//! Every network test binds a fresh IPv4 loopback socket and synthetic
//! credentials. No browser, DSH binary or stored profile is touched.
use super::*;
use futures_util::{SinkExt, StreamExt};
use http_body_util::{BodyExt, Full};
use hyper::{
    body::{Bytes, Incoming},
    service::service_fn,
    Request, Response,
};
use hyper_util::rt::TokioIo;
use std::{
    convert::Infallible,
    time::{SystemTime, UNIX_EPOCH},
};
use tokio::{
    net::TcpListener,
    sync::{mpsc, oneshot},
    time::{timeout, Duration},
};
use tokio_tungstenite::{
    tungstenite::{handshake::derive_accept_key, protocol::Role, Message},
    WebSocketStream,
};
type WebReply = Response<Full<Bytes>>;
const KEY: &str = "synthetic_key_123456789";
const COOKIE: &str = "fixture=opaque";
const MAX_WAIT: Duration = Duration::from_secs(4);
struct RequestLog {
    method: String,
    payload: V,
    respond: oneshot::Sender<V>,
}
impl RequestLog {
    fn ok(self, value: V) {
        self.respond.send(json!({"ok":true,"value":value})).ok();
    }
    fn fail(self, code: &str) {
        self.respond
            .send(json!({"ok":false,"error":{"code":code}}))
            .ok();
    }
}
#[derive(Clone)]
struct Mock {
    calls: mpsc::UnboundedSender<RequestLog>,
    frames: mpsc::UnboundedSender<(V, mpsc::UnboundedSender<V>)>,
    target: &'static str,
}
impl Mock {
    async fn respond(
        &self,
        mut request: Request<Incoming>,
    ) -> std::result::Result<WebReply, Infallible> {
        if request.uri().path() == "/connect" {
            assert_eq!(
                request.uri().query(),
                Some("token=synthetic_key_123456789&interactions=none")
            );
            assert!(request.headers().get("cookie").is_none());
            return Ok(Response::builder()
                .status(302)
                .header("Location", self.target)
                .header("Set-Cookie", "fixture=opaque; Path=/; HttpOnly")
                .body(Full::default())
                .unwrap());
        }
        assert_eq!(request.headers()["cookie"], COOKIE);
        if request.uri().path() == "/api/remote.mux" {
            let accept = derive_accept_key(request.headers()["sec-websocket-key"].as_bytes());
            let upgrading = hyper::upgrade::on(&mut request);
            let frames = self.frames.clone();
            tokio::spawn(async move {
                let Ok(io) = upgrading.await else { return };
                let mut ws =
                    WebSocketStream::from_raw_socket(TokioIo::new(io), Role::Server, None).await;
                let (tx, mut rx) = mpsc::unbounded_channel::<V>();
                loop {
                    tokio::select! {
                        value=rx.recv()=>match value{
                            Some(v) if !v.is_null()=>{if ws.send(Message::Text(v.to_string().into())).await.is_err(){break}}
                            _=>{let _=ws.close(None).await;break}
                        },
                        raw=ws.next()=>match raw{
                            Some(Ok(Message::Text(message)))=>{if frames.send((serde_json::from_str(&message).unwrap(),tx.clone())).is_err(){break}}
                            Some(Ok(Message::Ping(p)))=>{let _=ws.send(Message::Pong(p)).await;}
                            _=>break,
                        }
                    }
                }
            });
            return Ok(Response::builder()
                .status(101)
                .header("Upgrade", "websocket")
                .header("Connection", "Upgrade")
                .header("Sec-WebSocket-Accept", accept)
                .body(Full::default())
                .unwrap());
        }
        let method = request
            .uri()
            .path()
            .strip_prefix("/api/")
            .unwrap()
            .to_string();
        let msg: V = serde_json::from_slice(&request.collect().await.unwrap().to_bytes()).unwrap();
        assert_eq!(msg["type"], "client-request");
        assert_eq!(msg["method"], method);
        let result = if method == "session/list" {
            assert_eq!(msg["payload"]["args"], json!({"_request":{}}));
            json!({"ok":true,"value":{"items":[{"sessionId":"selected","cwd":r"C:\private\Example","title":"Example","updatedAt":99},{"sessionId":"private","origin":"subagent"},{"sessionId":"retired","formatStatus":"migration-required"}]}})
        } else {
            let (tx, rx) = oneshot::channel();
            self.calls
                .send(RequestLog {
                    method,
                    payload: msg["payload"]["args"]["request"].clone(),
                    respond: tx,
                })
                .unwrap();
            match rx.await {
                Ok(v) => v,
                Err(_) => {
                    return Ok(Response::builder()
                        .status(503)
                        .body(Full::default())
                        .unwrap())
                }
            }
        };
        let reply = json!({"type":"server-response","rpcId":msg["rpcId"],"result":result});
        Ok(Response::new(Full::new(Bytes::from(reply.to_string()))))
    }
}
struct Lab {
    app: Service,
    inbox: mpsc::Receiver<(String, V)>,
    calls: mpsc::UnboundedReceiver<RequestLog>,
    frames: mpsc::UnboundedReceiver<(V, mpsc::UnboundedSender<V>)>,
    link: String,
    server: tokio::task::JoinHandle<()>,
}
impl Drop for Lab {
    fn drop(&mut self) {
        self.server.abort()
    }
}
struct Socket(String, mpsc::UnboundedSender<V>);
impl Socket {
    fn item(&self, v: V) {
        self.1
            .send(json!({"type":"item","streamId":self.0,"value":v}))
            .unwrap()
    }
    fn live(&self, index: i64, text: &str) {
        self.item(json!({"type":"assistant-stream","frame":{"type":"chunk","attemptId":"a","index":index,"chunk":{"type":"text-delta","text":text}}}))
    }
    fn start(&self) {
        self.item(json!({"type":"assistant-stream","frame":{"type":"start","attemptId":"a"}}))
    }
    fn event(&self, evt: V) {
        self.item(json!({"type":"event","event":evt}))
    }
}
impl Lab {
    async fn bind(target: &'static str, cap: usize) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let link = format!("http://{}/?token={KEY}", listener.local_addr().unwrap());
        let (tx, inbox) = mpsc::channel(cap);
        let app = Service::new(tx);
        let (actions, calls) = mpsc::unbounded_channel();
        let (frames_tx, frames) = mpsc::unbounded_channel();
        let server = tokio::spawn(async move {
            let mock = Mock {
                calls: actions,
                frames: frames_tx,
                target,
            };
            while let Ok((socket, _)) = listener.accept().await {
                let mock = mock.clone();
                tokio::spawn(async move {
                    let service = service_fn(move |request| {
                        let m = mock.clone();
                        async move { m.respond(request).await }
                    });
                    let _ = hyper::server::conn::http1::Builder::new()
                        .serve_connection(TokioIo::new(socket), service)
                        .with_upgrades()
                        .await;
                });
            }
        });
        Self {
            app,
            inbox,
            calls,
            frames,
            link,
            server,
        }
    }
    async fn packet(&mut self, ty: &str) -> V {
        let (peer, p) = timeout(MAX_WAIT, self.inbox.recv())
            .await
            .expect("mobile response")
            .unwrap();
        assert_eq!(peer, "1");
        assert_eq!(p["type"], ty, "{}", view::cut(&p.to_string(), 350));
        p
    }
    async fn expect(&mut self, method: &str) -> RequestLog {
        let call = timeout(MAX_WAIT, self.calls.recv())
            .await
            .expect("rpc")
            .unwrap();
        assert_eq!(call.method, method);
        assert_eq!(call.payload["sessionId"], "selected");
        call
    }
    async fn open(&mut self, id: &str) -> Socket {
        self.app
            .handle(
                "1",
                json!({"type":"dsh_follow","sessionId":"selected","id":id}),
            )
            .await;
        loop {
            let (event, tx) = timeout(MAX_WAIT, self.frames.recv())
                .await
                .expect("open frame")
                .unwrap();
            if event["type"] == "cancel" {
                continue;
            }
            assert_eq!(event["type"], "open");
            assert_eq!(event["endpoint"], "session/follow");
            let p = &event["payload"]["args"]["request"];
            assert_eq!(p["address"]["sessionId"], "selected");
            assert_eq!(p["assistantStream"], true);
            assert_eq!(p["maxMessages"], 28);
            return Socket(field(&event, "streamId").to_owned(), tx);
        }
    }

