//! Isolated transcripts. The injected launcher has no executable and all
//! communication is over tokio's in-memory duplex stream.
use super::*;
use tokio::{
    io::{split, AsyncBufReadExt, AsyncWriteExt, BufReader, DuplexStream, ReadHalf, WriteHalf},
    time::timeout,
};
const T: &str = "11111111-2222-3333-8888-999999999999";
const T2: &str = "11111111-2222-3333-8888-999999999998";
const LIMIT: Duration = Duration::from_secs(6);
type Connections = mpsc::UnboundedReceiver<DuplexStream>;
struct Pipe {
    read: BufReader<ReadHalf<DuplexStream>>,
    write: WriteHalf<DuplexStream>,
}
impl Pipe {
    async fn open(rx: &mut Connections) -> Self {
        let pipe = timeout(LIMIT, rx.recv()).await.unwrap().unwrap();
        let (a, b) = split(pipe);
        let mut wire = Self {
            read: BufReader::new(a),
            write: b,
        };
        wire.answer("initialize", json!({"userAgent":"fixture"}))
            .await;
        assert_eq!(wire.next().await["method"], "initialized");
        wire
    }
    async fn next(&mut self) -> V {
        let mut line = String::new();
        let len = timeout(LIMIT, self.read.read_line(&mut line))
            .await
            .unwrap()
            .unwrap();
        assert!(len > 0, "backend closed unexpectedly");
        serde_json::from_str(&line).unwrap()
    }
    async fn send(&mut self, p: V) {
        self.write
            .write_all(format!("{p}\n").as_bytes())
            .await
            .unwrap();
    }
    async fn answer(&mut self, method: &str, reply: V) -> V {
        let p = self.next().await;
        assert_eq!(field(&p, "method"), method);
        self.send(json!({"id":p["id"],"result":reply})).await;
        p["params"].clone()
    }
    async fn quiet(&mut self) {
        let mut line = String::new();
        assert!(
            timeout(Duration::from_millis(40), self.read.read_line(&mut line))
                .await
                .is_err(),
            "unexpected RPC: {line}"
        );
    }
    async fn started(&mut self) {
        self.send(json!({"method":"turn/started","params":{"threadId":T,"turn":{"id":"run-1","status":"inProgress"}}})).await
    }
    async fn completed(&mut self) {
        self.send(json!({"method":"turn/completed","params":{"threadId":T,"turn":{"id":"run-1","status":"completed"}}})).await
    }
}
async fn fixture() -> (Backend, Connections, mpsc::Receiver<BackendEvent>) {
    let (mut app, events) = Backend::new(Path::new("unused-fixture"), None);
    let (tx, rx) = mpsc::unbounded_channel();
    Arc::get_mut(&mut app.0).unwrap().launcher.fixture = Some(tx);
    app.set_peer("a", true).await;
    app.set_peer("b", true).await;
    (app, rx, events)
}
fn row() -> V {
    json!({"queueId":"q-local","threadId":T,"deliveryMode":"background","submitMode":"enter","text":"test","images":[]})
}
fn command(kind: &str, id: &str) -> V {
    json!({"type":kind,"id":id,"threadId":T})
}
async fn fire(app: &Backend, row: V) -> tokio::task::JoinHandle<V> {
    let b = app.clone();
    tokio::spawn(async move { b.deliver(row).await })
}
async fn running(app: &Backend, rx: &mut Connections) -> Pipe {
    let call = fire(app, row()).await;
    let mut mock = Pipe::open(rx).await;
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T,"status":{"type":"idle"}}}),
    )
    .await;
    let request = mock.next().await;
    assert_eq!(request["method"], "turn/start");
    let args = &request["params"];
    mock.started().await;
    mock.send(json!({"id":request["id"],"result":{"turn":{"id":"run-1","status":"inProgress"}}}))
        .await;
    assert_eq!(args["clientUserMessageId"], "q-local");
    assert_eq!(call.await.unwrap()["state"], "running");
    mock
}
async fn broadcast(out: &mut mpsc::Receiver<BackendEvent>, kind: &str) -> V {
    timeout(LIMIT, async {
        loop {
            if let BackendEvent::Broadcast(p) = out.recv().await.unwrap() {
                if field(&p, "type") == kind {
                    return p;
                }
            }
        }
    })
    .await
    .unwrap()
}
async fn end(out: &mut mpsc::Receiver<BackendEvent>) -> (String, String, String) {
    timeout(LIMIT, async {
        loop {
            if let BackendEvent::Terminal {
                thread,
                turn,
                status,
            } = out.recv().await.unwrap()
            {
                return (thread, turn, status);
            }
        }
    })
    .await
    .unwrap()
}

