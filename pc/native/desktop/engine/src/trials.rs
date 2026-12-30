//! Native proxy fixture. Real tungstenite client, handshake, messages,
//! fragmentation and disconnects over memory pipes, no CLI or OS socket.
use super::*;
use futures_util::{SinkExt, StreamExt};
use std::fs;
use std::io::Write;
use tokio_tungstenite::{accept_async, tungstenite::Message};
const T: &str = "11111111-2222-3333-4444-555555555555";
mod predictions;
mod questions;

#[derive(Default)]
struct Mock {
    calls: Vec<String>,
    queue: Vec<V>,
    state: String,
    turn: String,
    fail: String,
    settings: V,
    goal: V,
    start_id: String,
    waiting: bool,
    form: V,
    answer: V,
    forces: Vec<V>,
}
impl Mock {
    fn answer(&mut self, method: &str, p: &V) -> V {
        self.calls.push(method.into());
        match method {
            "initialize" => json!({"userAgent":"test"}),
            "thread/loaded/list" => json!({"data":[T]}),
            "thread/queue/add" => {
                let q = json!({"id":format!("enqueued-{}",self.queue.len()),"input":p["input"],"clientUserMessageId":p["clientUserMessageId"]});
                self.queue.push(q.clone());
                json!({"queuedSubmission":q})
            }
            "thread/queue/list" => json!({"data":self.queue,"nextCursor":null}),
            "thread/queue/start" => {
                self.start_id = field(p, "queuedSubmissionId").to_owned();
                json!({"turn":{"id":"new","status":"inProgress"}})
            }
            "thread/queue/update" => {
                let q = self
                    .queue
                    .iter_mut()
                    .find(|q| q["id"] == p["queuedSubmissionId"])
                    .unwrap();
                q["input"] = p["input"].clone();
                json!({"queuedSubmission":q})
            }
            "thread/queue/delete" => {
                let old = self.queue.len();
                self.queue.retain(|q| q["id"] != p["queuedSubmissionId"]);
                json!({"deleted":old>self.queue.len()})
            }
            "turn/steer" => {
                assert_eq!(p["expectedTurnId"], self.turn);
                json!({"turnId":self.turn})
            }
            "thread/read" => {
                if self.waiting {
                    return json!({"thread":{"id":T,"status":{"type":"active","activeFlags":["waitingOnUserInput"]}}});
                }
                let mut r = self.settings.clone();
                r["id"] = T.into();
                r["status"] = json!({"type":self.state});
                json!({"thread":r})
            }
            "thread/turns/list" => {
                json!({"data":[{"id":self.turn,"status":if self.state=="active"{"inProgress"}else{"completed"}}]})
            }
            "thread/goal/get" => json!({"goal":self.goal}),
            "thread/resume" => {
                if !self.waiting {
                    self.state = "idle".into();
                }
                json!({"thread":{"id":T}})
            }
            "thread/unsubscribe" => json!({}),
            "thread/fork" => {
                self.forces.push(p.clone());
                json!({"thread":{"id":predictions::CHILD,"ephemeral":true,"forkedFromId":T}})
            }
            "turn/start" => {
                self.forces.push(p.clone());
                json!({"turn":{"id":"predicting"}})
            }
            "turn/interrupt" => {
                self.forces.push(p.clone());
                json!({})
            }
            "model/list" => {
                json!({"data":[{"model":"blue","displayName":"Blue","defaultReasoningEffort":"low",
                "supportedReasoningEfforts":[{"reasoningEffort":"low"},{"reasoningEffort":"high"},{"reasoningEffort":"risk"}],
                "serviceTiers":[{"id":"fast"},{"id":"priority"}]}]})
            }
            "thread/settings/update" => {
                if let Some(e) = p.get("effort") {
                    self.settings["reasoningEffort"] = e.clone()
                }
                if let Some(t) = p.get("serviceTier") {
                    self.settings["serviceTier"] = t.clone()
                }
                json!({})
            }
            _ => panic!("unexpected call {method}"),
        }
    }
    fn count(&self, method: &str) -> usize {
        self.calls.iter().filter(|s| *s == method).count()
    }
}
#[derive(Clone)]
struct Sandbox {
    path: Arc<PathBuf>,
}
impl Sandbox {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!("starly-engine-test-{}", nonce()));
        fs::create_dir(&path).unwrap();
        Self {
            path: Arc::new(path),
        }
    }
    fn log(&self) -> PathBuf {
        self.path.join("sample.jsonl")
    }
    fn append(&self, data: &str) {
        fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(self.log())
            .unwrap()
            .write_all(data.as_bytes())
            .unwrap();
    }
}
impl Drop for Sandbox {
    fn drop(&mut self) {
        if Arc::strong_count(&self.path) == 1 {
            let _ = fs::remove_file(self.log());
            let _ = fs::remove_file(self.path.join("codex_queue.json"));
            let _ = fs::remove_file(self.path.join("thread-writer-locks/.coordination.lock"));
            let _ = fs::remove_dir(self.path.join("thread-writer-locks"));
            let _ = fs::remove_dir(&*self.path);
        }
    }
}
async fn harness(
    root: &Sandbox,
    status: &str,
) -> (Engine, Arc<SyncMutex<Mock>>, mpsc::Receiver<Event>) {
    isolated(root, status, None).await
}
async fn isolated(
    root: &Sandbox,
    status: &str,
    local: Option<PathBuf>,
) -> (Engine, Arc<SyncMutex<Mock>>, mpsc::Receiver<Event>) {
    let (mut engine, events) = Engine::open(&root.path, &root.path, None, false).unwrap();
    if let Some(local) = local {
        engine.set_question_root(local).unwrap()
    }
    let (tx, mut incoming) = mpsc::unbounded_channel();
    let end = Endpoint {
        fixture: Some(tx),
        ..Default::default()
    };
    let me = Arc::get_mut(&mut engine.0).unwrap();
    me.rpc = Rpc::new(end.clone());
    me.reads = Rpc::new(end.clone());
    me.endpoint = end;
    // Manually drive ticks deterministically. No connections until a test calls tick.
    me.launched.store(true, Ordering::Release);
    me.session.set("session".to_owned()).unwrap();
    let log = root.log();
    engine.set_rollout(Arc::new(move |_| {
        let path = log.clone();
        Box::pin(async move { Some(path) })
    }));
    engine.set_peer("a", true).await;
    engine.watch("a", T).await;
    let mock = Arc::new(SyncMutex::new(Mock {
        state: status.into(),
        turn: "turn-1".into(),
        settings: json!({"model":"blue","reasoningEffort":"low","serviceTier":"default"}),
        ..Default::default()
    }));
    let state = mock.clone();
    tokio::spawn(async move {
        while let Some((temporary, pipe)) = incoming.recv().await {
            let server = state.clone();
            tokio::spawn(async move {
                assert!(!temporary);
                let mut session = accept_async(pipe).await.unwrap();
                while let Some(Ok(Message::Text(s))) = session.next().await {
                    let p: V = serde_json::from_str(&s).unwrap();
                    let method = field(&p, "method");
                    if method == "initialized" {
                        continue;
                    }
                    if method.is_empty() && p["id"] == 42 {
                        {
                            let mut m = server.lock().unwrap();
                            m.calls.push("answer".into());
                            m.answer = p["result"].clone();
                            m.waiting = false;
                        }
                        let r = json!({"method":"serverRequest/resolved","params":{"threadId":T,"requestId":42}});
                        let _ = session.send(Message::Text(r.to_string().into())).await;
                        continue;
                    }
                    let result = {
                        let mut mock = server.lock().unwrap();
                        let reply = mock.answer(method, &p["params"]);
                        if mock.fail == method {
                            mock.fail.clear();
                            break;
                        }
                        reply
                    };
                    let r = json!({"id":p["id"],"result":result}).to_string();
                    if method == "thread/resume" {
                        let notice = server.lock().unwrap().form.clone();
                        if !notice.is_null() {
                            let _ = session.send(Message::Text(notice.to_string().into())).await;
                        }
                    }
                    if method == "turn/start" {
                        for event in predictions::before_response() {
                            let _ = session.send(Message::Text(event.to_string().into())).await;
                        }
                    }
                    if session.send(Message::Text(r.into())).await.is_err() {
                        break;
                    }
                }
            });
        }
    });
    (engine, mock, events)
}
fn packet(op: &str) -> V {
    json!({"type":op,"id":if op=="codex_send"{"key-one"}else{"operation"},"threadId":T,"text":"hello",
        "queueId":"key-one","expiresAt":ms()+19_000,"syncSession":"session","deliveryMode":"native_queue"})
}
async fn send(engine: &Engine) -> V {
    engine.handle("a", packet("codex_send")).await.unwrap()
}

