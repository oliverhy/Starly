use super::*;
use std::{fs, io::Write, time::Duration};
use tokio::sync::mpsc;
use tokio::time::{sleep, timeout};
const KEY: &str = "aaaaaaaa-1111-2222-3333-1234567890ab";
const OTHER: &str = "aaaaaaaa-1111-2222-3333-1234567890ac";

#[test]
fn rejects_malformed_task_and_cursor() {
    assert!(valid_id(KEY));
    for invalid in [
        "aaaaaaaa1111-2222-3333-1234567890ab-",
        "------------------------------------",
        "aaaaaaaa-1111-2222-3333-1234567890az",
    ] {
        assert!(!valid_id(invalid))
    }
    for cursor in ["native:", "rollout:", "c\nbad"] {
        assert!(reader::Request::parse(&json!({"threadId":KEY,"beforeMessageId":cursor})).is_err())
    }
}
#[test]
fn pinned_snapshot_accepts_only_an_unchanged_prefix() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("history.jsonl");
    let mut out = fs::File::options()
        .read(true)
        .append(true)
        .create_new(true)
        .open(&path)
        .unwrap();
    let mut index = incremental::Index::default();
    out.write_all(b"{\"type\":\"agent_message\"}\n").unwrap();
    let mut file = fs::File::open(&path).unwrap();
    index.refresh(&mut file, &path).unwrap();
    let first = index.end;
    out.write_all(b"{\"type\":\"agent_message\",\"message\":\"\xe6")
        .unwrap();
    index.validate(&mut file, &path).unwrap();
    assert!(!index.refresh(&mut file, &path).unwrap().reset);
    assert_eq!(index.end, first);
    out.write_all(b"\xb5\x8b\"}\n").unwrap();
    for _ in 0..100 {
        out.write_all(b"{\"type\":\"task_complete\"}\n").unwrap();
    }
    assert!(index.validate(&mut file, &path).is_ok());
    assert!(!index.refresh(&mut file, &path).unwrap().reset);
    assert_eq!(index.offsets.detail_offsets.len(), 102);
    // Windows FILE_APPEND_DATA alone cannot truncate a file.
    fs::File::options()
        .write(true)
        .open(&path)
        .unwrap()
        .set_len(0)
        .unwrap();
    assert!(index.validate(&mut file, &path).is_err());
    out.write_all(b"{\"type\":\"task_started\"}\n").unwrap();
    assert!(index.refresh(&mut file, &path).unwrap().reset);
    let replacement = dir.path().join("moved.jsonl");
    fs::rename(&path, &replacement).unwrap();
    fs::copy(&replacement, &path).unwrap();
    assert!(index.validate(&mut file, &path).is_err());
    let mut fresh = fs::File::open(&path).unwrap();
    assert!(index.refresh(&mut fresh, &path).unwrap().reset);
    fs::write(
        &path,
        b"{\"type\":\"agent_message\",\"message\":\"this is a longer rewrite\"}\n",
    )
    .unwrap();
    assert!(index.validate(&mut fresh, &path).is_err());
    assert!(index.refresh(&mut fresh, &path).unwrap().reset);
}
type Output = mpsc::Receiver<(String, V)>;
fn fixture() -> (tempfile::TempDir, std::path::PathBuf, Service, Output) {
    let dir = tempfile::tempdir().unwrap();
    let sessions = dir.path().join("sessions");
    fs::create_dir(&sessions).unwrap();
    let path = sessions.join(format!("rollout-{KEY}.jsonl"));
    sqlite::fixture(&dir.path().join("state_5.sqlite"),&[
        "CREATE TABLE threads(id TEXT PRIMARY KEY, cwd TEXT, updated_at INTEGER, archived INTEGER, title TEXT, source TEXT, rollout_path TEXT, tokens_used INTEGER)",
        &format!("INSERT INTO threads VALUES('{KEY}','C:/project',10,0,'测试','appServer','{}',42)",path.display().to_string().replace('\'',"''")),
        &format!("INSERT INTO threads VALUES('{OTHER}','C:/project',100,0,'skip','subagent',NULL,NULL)")]);
    let (tx, rx) = mpsc::channel(64);
    let service = Service::new(dir.path().into(), tx);
    (dir, path, service, rx)
}
fn append(path: &std::path::Path, records: &[V]) {
    let mut data = Vec::new();
    for rec in records {
        serde_json::to_writer(&mut data, rec).unwrap();
        data.push(b'\n')
    }
    let mut f = fs::File::options()
        .create(true)
        .append(true)
        .open(path)
        .unwrap();
    f.write_all(&data).unwrap();
}
#[test]
fn matching_terminal_status_only_for_live_events() {
    for (action, status) in [
        ("turn/completed", "completed"),
        ("turn/interrupted", "interrupted"),
        ("turn/failed", "failed"),
    ] {
        let sample = |name: &str, live: bool, turn: &str| {
            (
                "peer".to_string(),
                "epoch".to_string(),
                json!({"type":"codex_event","event":name,"params":{"turnId":turn,"liveTurn":live}}),
                false,
            )
        };
        let mut packets = vec![
            sample(action, true, "A"),
            sample(action, false, "A"),
            sample(action, true, "B"),
            sample("turn/started", true, "A"),
        ];
        crate::service::mark_terminal(&mut packets, "A", "inProgress");
        assert!(packets
            .iter()
            .all(|p| p.2["params"].get("status").is_none()));
        crate::service::mark_terminal(&mut packets, "A", status);
        assert_eq!(packets[0].2["params"]["status"], status);
        assert!(packets[1..]
            .iter()
            .all(|p| p.2["params"].get("status").is_none()));
    }
}

