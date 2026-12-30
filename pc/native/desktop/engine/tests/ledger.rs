use serde_json::{json, Value as V};
use starly_engine::{inspect_queue, Engine, Event};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
};
const THREAD: &str = "11111111-2222-3333-4444-555555555555";
struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let folder = std::env::temp_dir().join(format!(
            "starly-rust-queue-{}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos(),
            NEXT.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir(&folder).unwrap();
        Self(folder)
    }
    fn path(&self) -> &Path {
        &self.0
    }
    fn db(&self) -> PathBuf {
        self.0.join("codex_queue.json")
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.db());
        let _ = fs::remove_dir(&self.0);
    }
}
fn packet() -> V {
    json!({"type":"codex_send","id":"only-once","threadId":THREAD,"text":"测试文本不可明文留存🔥","deliveryMode":"native_queue"})
}

#[tokio::test]
async fn inspect_never_writes_and_restart_never_replays() {
    let root = Fixture::new();
    assert_eq!(
        inspect_queue(root.path()).unwrap(),
        json!({"queue":{},"pending":0,"unconfirmed":0,"dedup":0})
    );
    assert!(!root.db().exists());
    let (engine, mut rx) = Engine::open(root.path(), root.path(), None, false).unwrap();
    assert_eq!(engine.handle("a", packet()).await.unwrap()["type"], "error");
    engine.set_peer("a", true).await;
    engine.set_peer("b", true).await;
    let (one, two) = tokio::join!(engine.handle("a", packet()), engine.handle("b", packet()));
    let (one, two) = (one.unwrap(), two.unwrap());
    assert_eq!(one["type"], "ack");
    assert_eq!(two["type"], "ack");
    assert_ne!(one["duplicate"], two["duplicate"]);
    assert!(matches!(rx.try_recv(),Ok(Event::Broadcast(v)) if v["event"]=="enqueued"));
    assert!(rx.try_recv().is_err());
    engine.shutdown().await;
    let before = fs::read_to_string(root.db()).unwrap();
    assert!(!before.contains("测试文本"));
    assert_eq!(
        inspect_queue(root.path()).unwrap(),
        json!({"queue":{"queued":1},"pending":1,"unconfirmed":0,"dedup":0})
    );
    let (engine, mut rx) = Engine::open(root.path(), root.path(), None, false).unwrap();
    engine.set_peer("b", true).await;
    let ack = engine.handle("b", packet()).await.unwrap();
    assert_eq!(ack["duplicate"], true);
    assert_eq!(ack["queueItem"]["text"], packet()["text"]);
    let mut changed = packet();
    changed["text"] = json!("changed");
    assert_eq!(engine.handle("b", changed).await.unwrap()["type"], "error");
    assert!(rx.try_recv().is_err());
    let query = json!({"id":"lookup","type":"codex_queue_receipt_request","queueId":"only-once","threadId":THREAD});
    assert_eq!(
        engine.handle("b", query).await.unwrap()["item"]["text"],
        packet()["text"]
    );
    assert_eq!(fs::read_to_string(root.db()).unwrap(), before);
    engine.shutdown().await;
}
#[tokio::test]
async fn corrupted_or_concurrently_replaced_stores_cannot_be_overwritten() {
    let root = Fixture::new();
    let (engine, _rx) = Engine::open(root.path(), root.path(), None, false).unwrap();
    engine.set_peer("a", true).await;
    for invalid in [
        r#"{"version":1,"items":[],"items":[]}"#,
        r#"{"version":1,"items":[{"queueId":"a","threadId":"b","payloadProtected":"xxx"}]}"#,
        r#"{"items":[],"tombstones":[{"state":"completed","completedAt":1,"threadId":"b","queueId":"a","signatureProtected":"MA=="}]}"#,
    ] {
        fs::write(root.db(), invalid).unwrap();
        assert!(inspect_queue(root.path()).is_err());
        assert_eq!(engine.handle("a", packet()).await.unwrap()["type"], "error");
        assert_eq!(fs::read_to_string(root.db()).unwrap(), invalid);
    }
}
#[tokio::test]
async fn unknown_stages_invalid_id_and_untrusted_images_are_rejected() {
    let root = Fixture::new();
    let (engine, _rx) = Engine::open(root.path(), root.path(), None, false).unwrap();
    engine.set_peer("p", true).await;
    for (name, v) in [
        ("threadId", json!("-".repeat(36))),
        ("images", json!(["https://bad"])),
        ("imageStageIds", json!(["unresolved"])),
        ("id", json!("")),
    ] {
        let mut p = packet();
        p[name] = v;
        assert_eq!(engine.handle("p", p).await.unwrap()["type"], "error");
    }
    assert!(!root.db().exists());
}