#[tokio::test]
async fn settings_are_bound_to_peer_catalogue_and_revision() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "active").await;
    let get = || packet("codex_native_settings_get");
    let apply = |view: &V| {
        let mut p = packet("codex_native_settings_apply");
        p["ticket"] = view["ticket"].clone();
        p["model"] = "blue".into();
        p["effort"] = "high".into();
        p["serviceTier"] = "priority".into();
        p
    };
    let view = engine.handle("a", get()).await.unwrap();
    assert_eq!(view["models"][0]["tiers"], json!(["default", "priority"]));
    assert_eq!(view["models"][0]["efforts"], json!(["low", "high"]));
    let p = apply(&view);
    engine.set_peer("b", true).await;
    engine.watch("b", T).await;
    assert!(engine.handle("b", p.clone()).await.unwrap()["error"].is_string());
    assert_eq!(
        engine.handle("a", p.clone()).await.unwrap()["applied"],
        true
    );
    assert!(engine.handle("a", p).await.unwrap()["error"].is_string());
    let view = engine.handle("a", get()).await.unwrap();
    let mut p = apply(&view);
    p["effort"] = "low".into();
    send(&engine).await;
    assert!(engine.handle("a", p).await.unwrap()["error"].is_string());
    let view = engine.handle("a", get()).await.unwrap();
    let mut p = apply(&view);
    p["effort"] = "low".into();
    assert!(view["queued"] == true);
    assert!(engine.handle("a", p).await.unwrap()["error"].is_string());
    engine.watch("a", "").await;
    engine.watch("a", T).await;
    assert!(engine.handle("a", apply(&view)).await.unwrap()["error"].is_string());
    assert_eq!(mock.lock().unwrap().count("thread/settings/update"), 1);
    engine.shutdown().await;
}

