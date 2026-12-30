//! Control a disposable child running the *same test executable*, no CLI resolution.
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value as V};
use std::{io::Write, path::Path, time::Duration};
use tokio_tungstenite::{accept_async, tungstenite::Message};
const T: &str = "12345678-1111-4222-9333-456789abcdef";
const ID: &str = "qa-pipe-item";
async fn server(root: &Path) {
    assert_eq!(std::env::args().nth(2).as_deref(), Some("proxy"));
    let stream = tokio::io::join(tokio::io::stdin(), tokio::io::stdout());
    let mut ws = accept_async(stream).await.unwrap();
    let log = root.join("qa-events");
    let mut record = std::fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open(log)
        .unwrap();
    let queued = root.join("qa-pending");
    while let Some(Ok(Message::Text(t))) = ws.next().await {
        let req: V = serde_json::from_str(&t).unwrap();
        let name = req["method"].as_str().unwrap();
        let params = &req["params"];
        assert!(params.get("threadId").is_none_or(|x| x == T));
        writeln!(&mut record, "{name}").unwrap();
        if req.get("id").is_none() {
            continue;
        }
        let reply = match name {
            "initialize" => json!({"userAgent":"qa-offline"}),
            "thread/loaded/list" => json!({"data":[T],"nextCursor":null}),
            "thread/queue/add" => {
                assert!(!queued.exists(), "duplicate add");
                let q = json!({"id":"generated-by-fixture","input":params["input"],
                    "clientUserMessageId":params["clientUserMessageId"]});
                std::fs::write(&queued, q.to_string()).unwrap();
                if root.join("drop-ack").is_file() {
                    return;
                }
                json!({"queuedSubmission":q})
            }
            "thread/queue/list" => {
                let mut items = Vec::new();
                if queued.exists() && !root.join("started").exists() {
                    let q: V = serde_json::from_slice(&std::fs::read(&queued).unwrap()).unwrap();
                    items.push(q);
                }
                json!({"data":items,"nextCursor":null})
            }
            "thread/turns/list" => json!({"data":[{"id":"previous","status":"completed"}]}),
            "thread/goal/get" => json!({"goal":null}),
            "thread/read" => json!({"thread":{"id":T,"status":{"type":"idle"}}}),
            "thread/queue/start" => {
                assert!(queued.exists() && params["queuedSubmissionId"] == "generated-by-fixture");
                assert!(!root.join("drop-ack").exists() && !root.join("started").exists());
                let mut history = std::fs::OpenOptions::new()
                    .append(true)
                    .open(root.join("events.jsonl"))
                    .unwrap();
                for evt in [
                    json!({"type":"task_started","turn_id":"qa-new"}),
                    json!({"type":"item_completed","turn_id":"qa-new","item":{"type":"UserMessage","client_id":ID}}),
                    json!({"type":"task_complete","turn_id":"qa-new"}),
                ] {
                    writeln!(history, "{}", json!({"type":"event_msg","payload":evt})).unwrap();
                }
                std::fs::write(root.join("started"), b"1").unwrap();
                json!({"turn":{"id":"qa-new","status":"inProgress"}})
            }
            _ => panic!("unknown RPC"),
        };
        let packet = json!({"id":req["id"],"result":reply});
        if ws
            .send(Message::Text(packet.to_string().into()))
            .await
            .is_err()
        {
            break;
        }
    }
}
pub async fn child(root: &Path) {
    tokio::time::timeout(Duration::from_secs(30), server(root))
        .await
        .expect("unexpected idle child");
    std::process::exit(0)
}
pub async fn exercise(root: &Path, lost: bool) -> V {
    let cfg = root.join("StarlyBridge");
    std::fs::create_dir(&cfg).unwrap();
    if lost {
        std::fs::write(root.join("drop-ack"), b"y").unwrap()
    }
    let history = root.join("events.jsonl");
    std::fs::write(&history, b"").unwrap();
    let me = std::env::current_exe().unwrap();
    let (engine, mut events) = starly_engine::Engine::open(&cfg, root, Some(me), false).unwrap();
    engine.set_rollout(std::sync::Arc::new(move |thread| {
        let log = history.clone();
        Box::pin(async move { (thread == T).then_some(log) })
    }));
    let drain = tokio::spawn(async move {
        while let Some(evt) = events.recv().await {
            assert!(
                !matches!(evt, starly_engine::Event::Backend { .. }),
                "no desktop dispatch allowed"
            );
        }
    });
    engine.set_peer("123", true).await;
    engine.start();
    let submit = json!({"id":ID,"threadId":T,"type":"codex_send","text":"独立进程·不调用真实服务",
        "deliveryMode":"native_queue","submitMode":"enter"});
    for i in 0..2 {
        let ack = engine.handle("123", submit.clone()).await.unwrap();
        assert_eq!(ack["type"], "ack");
        assert_eq!(ack["duplicate"], i == 1);
    }
    let want = if lost { "native_queued" } else { "completed" };
    let mut last = String::new();
    let mut changed = Vec::new();
    let until = tokio::time::Instant::now() + Duration::from_secs(22);
    while tokio::time::Instant::now() < until {
        let receipt = engine
            .handle(
                "123",
                json!({"id":"qa-read","type":"codex_queue_receipt_request",
            "queueId":ID,"threadId":T}),
            )
            .await
            .unwrap();
        let state = receipt["item"]["state"].as_str().unwrap_or_default();
        if state != last {
            changed.push(state.to_owned());
            last = state.to_owned();
        }
        if state == want {
            break;
        }
        tokio::time::sleep(Duration::from_millis(80)).await;
    }
    engine.shutdown().await;
    drop(engine);
    tokio::time::timeout(Duration::from_secs(3), drain)
        .await
        .unwrap()
        .unwrap();
    let log = std::fs::read_to_string(root.join("qa-events")).unwrap_or_default();
    let n = |method: &str| log.lines().filter(|line| *line == method).count();
    assert_eq!(last, want, "{changed:?} RPC {log}");
    assert_eq!(n("thread/queue/add"), 1);
    assert_eq!(n("thread/queue/start"), usize::from(!lost));
    assert_eq!(n("thread/queue/delete"), 0);
    json!({"trajectory":changed,"submitted":1,"started":n("thread/queue/start"),
        "connected":n("initialize"),"droppedAck":lost})
}