fn event(kind: &str, turn: &str) -> V {
    json!({"type":"event_msg","timestamp":"2026-01-01T00:00:00.000Z","payload":{"type":kind,"turn_id":turn}})
}
fn message(text: &str) -> V {
    json!({"type":"response_item","timestamp":"2026-01-01T00:00:01.000Z","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":text}]}})
}
async fn packet(rx: &mut Output) -> (String, V) {
    timeout(Duration::from_secs(5), rx.recv())
        .await
        .unwrap()
        .unwrap()
}
async fn answer(svc: &Service, rx: &mut Output, id: &str, peer: &str, mut msg: V) -> V {
    msg["id"] = id.into();
    assert!(svc.handle(peer, msg).await);
    let (to, out) = packet(rx).await;
    assert_eq!(to, peer);
    assert_eq!(out["id"], id);
    out
}
fn latest() -> V {
    json!({"type":"codex_thread_request","threadId":KEY,"historyMode":"text"})
}

#[tokio::test]
async fn local_list_history_goal_new_lines_replay_and_older_page() {
    let (dir, path, svc, mut rx) = fixture();
    sqlite::fixture(&dir.path().join("goals_1.sqlite"),&["CREATE TABLE thread_goals(thread_id TEXT, goal_id TEXT,objective TEXT,status TEXT,token_budget INT,tokens_used INT,time_used_seconds INT,created_at_ms INT,updated_at_ms INT)",
        &format!("INSERT INTO thread_goals VALUES('{KEY}','g','目标','active',100,2,5,15,16)")]);
    let mut records = vec![event("task_started", "a")];
    for i in 0..30 {
        records.push(message(&format!("段落 {i}")));
        records.push(json!({"type":"response_item","payload":{"type":"function_call","name":"exec_command","call_id":format!("c{i}"),"arguments":"DO NOT LEAK"}}))
    }
    records.push(event("task_complete", "a"));
    append(&path, &records);
    let snapshot = answer(
        &svc,
        &mut rx,
        "list",
        "a",
        json!({"type":"codex_snapshot_request"}),
    )
    .await;
    assert_eq!(snapshot["threads"].as_array().unwrap().len(), 1);
    assert_eq!(snapshot["threads"][0]["id"], KEY);
    assert_eq!(snapshot["threads"][0]["status"], "idle");
    assert!(!snapshot.to_string().contains("rollout-"));
    let first = answer(&svc, &mut rx, "p1", "a", latest()).await;
    assert_eq!(first["thread"]["goal"]["objective"], "目标");
    assert_eq!(
        list(&first["thread"], "messages")
            .iter()
            .filter(|r| r["role"] == "assistant")
            .count(),
        15
    );
    assert!(!first.to_string().contains("DO NOT LEAK"));
    let cursor = s(&first["thread"], "historyCursor");
    assert!(cursor.starts_with("rollout:"));
    let mut older = latest();
    older["beforeMessageId"] = cursor.into();
    let previous = answer(&svc, &mut rx, "p2", "a", older).await;
    assert_eq!(previous["thread"]["updateMode"], "older");
    assert!(list(&previous["thread"], "messages")
        .iter()
        .any(|r| r["text"] == "段落 0"));
    assert!(rx.try_recv().is_err(), "historical completion is not live");
    let start = first["thread"]["contentSequence"].as_u64().unwrap();
    let before = n(&svc.counters(), "indexBytes");
    append(&path, &[event("task_started", "b"), message("新内容")]);
    let (_, delta) = packet(&mut rx).await;
    assert_eq!(delta["thread"]["updateMode"], "delta");
    assert_eq!(delta["thread"]["contentBase"], start);
    assert!(list(&delta["thread"], "messages")
        .iter()
        .any(|v| v["text"] == "新内容"));
    let (_, event) = packet(&mut rx).await;
    assert_eq!(event["event"], "turn/started");
    assert_eq!(event["params"]["turnId"], "b");
    assert!(n(&svc.counters(), "indexBytes") - before < before);
    svc.disconnect("a");
    let mut replay = latest();
    replay["contentSession"] = svc.session_id().into();
    replay["afterContentSequence"] = start.into();
    let ack = answer(&svc, &mut rx, "r", "b", replay.clone()).await;
    assert_eq!(ack["thread"]["updateMode"], "replay");
    assert_eq!(ack["contentReplay"][0], delta["thread"]);
    svc.disconnect("b");
    fs::write(&path, b"").unwrap();
    append(&path, &[message("重写后的任务")]);
    let reloaded = answer(&svc, &mut rx, "new", "new", replay).await;
    assert_eq!(reloaded["thread"]["updateMode"], "latest");
    assert!(reloaded.to_string().contains("重写后的任务"));
    assert!(!reloaded.to_string().contains("新内容"));
}
#[tokio::test]
async fn rpc_only_read_and_cancel_do_not_leak_between_peers() {
    let (_dir, _path, svc, mut rx) = fixture();
    let calls = Arc::new(std::sync::Mutex::new(Vec::new()));
    let log = calls.clone();
    svc.set_rpc(Arc::new(move|method,params|{
        lock(&log).push(method.clone());
        Box::pin(async move{
            assert_eq!(params["threadId"],KEY);
            sleep(Duration::from_millis(100)).await;
            match method.as_str(){
                "thread/read"=>Ok(json!({"thread":{"id":KEY,"name":"无本地历史","cwd":"test"}})),
                "thread/turns/list"=>Ok(json!({"data":[{"id":"turn","status":"completed","items":[{"type":"agentMessage","id":"answer","text":"模拟回复"}]}]})),
                _=>panic!()
            }
        })
    }));
    let mut msg = latest();
    msg["id"] = "same".into();
    let (one, two) = (svc.clone(), svc.clone());
    let read = msg.clone();
    let a = tokio::spawn(async move { one.handle("a", read).await });
    let b = tokio::spawn(async move { two.handle("b", msg).await });
    sleep(Duration::from_millis(20)).await;
    svc.handle(
        "a",
        json!({"type":"codex_thread_read_cancel","originalRequestId":"same"}),
    )
    .await;
    a.await.unwrap();
    b.await.unwrap();
    let (peer, out) = packet(&mut rx).await;
    assert_eq!(peer, "b");
    assert_eq!(out["id"], "same");
    assert_eq!(out["thread"]["messages"][0]["text"], "模拟回复");
    assert!(rx.try_recv().is_err());
    assert!(lock(&calls)
        .iter()
        .all(|m| matches!(m.as_str(), "thread/read" | "thread/turns/list")));
}
#[tokio::test]
async fn watches_stream_only_to_active_detail_and_retire() {
    let (_dir, _path, svc, mut rx) = fixture();
    for (peer, task) in [("subscriber", KEY), ("unwatched", OTHER), ("p2p", KEY)] {
        svc.handle(
            peer,
            json!({"type":"codex_watch","threadId":task,"acceptTextDeltas":true}),
        )
        .await;
    }
    svc.set_push("p2p", false);
    svc.native_event("turn/started", json!({"threadId":KEY,"turn":{"id":"t"}}));
    for _ in 0..4 {
        let (peer, msg) = packet(&mut rx).await;
        assert_ne!(peer, "p2p");
        assert_eq!(
            msg["syncStreamSeq"],
            if msg["event"] == "turn/started" { 2 } else { 1 }
        );
    }
    for fragment in ["甲".repeat(256), "乙😀".into(), "丙".into()] {
        svc.native_event(
            "item/agentMessage/delta",
            json!({"threadId":KEY,"turnId":"t","itemId":"i","delta":fragment}),
        );
    }
    for _ in 0..2 {
        let (peer, msg) = packet(&mut rx).await;
        if peer == "unwatched" {
            assert_eq!(msg["type"], "codex_task_delta");
            assert!(!msg.to_string().contains("乙"))
        } else {
            assert_eq!(peer, "subscriber");
            assert!(s(&msg["thread"]["messages"][0], "text").ends_with("乙😀丙"))
        }
    }
    svc.native_event(
        "item/agentMessage/delta",
        json!({"threadId":KEY,"turnId":"t","itemId":"i","delta":"丁"}),
    );
    for _ in 0..2 {
        let (peer, msg) = packet(&mut rx).await;
        if peer == "subscriber" {
            let row = &msg["thread"]["messages"][0];
            assert_eq!(row["textBaseLength"], 260);
            assert_eq!(row["textAppend"], "丁");
        }
    }
    svc.handle("subscriber", json!({"type":"codex_watch","threadId":""}))
        .await;
    svc.disconnect("unwatched");
    svc.native_event(
        "turn/completed",
        json!({"threadId":KEY,"turn":{"id":"t","status":"completed"}}),
    );
    let (_, summary) = packet(&mut rx).await;
    assert_eq!(summary["type"], "codex_task_delta");
    assert!(!summary.to_string().contains("甲"));
    let (_, terminal) = packet(&mut rx).await;
    assert_eq!(terminal["event"], "turn/completed");
    assert_eq!(terminal["params"]["status"], "completed");
    assert_eq!(terminal["params"]["turnId"], "t");
    assert_eq!(terminal["params"]["liveTurn"], true);
    svc.native_event(
        "item/agentMessage/delta",
        json!({"threadId":KEY,"turnId":"t","itemId":"i","delta":"late"}),
    );
    sleep(Duration::from_millis(125)).await;
    assert!(rx.try_recv().is_err());
}