#[tokio::test]
async fn desktop_proxy_loss_falls_back_to_readonly_history_without_ownership() {
    let (app, mut rx, _out) = fixture().await;
    app.set_read_rpc(Arc::new(|method, params| {
        Box::pin(async move {
            assert_eq!(method, "thread/turns/list");
            assert_eq!(params["threadId"], T);
            Err("proxy not available".to_string())
        })
    }));
    let reader = app.clone();
    let job = tokio::spawn(async move { reader.wait_receipt(T, "baseline", "correct", 0).await });
    let mut mock = Pipe::open(&mut rx).await;
    for thread in [T2, T] {
        let params = mock
            .answer(
                "thread/turns/list",
                json!({"threadId":thread,
            "data":[{"id":"new","status":"completed","items":[{"type":"userMessage",
            "content":[{"type":"text","text":"correct"}]}]},{"id":"baseline"}]}),
            )
            .await;
        assert_eq!(params["threadId"], T);
        assert_eq!(params["itemsView"], "full");
    }
    assert_eq!(job.await.unwrap(), Some(("new".into(), "completed")));
    assert!(app.0.state.lock().unwrap().owned.is_empty());
    mock.quiet().await;
    app.shutdown().await;
}
#[tokio::test(start_paused = true)]
async fn slow_receipt_and_missing_receipt_use_a_bounded_window_without_ui_or_writer_locks() {
    let (app, mut rx, _out) = fixture().await;
    let start = tokio::time::Instant::now();
    app.set_read_rpc(Arc::new(move |method, params| {
        Box::pin(async move {
            assert_eq!(method, "thread/turns/list");
            let mut rows = vec![json!({"id":"baseline","items":[{"type":"userMessage",
            "content":[{"type":"text","text":"same"}]}]})];
            if params["threadId"] == T && start.elapsed() >= Duration::from_secs(41) {
                rows.insert(
                    0,
                    json!({"id":"just-committed","status":"completed",
                "items":[{"type":"userMessage","content":[{"type":"text","text":"same"}]}]}),
                );
            }
            Ok(json!({"data":rows}))
        })
    }));
    let a = app.clone();
    let b = app.clone();
    let slow = tokio::spawn(async move { a.wait_receipt(T, "baseline", "same", 0).await });
    let missing = tokio::spawn(async move { b.wait_receipt(T2, "baseline", "same", 0).await });
    tokio::time::sleep(Duration::from_secs(14)).await;
    assert!(!slow.is_finished() && !missing.is_finished());
    assert!(app.0.ui.try_lock().is_ok());
    assert!(app.0.writer.try_lock().is_ok());
    assert_eq!(
        slow.await.unwrap(),
        Some(("just-committed".into(), "completed"))
    );
    assert_eq!(missing.await.unwrap(), None);
    assert!(
        start.elapsed() >= Duration::from_secs(45) && start.elapsed() < Duration::from_secs(46)
    );
    assert!(rx.try_recv().is_err());
    app.shutdown().await;
}
#[tokio::test]
async fn inert_new_unauthenticated_and_readonly_guards() {
    let (app, mut rx, _events) = fixture().await;
    assert!(app.rpc("turn/start", json!({})).await.is_err());
    let mut expired = row();
    expired["dispatchBefore"] = 1.into();
    assert_eq!(app.deliver(expired).await["state"], "deferred");
    assert_eq!(
        app.handle("x", command("codex_archive", "a"))
            .await
            .unwrap()["type"],
        "error"
    );
    let mut p = command("codex_user_input", "n");
    p["approvalId"] = "native-question-abc".into();
    assert!(app.handle("a", p).await.is_none());
    for key in [
        "threadId",
        "submitMode",
        "deliveryMode",
        "permissionMode",
        "model",
        "effort",
        "serviceTier",
    ] {
        let mut p = row();
        p[key] = "invalid$".into();
        assert_eq!(app.deliver(p).await["state"], "failed");
    }
    assert!(app.try_quiesce());
    assert_eq!(app.deliver(row()).await["state"], "waiting_user");
    assert_eq!(
        app.handle("a", command("codex_archive", "a"))
            .await
            .unwrap()["type"],
        "error"
    );
    assert!(rx.try_recv().is_err());
    app.resume();
    app.shutdown().await;
}