#[tokio::test]
async fn queued_settings_only_change_background_item() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "idle").await;
    let mut p = packet("codex_send");
    p["deliveryMode"] = "background".into();
    engine.handle("a", p.clone()).await.unwrap();
    let view = engine
        .handle("a", packet("codex_queued_settings_get"))
        .await
        .unwrap();
    let mut edit = packet("codex_queued_settings_apply");
    edit["ticket"] = view["ticket"].clone();
    edit["model"] = "blue".into();
    edit["effort"] = "high".into();
    edit["serviceTier"] = "priority".into();
    let r = engine.handle("a", edit.clone()).await.unwrap();
    assert_eq!(r["applied"], true, "{r}");
    assert!(!r["temporary"].as_bool().unwrap());
    assert!(engine.handle("a", edit).await.unwrap()["error"].is_string());
    assert_eq!(engine.handle("a", p).await.unwrap()["duplicate"], true);
    assert_eq!(mock.lock().unwrap().count("thread/settings/update"), 0);
    engine.shutdown().await;
    let (second, _mock, _rx) = harness(&root, "idle").await;
    assert_eq!(
        second.row("key-one").await.unwrap().backend()["effort"],
        "high"
    );
    second.shutdown().await;
}

#[tokio::test]
async fn immutable_closed_item_survives_wake_callback() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "idle").await;
    send(&engine).await;
    let row = engine
        .change("key-one", "", |r| {
            r.waking = true;
            r.wake = false;
            Ok(())
        })
        .await
        .unwrap();
    engine.tick(T).await.unwrap();
    let answer = engine
        .handle("a", packet("codex_queue_cancel"))
        .await
        .unwrap();
    assert_eq!(answer["type"], "ack");
    engine.finish_wake(row, true).await;
    engine.tick(T).await.unwrap();
    assert_eq!(engine.row("key-one").await.unwrap().state, Canceled);
    assert_eq!(mock.lock().unwrap().count("thread/queue/add"), 0);
    engine.shutdown().await;
}