    async fn authorize(&mut self) {
        self.app.authorize(&self.link).await.unwrap();
        assert!(self.app.ready());
        self.app
            .handle("1", json!({"type":"dsh_list","id":"list"}))
            .await;
        let list = self.packet("dsh_sessions").await;
        assert_eq!(
            list["sessions"],
            json!([{"id":"selected","title":"Example","project":"Example","running":false,"updatedAt":99}])
        );
    }
    async fn start(cap: usize) -> (Self, Socket) {
        let mut lab = Self::bind("/api/remote.mux", cap).await;
        lab.authorize().await;
        let sock = lab.open("w").await;
        sock.item(json!({"type":"snapshot","records":[{"event":event("user",1,"history")}]}));
        let frame = lab.packet("dsh_snapshot").await;
        assert_eq!(frame["messages"][0]["text"], "history");
        assert_eq!(frame["revision"], 1);
        (lab, sock)
    }
    fn spawn(&self, msg: V) -> tokio::task::JoinHandle<bool> {
        let app = self.app.clone();
        tokio::spawn(async move { app.handle("1", msg).await })
    }
}
fn event(role: &str, seq: i64, text: &str) -> V {
    let message = json!({"role":role,"content":[{"type":"text","text":text}]});
    let data = if role == "assistant" {
        json!({"message":message})
    } else {
        message
    };
    json!({"type":format!("{role}/message"),"seq":seq,"data":data,"time":1_800_000_000_000_i64})
}
fn prompt(text: &str) -> V {
    let expiry = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_millis() as u64
        + 60_000;
    json!({"type":"dsh_send","id":"stable-id","sessionId":"selected","watchId":"w","text":text,"expiresAt":expiry})
}
#[test]
fn token_is_loopback_only_no_hidden_identity() {
    let launch = format!("dsh web: http://localhost:3080/?token={KEY}");
    let parsed = rpc::parse(&launch).unwrap();
    assert_eq!(parsed.0, 3080);
    assert_eq!(*parsed.1, KEY);
    for name in [
        "user@127.0.0.1",
        "127.0.0.1.example.invalid",
        "[::1]",
        "192.168.100.16",
        "127.1",
        "localhost.",
        "localhost?b",
    ] {
        assert!(rpc::parse(&format!("http://{name}:3080/?token={KEY}")).is_err())
    }
    for trailer in ["/", "#test", "&other=yes", "&token=another"] {
        assert!(rpc::parse(&format!("{launch}{trailer}")).is_err())
    }
}
#[tokio::test]
async fn no_redirect_away_from_mux() {
    let lab = Lab::bind("https://example.invalid/steal", 2).await;
    assert_eq!(lab.app.authorize(&lab.link).await.unwrap_err(), VERSION);
    assert!(!lab.app.ready())
}
#[tokio::test]
async fn hidden_content_and_resync_on_gap() {
    let (mut lab, socket) = Lab::start(10).await;
    socket.start();
    let p = lab.packet("dsh_live_start").await;
    assert_eq!(p["revision"], 2);
    socket.item(json!({"type":"assistant-stream","frame":{"type":"chunk","attemptId":"a","index":0,"chunk":{"type":"internal","text":"PRIVATE"}}}));
    socket.live(1, "v");
    socket.live(1, "replay");
    socket.live(2, "isible");
    let delta = lab.packet("dsh_delta").await;
    assert_eq!(delta["text"], "visible");
    socket.live(4, "gap");
    assert_eq!(lab.packet("dsh_stream_closed").await["code"], "stream-gap");
    lab.app.handle("1", prompt("no")).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "watch-required");
    assert!(lab.calls.try_recv().is_err());
}
#[tokio::test]
async fn uncertain_receipt_recovers_without_resend_across_reauth() {
    let (mut lab, _) = Lab::start(10).await;
    let first = lab.spawn(prompt("hello"));
    let call = lab.expect("session/prompt").await;
    assert_eq!(call.payload["mode"], "queue");
    assert_eq!(
        call.payload["content"],
        json!([{"type":"text","text":"hello"}])
    );
    let rid = call.payload["requestId"].clone();
    call.fail("gateway/cancelled");
    assert!(first.await.unwrap());
    assert_eq!(lab.packet("dsh_receipt").await["status"], "uncertain");
    lab.app.close().await;
    assert!(!lab.app.ready());
    lab.authorize().await;
    let _new = lab.open("w").await;
    lab.app.handle("1", prompt("hello")).await;
    assert_eq!(lab.packet("dsh_receipt").await["status"], "uncertain");
    let check = lab.spawn(
        json!({"type":"dsh_check","id":"check","sessionId":"selected","requestId":"stable-id"}),
    );
    lab.expect("session/state").await.ok(json!({"queue":[]}));
    let page = timeout(MAX_WAIT, lab.calls.recv()).await.unwrap().unwrap();
    assert_eq!(page.method, "session/events");
    assert_eq!(page.payload["address"]["sessionId"], "selected");
    page.ok(json!({"records":[{"event":{"type":"user/message","data":{"source":{"rpcId":rid}}}}]}));
    assert!(check.await.unwrap());
    assert_eq!(lab.packet("dsh_receipt").await["status"], "accepted");
    lab.app.handle("1", prompt("hello")).await;
    assert_eq!(lab.packet("dsh_receipt").await["status"], "accepted");
    assert!(lab.calls.try_recv().is_err());
}
#[tokio::test]
async fn repeated_nonce_conflict_and_shutdown_during_post() {
    let (mut lab, _) = Lab::start(10).await;
    let first = lab.spawn(prompt("hello"));
    let call = lab.expect("session/prompt").await;
    assert!(!lab.app.try_quiesce());
    assert_eq!(lab.app.authorize(&lab.link).await.unwrap_err(), "busy");
    lab.app.handle("1", prompt("hello")).await;
    assert_eq!(lab.packet("dsh_receipt").await["status"], "sending");
    lab.app.handle("1", prompt("changed")).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "request-conflict");
    call.ok(json!({"accepted":true}));
    assert!(first.await.unwrap());
    assert_eq!(lab.packet("dsh_receipt").await["status"], "accepted");
    lab.app.handle("1", prompt("hello")).await;
    assert_eq!(lab.packet("dsh_receipt").await["status"], "accepted");
    assert!(lab.app.try_quiesce());
    lab.app.handle("1", prompt("hello")).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "busy");
    lab.app.resume();
    assert!(lab.app.ready());
    assert!(lab.calls.try_recv().is_err());
}
#[tokio::test]
async fn watch_rejection_expiry_and_read_only_model() {
    let (mut lab, _) = Lab::start(10).await;
    let mut bad = prompt("not sent");
    bad["expiresAt"] = 1.into();
    lab.app.handle("1", bad).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "request-expired");
    lab.app.handle("2", prompt("wrong peer")).await;
    let (peer, out) = lab.inbox.recv().await.unwrap();
    assert_eq!(peer, "2");
    assert_eq!(out["code"], "watch-required");
    let mut wrong = prompt("wrong task");
    wrong["watchId"] = "w2".into();
    lab.app.handle("1", wrong).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "watch-required");
    lab.app.disconnect("1");
    lab.app.handle("1", prompt("disconnected")).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "watch-required");
    for op in ["dsh_model", "dsh_select_model", "session/selectModel"] {
        assert!(
            !lab.app
                .handle("1", json!({"type":op,"id":"try","model":"bad"}))
                .await
        )
    }
    assert!(lab.calls.try_recv().is_err())
}

