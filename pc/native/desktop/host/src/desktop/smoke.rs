//! This module is compiled into the desktop *test* binary only.
//! A fresh port-zero, loopback-only profile, no discovery, no shell-run,
//! no RPC transport, no Engine::start, no registry or hook administration.
use super::*;
use futures_util::{SinkExt, StreamExt};
use std::fs;
use tokio::net::TcpStream;
use tokio_tungstenite::{client_async, tungstenite::Message, WebSocketStream};

type Phone = WebSocketStream<TcpStream>;
async fn read(phone: &mut Phone, accept: impl Fn(&V) -> bool) -> V {
    timeout(Duration::from_secs(15), async {
        loop {
            if let Message::Text(text) = phone.next().await.expect("closed").expect("frame") {
                let data: V = serde_json::from_str(&text).unwrap();
                if accept(&data) {
                    return data;
                }
            }
        }
    })
    .await
    .expect("missing isolated phone response")
}
async fn call(phone: &mut Phone, p: V) -> V {
    phone.send(Message::text(p.to_string())).await.unwrap();
    read(phone, |v| v["id"] == p["id"]).await
}

#[tokio::test]
async fn live_dispatch_admin_and_exit_barrier_are_distinct() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("CodexFixture");
    let root = tmp.path().join("Roaming");
    fs::create_dir(&home).unwrap();
    fs::create_dir(&root).unwrap();
    let profile = Profile::create(&root, 0).unwrap();
    let (network, requests) = Network::start(profile.clone(), true).await.unwrap();
    let (engine, events) = Engine::open(&root, &home, None, false).unwrap();
    let (output, frames) = mpsc::channel(64);
    let reader = Reader::new(home.clone(), output.clone());
    engine.set_session(reader.session_id());
    reader.set_capabilities(crate::capabilities(&profile.settings(), Mode::Production));
    reader.set_rpc(Arc::new(|method, _| {
        Box::pin(async move {
            if method == "thread/list" {
                Ok(json!({"data":[],"nextCursor":null}))
            } else {
                Err("no such operation in synthetic fixture".into())
            }
        })
    }));
    let media = Media::with_signer(
        home.clone(),
        root.join("phone_attachments"),
        Arc::new(|_| "isolated-no-resources".into()),
        output.clone(),
    );
    let (backend, backend_events) = Backend::new(&home, None);
    let side = Arc::new(backend.clone());
    let (admin, local_commands) = mpsc::channel(8);
    let mut panel = None;
    let (stop, done) = watch::channel(false);
    let mut jobs = JoinSet::new();
    let (owner, live) = assemble(
        &home,
        &profile,
        &engine,
        &network,
        &reader,
        output,
        &mut jobs,
        done.clone(),
        false,
        backend,
        backend_events,
        side,
        |dir, view| {
            panel = Some(view.clone());
            let (console, feed, _) = starly_shell::channels(dir, view);
            (console, feed, local_commands)
        },
    );
    let panel = panel.unwrap();
    let initial = panel();
    assert_eq!(initial["host"], "127.0.0.1");
    assert_eq!(initial["questionRootAvailable"], false);
    assert_eq!(initial["dshReady"], false);
    assert_eq!(initial["nativeQuestionsEnabled"], true);
    let app = Arc::new(App {
        mode: Mode::Production,
        network: network.clone(),
        reader,
        media,
        engine: engine.clone(),
        live: Some(live.clone()),
        permits: Arc::new(Semaphore::new(8)),
    });
    jobs.spawn(router::run(app, requests, events, frames, done));
    let port = initial["port"].as_u64().unwrap() as u16;
    let token = field(&initial, "pairingUri")
        .split("token=")
        .last()
        .unwrap();
    let address = format!("ws://127.0.0.1:{port}/?token={token}&deviceId=phone-lab-123456");
    let (mut phone, _) = client_async(
        address,
        TcpStream::connect(("127.0.0.1", port)).await.unwrap(),
    )
    .await
    .unwrap();
    let first = read(&mut phone, |v| v["type"] == "codex_snapshot").await;
    for name in ["nativeSettings", "dshProtocol", "fileStage"] {
        assert_eq!(first[name], 1, "{name}");
    }
    for name in [
        "codexMetrics",
        "codexPrediction",
        "imagePreupload",
        "nativeQueueImages",
    ] {
        assert_eq!(first[name], true, "{name}");
    }
    assert_eq!(first["dshHost"], initial["gatewayDeviceId"]);
    for private in [
        "pairingCode",
        "pairingUri",
        "questionHook",
        "gatewayToken",
        "devices",
    ] {
        assert!(first.get(private).is_none());
    }
    // This request goes through Live::direct, not the offline fixture branch.
    let dsh = call(&mut phone, json!({"type":"dsh_list","id":"isolated-1"})).await;
    assert_eq!(dsh["type"], "dsh_error");
    assert_eq!(dsh["code"], "authorization-required");
    let queue = call(
        &mut phone,
        json!({"type":"codex_queue_snapshot_request","id":"isolated-2"}),
    )
    .await;
    let backend_state = live.backend.snapshot().await;
    for key in [
        "approvalsAvailable",
        "approvals",
        "approvalEpoch",
        "approvalRevision",
    ] {
        assert!(queue.get(key).is_some());
        assert_eq!(queue[key], backend_state[key]);
    }
    for kind in [
        "request_exit",
        "set_questions",
        "set_question_hook",
        "set_autostart",
        "dsh_authorize",
        "rotate_token",
    ] {
        let result = call(
            &mut phone,
            json!({"type":kind,"id":kind,"confirmed":true,"enabled":false}),
        )
        .await;
        assert_eq!(result["type"], "error", "{kind}");
    }
    assert_eq!(panel()["nativeQuestionsEnabled"], true);
    assert_eq!(panel()["pairingUri"], initial["pairingUri"]);
    // Pretend another operation owns the private backend. A local request
    // must fail without leaving the queue frozen or disabling its next command.
    assert!(live.backend.try_quiesce());
    admin.send(json!({"type":"request_exit"})).await.unwrap();
    admin
        .send(json!({"type":"set_questions","enabled":false}))
        .await
        .unwrap();
    timeout(Duration::from_secs(6), async {
        while panel()["nativeQuestionsEnabled"] != false {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    assert!(engine.try_quiesce());
    engine.resume();
    live.backend.resume();
    phone.close(None).await.unwrap();
    timeout(Duration::from_secs(6), async {
        loop {
            live.feed.flush();
            let text = fs::read_to_string(root.join("bridge.log")).unwrap_or_default();
            if text.contains("设备已断开") {
                assert!(text.contains("设备已连接"));
                assert!(!text.contains(token));
                break;
            }
            tokio::time::sleep(Duration::from_millis(25)).await;
        }
    })
    .await
    .unwrap();
    assert!(!panel()["devices"]
        .as_array()
        .unwrap()
        .iter()
        .any(|d| d["online"] == true));
    admin.send(json!({"type":"request_exit"})).await.unwrap();
    timeout(Duration::from_secs(6), admin.closed())
        .await
        .unwrap();
    assert!(!engine.try_quiesce());
    assert!(!live.backend.try_quiesce());
    stop.send_replace(true);
    network.shutdown().await;
    timeout(Duration::from_secs(6), async {
        while let Some(result) = jobs.join_next().await {
            result.unwrap();
        }
    })
    .await
    .unwrap();
    engine.shutdown().await;
    owner.shutdown().await;
    assert!(!root.join("codex_queue.json").exists());
    assert!(!home.join("hooks.json").exists());
}