#[tokio::test]
async fn private_details_telemetry_and_recent_scope() {
    let (_dir, path, svc, mut rx) = fixture();
    append(
        &path,
        &[
            event("task_started", "t"),
            json!({"type":"turn_context","payload":{"turn_id":"t","model":"model-a","effort":"high","service_tier":"priority"}}),
            json!({"type":"event_msg","payload":{"type":"item_completed","turn_id":"t","item":{"id":"cmd","type":"CommandExecution","command":"echo private","status":"completed","exitCode":0,"durationMs":12,"aggregatedOutput":"PRIVATE"},"started_at_ms":400,"completed_at_ms":450}}),
            json!({"type":"event_msg","payload":{"type":"item_completed","turn_id":"t","item":{"type":"AgentMessage"},"started_at_ms":1000,"completed_at_ms":1500}}),
            json!({"type":"event_msg","payload":{"type":"token_usage_record","thread_id":KEY,"usage":{"output_tokens":100},"thread_token_usage":{"input_tokens":200,"output_tokens":100}}}),
            json!({"type":"event_msg","payload":{"type":"token_usage_record","thread_id":OTHER,"thread_token_usage":{"total_tokens":9999}}}),
            event("task_complete", "t"),
        ],
    );
    assert_eq!(svc.recent_rollouts().await, vec![(KEY.into(), path)]);
    let first = answer(&svc, &mut rx, "latest", "a", latest()).await;
    assert!(!first.to_string().contains("PRIVATE"));
    let activity = list(&first["thread"], "messages")
        .iter()
        .find(|r| r["role"] == "activity" && r["activityDetailVersion"] == 1)
        .expect("activity detail");
    let req = json!({"type":"codex_activity_detail_request","threadId":KEY,"turnId":"t","activityId":activity["id"]});
    assert_eq!(
        answer(&svc, &mut rx, "q", "a", req.clone()).await["type"],
        "error"
    );
    svc.set_private("a", true);
    let detail = answer(&svc, &mut rx, "q", "a", req).await;
    assert_eq!(detail["type"], "codex_activity_detail");
    assert!(!detail.to_string().contains("PRIVATE"));
    let metric = answer(
        &svc,
        &mut rx,
        "m",
        "a",
        json!({"type":"codex_metrics_request","queueSettings":true,"threadId":KEY}),
    )
    .await;
    assert_eq!(metric["usage"]["totalTokens"], 300);
    assert_eq!(metric["usage"]["outputTokensPerSecond"], 200.0);
    assert_eq!(metric["turnSettings"]["speedTier"], "fast");
    svc.settings_applied(
        KEY,
        json!({"model":"model-b","effort":"low","serviceTier":"standard"}),
    );
    let metric = answer(
        &svc,
        &mut rx,
        "m2",
        "a",
        json!({"type":"codex_metrics_request","queueSettings":true,"threadId":KEY}),
    )
    .await;
    assert_eq!(metric["turnSettings"]["model"], "model-a");
    assert_eq!(metric["queueSettings"]["model"], "model-b");
}
#[tokio::test]
async fn native_catalog_paginate_fallback_and_capabilities() {
    let (_dir, _path, svc, mut rx) = fixture();
    svc.set_capabilities(json!({"fileStage":1,"nativeSettings":1,"sensitive":"no"}));
    svc.set_rpc(Arc::new(|method,args|Box::pin(async move{
        match method.as_str(){
            "thread/list" if args["cursor"]=="n"=>Ok(json!({"data":[{"id":OTHER,"name":"older","status":"idle"}]})),
            "thread/list"=>Ok(json!({"data":[{"id":KEY,"name":"new","status":{"type":"active"}}],"nextCursor":"n"})),
            "account/rateLimits/read"=>Ok(json!({"rateLimits":{"primary":{"usedPercent":31}}})),
            "account/usage/read"=>Ok(json!({"lifetimeTokens":7300})),
            "model/list"=>Ok(json!({"data":[{"id":"alpha"},{"id":"beta","hidden":true}]})),
            _=>panic!("unexpected RPC")
        }
    })));
    let snapshot = answer(
        &svc,
        &mut rx,
        "x",
        "p",
        json!({"type":"codex_snapshot_request"}),
    )
    .await;
    assert_eq!(list(&snapshot, "threads").len(), 2);
    assert_eq!(snapshot["fileStage"], 0);
    assert_eq!(snapshot["threads"][0]["status"], "active");
    assert!(!snapshot.to_string().contains("sensitive"));
    let (_, catalog) = packet(&mut rx).await;
    assert_eq!(catalog["type"], "codex_catalog");
    assert_eq!(catalog["quota"]["remainingPercent"], 69.);
    assert_eq!(catalog["quota"]["lifetimeTokens"], 7300);
    assert_eq!(list(&catalog, "models").len(), 1);
    svc.set_private("p", true);
    svc.set_rpc(Arc::new(|_, _| Box::pin(async { Err("sensitive".into()) })));
    let fallback = answer(
        &svc,
        &mut rx,
        "y",
        "p",
        json!({"type":"codex_snapshot_request"}),
    )
    .await;
    assert_eq!(fallback["localFallback"], true);
    assert_eq!(fallback["fileStage"], 1);
    assert!(!fallback.to_string().contains("sensitive"));
}