#[tokio::test]
async fn started_and_completed_before_start_ack_deliver_two_images_once() {
    let (app, mut rx, mut events) = fixture().await;
    let mut item = row();
    item["images"] = json!(["data:image/png;base64,AQID", "data:image/jpeg;base64,BAUG"]);
    item["model"] = "gpt-6.3-astra".into();
    item["effort"] = "high".into();
    item["serviceTier"] = "fast".into();
    let call = fire(&app, item).await;
    let mut mock = Pipe::open(&mut rx).await;
    assert!(!app.try_quiesce());
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T,"status":{"type":"idle"}}}),
    )
    .await;
    let update = mock.answer("thread/settings/update", json!({})).await;
    assert_eq!(update["threadId"], T);
    let start = mock.next().await;
    assert_eq!(start["method"], "turn/start");
    assert_eq!(start["params"]["input"].as_array().unwrap().len(), 3);
    assert_eq!(
        start["params"]["input"][2]["url"],
        "data:image/jpeg;base64,BAUG"
    );
    mock.started().await;
    mock.completed().await;
    mock.started().await;
    mock.completed().await;
    mock.send(json!({"id":start["id"],"result":{"turn":{"id":"run-1","status":"inProgress"}}}))
        .await;
    assert_eq!(call.await.unwrap()["state"], "completed");
    assert_eq!(
        end(&mut events).await,
        (T.into(), "run-1".into(), "completed".into())
    );
    assert!(!app.has_active());
    while let Ok(event) = events.try_recv() {
        assert!(!matches!(event, BackendEvent::Terminal { .. }))
    }
    mock.quiet().await;
    assert!(app.try_quiesce());
    app.shutdown().await;
}
#[tokio::test]
async fn external_writer_busy_or_switching_task_never_steers() {
    let (app, mut rx, _events) = fixture().await;
    let call = fire(&app, row()).await;
    let mut mock = Pipe::open(&mut rx).await;
    let req = mock.next().await;
    assert_eq!(req["method"], "thread/resume");
    mock.send(json!({"id":req["id"],"error":{"message":"already has an active writer"}}))
        .await;
    assert_eq!(call.await.unwrap()["state"], "waiting_user");
    let call = fire(&app, row()).await;
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T2,"status":{"type":"idle"}}}),
    )
    .await;
    assert_eq!(call.await.unwrap()["state"], "waiting_user");
    let call = fire(&app, row()).await;
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T,"status":{"type":"active"}}}),
    )
    .await;
    assert_eq!(call.await.unwrap()["state"], "deferred");
    mock.quiet().await;
    let call = fire(&app, row()).await;
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T,"status":{"type":"idle"}}}),
    )
    .await;
    let req = mock.next().await;
    assert_eq!(req["method"], "turn/start");
    mock.send(json!({"id":req["id"],"error":{"message":"active turn"}}))
        .await;
    assert_eq!(call.await.unwrap()["state"], "deferred");
    mock.quiet().await;
    app.shutdown().await;
}
#[tokio::test]
async fn abrupt_disconnect_or_missing_write_ack_never_triggers_retry() {
    let (app, mut rx, mut out) = fixture().await;
    let mock = running(&app, &mut rx).await;
    assert!(!app.try_quiesce());
    assert_eq!(
        (app.preflight())(T, "background"),
        starly_engine::DispatchCheck::Busy
    );
    assert_eq!(app.deliver(row()).await["state"], "deferred");
    drop(mock);
    assert_eq!(
        end(&mut out).await,
        (T.into(), "run-1".into(), "unconfirmed".into())
    );
    let call = fire(&app, row()).await;
    let mut mock = Pipe::open(&mut rx).await;
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T,"status":{"type":"idle"}}}),
    )
    .await;
    assert_eq!(mock.next().await["method"], "turn/start");
    drop(mock);
    assert_eq!(call.await.unwrap()["state"], "unconfirmed");
    assert!(rx.try_recv().is_err());
    app.shutdown().await;
}
#[tokio::test]
async fn create_rejects_untrusted_roots_and_replays_only_receipt() {
    let (app, mut rx, _events) = fixture().await;
    let dir = std::env::temp_dir().join(format!("starly-create-{}", nonce()));
    let root = dir.join("allowed");
    let other = dir.join("outside");
    std::fs::create_dir(&dir).unwrap();
    std::fs::create_dir(&root).unwrap();
    std::fs::create_dir(&other).unwrap();
    let authorized = root.clone();
    app.set_roots(Arc::new(move || {
        let root = authorized.clone();
        Box::pin(async move { vec![root] })
    }));
    let mut p = json!({"type":"codex_create","id":"untrusted","text":"hi","deliveryMode":"background",
        "permissionMode":"readOnly","cwd":root.join("..").join("outside"),
        "images":["data:image/png;base64,AQID"]});
    assert_eq!(app.handle("a", p.clone()).await.unwrap()["type"], "error");
    assert!(rx.try_recv().is_err());
    p["id"] = "new".into();
    p["cwd"] = root.to_string_lossy().to_string().into();
    let req = p.clone();
    let a = app.clone();
    let requester = tokio::spawn(async move { a.handle("a", req).await.unwrap() });
    let mut mock = Pipe::open(&mut rx).await;
    let start = mock
        .answer(
            "thread/start",
            json!({"thread":{"id":T,"status":{"type":"idle"}}}),
        )
        .await;
    assert_eq!(start["sandbox"], "read-only");
    let turn = mock
        .answer(
            "turn/start",
            json!({"turn":{"id":"started","status":"completed"}}),
        )
        .await;
    assert_eq!(turn["clientUserMessageId"], "new");
    assert_eq!(turn["input"][1]["type"], "image");
    let reply = requester.await.unwrap();
    assert_eq!(reply["type"], "codex_created");
    assert_eq!(reply["threadId"], T);
    assert_eq!(app.handle("a", p).await.unwrap(), reply);
    mock.quiet().await;
    assert!(app.try_quiesce());
    app.shutdown().await;
    std::fs::remove_dir(&other).unwrap();
    std::fs::remove_dir(&root).unwrap();
    std::fs::remove_dir(&dir).unwrap();
}
#[tokio::test]
async fn metadata_and_goals_use_exact_rpc_without_resuming_a_writer() {
    let (app, mut rx, _events) = fixture().await;
    let first = app.clone();
    let caller = tokio::spawn(async move {
        first
            .handle(
                "a",
                json!({"id":"rename","type":"codex_rename","threadId":T,"name":"new name"}),
            )
            .await
            .unwrap()
    });
    let mut mock = Pipe::open(&mut rx).await;
    assert_eq!(
        mock.answer("thread/name/set", json!({})).await,
        json!({"threadId":T,"name":"new name"})
    );
    assert_eq!(caller.await.unwrap()["type"], "ack");
    for (id, archive, method) in [
        ("hide", true, "thread/archive"),
        ("restore", false, "thread/unarchive"),
    ] {
        let b = app.clone();
        let call = tokio::spawn(async move {
            b.handle(
                "a",
                json!({"id":id,"type":"codex_archive","threadId":T,"archived":archive}),
            )
            .await
            .unwrap()
        });
        assert_eq!(mock.answer(method, json!({})).await, json!({"threadId":T}));
        assert_eq!(call.await.unwrap()["type"], "ack");
    }
    let b = app.clone();
    let call = tokio::spawn(async move {
        b.handle(
            "a",
            json!({"id":"goal","type":"codex_goal_update","threadId":T,"goalId":T,
            "expectedObjective":"sample","action":"pause"}),
        )
        .await
        .unwrap()
    });
    mock.answer(
        "thread/goal/get",
        json!({"goal":{"objective":"sample","status":"active"}}),
    )
    .await;
    let args = mock
        .answer(
            "thread/goal/set",
            json!({"goal":{"objective":"sample","status":"paused"}}),
        )
        .await;
    assert_eq!(
        args,
        json!({"threadId":T,"origin":"user","status":"paused"})
    );
    assert_eq!(call.await.unwrap()["goal"]["status"], "paused");
    mock.quiet().await;
    assert!(app.try_quiesce());
    app.shutdown().await;
}
#[tokio::test]
async fn guarded_interrupt_duplicate_identical_id_and_wrong_turn() {
    let (app, mut rx, _events) = fixture().await;
    let mut wire = running(&app, &mut rx).await;
    let mut stop = command("codex_interrupt", "stale");
    stop["turnId"] = "another".into();
    assert_eq!(
        app.handle("a", stop.clone()).await.unwrap()["type"],
        "error"
    );
    stop["id"] = "fresh".into();
    stop["turnId"] = "run-1".into();
    let b = app.clone();
    let request = stop.clone();
    let ask = tokio::spawn(async move { b.handle("a", request).await.unwrap() });
    let req = wire.next().await;
    assert_eq!(req["method"], "turn/interrupt");
    assert_eq!(
        app.handle("a", stop.clone()).await.unwrap()["type"],
        "error"
    );
    wire.send(json!({"id":req["id"],"result":{}})).await;
    let answer = ask.await.unwrap();
    assert_eq!(answer["type"], "ack");
    assert_eq!(app.handle("a", stop.clone()).await.unwrap(), answer);
    stop["turnId"] = "some-other".into();
    assert_eq!(app.handle("a", stop).await.unwrap()["type"], "error");
    wire.quiet().await;
    app.shutdown().await;
}

