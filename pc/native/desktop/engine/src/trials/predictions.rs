use super::*;
pub(super) const CHILD: &str = "33333333-aaaa-bbbb-cccc-111111111111";
pub(super) fn before_response() -> [V; 2] {
    [
        json!({"method":"item/completed","params":{"threadId":CHILD,"turnId":"predicting","item":{"type":"agentMessage","text":"{\"suggestion\":\"请帮我比较。\"}"}}}),
        json!({"method":"turn/completed","params":{"threadId":CHILD,"turn":{"id":"predicting","status":"completed"}}}),
    ]
}
#[tokio::test]
async fn only_ephemeral_fork_can_receive_a_draft_and_replay_is_ignored() {
    let root = Sandbox::new();
    let (engine, mock, mut rx) = harness(&root, "idle").await;
    let mut req = packet("codex_prediction_request");
    req["turnId"] = "turn-1".into();
    assert!(engine.handle("a", req.clone()).await.is_none());
    let Event::Reply(peer, p) = tokio::time::timeout(Duration::from_secs(3), rx.recv())
        .await
        .unwrap()
        .unwrap()
    else {
        panic!()
    };
    assert_eq!(peer, "a");
    assert_eq!(p["status"], "ready");
    assert_eq!(p["text"], "请帮我比较。");
    assert_eq!(engine.handle("a", req).await.unwrap()["status"], "replay");
    engine.shutdown().await;
    let m = mock.lock().unwrap();
    assert_eq!(m.forces.len(), 2);
    assert_eq!(m.forces[0]["ephemeral"], true);
    assert_eq!(m.forces[0]["experimentalDisablePredictionMcp"], true);
    assert_eq!(m.forces[1]["threadId"], CHILD);
    assert_eq!(m.forces[1]["sandboxPolicy"]["networkAccess"], false);
    assert_eq!(m.count("thread/resume"), 0);
}
#[tokio::test]
async fn active_and_queued_threads_cannot_predict() {
    let root = Sandbox::new();
    let (engine, mock, mut rx) = harness(&root, "active").await;
    let mut req = packet("codex_prediction_request");
    req["turnId"] = "turn-1".into();
    assert!(engine.handle("a", req.clone()).await.is_none());
    let Event::Reply(_, p) = tokio::time::timeout(Duration::from_secs(3), rx.recv())
        .await
        .unwrap()
        .unwrap()
    else {
        panic!()
    };
    assert_eq!(p["status"], "active");
    send(&engine).await;
    assert_eq!(engine.handle("a", req).await.unwrap()["status"], "queued");
    assert_eq!(mock.lock().unwrap().count("turn/start"), 0);
    engine.shutdown().await;
}