#[tokio::test]
async fn simultaneous_catalog_reads_share_one_query_but_not_capabilities() {
    let (_dir, _path, svc, mut rx) = fixture();
    svc.set_capabilities(json!({"fileStage":1}));
    svc.set_private("a", true);
    let count = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let observed = count.clone();
    svc.set_rpc(Arc::new(move |method, _| {
        if method == "thread/list" {
            observed.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        }
        Box::pin(async move {
            if method != "thread/list" {
                return Err("optional".into());
            }
            sleep(Duration::from_millis(80)).await;
            Ok(json!({"data":[{"id":KEY}]}))
        })
    }));
    let (a, b) = tokio::join!(
        svc.handle("a", json!({"type":"codex_snapshot_request","id":"1"})),
        svc.handle("b", json!({"type":"codex_snapshot_request","id":"2"}))
    );
    assert!(a && b);
    assert_eq!(count.load(std::sync::atomic::Ordering::Relaxed), 1);
    for _ in 0..2 {
        let (peer, row) = packet(&mut rx).await;
        assert_eq!(row["fileStage"], if peer == "a" { 1 } else { 0 })
    }
}

#[tokio::test]
async fn slow_active_server_previews_full_local_page_without_claiming_cursor() {
    let (_dir, path, svc, mut rx) = fixture();
    append(&path, &[event("task_started", "t"), message("本地先行")]);
    svc.set_frame_mapper(Arc::new(|mut page| {
        page["testFrame"] = true.into();
        page
    }));
    svc.set_rpc(Arc::new(move |method,_|{
        Box::pin(async move{
            match method.as_str(){
                "thread/list"=>Ok(json!({"data":[{"id":KEY,"name":"测试","cwd":"test","status":{"type":"active"}}]})),
                "thread/read"=>Ok(json!({"thread":{"id":KEY,"name":"测试","cwd":"test","status":{"type":"active"}}})),
                "thread/turns/list"=>{
                    sleep(Duration::from_millis(410)).await;
                    Ok(json!({"data":[{"id":"t","status":"inProgress","items":[{"type":"agentMessage","id":"live","text":"桌面实时消息"}]}]}))
                },
                _=>Err("optional".into())
            }
        })
    }));
    let snapshot = answer(
        &svc,
        &mut rx,
        "a",
        "reader",
        json!({"type":"codex_snapshot_request","includeArchived":false}),
    )
    .await;
    assert_eq!(snapshot["listSource"], "app-server");
    let mut request = latest();
    request["id"] = "b".into();
    request["acceptFirstPreview"] = true.into();
    request["acceptInlineFrames"] = true.into();
    assert!(svc.handle("reader", request).await);
    let (_, preview) = packet(&mut rx).await;
    assert_eq!(preview["type"], "codex_thread_preview");
    assert_eq!(preview["threadId"], KEY);
    assert_eq!(preview["previewFor"], "b");
    assert!(preview.get("id").is_none());
    assert_eq!(preview["page"]["id"], KEY);
    assert_eq!(preview["page"]["testFrame"], true);
    assert!(n(&preview["page"], "revision") >= n(&snapshot["threads"][0], "revision"));
    assert_eq!(preview["page"]["updateMode"], "latest");
    assert_eq!(preview["page"]["syncSession"], svc.session_id());
    assert!(preview["page"].get("contentSequence").is_none());
    assert_eq!(preview["page"]["messages"][0]["text"], "本地先行");
    let (_, final_page) = packet(&mut rx).await;
    assert_eq!(final_page["type"], "codex_thread");
    assert_eq!(final_page["id"], "b");
    assert_eq!(final_page["thread"]["testFrame"], true);
    assert!(n(&final_page["thread"], "contentSequence") > 0);
    assert!(final_page.to_string().contains("本地先行"));
    assert!(final_page.to_string().contains("桌面实时消息"));
}
#[tokio::test]
async fn rtc_refresh_does_not_consume_watched_version() {
    let (_dir, path, svc, mut rx) = fixture();
    append(&path, &[event("task_started", "a"), message("old")]);
    let first = answer(&svc, &mut rx, "1", "reader", latest()).await;
    let cursor = n(&first["thread"], "contentSequence");
    svc.set_push("rtc", false);
    append(&path, &[message("new")]);
    let part = answer(&svc, &mut rx, "2", "rtc", latest()).await;
    assert!(part.to_string().contains("new"));
    let (dest, delta) = packet(&mut rx).await;
    assert_eq!(dest, "reader");
    assert_eq!(delta["thread"]["contentBase"], cursor);
    assert_eq!(delta["thread"]["updateMode"], "delta");
    assert!(delta.to_string().contains("new"));
    assert!(!delta.to_string().contains("old"));
}
#[test]
fn merged_frontier_and_context_gap_keep_their_cursor_namespaces() {
    let mut req = reader::Request::recent(KEY);
    req.limit = 2;
    let body = |label: &str| json!({"id":label,"role":"assistant","text":label});
    let disk = json!({"messages":[body("first"),body("second")],"hasMoreBefore":false});
    let live = json!({"messages":[body("third")]});
    let out = reader::merge(live, &disk, &req);
    assert_eq!(list(&out, "messages").len(), 2);
    assert_eq!(out["historyCursor"], "rollout:second");
    let mut row = vec![body("first")];
    row.extend((0..90).map(|i| json!({"role":"activity","id":format!("c{i}")})));
    row.push(body("second"));
    let mut detail = reader::paginate(
        json!({"messages":row}),
        &reader::Request::recent(KEY),
        false,
    );
    assert_eq!(list(&detail, "messages").len(), 66);
    assert_eq!(detail["contextCursor"], "native:c26");
    assert_eq!(detail["hasMoreBefore"], false);
    detail["contextCursor"] = "rollout:c26".into();
    let out = reader::merge(
        json!({"messages":[body("third")]}),
        &detail,
        &reader::Request::recent(KEY),
    );
    assert_eq!(out["contextCursor"], "rollout:c26");
}