#[test]
fn public_rows_only_and_tool_cursor() {
    let mut items: Vec<_> = (1..=21)
        .map(|i| json!({"event":event("user",i,&format!("visible {i}"))}))
        .collect();
    items.push(json!({"event":{"type":"user/message","seq":22,"data":{"content":"synthetic","source":{"kind":"tool"}}}}));
    items.push(json!({"event":{"type":"assistant/message","seq":23,"data":{"message":{"content":[{"type":"thought","text":"secret"}]}}}}));
    items.reverse();
    let view = view::history(&json!({"records":items}));
    assert_eq!(view["messages"].as_array().unwrap().len(), 15);
    assert_eq!(view["before"], 7);
    assert_eq!(view["hasMore"], true);
    assert!(!view.to_string().contains("secret"));
    let tools = view::history(
        &json!({"records":[{"event":{"type":"tool/result","seq":31}}],"hasMore":true}),
    );
    assert_eq!(tools, json!({"messages":[],"before":31,"hasMore":true}));
}
#[test]
fn long_unicode_tail_and_visible_cut() {
    let content = "段🙂".repeat(46000) + "END";
    let mut rows: Vec<V> = (1..=16)
        .map(|i| json!({"event":event("assistant",i,&content)}))
        .collect();
    let mut seen = 0;
    while !rows.is_empty() {
        let page = view::history(&json!({"records":rows}));
        assert!(page.to_string().len() < HISTORY_BYTES + 2048);
        let messages = page["messages"].as_array().unwrap();
        assert!(!messages.is_empty());
        for msg in messages {
            assert_eq!(msg["text"], content);
            assert!(msg.get("truncated").is_none());
            seen += 1
        }
        let limit = page["before"].as_i64().unwrap();
        rows.retain(|r| r["event"]["seq"].as_i64().unwrap() < limit);
    }
    assert_eq!(seen, 16);
    for extra in [0, 1] {
        let row = view::transcript(&event("assistant", 1, &"z".repeat(MAX_TEXT + extra))).unwrap();
        assert_eq!(row.get("truncated").is_some(), extra > 0);
    }
}
fn projection(seq: i64, model: &str) -> V {
    json!({"kind":"sequenced","asOfSeq":seq,"values":{"modelSelection":{
        "next":{"provider":"deepseek","model":model,"key":"secret"},
        "lastUsed":{"provider":"dsh","model":"saved"}}}})
}
#[test]
fn only_model_routes_at_valid_cut() {
    let model = view::model(&projection(5, "valid"));
    assert_eq!(
        model["next"],
        json!({"provider":"deepseek","model":"valid"})
    );
    assert_eq!(model["lastUsed"], json!({"provider":"dsh","model":"saved"}));
    for name in ["\n", "x\x07", " name", "x\u{200e}"] {
        assert!(view::model(&projection(5, name))["next"].is_null())
    }
    assert_eq!(view::model(&projection(-2, "no")), view::unavailable(-1));
    assert_eq!(
        view::model(&projection(1_i64 << 53, "no")),
        view::unavailable(-1)
    )
}
#[tokio::test]
async fn model_projection_cannot_delay_or_scroll_chat() {
    let (mut lab, sock) = Lab::start(16).await;
    sock.event(json!({"type":"model/selection","seq":2}));
    let change = lab.expect("session/projections").await;
    sock.event(json!({"type":"request/header","seq":3}));
    sock.start();
    sock.live(0, "hi");
    assert_eq!(lab.packet("dsh_live_start").await["revision"], 2);
    assert_eq!(lab.packet("dsh_delta").await["revision"], 3);
    change.ok(projection(2, "old"));
    let latest = lab.expect("session/projections").await;
    latest.ok(projection(3, "new"));
    let updated = lab.packet("dsh_model").await;
    assert_eq!(updated["modelSelection"]["next"]["model"], "new");
    assert!(updated.get("revision").is_none() && !updated.to_string().contains("secret"));
    sock.event(json!({"type":"model/selection","seq":4}));
    lab.expect("session/projections").await.fail("unsupported");
    assert_eq!(
        lab.packet("dsh_model").await["modelSelection"],
        view::unavailable(4)
    );
    sock.live(1, "!");
    assert_eq!(lab.packet("dsh_delta").await["revision"], 4)
}

