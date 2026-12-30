//! Synthetic ordinary question broker. Does not enable any Codex integration.
use serde_json::{json, Value};
use std::{
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::time::{sleep, timeout};
const T: &str = "12345678-1111-4222-9333-456789abcdef";
pub async fn exercise(root: &Path) {
    let local = PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap())
        .canonicalize()
        .unwrap();
    assert_eq!(local, root.join("Local"));
    let cfg = root.join("StarlyBridge");
    let endpoint = local.join("StarlyBridge");
    let target = endpoint.join("phone-question.json");
    std::fs::create_dir(&cfg).unwrap();
    std::fs::create_dir(&endpoint).unwrap();
    let history = root.join("events.jsonl");
    let (engine, mut events) = starly_engine::Engine::open(&cfg, root, None, true).unwrap();
    engine.set_rollout(Arc::new(move |id| {
        let history = history.clone();
        Box::pin(async move { (id == T).then_some(history) })
    }));
    engine.set_question_root(endpoint).unwrap();
    engine.set_peer("qa-phone", true).await;
    engine.start();
    timeout(Duration::from_secs(7), async {
        while !target.is_file() {
            sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .expect("mock endpoint");
    assert!(!cfg.join("phone-question.json").exists());
    println!("{}", json!({"ready":true}));
    let mut lines = BufReader::new(tokio::io::stdin()).lines();
    while let Some(raw) = lines.next_line().await.unwrap() {
        let packet: Value = serde_json::from_str(&raw).unwrap();
        let response = engine.handle("qa-phone", packet).await;
        println!("{}", json!(response));
    }
    engine.shutdown().await;
    while let Ok(evt) = events.try_recv() {
        assert!(matches!(
            evt,
            starly_engine::Event::Broadcast(_) | starly_engine::Event::Reply(..)
        ));
    }
    timeout(Duration::from_secs(3), async {
        while target.is_file() {
            sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .expect("endpoint not released");
}