#[tokio::test]
async fn attaching_mid_item_preserves_remote_prefix_then_replaces_it() {
    let (_dir, _path, svc, mut rx) = fixture();
    svc.set_rpc(Arc::new(move |method,_|{
        Box::pin(async move{
            match method.as_str(){
                "thread/read"=>Ok(json!({"thread":{"id":KEY,"status":{"type":"active"}}})),
                "thread/turns/list"=>Ok(json!({"data":[{"id":"turn","status":"inProgress","items":[{"id":"m","type":"agentMessage","text":"先发😀"}]}]})),
                _=>Err("不应写入".into())
            }
        })
    }));
    let latest = answer(&svc, &mut rx, "first", "reader", latest()).await;
    assert_eq!(latest["thread"]["messages"][0]["text"], "先发😀");
    svc.native_event(
        "item/agentMessage/delta",
        json!({"threadId":KEY,"turnId":"turn","itemId":"m","delta":"后发"}),
    );
    let (_, change) = packet(&mut rx).await;
    assert_eq!(change["thread"]["messages"][0]["text"], "先发😀后发");
    svc.native_event("item/completed",json!({"threadId":KEY,"turnId":"turn","item":{"id":"m","type":"agentMessage","text":"最终版本","phase":"final_answer"}}));
    let (_, replace) = packet(&mut rx).await;
    assert_eq!(replace["thread"]["messages"][0]["text"], "最终版本");
    assert_eq!(list(&replace["thread"], "messages").len(), 1);
}