fn form(number: i64) -> V {
    json!({"id":number,"method":"item/tool/requestUserInput","params":{"threadId":T,"turnId":"run-1",
        "questions":[{"id":"color","question":"颜色","options":[{"label":"蓝色"},{"label":"绿色"}]}]}})
}
fn answer(form: &V, key: &str) -> V {
    json!({"type":"codex_user_input","id":key,"threadId":T,"turnId":"run-1",
        "approvalId":form["approvalId"],"approvalEpoch":form["approvalEpoch"],
        "answers":[{"questionId":"color","value":"蓝色"}],"expiresAt":ms()+15_000})
}
#[tokio::test]
async fn backpressure_does_not_consume_a_disconnected_or_superseded_answer() {
    let (app, mut rx, mut out) = fixture().await;
    let mut mock = running(&app, &mut rx).await;
    let link = app.0.link.lock().await.clone().unwrap();
    mock.send(form(72)).await;
    let msg = broadcast(&mut out, "codex_approval").await;
    let q = &msg["approval"];
    let gate = link.hold_output().await;
    let delayed = app.handle("a", answer(q, "disconnect"));
    tokio::pin!(delayed);
    tokio::select! {
        biased;
        _ = &mut delayed => panic!("response crossed the blocked output"),
        _ = tokio::task::yield_now() => {}
    }
    assert_eq!(
        app.snapshot().await["approvals"][0]["approvalId"],
        q["approvalId"]
    );
    app.set_peer("a", false).await;
    drop(gate);
    assert_eq!(delayed.await.unwrap()["type"], "error");
    mock.quiet().await;
    assert_eq!(
        app.handle("b", answer(q, "retry")).await.unwrap()["type"],
        "ack"
    );
    assert_eq!(mock.next().await["id"], 72);
    mock.send(form(73)).await;
    let msg = broadcast(&mut out, "codex_approval").await;
    let gate = link.hold_output().await;
    let delayed = app.handle("b", answer(&msg["approval"], "terminal"));
    tokio::pin!(delayed);
    tokio::select! {
        biased;
        _ = &mut delayed => panic!("stale approval crossed the blocked output"),
        _ = tokio::task::yield_now() => {}
    }
    mock.completed().await;
    assert_eq!(end(&mut out).await.1, "run-1");
    drop(gate);
    assert_eq!(delayed.await.unwrap()["type"], "error");
    mock.quiet().await;
    assert!(app.try_quiesce());
    app.shutdown().await;
}
#[tokio::test]
async fn exact_question_only_one_peer_and_owner_bridge_only_while_running() {
    let (app, mut rx, mut out) = fixture().await;
    let mut mock = running(&app, &mut rx).await;
    let owner = app.question_owner();
    assert!(owner(T.into(), "run-1".into(), None).await.unwrap());
    assert!(!owner(T2.into(), "run-1".into(), None).await.unwrap());
    assert!(!owner(T.into(), "other".into(), None).await.unwrap());
    mock.send(form(15)).await;
    let msg = broadcast(&mut out, "codex_approval").await;
    let q = &msg["approval"];
    let mut p = answer(q, "x");
    p["threadId"] = T2.into();
    assert_eq!(app.handle("a", p).await.unwrap()["type"], "error");
    let mut p = answer(q, "y");
    p["turnId"] = "another".into();
    assert_eq!(app.handle("a", p).await.unwrap()["type"], "error");
    let mut p = answer(q, "z");
    p["expiresAt"] = 1.into();
    assert_eq!(app.handle("a", p).await.unwrap()["type"], "error");
    let mut p = answer(q, "bad");
    p["answers"][0]["value"] = "非法".into();
    assert_eq!(app.handle("a", p).await.unwrap()["type"], "error");
    mock.quiet().await;
    let mut mobile = answer(q, "1");
    mobile["threadId"] = "".into();
    mobile["turnId"] = "".into();
    let (first, second) = tokio::join!(biased;app.handle("a",mobile),app.handle("b",answer(q,"2")));
    assert_eq!(first.as_ref().unwrap()["type"], "ack");
    assert_ne!(first.unwrap()["type"], second.unwrap()["type"]);
    assert_eq!(
        mock.next().await,
        json!({"id":15,"result":{"answers":{"color":{"answers":["蓝色"]}}}})
    );
    assert!(app.snapshot().await["approvals"]
        .as_array()
        .unwrap()
        .is_empty());
    mock.quiet().await;
    let body = "<send_user_message_question_reply>\n[]\n</send_user_message_question_reply>";
    let job = tokio::spawn(owner(
        T.into(),
        "run-1".into(),
        Some(("native-question-async-test".into(), body.into())),
    ));
    let args = mock.answer("turn/steer", json!({"turnId":"run-1"})).await;
    assert_eq!(args["threadId"], T);
    assert_eq!(args["expectedTurnId"], "run-1");
    assert!(job.await.unwrap().unwrap());
    mock.completed().await;
    end(&mut out).await;
    assert!(!owner(T.into(), "run-1".into(), None).await.unwrap());
    app.shutdown().await;
}
#[tokio::test]
async fn cold_and_detached_snapshots_are_versioned_but_cannot_authorize() {
    let (app, mut rx, mut out) = fixture().await;
    let cold = app.snapshot().await;
    assert_eq!(cold["approvalsAvailable"], false);
    assert!(!field(&cold, "approvalEpoch").is_empty());
    assert_eq!(cold, app.snapshot().await);
    let mut mock = running(&app, &mut rx).await;
    mock.send(form(19)).await;
    let q = broadcast(&mut out, "codex_approval").await;
    let live = app.snapshot().await;
    assert_ne!(live["approvalEpoch"], cold["approvalEpoch"]);
    assert_eq!(live["approvalsAvailable"], true);
    drop(mock);
    let notice = broadcast(&mut out, "codex_approval_unavailable").await;
    end(&mut out).await;
    let offline = app.snapshot().await;
    assert_eq!(offline["approvalEpoch"], live["approvalEpoch"]);
    assert_eq!(offline["approvalEpoch"], notice["approvalEpoch"]);
    assert_eq!(offline["approvalRevision"], notice["approvalRevision"]);
    assert_eq!(
        offline["approvalRevision"],
        live["approvalRevision"].as_u64().unwrap() + 1
    );
    assert_eq!(offline["approvalsAvailable"], false);
    assert_eq!(offline["approvals"], json!([]));
    assert_eq!(
        app.handle("a", answer(&q["approval"], "offline"))
            .await
            .unwrap()["type"],
        "error"
    );
    assert_eq!(offline, app.snapshot().await);
    app.shutdown().await;
}
#[tokio::test]
async fn stale_epoch_disconnect_expiry_or_sensitive_form_cannot_be_answered() {
    let (app, mut rx, mut out) = fixture().await;
    let mut mock = running(&app, &mut rx).await;
    let mut secret = form(11);
    secret["params"]["questions"][0]["isSecret"] = true.into();
    mock.send(secret).await;
    let denied = mock.next().await;
    assert_eq!(denied["error"]["code"], -32001);
    assert!(app.snapshot().await["approvals"]
        .as_array()
        .unwrap()
        .is_empty());
    let mut short = form(12);
    short["params"]["autoResolutionMs"] = 1.into();
    mock.send(short).await;
    let old = broadcast(&mut out, "codex_approval").await;
    tokio::time::sleep(Duration::from_millis(20)).await;
    assert_eq!(
        app.handle("a", answer(&old["approval"], "too-late"))
            .await
            .unwrap()["type"],
        "error"
    );
    assert!(app.snapshot().await["approvals"]
        .as_array()
        .unwrap()
        .is_empty());
    mock.send(form(13)).await;
    let q = broadcast(&mut out, "codex_approval").await;
    drop(mock);
    end(&mut out).await;
    let mut mock = running(&app, &mut rx).await;
    mock.send(form(13)).await;
    let next = broadcast(&mut out, "codex_approval").await;
    assert_ne!(
        q["approval"]["approvalEpoch"],
        next["approval"]["approvalEpoch"]
    );
    assert_eq!(
        app.handle("a", answer(&q["approval"], "previous-epoch"))
            .await
            .unwrap()["type"],
        "error"
    );
    app.set_peer("a", false).await;
    assert_eq!(
        app.handle("a", answer(&next["approval"], "disconnected"))
            .await
            .unwrap()["type"],
        "error"
    );
    mock.completed().await;
    end(&mut out).await;
    assert_eq!(
        app.handle("b", answer(&next["approval"], "completed"))
            .await
            .unwrap()["type"],
        "error"
    );
    mock.quiet().await;
    app.shutdown().await;
}
#[tokio::test]
async fn incoming_turn_during_settings_does_not_submit_to_the_new_turn() {
    let (app, mut rx, _events) = fixture().await;
    let mut item = row();
    item["model"] = "example".into();
    let call = fire(&app, item).await;
    let mut mock = Pipe::open(&mut rx).await;
    mock.answer(
        "thread/resume",
        json!({"thread":{"id":T,"status":{"type":"idle"}}}),
    )
    .await;
    let request = mock.next().await;
    assert_eq!(request["method"], "thread/settings/update");
    mock.started().await;
    mock.send(json!({"id":request["id"],"result":{}})).await;
    assert_eq!(call.await.unwrap()["state"], "deferred");
    mock.quiet().await;
    app.shutdown().await;
}
#[tokio::test]
async fn permission_decision_is_bounded_by_original_request() {
    let (app, mut rx, mut out) = fixture().await;
    let mut mock = running(&app, &mut rx).await;
    mock.send(json!({"id":100,"method":"item/permissions/requestApproval","params":{"threadId":T,"turnId":"run-1",
         "permissions":{"fileSystem":{"read":["fixture"]}}}})).await;
    let msg = broadcast(&mut out, "codex_approval").await;
    assert_eq!(msg["approval"]["highRisk"], true);
    let mut p = json!({"type":"codex_approval_decision","threadId":T,"turnId":"run-1","id":"try1","approvalId":msg["approval"]["approvalId"],
         "decision":"accept","permissions":{"fileSystem":{"read":["other"]}}});
    let mut bad = p.clone();
    bad["id"] = "malformed".into();
    bad["decision"] = "decline".into();
    bad["permissions"] = "invalid".into();
    assert_eq!(app.handle("a", bad).await.unwrap()["type"], "error");
    assert_eq!(app.handle("a", p.clone()).await.unwrap()["type"], "error");
    p["id"] = "try2".into();
    p["decision"] = "decline".into();
    assert_eq!(app.handle("a", p).await.unwrap()["type"], "ack");
    assert_eq!(
        mock.next().await,
        json!({"id":100,"result":{"permissions":{}}})
    );
    mock.quiet().await;
    app.shutdown().await;
}
