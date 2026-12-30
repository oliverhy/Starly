//! Diagnostic helpers shared by self-test and normal startup.
//! No listener, outbound socket, process launch or user profile access.
use crate::{
    crypto::{self, Session},
    json,
    migration::digest,
    profile::{read_limited, regular, regular_dir},
    rid, Res,
};
use futures_util::{SinkExt, StreamExt};
use std::path::Path;
use tokio_tungstenite::{
    tungstenite::{protocol::Role, Message},
    WebSocketStream,
};

const FILES: [&str; 5] = [
    "StarlyBridge.exe",
    "StarlyQuestion.exe",
    "starly_channel.exe",
    "README.md",
    "THIRD-PARTY-NOTICES.txt",
];
const INVALID: &str = "安装目录不完整或版本不一致，请保留原配对并重新解压整个发布包。";

/// Consistency with the release checksum list (not a code-signing assertion).
/// Only fixed neighbors are ever opened; never follow a path from the list.
pub fn check_bundle(base: &Path) -> Res<()> {
    regular_dir(base).map_err(|_| INVALID)?;
    let bytes = read_limited(&base.join("SHA256SUMS.txt"), 4096).map_err(|_| INVALID)?;
    let text = std::str::from_utf8(&bytes)
        .map_err(|_| INVALID)?
        .trim_start_matches('\u{feff}');
    if text.lines().count() != FILES.len() {
        return Err(INVALID.into());
    }
    for name in FILES {
        let path = base.join(name);
        let (fh, before) = regular(&path).map_err(|_| INVALID)?;
        let lookup = format!("{}  {name}", digest(fh).map_err(|_| INVALID)?);
        if !text.lines().any(|row| row == lookup)
            || regular(&path).map_err(|_| INVALID)?.1 != before
        {
            return Err(INVALID.into());
        }
    }
    Ok(())
}

pub async fn offline_checks() -> Res<Vec<&'static str>> {
    let sample = rid()?;
    let protected = crypto::protect_secret(&sample)?;
    if protected == sample || crypto::unprotect_secret(&protected)? != sample {
        return Err("dpapi".into());
    }
    let (a, x) = crypto::identity()?;
    let (b, y) = crypto::identity()?;
    let left = Session::new("bridge", &crypto::private(&a)?, "phone", &y, "offline")?;
    let right = Session::new("phone", &crypto::private(&b)?, "bridge", &x, "offline")?;
    let value = json!({"type":"ping","id":sample});
    let envelope = left.seal(&value, 1)?;
    if right.open(&envelope, 0) != Ok((value, 1))
        || right.open(&envelope, 1) != Err("ReplayMessageError")
    {
        return Err("relay".into());
    }
    // Exercise masking and framing without starting a localhost listener.
    let (a, b) = tokio::io::duplex(4096);
    let mut tx = WebSocketStream::from_raw_socket(a, Role::Client, None).await;
    let mut rx = WebSocketStream::from_raw_socket(b, Role::Server, None).await;
    let frame = Message::text(envelope.to_string());
    tx.send(frame.clone()).await.map_err(|_| "websocket")?;
    if rx.next().await.transpose().map_err(|_| "websocket")? != Some(frame) {
        return Err("websocket".into());
    }
    Ok(vec!["dpapi", "relay", "websocket"])
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn bundle_checks_never_follow_manifest_paths_or_allow_mixed_releases() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let mut lines = String::new();
        for name in FILES {
            let path = root.join(name);
            std::fs::write(&path, name).unwrap();
            lines += &format!("{}  {name}\r\n", digest(regular(&path).unwrap().0).unwrap());
        }
        let file = root.join("SHA256SUMS.txt");
        std::fs::write(&file, &lines).unwrap();
        check_bundle(root).unwrap();
        assert_eq!(
            offline_checks().await.unwrap(),
            ["dpapi", "relay", "websocket"]
        );
        std::fs::write(&file, lines.replace("README.md", "../README.md")).unwrap();
        assert!(check_bundle(root).is_err());
        std::fs::write(&file, &lines).unwrap();
        std::fs::write(root.join("StarlyQuestion.exe"), b"different build").unwrap();
        assert!(check_bundle(root).is_err());
    }
}