#[test]
fn watches_retire_late_pages_without_cancelling_same_task_reads() {
    let mut peer = state::Peer::default();
    peer.begin_read("a", KEY, 1);
    assert_eq!(peer.watch.as_deref(), Some(KEY));
    peer.begin_read("b", OTHER, 2);
    assert_eq!(peer.watch.as_deref(), Some(OTHER));
    assert_eq!(peer.current_read("a"), None);
    peer.subscribe(&json!({"threadId":OTHER,"acceptTextDeltas":true}));
    assert_eq!(peer.current_read("b"), Some(2));
    peer.subscribe(&json!({"threadId":KEY}));
    assert_eq!(peer.current_read("b"), None);
    peer.begin_read("c", OTHER, 3);
    assert_eq!(peer.watch.as_deref(), Some(KEY));
    peer.subscribe(&json!({"threadId":""}));
    assert!(peer.reads.is_empty());
}
#[test]
fn bad_quota_does_not_invent_a_full_balance_or_hide_models() {
    let model = json!({"data":[{"id":"secret","hidden":true},{"id":"shown"}]});
    let bad = catalog::account(
        &json!({"rateLimits":{"primary":{"usedPercent":"NaN"}}}),
        &V::Null,
        &model,
    );
    assert_eq!(bad["quotaUpdated"], false);
    assert_eq!(bad["quota"]["remainingPercent"], -1.);
    assert_eq!(bad["modelsUpdated"], true);
    assert_eq!(list(&bad, "models").len(), 1);
    let good = catalog::account(
        &json!({"rateLimits":{"primary":{"usedPercent":"25.4"}}}),
        &json!({"usage":null,"summary":{"lifetimeTokens":2340}}),
        &model,
    );
    assert_eq!(good["quota"]["remainingPercent"], 74.6);
    assert_eq!(good["quota"]["lifetimeTokens"], 2340);
}
#[tokio::test]
async fn unavailable_snapshot_keeps_capabilities_and_never_returns_raw_errors() {
    let empty = tempfile::tempdir().unwrap();
    let (tx, mut rx) = mpsc::channel(8);
    let svc = Service::new(empty.path().into(), tx);
    svc.set_rpc(Arc::new(|_, _| {
        Box::pin(async { Err("sensitive diagnostic".into()) })
    }));
    svc.set_capabilities(json!({"nativeSettings":1,"fileStage":1}));
    let packet = answer(
        &svc,
        &mut rx,
        "list",
        "a",
        json!({"type":"codex_snapshot_request"}),
    )
    .await;
    assert_eq!(packet["type"], "codex_snapshot");
    assert_eq!(packet["available"], false);
    assert!(packet.get("listSequence").is_none());
    assert_eq!(packet["nativeSettings"], 1);
    assert_eq!(packet["fileStage"], 0);
    assert!(!packet.to_string().contains("sensitive"));
}