#[tokio::test]
async fn terminal_status_reaches_saturated_receiver() {
    let root = Sandbox::new();
    let (engine, _mock, mut rx) = harness(&root, "idle").await;
    let n = engine.0.events.max_capacity();
    for _ in 0..n {
        assert!(engine.0.events.try_send(Event::Broadcast(V::Null)).is_ok())
    }
    let res = tokio::time::timeout(Duration::from_secs(3), async {
        send(&engine).await;
        engine
            .handle("a", packet("codex_queue_cancel"))
            .await
            .unwrap()
    })
    .await
    .unwrap();
    assert_eq!(res["type"], "ack");
    for _ in 0..n {
        rx.recv().await.unwrap();
    }
    let Event::Broadcast(s) = tokio::time::timeout(Duration::from_secs(3), rx.recv())
        .await
        .unwrap()
        .unwrap()
    else {
        panic!()
    };
    assert_eq!(s["type"], "codex_queue_snapshot");
    assert_eq!(s["items"][0]["state"], "canceled");
    assert_eq!(s["queueRevision"], 2);
    engine.shutdown().await;
}

#[tokio::test]
async fn mobile_defaults_not_confused_with_unresolved_attachment() {
    let root = Sandbox::new();
    let (engine, _mock, _rx) = harness(&root, "idle").await;
    let mut p = packet("codex_send");
    p["imageTransferId"] = "".into();
    p["imageData"] = "".into();
    p["imageMimeType"] = "".into();
    p["queueId"] = "".into();
    p["turnId"] = "".into();
    p["expiresAt"] = 0.into();
    assert_eq!(engine.handle("a", p.clone()).await.unwrap()["type"], "ack");
    p["id"] = "missing-transfer".into();
    p["imageTransferId"] = "unresolved".into();
    assert_eq!(engine.handle("a", p).await.unwrap()["type"], "error");
    engine.shutdown().await;
}
#[tokio::test]
async fn waiting_dispatch_remains_editable_no_rewrites_or_send_after_cancel() {
    for (mode, status) in [
        ("background", DispatchCheck::Busy),
        ("desktop", DispatchCheck::Locked),
    ] {
        let root = Sandbox::new();
        let (engine, _mock, mut rx) = harness(&root, "idle").await;
        let wait = Arc::new(AtomicBool::new(true));
        let signal = wait.clone();
        engine.set_backend_ready(Arc::new(move |_, _| {
            if signal.load(Ordering::Acquire) {
                status
            } else {
                DispatchCheck::Ready
            }
        }));
        let mut p = packet("codex_send");
        p["deliveryMode"] = mode.into();
        engine.handle("a", p.clone()).await.unwrap();
        engine.tick(T).await.unwrap();
        let snapshot = engine.snapshot("probe".into()).await.unwrap();
        assert_eq!(snapshot["items"][0]["canEditText"], true);
        for _ in 0..3 {
            engine.tick(T).await.unwrap()
        }
        assert_eq!(
            engine.snapshot("probe".into()).await.unwrap()["queueRevision"],
            snapshot["queueRevision"]
        );
        let mut e = packet("codex_queue_edit");
        e["text"] = "keep".into();
        e["textRevision"] = 0.into();
        assert_eq!(engine.handle("a", e).await.unwrap()["type"], "ack");
        let mut cancel = packet("codex_queue_cancel");
        cancel["threadId"] = "bad".into();
        assert_eq!(
            engine.handle("a", cancel.clone()).await.unwrap()["type"],
            "error"
        );
        cancel["threadId"] = "".into();
        assert_eq!(engine.handle("a", cancel).await.unwrap()["type"], "ack");
        wait.store(false, Ordering::Release);
        assert_eq!(engine.handle("a", p).await.unwrap()["duplicate"], true);
        engine.tick(T).await.unwrap();
        assert_eq!(engine.row("key-one").await.unwrap().state, Canceled);
        while let Ok(event) = rx.try_recv() {
            assert!(!matches!(event, Event::Backend { .. }))
        }
        engine.shutdown().await;
    }
}

