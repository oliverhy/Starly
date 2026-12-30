//! Only compiled into the separate QA executable with host/qa enabled.
//! No user profile, public network, desktop input or command dispatch.
use serde_json::Value;
use std::{
    io::{self, Write},
    path::Path,
    time::Duration,
};
pub async fn serve(root: &Path) -> Value {
    let cfg = root.join("StarlyBridge");
    assert!(!cfg.exists());
    let home = root.join(".codex");
    std::fs::create_dir(&cfg).expect("empty bridge profile");
    assert!(home.is_dir());
    let service = starly_host::Lab::start_offline_queue(&cfg, &home)
        .await
        .expect("isolated lab");
    let snapshot = service.snapshot();
    let port = snapshot["port"].as_u64().unwrap();
    assert!((1024..65536).contains(&port));
    println!("listening:{port}");
    io::stdout().flush().unwrap();
    let mut quit = [0u8; 1];
    use tokio::io::AsyncReadExt;
    let _ = tokio::time::timeout(
        Duration::from_secs(90),
        tokio::io::stdin().read_exact(&mut quit),
    )
    .await;
    service.shutdown().await;
    serde_json::json!({"stopped":true})
}
