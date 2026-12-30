//! Separate offline acceptance probes, never shipped as part of the Windows client.
use serde_json::{json, Value};
use std::path::PathBuf;
#[cfg(feature = "harness")]
mod dsh;
#[cfg(feature = "pipe")]
mod fake;
#[cfg(feature = "wire")]
mod lab;
#[cfg(feature = "pipe")]
mod questions;
#[cfg(feature = "reader")]
mod reader;

fn fixture() -> PathBuf {
    let dir = std::env::current_dir().unwrap().canonicalize().unwrap();
    let prefix = dir.file_name().unwrap().to_str().unwrap();
    assert!(prefix.starts_with("starly-qa-") && dir.join(".qa-only").is_file());
    assert_eq!(
        dir,
        std::path::Path::new(&std::env::var_os("APPDATA").unwrap())
            .canonicalize()
            .unwrap()
    );
    dir
}

#[tokio::main(worker_threads = 2)]
async fn main() {
    let root = fixture();
    let profile = root.join("StarlyBridge");
    let mode = std::env::args().nth(1).unwrap();
    let checks = match mode.as_str() {
        #[cfg(feature = "pipe")]
        "questions" => {
            questions::exercise(&root).await;
            return;
        }
        #[cfg(feature = "harness")]
        "dsh" => {
            dsh::exercise().await;
            return;
        }
        #[cfg(feature = "pipe")]
        "app-server" => {
            fake::child(&root).await;
            return;
        }
        #[cfg(feature = "pipe")]
        "pipe-ok" | "pipe-lost" => fake::exercise(&root, mode == "pipe-lost").await,
        #[cfg(feature = "wire")]
        "wire" => lab::serve(&root).await,
        #[cfg(feature = "reader")]
        "reader" => reader::inspect(&root).await,
        #[cfg(feature = "reader")]
        "compare" => reader::compare(&root).await,
        "inspect" => {
            let result = starly_net::Migration::inspect(&profile, starly_engine::inspect_queue);
            let q = starly_engine::inspect_queue(&profile);
            json!({"profile":result,"queueOk":q.is_ok(),"queue":q.unwrap_or(Value::Null)})
        }
        "new" => {
            assert!(!profile.exists());
            let _p = starly_net::Profile::create(&profile, 19217).unwrap();
            json!({"created":true})
        }
        "enqueue" => {
            // Explicitly never call start(), attach any real RPC transport, or open a socket.
            let (engine, mut events) =
                starly_engine::Engine::open(&profile, &root, None, false).unwrap();
            let drain = tokio::spawn(async move {
                while let Some(e) = events.recv().await {
                    assert!(
                        !matches!(e, starly_engine::Event::Backend { .. }),
                        "unexpected dispatch"
                    );
                }
            });
            engine.set_peer("123", true).await;
            let compacted = json!({"type":"codex_send","threadId":"12345678-1111-4222-9333-456789abcdef",
              "id":"qa-compact","text":"合并记录·🌙","deliveryMode":"native_queue","submitMode":"enter"});
            let reply = engine
                .handle("123", compacted)
                .await
                .expect("missing compacted receipt");
            assert_ne!(reply["type"], "error", "old v1 signature not recognized");
            let message = json!({"type":"codex_send","threadId":"12345678-1111-4222-9333-456789abcdef",
                "id":"qa-rust-roundtrip", "text":"终端换行\n独立测试·🦀","submitMode":"enter",
                "deliveryMode":"background","permissionMode":"default"});
            for _ in 0..2 {
                let answer = engine
                    .handle("123", message.clone())
                    .await
                    .expect("missing receipt");
                assert_ne!(answer["type"], "error", "valid synthetic send rejected");
            }
            let mut conflict = message;
            conflict["text"] = json!("不得覆盖");
            let answer = engine
                .handle("123", conflict)
                .await
                .expect("missing rejection");
            assert_eq!(answer["type"], "error");
            engine.set_peer("123", false).await;
            engine.shutdown().await;
            drop(engine);
            tokio::time::timeout(std::time::Duration::from_secs(3), drain)
                .await
                .unwrap()
                .unwrap();
            json!({"ok":true})
        }
        _ => panic!("unsupported QA action"),
    };
    println!("{}", checks);
}