#[tokio::test]
async fn canceled_waiter_cannot_expose_an_in_progress_store_write_at_shutdown() {
    let root = Sandbox::new();
    let (engine, _mock, _rx) = harness(&root, "idle").await;
    let (entered, ready) = tokio::sync::oneshot::channel();
    let (finish, stop) = std::sync::mpsc::channel();
    let worker = engine.clone();
    let waiter = tokio::spawn(async move {
        worker
            .store_write(move |_| {
                let _ = entered.send(());
                stop.recv_timeout(Duration::from_secs(5)).unwrap();
                Ok(())
            })
            .await
    });
    ready.await.unwrap();
    waiter.abort();
    assert!(waiter.await.unwrap_err().is_cancelled());
    assert!(!engine.try_quiesce());
    finish.send(()).unwrap();
    // A second store call can pass the lock only once the first finished.
    engine.store(|_| Ok(())).await.unwrap();
    assert!(engine.try_quiesce());
    assert!(engine.store_write(|_| Ok(())).await.is_err());
    engine.shutdown().await;
}
#[tokio::test]
async fn offline_preflight_and_racing_busy_response_dont_reissue() {
    let root = Sandbox::new();
    let (engine, _mock, mut rx) = harness(&root, "idle").await;
    let offline = Arc::new(AtomicBool::new(true));
    let signal = offline.clone();
    engine.set_backend_ready(Arc::new(move |_, _| {
        if signal.load(Ordering::Acquire) {
            DispatchCheck::Offline
        } else {
            DispatchCheck::Ready
        }
    }));
    let mut p = packet("codex_send");
    p["deliveryMode"] = "background".into();
    engine.handle("a", p.clone()).await.unwrap();
    engine.tick(T).await.unwrap();
    assert_eq!(engine.row("key-one").await.unwrap().state, WaitingUser);
    offline.store(false, Ordering::Release);
    engine.tick(T).await.unwrap();
    let mut retry = packet("codex_queue_retry");
    retry["threadId"] = "".into();
    assert_eq!(engine.handle("a", retry).await.unwrap()["type"], "ack");
    let me = engine.clone();
    let task = tokio::spawn(async move { me.tick(T).await });
    loop {
        if let Event::Backend { answer, .. } = rx.recv().await.unwrap() {
            assert!(!engine.try_quiesce());
            answer
                .send(json!({"state":"deferred","error":"busy"}))
                .unwrap();
            break;
        }
    }
    task.await.unwrap().unwrap();
    let row = engine.row("key-one").await.unwrap();
    assert_eq!(row.state, Queued);
    assert_eq!(row.started_at, 0);
    assert!(row.retry_after.is_some());
    engine.tick(T).await.unwrap();
    while let Ok(event) = rx.try_recv() {
        assert!(!matches!(event, Event::Backend { .. }))
    }
    assert!(engine.try_quiesce());
    assert_eq!(
        engine.handle("a", p.clone()).await.unwrap()["retryDelivery"],
        true
    );
    engine.resume();
    assert_eq!(engine.handle("a", p).await.unwrap()["duplicate"], true);
    engine.shutdown().await;
}

