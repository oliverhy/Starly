//! Adapter stdin is supplied solely by test_harness.py, inside a guarded synthetic directory.
use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::sync::mpsc;

pub async fn exercise() {
    let mut lines = BufReader::new(tokio::io::stdin()).lines();
    let line = lines.next_line().await.unwrap().unwrap();
    let options: Value = serde_json::from_str(&line).unwrap();
    let port = options["port"].as_u64().unwrap();
    let token = options["token"].as_str().unwrap();
    assert!((1024..=65535).contains(&port));
    assert!(
        token.len() == 32
            && token
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_'))
    );
    let (output, mut receive) = mpsc::channel::<(String, Value)>(32);
    let harness = starly_harness::Service::new(output);
    harness
        .authorize(&format!("http://127.0.0.1:{port}/?token={token}"))
        .await
        .expect("mock connection");
    assert!(harness.ready());
    println!("{}", json!({"ready": true}));
    let sink = tokio::spawn(async move {
        while let Some((peer, packet)) = receive.recv().await {
            assert_eq!(peer, "p");
            println!("{}", packet);
        }
    });
    while let Some(raw) = lines.next_line().await.unwrap() {
        let packet: Value = serde_json::from_str(&raw).unwrap();
        assert!(harness.handle("p", packet).await);
    }
    harness.disconnect("p");
    harness.close().await;
    drop(harness);
    tokio::time::timeout(std::time::Duration::from_secs(2), sink)
        .await
        .unwrap()
        .unwrap();
}
