//! Compile-time integration fixture; not reachable from the shipped binary.
use super::{Mode, Runtime, V};
use starly_net::Profile;
use std::{
    fs,
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
};
use windows_sys::Win32::Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT;
const DENIED: &str = "仅支持隔离的测试目录";

fn directory(p: &Path) -> Result<PathBuf, String> {
    let meta = fs::symlink_metadata(p).map_err(|_| DENIED)?;
    if !meta.is_dir() || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(DENIED.into());
    }
    p.canonicalize().map_err(|_| DENIED.into())
}
fn check(root: &Path, home: &Path) -> Result<(PathBuf, PathBuf), String> {
    let tmp = std::env::temp_dir().canonicalize().map_err(|_| DENIED)?;
    let root = directory(root)?;
    let home = directory(home)?;
    let parent = directory(root.parent().ok_or(DENIED)?)?;
    // The separate QA binary pins APPDATA to a fresh, marked fixture.
    // It reproduces the exact legacy directory names without consulting the
    // user's Codex home or any configured Bridge profile.
    let marked = parent
        .file_name()
        .and_then(|n| n.to_str())
        .is_some_and(|n| n.starts_with("starly-qa-"))
        && parent.join(".qa-only").is_file()
        && std::env::var_os("APPDATA")
            .and_then(|p| directory(Path::new(&p)).ok())
            .as_ref()
            == Some(&parent);
    if (parent.parent() != Some(tmp.as_path()) && !marked)
        || home.parent() != Some(parent.as_path())
        || root == home
        || root.ends_with(".codex")
        || (home.ends_with(".codex") && !marked)
        || fs::read_dir(&root).map_err(|_| DENIED)?.next().is_some()
    {
        return Err(DENIED.into());
    }
    let mut dirs = vec![home.clone()];
    let mut count = 0;
    while let Some(dir) = dirs.pop() {
        for entry in fs::read_dir(dir).map_err(|_| DENIED)? {
            count += 1;
            if count > 32768 {
                return Err(DENIED.into());
            }
            let path = entry.map_err(|_| DENIED)?.path();
            let meta = fs::symlink_metadata(&path).map_err(|_| DENIED)?;
            if meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(DENIED.into());
            }
            if meta.is_dir() {
                dirs.push(path);
            }
        }
    }
    Ok((root, home))
}
pub struct Lab(Runtime);
impl Lab {
    pub async fn start(root: &Path, codex_home: &Path) -> Result<Self, String> {
        Self::build(root, codex_home, Mode::ReadFixture).await
    }
    pub async fn start_offline_queue(root: &Path, codex_home: &Path) -> Result<Self, String> {
        Self::build(root, codex_home, Mode::QueueFixture).await
    }
    async fn build(root: &Path, codex_home: &Path, mode: Mode) -> Result<Self, String> {
        let (root, home) = check(root, codex_home)?;
        let profile = Profile::create(&root, 0)?;
        Ok(Self(Runtime::start(profile, &home, mode, None).await?))
    }
    pub fn snapshot(&self) -> V {
        self.0.network.snapshot()
    }
    pub async fn shutdown(&self) {
        self.0.shutdown().await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reject_unrelated_or_existing_paths() {
        let a = tempfile::tempdir().unwrap();
        let b = tempfile::tempdir().unwrap();
        let root = a.path().join("data");
        let home = a.path().join("home");
        let foreign = b.path().join("home");
        for p in [&root, &home, &foreign] {
            fs::create_dir(p).unwrap();
        }
        assert!(check(&root, &home).is_ok());
        assert!(check(&root, &root).is_err());
        assert!(check(&root, &foreign).is_err());
        fs::write(root.join("history.keep"), b"synthetic").unwrap();
        assert!(check(&root, &home).is_err());
    }
}

#[cfg(test)]
mod wire {
    use super::*;
    use futures_util::{SinkExt, StreamExt};
    use serde_json::json;
    use tokio::{
        net::TcpStream,
        time::{timeout, Duration},
    };
    use tokio_tungstenite::{client_async, tungstenite::Message, WebSocketStream};
    type Phone = WebSocketStream<TcpStream>;
    // Match ArkTS CodexWireMessage defaults. An absent key and a serialized
    // empty string must not change queue identity, media or cancellation.
    fn phone_wire(delta: V) -> V {
        let mut message:V = serde_json::from_str(r#"{"type":"","id":"","threadId":"","queueSettings":false,"turnId":"","text":"",
            "name":"","submitMode":"enter","imageData":"","imageMimeType":"","beforeMessageId":"","limit":15,
            "cwd":"","approvalId":"","decision":"","answers":[],"expiresAt":0,"permissions":{},"includeArchived":false,
            "archived":false,"model":"","effort":"","permissionMode":"default","serviceTier":"","deliveryMode":"background",
            "desktopStreaming":false,"queueId":"","resourceId":"","acceptResourceChunks":false,"acceptTextDeltas":false,
            "imageTransferId":"","transferId":"","originalRequestId":"","originalOperation":"","imageBytes":0,
            "chunkIndex":0,"chunkCount":0,"sha256":"","data":"","action":"","goalId":"","expectedObjective":"",
            "objective":"","tokenBudget":null}"#).unwrap();
        message
            .as_object_mut()
            .unwrap()
            .extend(delta.as_object().unwrap().clone());
        message
    }
    async fn request(ws: &mut Phone, delta: V) -> V {
        let v = phone_wire(delta);
        ws.send(Message::text(v.to_string())).await.unwrap();
        timeout(Duration::from_secs(15), async {
            loop {
                let msg = ws.next().await.unwrap().unwrap();
                if let Message::Text(text) = msg {
                    let reply: V = serde_json::from_str(&text).unwrap();
                    if reply["id"] == v["id"]
                        || v["type"] == "codex_image_stage"
                            && (reply["id"] == v["transferId"]
                                || reply["transferId"] == v["transferId"])
                    {
                        return reply;
                    }
                }
            }
        })
        .await
        .expect("phone RPC timeout")
    }
    async fn open(online: bool) -> (tempfile::TempDir, Lab, Phone) {
        let root = tempfile::tempdir().unwrap();
        let data = root.path().join("bridge");
        let home = root.path().join("home");
        fs::create_dir(&home).unwrap();
        fs::create_dir(&data).unwrap();
        let lab = if online {
            Lab::start_offline_queue(&data, &home).await
        } else {
            Lab::start(&data, &home).await
        }
        .unwrap();
        let snapshot = lab.snapshot();
        assert_eq!(snapshot["host"], "127.0.0.1");
        let port = snapshot["port"].as_u64().unwrap() as u16;
        let token = snapshot["pairingUri"]
            .as_str()
            .unwrap()
            .split("token=")
            .last()
            .unwrap();
        let address = format!("ws://127.0.0.1:{port}/?token={token}&deviceId=phone-qa-fixture");
        let tcp = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
        let (mut phone, _) = client_async(address, tcp).await.unwrap();
        let hello: V =
            serde_json::from_str(phone.next().await.unwrap().unwrap().to_text().unwrap()).unwrap();
        assert_eq!(hello["type"], "hello");
        assert_eq!(hello["nativeSettings"], 0);
        assert_eq!(hello["codexPrediction"], false);
        (root, lab, phone)
    }
    #[tokio::test]
    async fn refuse_admin_desktop_and_raw_commands() {
        let (dir, lab, mut ws) = open(false).await;
        for ty in [
            "set_autostart",
            "gateway_configure",
            "input",
            "enter",
            "rotate_token",
            "codex_approval_decision",
            "codex_question_seen",
            "codex_send",
            "codex_create",
            "codex_native_settings_apply",
            "codex_user_input",
            "codex_queue_retry",
            "codex_interrupt",
        ] {
            let response = request(&mut ws, json!({"id":ty,"type":ty})).await;
            assert_eq!(response["type"], "error");
        }
        assert_eq!(
            request(&mut ws, json!({"id":"p1","type":"ping"})).await["message"],
            "pong"
        );
        assert!(!dir.path().join("bridge/codex_queue.json").exists());
        lab.shutdown().await;
        timeout(Duration::from_secs(5), async {
            while let Some(Ok(frame)) = ws.next().await {
                if frame.is_close() {
                    break;
                }
            }
        })
        .await
        .unwrap();
    }
    #[tokio::test]
    async fn staged_pair_enqueues_just_once_and_never_echoes_image_data() {
        let (dir, lab, mut phone) = open(true).await;
        let asset = include_str!("../../../bridge_lab/src/tray-icon.b64").trim();
        let thread = "00112233-4444-5555-6666-777788889999";
        for id in ["photo-a", "photo-b"] {
            let result=request(&mut phone,json!({"type":"codex_image_stage","id":format!("{id}-chunk-0"),"transferId":id,
                "originalRequestId":id,"originalOperation":"codex_image_stage","imageMimeType":"image/png","chunkIndex":0,"chunkCount":1,"imageBytes":1978,
                "sha256":"c21445b137d3b84045fcb4a28f582e52e27cd0ee77b6415f656f5037fba68d5c","data":asset})).await;
            assert_eq!(result["type"], "codex_image_ready", "{result}");
        }
        let p = json!({"type":"codex_image_send","id":"pair","deliveryMode":"native_queue","threadId":thread,
            "text":"fixture","imageStageIds":["photo-a","photo-b"],"imageBatchCount":2});
        let first = request(&mut phone, p.clone()).await;
        assert_eq!(first["type"], "ack", "{first}");
        assert_eq!(first["queueItem"]["imageCount"], 2);
        assert!(!first.to_string().contains(asset));
        tokio::time::sleep(Duration::from_millis(140)).await;
        let repeat = request(&mut phone, p).await;
        assert_eq!(repeat["duplicate"], true, "{repeat}");
        let data = dir.path().join("bridge");
        assert_eq!(starly_engine::inspect_queue(&data).unwrap()["pending"], 1);
        let persisted = fs::read_to_string(data.join("codex_queue.json")).unwrap();
        assert!(!persisted.contains(asset));
        lab.shutdown().await;
    }
    #[tokio::test]
    async fn fixture_enqueues_recovers_and_cancels_without_execution() {
        let (dir, lab, mut ws) = open(true).await;
        let seen=request(&mut ws, json!({"type":"codex_question_seen", "id":"seen", "approvalId":"native-question-synthetic"})).await;
        assert_eq!(seen["type"], "error", "{seen}");
        let thread = "00112233-4444-5555-6666-777788889999";
        let packet = json!({"type":"codex_send","text":"fixture","id":"m1","deliveryMode":"native_queue","threadId":thread});
        let a = request(&mut ws, packet.clone()).await;
        assert_eq!(a["type"], "ack", "{a}");
        assert_eq!(a["duplicate"], false);
        // A recovered send is not a second tap. Stay outside the legacy
        // same-operation guard even on a fast filesystem.
        tokio::time::sleep(Duration::from_millis(140)).await;
        let b = request(&mut ws, packet.clone()).await;
        assert_eq!(b["type"], "ack", "{b}");
        assert_eq!(b["duplicate"], true);
        let receipt=request(&mut ws,json!({"type":"codex_queue_receipt_request","id":"lookup1","queueId":"m1","threadId":thread})).await;
        assert_eq!(receipt["status"], "found");
        let cfg = dir.path().join("bridge");
        assert_eq!(starly_engine::inspect_queue(&cfg).unwrap()["pending"], 1);
        let cancel = request(
            &mut ws,
            json!({"type":"codex_queue_cancel","id":"cancel1","queueId":"m1"}),
        )
        .await;
        assert_eq!(cancel["type"], "ack", "{cancel}");
        assert_eq!(starly_engine::inspect_queue(&cfg).unwrap()["pending"], 0);
        lab.shutdown().await;
    }
}