#[tokio::test]
async fn private_and_desktop_restart_only_terminal_receipts_for_original_operation() {
    for (mode, accepted_turn, user_id, finished_turn, event, expected) in [
        (
            "background",
            "run-1",
            "key-one",
            "run-1",
            "task_complete",
            Completed,
        ),
        (
            "desktop",
            "run-1",
            "desktop-generated",
            "run-1",
            "turn_aborted",
            Canceled,
        ),
        (
            "cdp",
            "run-1",
            "key-one",
            "different",
            "task_complete",
            Unconfirmed,
        ),
        (
            "background",
            "",
            "key-one",
            "run-1",
            "task_complete",
            Completed,
        ),
        (
            "background",
            "",
            "key-one",
            "different",
            "task_complete",
            Unconfirmed,
        ),
        (
            "background",
            "",
            "key-one",
            "run-1",
            "task_started",
            Unconfirmed,
        ),
        (
            "desktop",
            "",
            "another",
            "run-1",
            "task_complete",
            Unconfirmed,
        ),
    ] {
        let root = Sandbox::new();
        let (engine, _, mut events) = harness(&root, "idle").await;
        let mut p = packet("codex_send");
        p["deliveryMode"] = mode.into();
        assert_eq!(
            engine.handle("a", p.clone()).await.unwrap()["duplicate"],
            false
        );
        if accepted_turn.is_empty() {
            // Pre-migration rows, or a crash between dispatch and its ACK.
            engine
                .change("key-one", "", |r| r.transition(Running, ""))
                .await
                .unwrap();
        } else {
            let me = engine.clone();
            let task = tokio::spawn(async move { me.tick(T).await });
            loop {
                if let Event::Backend { answer, .. } = events.recv().await.unwrap() {
                    answer
                        .send(json!({"state":"running","turnId":accepted_turn}))
                        .unwrap();
                    break;
                }
            }
            task.await.unwrap().unwrap();
        }
        engine.shutdown().await;
        root.append(&format!(
            "{}\n{}\n",
            json!({"type":"event_msg","payload":{"type":"item_completed","turn_id":"run-1",
                "item":{"type":"UserMessage","client_id":user_id,"content":"hello"}}}),
            json!({"type":"event_msg","payload":{"type":event,"turn_id":finished_turn}})
        ));
        let (restored, mock, mut out) = harness(&root, "idle").await;
        assert_eq!(
            restored.row("key-one").await.unwrap().background_turn,
            accepted_turn
        );
        restored
            .restore_legacy(restored.0.fence.acquire().unwrap())
            .await
            .unwrap();
        let ack = restored.handle("a", p).await.unwrap();
        assert_eq!(ack["duplicate"], true);
        assert_eq!(ack["queueItem"]["state"], expected.as_str());
        restored.tick(T).await.unwrap();
        let mut seen = false;
        while let Ok(event) = out.try_recv() {
            match event {
                Event::Backend { .. } => panic!("replayed a recovered operation"),
                Event::Broadcast(p) if p["item"]["state"] == expected.as_str() => seen = true,
                _ => (),
            }
        }
        assert!(seen);
        assert!(mock.lock().unwrap().calls.is_empty());
        restored.shutdown().await;
    }
}
#[tokio::test]
async fn lost_backend_terminal_never_replays_after_restart() {
    let root = Sandbox::new();
    let (engine, _mock, mut rx) = harness(&root, "idle").await;
    let mut p = packet("codex_send");
    p["deliveryMode"] = "background".into();
    engine.handle("a", p.clone()).await.unwrap();
    let me = engine.clone();
    let task = tokio::spawn(async move { me.tick(T).await });
    loop {
        if let Event::Backend { answer, .. } = rx.recv().await.unwrap() {
            answer
                .send(json!({"state":"running","turnId":"run-1"}))
                .unwrap();
            break;
        }
    }
    task.await.unwrap().unwrap();
    engine.terminal(T, "other", "unconfirmed").await;
    assert_eq!(engine.row("key-one").await.unwrap().state, Running);
    engine.terminal(T, "run-1", "unconfirmed").await;
    assert_eq!(engine.row("key-one").await.unwrap().state, Unconfirmed);
    engine.shutdown().await;
    let (restored, _mock, mut out) = harness(&root, "idle").await;
    assert_eq!(restored.handle("a", p).await.unwrap()["duplicate"], true);
    restored.tick(T).await.unwrap();
    while let Ok(event) = out.try_recv() {
        assert!(!matches!(event, Event::Backend { .. }))
    }
    restored.shutdown().await;
}

