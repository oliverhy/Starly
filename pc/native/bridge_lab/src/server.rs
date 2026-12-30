//! Disposable loopback WS endpoint for testing the phone's read protocol.
//! No pairing, discovery, native queue, shell, file path or send operations.
use crate::{json, output, read_packet, run, Engine, Result, THREAD, V};
use futures_util::{SinkExt, StreamExt};
use std::{io, net::Ipv4Addr, time::Duration};
use subtle::ConstantTimeEq;
use tokio::{net::TcpListener, sync::mpsc, time::timeout};
use tokio_tungstenite::{
    accept_hdr_async_with_config,
    tungstenite::{
        handshake::server::{ErrorResponse, Request, Response},
        protocol::WebSocketConfig,
        Message,
    },
};

fn key<'a>(msg: &'a V, field: &str) -> &'a str {
    msg[field].as_str().unwrap_or_default()
}
struct View {
    engine: Engine,
    revision: u64,
    live: bool,
    watching: bool,
}
impl View {
    fn snapshot(&self, id: &str) -> V {
        json!({"type":"codex_snapshot","id":id,"available":true,"readLanes":1,"syncProtocol":2,
            "threads":[{"id":THREAD,"title":"Starly 离线样本","status":"unknown","readOnly":true}],
            "projects":[],"quota":{},"labReadOnly":true})
    }

    fn read(&mut self, msg: V) -> Result<Option<V>> {
        let id = key(&msg, "id");
        let thread = key(&msg, "threadId");
        if id.len() > 160 {
            return Err("id too long");
        }
        match key(&msg, "type") {
            "ping" => Ok(Some(json!({"type":"pong","id":id}))),
            "codex_snapshot_request" => Ok(Some(self.snapshot(id))),
            "codex_watch" if thread == THREAD || thread.is_empty() => {
                self.watching = thread == THREAD;
                Ok(None)
            }
            "codex_thread_request" if thread == THREAD => {
                let cursor = key(&msg, "beforeMessageId");
                let before = cursor.strip_prefix("rollout:").unwrap_or(cursor);
                if !cursor.is_empty() && before.is_empty() {
                    return Err("invalid cursor");
                }
                if before.len() > 512 {
                    return Err("invalid cursor");
                }
                let args = json!({"op":"page","limit":msg["limit"].as_u64().unwrap_or(15).clamp(1,100),
                    "textHistory":msg["historyMode"]=="text","before":before,
                    "mergeLive":self.live && before.is_empty()});
                let mut page = run(&mut self.engine, args)?["page"].take();
                page["id"] = THREAD.into();
                page["title"] = "Starly 离线样本".into();
                page["revision"] = self.revision.into();
                page["readOnly"] = true.into();
                Ok(Some(json!({"type":"codex_thread","id":id,"thread":page})))
            }
            _ => Err("read-only fixture"),
        }
    }

    fn input(&mut self, msg: V) -> Result<Option<V>> {
        let events = msg["events"].as_array().ok_or("expected events")?;
        if events.is_empty()
            || events.len() > 128
            || events.iter().any(|ev| ev["params"]["threadId"] != THREAD)
        {
            return Err("invalid fixture event");
        }
        let mut delta =
            run(&mut self.engine, json!({"op":"stream","events":events}))?["delta"].take();
        if delta.is_null() {
            return Ok(None);
        }
        self.live = true;
        self.revision += 1;
        delta["revision"] = self.revision.into();
        delta["updateMode"] = "delta".into();
        if !self.watching {
            return Ok(None);
        }
        Ok(Some(json!({"type":"codex_thread","thread":delta})))
    }
}

// Native HarmonyOS WebSocket clients always send this specific Origin. Require
// an explicit USB fixture invocation, never relax the default endpoint or node.
pub async fn serve(engine: Engine, usb_fixture: bool) -> Result<()> {
    let mut bytes = [0; 32];
    getrandom::getrandom(&mut bytes).map_err(|_| "rng")?;
    let token = hex::encode(bytes);
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
        .await
        .map_err(|_| "bind")?;
    let port = listener.local_addr().map_err(|_| "endpoint")?.port();
    let (tx, mut rx) = mpsc::channel(8);
    std::thread::spawn(move || {
        let mut input = io::stdin().lock();
        while let Ok(Some(row)) = read_packet(&mut input) {
            if tx.blocking_send(row).is_err() {
                break;
            }
        }
    });
    let mut view = View {
        engine,
        revision: 1,
        live: false,
        watching: false,
    };
    // The test launcher alone reads this single line. Never save it to disk.
    output(json!({"token":token,"port":port,"thread":THREAD}))?;
    loop {
        let stream = tokio::select! {
            input=rx.recv()=>{if let Some(batch)=input{view.input(batch)?;continue;}else{return Ok(());}}
            conn=listener.accept()=>conn.map_err(|_|"accept")?.0,
        };
        let authorize = |req: &Request, resp: Response| {
            let supplied = req
                .uri()
                .query()
                .and_then(|s| s.strip_prefix("token="))
                .unwrap_or_default();
            let mut origins = req.headers().get_all("origin").iter();
            let origin_ok = if usb_fixture {
                origins.next().map(|h| h.as_bytes()) == Some(b"http://127.0.0.1".as_slice())
                    && origins.next().is_none()
            } else {
                origins.next().is_none()
            };
            if req.uri().path() == "/"
                && origin_ok
                && bool::from(token.as_bytes().ct_eq(supplied.as_bytes()))
            {
                Ok(resp)
            } else {
                let mut err = ErrorResponse::new(None);
                *err.status_mut() = tokio_tungstenite::tungstenite::http::StatusCode::FORBIDDEN;
                Err(err)
            }
        };
        let config = WebSocketConfig::default()
            .max_message_size(Some(16384))
            .max_frame_size(Some(16384));
        let Ok(Ok(mut ws)) = timeout(
            Duration::from_secs(2),
            accept_hdr_async_with_config(stream, authorize, Some(config)),
        )
        .await
        else {
            continue;
        };
        view.watching = false;

        let hello = json!({"type":"hello","syncProtocol":2,"readLanes":1,"computer":"Starly Rust Lab","labReadOnly":true});
        let mut initial = std::collections::VecDeque::from([hello, view.snapshot("")]);
        loop {
            let next = if let Some(value) = initial.pop_front() {
                Some(value)
            } else {
                tokio::select! {
                    batch=rx.recv()=>match batch {
                        Some(events)=>view.input(events)?,
                        None=>return Ok(()),
                    },
                    item=ws.next()=>match item {
                        Some(Ok(Message::Text(data)))=>{
                            let Ok(msg)=serde_json::from_str::<V>(&data) else {break;};
                            let id=key(&msg,"id").chars().take(160).collect::<String>();
                            view.read(msg).unwrap_or_else(|why|Some(json!({"type":"error","id":id,"message":why})))
                        }
                        Some(Ok(Message::Ping(_)|Message::Pong(_)))=>continue,
                        _=>break,
                    }
                }
            };
            if let Some(out) = next {
                if !matches!(
                    timeout(
                        Duration::from_secs(3),
                        ws.send(Message::Text(out.to_string().into()))
                    )
                    .await,
                    Ok(Ok(()))
                ) {
                    break;
                }
            }
        }
    }
}