#[tokio::test]
async fn snapshot_replaces_pending_chunks_and_replayed_start() {
    let (mut lab, sock) = Lab::start(12).await;
    sock.start();
    lab.packet("dsh_live_start").await;
    sock.live(0, "hello");
    sock.item(
        json!({"type":"snapshot","assistantStream":{"activeAttempt":{"attemptId":"a","nextIndex":1,
        "stream":[{"type":"private","texts":["NO"]},{"type":"text-chunks","texts":["hello"]}]}}}),
    );
    let snapshot = lab.packet("dsh_snapshot").await;
    assert_eq!(snapshot["live"], "hello");
    sock.start();
    sock.live(0, "old");
    sock.live(1, " new");
    sock.item(json!({"type":"snapshot","assistantStream":{"activeAttempt":{"attemptId":"a","nextIndex":1,"stream":[]}}}));
    assert_eq!(lab.packet("dsh_delta").await["text"], " new");
    sock.item(json!({"type":"assistant-stream","frame":{"type":"end","attemptId":"a","outcome":{"eventType":"assistant/message"}}}));
    sock.event(event("assistant", 2, "hello new"));
    assert_eq!(lab.packet("dsh_message").await["settles"], "a")
}
#[tokio::test]
async fn slow_reader_coalesces_before_final_event() {
    let (mut lab, sock) = Lab::start(1).await;
    sock.start();
    sock.live(0, "first");
    // The only outbound slot is held by start, delaying the initial flush.
    tokio::time::sleep(Duration::from_millis(120)).await;
    let parts = (1..100).map(|i| format!("{i}段🙂")).collect::<Vec<_>>();
    for (i, part) in parts.iter().enumerate() {
        sock.live(i as i64 + 1, part)
    }
    sock.event(event("assistant", 2, &format!("first{}", parts.concat())));
    tokio::time::sleep(Duration::from_millis(70)).await;
    assert_eq!(lab.packet("dsh_live_start").await["revision"], 2);
    assert_eq!(lab.packet("dsh_delta").await["text"], "first");
    assert_eq!(lab.packet("dsh_delta").await["text"], parts.concat());
    let final_msg = lab.packet("dsh_message").await;
    assert_eq!(final_msg["revision"], 5);
    assert_eq!(final_msg["settles"], "a")
}
#[tokio::test]
async fn history_correction_cannot_end_new_attempt_and_tool_only_ends_it() {
    let (mut lab, sock) = Lab::start(10).await;
    sock.start();
    lab.packet("dsh_live_start").await;
    sock.event(event("assistant", 1, "correction"));
    assert_eq!(lab.packet("dsh_message").await["settles"], "");
    sock.live(0, "new text");
    sock.event(json!({"type":"assistant/message","seq":2,"data":{"message":{"content":[{"type":"tool","text":"PRIVATE"}]}}}));
    assert_eq!(lab.packet("dsh_delta").await["text"], "new text");
    let end = lab.packet("dsh_live_end").await;
    assert!(!end.to_string().contains("PRIVATE"));
    assert_eq!(end["attempt"], "a");
    sock.event(event("assistant", 3, "next message"));
    assert_eq!(lab.packet("dsh_message").await["settles"], "")
}
#[tokio::test]
async fn replacing_watch_cancels_projection_no_old_peer_writes() {
    let (mut lab, old) = Lab::start(10).await;
    old.event(json!({"type":"model/selection","seq":3}));
    let pending = lab.expect("session/projections").await;
    let fresh = lab.open("fresh").await;
    pending.ok(projection(3, "old-data"));
    old.event(event("user", 9, "previous view"));
    fresh.item(json!({"type":"snapshot","records":[]}));
    let page = lab.packet("dsh_snapshot").await;
    assert_eq!(page["watchId"], "fresh");
    assert_eq!(page["revision"], 1);
    lab.app
        .handle("1", json!({"id":"old","type":"dsh_unfollow","watchId":"w"}))
        .await;
    fresh.event(event("assistant", 5, "hi"));
    assert_eq!(lab.packet("dsh_message").await["message"]["text"], "hi");
    lab.app
        .handle(
            "1",
            json!({"id":"drop","type":"dsh_unfollow","watchId":"fresh"}),
        )
        .await;
    let (frame, _) = timeout(MAX_WAIT, lab.frames.recv()).await.unwrap().unwrap();
    assert_eq!(frame["type"], "cancel");
    assert_eq!(frame["streamId"], fresh.0)
}
#[tokio::test]
async fn safe_history_parameters_and_no_secrets() {
    let (mut lab, _) = Lab::start(10).await;
    let mut p =
        json!({"type":"dsh_page","id":"next","sessionId":"selected","watchId":"w","before":-3});
    lab.app.handle("1", p.clone()).await;
    assert_eq!(lab.packet("dsh_error").await["code"], "invalid-cursor");
    p["before"] = 45.into();
    let page = lab.spawn(p);
    let call = timeout(MAX_WAIT, lab.calls.recv()).await.unwrap().unwrap();
    assert_eq!(call.method, "session/events");
    assert_eq!(
        call.payload,
        json!({"address":{"kind":"session","sessionId":"selected"},"maxMessages":28,"beforeSeq":45})
    );
    call.ok(json!({"records":[{"event":{"type":"assistant/message","seq":44,"data":{
        "message":{"content":[{"type":"private","text":"NO"}]},"stream":[{"type":"text-chunks","texts":["汉","字"]}]}}}],"hasMore":true}));
    assert!(page.await.unwrap());
    let response = lab.packet("dsh_history").await;
    assert_eq!(response["messages"][0]["text"], "汉字");
    assert!(!response.to_string().contains("NO"));
    assert_eq!(response["before"], 44)
}
#[tokio::test]
async fn cancelled_post_and_queue_confirmation() {
    let (mut lab, _) = Lab::start(10).await;
    let sent = lab.spawn(prompt("hello"));
    let request = lab.expect("session/prompt").await;
    let rid = request.payload["requestId"].clone();
    sent.abort();
    let _ = sent.await;
    drop(request);
    lab.app.handle("1", prompt("hello")).await;
    assert_eq!(lab.packet("dsh_receipt").await["status"], "uncertain");
    let checked = lab.spawn(
        json!({"type":"dsh_check","id":"verify","sessionId":"selected","requestId":"stable-id"}),
    );
    lab.expect("session/state")
        .await
        .ok(json!({"queue":[{"rpcId":rid}]}));
    checked.await.unwrap();
    assert_eq!(lab.packet("dsh_receipt").await["status"], "accepted");
    assert!(lab.calls.try_recv().is_err())
}
#[tokio::test]
async fn unplugging_socket_retires_watch_and_revokes_cookie() {
    let (mut lab, socket) = Lab::start(10).await;
    socket.1.send(V::Null).unwrap();
    assert_eq!(lab.packet("dsh_stream_closed").await["code"], OFFLINE);
    assert!(!lab.app.ready());
    lab.app
        .handle("1", json!({"id":"again","type":"dsh_list"}))
        .await;
    assert_eq!(lab.packet("dsh_error").await["code"], AUTH);
    assert!(lab.calls.try_recv().is_err());
}