#[tokio::test]
async fn early_backend_finish_is_not_blocked_by_its_own_lane() {
    let root = Sandbox::new();
    let (engine, _mock, mut rx) = harness(&root, "idle").await;
    let mut p = packet("codex_send");
    p["deliveryMode"] = "background".into();
    engine.handle("a", p).await.unwrap();
    let me = engine.clone();
    let job = tokio::spawn(async move {
        let l = me.lane(T);
        let _guard = l.lock().await;
        me.tick(T).await
    });
    let run = async {
        loop {
            if let Event::Backend { answer, .. } = rx.recv().await.unwrap() {
                engine.terminal(T, "unrelated", "failed").await;
                engine.terminal(T, "bg-turn", "completed").await;
                answer
                    .send(json!({"state":"running","turnId":"bg-turn"}))
                    .unwrap();
                break;
            }
        }
        job.await.unwrap().unwrap()
    };
    tokio::time::timeout(Duration::from_secs(3), run)
        .await
        .unwrap();
    assert_eq!(engine.row("key-one").await.unwrap().state, Completed);
    engine.shutdown().await;
}

#[tokio::test]
async fn lost_add_is_reconciled_once_even_across_restart() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "active").await;
    mock.lock().unwrap().fail = "thread/queue/add".into();
    assert_eq!(send(&engine).await["duplicate"], false);
    engine.tick(T).await.unwrap();
    assert_eq!(engine.row("key-one").await.unwrap().state, NativeSubmitting);
    let queue = mock.lock().unwrap().queue.clone();
    assert_eq!(mock.lock().unwrap().count("thread/queue/add"), 1);
    engine.shutdown().await;
    let (second, mock, _rx) = harness(&root, "idle").await;
    mock.lock().unwrap().queue = queue;
    second.tick(T).await.unwrap();
    assert_eq!(second.row("key-one").await.unwrap().state, NativeQueued);
    assert_eq!(send(&second).await["duplicate"], true);
    second.tick(T).await.unwrap();
    assert_eq!(mock.lock().unwrap().count("thread/queue/add"), 0);
    assert_eq!(mock.lock().unwrap().count("thread/queue/start"), 0);
    second.shutdown().await;
}
#[tokio::test]
async fn exact_receipt_correct_turn_only_and_partial_utf8() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "idle").await;
    send(&engine).await;
    engine.tick(T).await.unwrap();
    engine.tick(T).await.unwrap();
    assert_eq!(mock.lock().unwrap().start_id, "enqueued-0");
    assert_eq!(mock.lock().unwrap().count("thread/queue/start"), 1);
    mock.lock().unwrap().queue.clear();
    root.append("{\"type\":\"event_msg\",\"payload\":{\"type\":\"item_completed\",\"turn_id\":\"t\",\"item\":{\"type\":\"UserMessage\",\"client_id\":\"other\"}}}\n");
    root.append(
        "{\"type\":\"event_msg\",\"payload\":{\"type\":\"task_complete\",\"turn_id\":\"t\"}}\n",
    );
    root.append("{\"type\":\"event_msg\",\"payload\":{\"type\":\"item_completed\",\"turn_id\":\"unique\",\"item\":{\"type\":\"UserMessage\",\"client_id\":\"key-");
    engine.tick(T).await.unwrap();
    assert_eq!(engine.row("key-one").await.unwrap().state, NativeQueued);
    root.append("one\",\"content\":\"中文\"}}}\n");
    root.append(
        "{\"type\":\"event_msg\",\"payload\":{\"type\":\"task_complete\",\"turn_id\":\"other\"}}\n",
    );
    engine.tick(T).await.unwrap();
    assert_eq!(engine.row("key-one").await.unwrap().state, Running);
    root.append("{\"type\":\"event_msg\",\"payload\":{\"type\":\"task_complete\",\"turn_id\":\"unique\"}}\n");
    engine.tick(T).await.unwrap();
    let r = engine.row("key-one").await.unwrap();
    assert_eq!(r.state, Completed);
    assert_eq!(r.receipt, "unique");
    engine.shutdown().await;
}
#[tokio::test]
async fn edit_lost_ack_read_back_no_delete_and_original_dedup() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "active").await;
    send(&engine).await;
    engine.tick(T).await.unwrap();
    let mut p = packet("codex_queue_edit");
    p["text"] = "changed".into();
    p["textRevision"] = 0.into();
    mock.lock().unwrap().fail = "thread/queue/update".into();
    assert_eq!(
        engine.handle("a", p.clone()).await.unwrap()["type"],
        "error"
    );
    assert_eq!(
        engine.row("key-one").await.unwrap().body.pending_text,
        "changed"
    );
    engine.tick(T).await.unwrap();
    let row = engine.row("key-one").await.unwrap();
    assert_eq!(row.body.text, "changed");
    assert_eq!(row.body.text_revision, 1);
    assert_eq!(send(&engine).await["queueItem"]["text"], "changed");
    assert_eq!(engine.handle("a", p).await.unwrap()["type"], "error");
    assert_eq!(mock.lock().unwrap().count("thread/queue/update"), 1);
    assert_eq!(mock.lock().unwrap().count("thread/queue/delete"), 0);
    assert_eq!(mock.lock().unwrap().count("thread/queue/add"), 1);
    engine.shutdown().await;
}
#[tokio::test]
async fn steer_requires_positive_delete_and_matching_turn() {
    for lost in ["thread/queue/delete", "turn/steer", ""] {
        let root = Sandbox::new();
        let (engine, mock, _rx) = harness(&root, "active").await;
        send(&engine).await;
        engine.tick(T).await.unwrap();
        let mut p = packet("codex_queue_steer");
        p["turnId"] = "other".into();
        assert_eq!(
            engine.handle("a", p.clone()).await.unwrap()["type"],
            "error"
        );
        p["turnId"] = "turn-1".into();
        mock.lock().unwrap().fail = lost.into();
        let answer = engine.handle("a", p.clone()).await.unwrap();
        assert_eq!(
            answer["type"],
            if lost.is_empty() { "ack" } else { "error" }
        );
        engine.tick(T).await.unwrap();
        assert_eq!(engine.handle("a", p).await.unwrap()["type"], "error");
        assert_eq!(mock.lock().unwrap().count("thread/queue/delete"), 1);
        assert_eq!(
            mock.lock().unwrap().count("turn/steer"),
            usize::from(lost != "thread/queue/delete")
        );
        assert_eq!(mock.lock().unwrap().count("thread/queue/add"), 1);
        engine.shutdown().await;
    }
}
#[tokio::test]
async fn two_images_one_logical_rpc_across_multiple_frames() {
    use base64::{engine::general_purpose::STANDARD, Engine as _};
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "active").await;
    let mut p = packet("codex_send");
    let first = format!(
        "data:image/png;base64,{}",
        STANDARD.encode(vec![54u8; 1024 * 1024])
    );
    let second = "data:image/png;base64,SGk=";
    p["images"] = json!([first, second]);
    p["text"] = "".into();
    assert_eq!(engine.handle("a", p).await.unwrap()["type"], "ack");
    engine.tick(T).await.unwrap();
    let r = engine.row("key-one").await.unwrap();
    assert_eq!(r.steer_target(), "");
    assert_eq!(r.body.urls().len(), 2);
    {
        let m = mock.lock().unwrap();
        assert_eq!(m.count("thread/queue/add"), 1);
        assert_eq!(m.queue[0]["input"][0]["url"], first);
        assert_eq!(m.queue[0]["input"][1]["url"], second);
    }
    engine.shutdown().await;
}
