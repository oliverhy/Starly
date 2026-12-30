//! Independent, unprivileged reader exercises. Synthetic files only.
use serde_json::{json, Value as V};
use starly_sync::Service;
use std::{
    path::Path,
    time::{Duration, Instant},
};
use tokio::sync::mpsc::{self, Receiver};

const ID: &str = "12345678-1111-4222-9333-456789abcdef";
async fn read(service: &Service, out: &mut Receiver<(String, V)>, packet: V) -> V {
    let id = packet["id"].clone();
    tokio::time::timeout(Duration::from_secs(8), async {
        assert!(service.handle("17", packet).await);
        loop {
            let (to, reply) = out.recv().await.unwrap();
            assert_eq!(to, "17");
            if reply["id"] != id || reply["type"] == "codex_thread_preview" {
                continue;
            }
            assert_ne!(reply["type"], "error", "unexpected failure on {id}");
            return reply;
        }
    })
    .await
    .expect("read timeout")
}
pub async fn inspect(root: &Path) -> V {
    let (tx, mut rx) = mpsc::channel(96);
    let svc = Service::new(root.to_owned(), tx);
    svc.set_private("17", true);
    let list = read(
        &svc,
        &mut rx,
        json!({"type":"codex_snapshot_request","id":"list"}),
    )
    .await;
    assert_eq!(list["type"], "codex_snapshot");
    let threads = list["threads"].as_array().unwrap();
    assert_eq!(threads.len(), 1, "archived or non-primary thread leaked");
    assert_eq!(threads[0]["id"], ID);
    let all = read(
        &svc,
        &mut rx,
        json!({"type":"codex_snapshot_request","id":"all","includeArchived":true}),
    )
    .await;
    assert_eq!(all["threads"].as_array().unwrap().len(), 2);
    let mut pages = Vec::new();
    let mut cursor = String::new();
    let mut seen = std::collections::HashSet::new();
    let count = std::env::args().nth(2).unwrap().parse::<usize>().unwrap();
    assert!((1..=200).contains(&count));
    for i in 0..count {
        let started = Instant::now();
        let page = read(
            &svc,
            &mut rx,
            json!({"type":"codex_thread_request","id":format!("q{i}"),
            "threadId":ID,"beforeMessageId":cursor,"limit":15,"historyMode":"text",
            "acceptFirstPreview":true,"acceptInlineFrames":true}),
        )
        .await;
        let us = started.elapsed().as_micros() as u64;
        assert_eq!(page["type"], "codex_thread");
        let thread = &page["thread"];
        assert_eq!(thread["id"], ID);
        let mut ids = Vec::new();
        for m in thread["messages"].as_array().unwrap() {
            let key = m["id"].as_str().unwrap();
            if key.len() > 1
                && (key.starts_with('u') || key.starts_with('a'))
                && key[1..].bytes().all(|x| x.is_ascii_digit())
            {
                assert!(seen.insert(key.to_string()), "duplicate");
                ids.push(key);
            }
        }
        cursor = thread["historyCursor"]
            .as_str()
            .unwrap_or_default()
            .to_string();
        if i + 1 < count {
            assert!(!cursor.is_empty(), "no older cursor");
        }
        let counters = svc.counters();
        pages.push(
            json!({"ids":ids,"micros":us,"hasMore":thread["hasMoreBefore"],
            "scan":counters["indexBytes"],"decode":counters["historyBytes"]}),
        );
    }
    svc.disconnect("17");
    json!({"pages":pages,"count":seen.len()})
}

// Only on synthetic test data under the guarded root. Compare serialized history to
// what an unmodified phone would have received from the previous implementation.
pub async fn compare(root: &Path) -> V {
    let (tx, mut rx) = mpsc::channel(30);
    let svc = Service::new(root.to_owned(), tx);
    svc.set_private("17", true);
    svc.set_push("17", false);
    let mut cursor = String::new();
    let mut pages = Vec::new();
    for i in 0..12 {
        let page = read(
            &svc,
            &mut rx,
            json!({"type":"codex_thread_request","id":format!("diff{i}"),
            "threadId":ID,"beforeMessageId":cursor,"limit":15,"historyMode":"text"}),
        )
        .await;
        let mut thread = page["thread"].clone();
        assert_eq!(thread["id"], ID);
        if let Some(rows) = thread["messages"].as_array_mut() {
            for m in rows {
                if m.get("activityDetailVersion").is_some() {
                    let ticket = json!({"type":"codex_activity_detail_request",
                        "id":format!("detail{i}"),"activityId":m["id"],"turnId":m["turnId"],
                        "threadId":ID,"version":m["activityDetailVersion"]});
                    let detail = read(&svc, &mut rx, ticket).await;
                    m["qaDetail"] = detail["detail"].clone();
                }
            }
        }
        let more = thread["hasMoreBefore"] == true;
        cursor = thread["historyCursor"]
            .as_str()
            .unwrap_or_default()
            .to_owned();
        pages.push(thread);
        if !more || cursor.is_empty() {
            break;
        }
    }
    svc.disconnect("17");
    V::Array(pages)
}
