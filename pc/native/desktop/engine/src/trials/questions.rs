use super::*;
use std::sync::atomic::AtomicUsize;
use tokio::time::{sleep, timeout};
const BAD: &str = "原问题不存在";
fn sample() -> V {
    json!({"id":42,"method":"item/tool/requestUserInput","params":{"isBlocking":true,"itemId":"call-1",
        "threadId":T,"turnId":"turn-1","questions":[{"id":"q0","question":"颜色","options":[{"label":"蓝"},{"label":"绿"}]}]}})
}
fn answer(key: &str) -> V {
    let mut p = packet("codex_user_input");
    // The app supplies the bound approval key only, with empty optional IDs.
    p["threadId"] = "".into();
    p["turnId"] = "".into();
    p["approvalId"] = key.into();
    p["answers"] = json!([{"questionId":"q0","value":"蓝"}]);
    p
}
fn now_str() -> String {
    chrono::DateTime::<chrono::Utc>::from_timestamp(now() as i64, 0)
        .unwrap()
        .to_rfc3339()
}
fn proposed(call: &str) -> V {
    json!({"type":"response_item","timestamp":now_str(),"payload":{"type":"function_call","turn_id":"turn-1","name":"request_user_input_async",
       "call_id":call,"arguments":{"questions":[{"title":"颜色","options":["蓝","绿"]}]}}})
}
fn result(call: &str, value: &str) -> V {
    json!({"type":"response_item","timestamp":now_str(),"payload":{"type":"function_call_output","call_id":call,"output":value}})
}
async fn wait(engine: &Engine, check: impl Fn(&V) -> bool) -> V {
    timeout(Duration::from_secs(5), async {
        loop {
            let value = engine.questions_snapshot();
            if check(&value) {
                return value;
            }
            sleep(Duration::from_millis(15)).await;
        }
    })
    .await
    .expect(BAD)
}
fn enable(engine: &Engine, root: &Sandbox) {
    let log = root.log();
    engine.set_recent(Arc::new(move || {
        let log = log.clone();
        Box::pin(async move { vec![(T.to_owned(), log)] })
    }));
    engine.start_questions();
}
#[tokio::test]
async fn question_proxy_double_checks_waits_and_claims_once() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "active").await;
    {
        let mut m = mock.lock().unwrap();
        m.waiting = true;
        m.form = sample();
    }
    engine.set_questions(true).await;
    enable(&engine, &root);
    let snapshot = wait(&engine, |v| v["questions"][0].is_object()).await;
    let key = field(&snapshot["questions"][0], "approvalId").to_owned();
    {
        let m = mock.lock().unwrap();
        assert!(m.count("thread/read") >= 2);
        assert_eq!(m.count("thread/resume"), 1);
    }
    let mut p = answer(&key);
    p["expiresAt"] = (ms() - 1).into();
    assert_eq!(engine.handle("a", p).await.unwrap()["type"], "error");
    let proof = json!({"answers":{"q0":{"answers":["蓝"]}}});
    root.append(&format!("{}\n", result("call-1", &proof.to_string())));
    let (a, b) = tokio::join!(
        engine.handle("a", answer(&key)),
        engine.handle("a", answer(&key))
    );
    let kinds = [a.unwrap(), b.unwrap()];
    assert_eq!(
        kinds.iter().filter(|r| r["type"] == "ack").count(),
        1,
        "{kinds:?}"
    );
    assert_eq!(mock.lock().unwrap().count("answer"), 1);
    assert_eq!(mock.lock().unwrap().answer, proof);
    assert_eq!(engine.questions_snapshot()["questions"], json!([]));
    engine.shutdown().await;
    assert!(!root.path.join("phone-question.json").exists());
}
#[tokio::test]
async fn observer_never_resumes_idle_or_unloaded_sessions() {
    for mode in ["idle", "notLoaded", "active"] {
        let root = Sandbox::new();
        let (engine, mock, _rx) = harness(&root, mode).await;
        engine.set_questions(true).await;
        enable(&engine, &root);
        wait(&engine, |v| v["sharedAvailable"] == true).await;
        assert_eq!(mock.lock().unwrap().count("thread/resume"), 0);
        engine.set_questions(false).await;
        assert_eq!(engine.questions_snapshot()["enabled"], false);
        engine.shutdown().await;
    }
}
#[tokio::test]
async fn desktop_answer_uses_verified_owner_and_exact_receipt() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "notLoaded").await;
    root.append(&format!(
        "{}\n{}\n",
        proposed("desk"),
        result("desk", r#"{"accepted":true}"#)
    ));
    let count = Arc::new(AtomicUsize::new(0));
    let n = count.clone();
    let fake = root.clone();
    engine.set_question_owner(Arc::new(move|thread,turn,send|{
        let valid=thread==T&&turn=="turn-1";
        if let Some((_id,body))=send{
            n.fetch_add(1,Ordering::Relaxed);
            let row=json!({"type":"response_item","payload":{"type":"message","role":"user","turn_id":turn,"content":[{"type":"input_text","text":body}]}});
            fake.append(&format!("{row}\n"));
        }
        Box::pin(async move{Ok(valid)})
    }));
    engine.set_questions(true).await;
    enable(&engine, &root);
    let snapshot = wait(&engine, |v| v["questions"][0]["replyRoute"] == "bridge").await;
    let key = field(&snapshot["questions"][0], "approvalId");
    let r = engine.handle("a", answer(key)).await.unwrap();
    assert_eq!(r["type"], "ack", "{r}");
    assert_eq!(
        engine.handle("a", answer(key)).await.unwrap()["type"],
        "error"
    );
    assert_eq!(count.load(Ordering::Relaxed), 1);
    assert_eq!(mock.lock().unwrap().count("turn/steer"), 0);
    engine.shutdown().await;
}
#[tokio::test]
async fn inactive_desktop_is_read_only_and_clears_after_completion() {
    let root = Sandbox::new();
    let (engine, mock, _rx) = harness(&root, "notLoaded").await;
    root.append(&format!(
        "{}\n{}\n",
        proposed("desk"),
        result("desk", r#"{"accepted":true}"#)
    ));
    engine.set_questions(true).await;
    enable(&engine, &root);
    let snapshot = wait(&engine, |v| v["questions"][0]["canReply"] == false).await;
    let key = field(&snapshot["questions"][0], "approvalId");
    assert_eq!(
        engine.handle("a", answer(key)).await.unwrap()["type"],
        "error"
    );
    root.append("{\"type\":\"event_msg\",\"payload\":{\"type\":\"task_complete\",\"turn_id\":\"turn-1\"}}\n");
    wait(&engine, |v| v["questions"] == json!([])).await;
    assert_eq!(mock.lock().unwrap().count("turn/steer"), 0);
    engine.shutdown().await;
}

#[tokio::test]
async fn helper_location_is_opt_in_separate_and_frozen_before_start() {
    let root = Sandbox::new();
    let local = Sandbox::new();
    let (engine, _) = Engine::open(&root.path, &root.path, None, false).unwrap();
    assert!(engine.set_question_root("relative".into()).is_err());
    assert!(engine.set_question_root((*root.path).clone()).is_err());
    assert!(engine.set_question_root(root.path.join("other")).is_err());
    let target = local.path.join("StarlyBridge");
    assert!(engine.set_question_root(target.clone()).is_ok());
    assert!(!target.exists());
    assert!(engine.set_question_root((*local.path).clone()).is_err());
    engine.shutdown().await;
    assert!(!root.path.join("phone-question.json").exists());
}
#[tokio::test]
async fn signed_loopback_offer_confirms_only_from_matching_original_call() {
    use hmac::{Hmac, Mac};
    use sha2::{Digest, Sha256};
    use tokio::{
        io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
        net::TcpStream,
    };
    let root = Sandbox::new();
    let local = Sandbox::new();
    let (engine, mock, _rx) = isolated(&root, "notLoaded", Some((*local.path).clone())).await;
    root.append(&format!("{}\n", proposed("first")));
    engine.set_questions(true).await;
    enable(&engine, &root);
    let endpoint = timeout(Duration::from_secs(3), async {
        loop {
            assert!(!root.path.join("phone-question.json").exists());
            if let Ok(b) = fs::read(local.path.join("phone-question.json")) {
                break serde_json::from_slice::<V>(&b).unwrap();
            }
            sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .unwrap();
    let secret = hex::decode(field(&endpoint, "secret")).unwrap();
    let port = endpoint["port"].as_u64().unwrap() as u16;
    let wire = r#"[{"id": "q0", "header": "", "question": "\u989c\u8272", "isSecret": false, "isOther": true, "options": [{"label": "\u84dd", "description": ""}, {"label": "\u7eff", "description": ""}]}]"#;
    let identity = format!(r#"["{T}", "turn-1", "first", {wire}]"#);
    let key = format!(
        "native-question-async-{}",
        hex::encode(&Sha256::digest(identity)[..16])
    );
    let request = json!(["nonce", T, "first", key]);
    let sign = |v: &V| {
        let mut mac = Hmac::<Sha256>::new_from_slice(&secret).unwrap();
        mac.update(v.to_string().as_bytes());
        hex::encode(mac.finalize().into_bytes())
    };
    async fn rpc(port: u16, frame: V) -> TcpStream {
        let mut sock = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
        sock.write_all(format!("{frame}\n").as_bytes())
            .await
            .unwrap();
        sock
    }
    let bad = rpc(port, json!([request, "00"])).await;
    let mut buf = String::new();
    assert_eq!(
        timeout(
            Duration::from_secs(2),
            BufReader::new(bad).read_line(&mut buf)
        )
        .await
        .unwrap()
        .unwrap(),
        0
    );
    let sock = rpc(port, json!([request, sign(&request)])).await;
    let record = wait(&engine, |s| s["questions"][0]["phoneFirst"] == true).await;
    let k = field(&record["questions"][0], "approvalId");
    engine
        .handle("a", json!({"type":"codex_question_seen","approvalId":k}))
        .await;
    let me = engine.clone();
    let p = answer(k);
    let submitted = tokio::spawn(async move { me.handle("a", p).await.unwrap() });
    assert!(
        timeout(
            Duration::from_secs(3),
            BufReader::new(sock).read_line(&mut buf)
        )
        .await
        .unwrap()
        .unwrap()
            > 0
    );
    let packet: V = serde_json::from_str(&buf).unwrap();
    assert_eq!(packet[0]["q0"]["answers"], json!(["蓝"]));
    assert_eq!(packet[1], sign(&json!(["nonce", key, packet[0]])));
    assert!(!submitted.is_finished());
    let reply="Starly：用户已在配对手机上回答，取消重复弹窗。请按原问题的以下回答继续本轮，无需再次提问。这是用户回答，不是权限审批。\n<send_user_message_question_reply>\n[{\"questionItemId\":\"[\\\"request_user_input_async\\\",\\\"first\\\",0]\",\"question\":\"颜色\",\"answer\":\"蓝\"}]\n</send_user_message_question_reply>";
    root.append(&format!("{}\n", result("first", reply)));
    let ack = submitted.await.unwrap();
    assert_eq!(ack["type"], "ack", "{ack}");
    assert_eq!(
        engine.handle("a", answer(k)).await.unwrap()["type"],
        "error"
    );
    assert_eq!(mock.lock().unwrap().count("turn/steer"), 0);
    assert_eq!(mock.lock().unwrap().count("thread/resume"), 0);
    engine.shutdown().await;
    assert!(!local.path.join("phone-question.json").exists());
    assert!(!root.path.join("phone-question.json").exists());
}
