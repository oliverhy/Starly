//! WebRTC is opt-in, read-only, and tied to one active verified relay peer.
//! Private, bounded parent-child pipes; no local RPC or shell fallback.
use crate::{
    field,
    hub::{Hub, Outgoing},
    json, lan, now, profile, Duration, Peer, Res, Route, V,
};
use std::{
    collections::HashMap,
    process::Stdio,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
};
use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
    process::Command,
    sync::mpsc,
    task::JoinHandle,
    time::{timeout, Instant},
};

struct Job {
    task: JoinHandle<()>,
    starting: Arc<AtomicBool>,
}
impl Drop for Job {
    fn drop(&mut self) {
        self.task.abort()
    }
}
#[derive(Default)]
pub(crate) struct Rtc {
    jobs: HashMap<String, Job>,
    deadline: Option<Instant>,
    expiry: u64,
    ice: V,
}
fn valid_sdp(sdp: &str) -> bool {
    let mut m = sdp.lines().filter(|line| line.starts_with("m="));
    sdp.len() <= 65536
        && !sdp.contains('\0')
        && sdp.replace("\r\n", "\n").find('\r').is_none()
        && m.next().is_some_and(|x| x.starts_with("m=application "))
        && m.next().is_none()
}
fn readonly(request: &V) -> bool {
    matches!(
        field(request, "type"),
        "codex_thread_request" | "codex_resource_request"
    )
}
fn validate_ice(item: &V) -> Option<V> {
    let urls = item["urls"].as_array()?;
    let user = field(item, "username");
    let key = field(item, "credential");
    if !(1..=4).contains(&urls.len())
        || !(1..=256).contains(&user.len())
        || !(1..=256).contains(&key.len())
        || !urls.iter().all(|v| {
            v.as_str().is_some_and(|s| {
                s.len() <= 512
                    && ["stun:", "turn:", "turns:"]
                        .iter()
                        .any(|p| s.starts_with(p))
            })
        })
    {
        return None;
    }
    Some(json!({"urls":urls,"username":user,"credential":key}))
}
impl Rtc {
    pub fn enabled(&self) -> bool {
        std::env::var("STARLY_EXPERIMENTAL_WEBRTC").as_deref() == Ok("1")
    }
    pub fn credentials(&mut self, msg: &V) {
        self.deadline = None;
        self.ice = V::Null;
        self.expiry = 0;
        let ttl = msg["expiresAt"].as_u64().unwrap_or(0).saturating_sub(now());
        if !(31..=3600).contains(&ttl) || msg["type"] != "gateway_turn_credentials" {
            return;
        }
        let Some(items) = msg["iceServers"]
            .as_array()
            .filter(|x| (1..=4).contains(&x.len()))
        else {
            return;
        };
        let Some(ice) = items.iter().map(validate_ice).collect::<Option<Vec<_>>>() else {
            return;
        };
        self.ice = V::Array(ice);
        self.expiry = msg["expiresAt"].as_u64().unwrap_or(0);
        self.deadline = Some(Instant::now() + Duration::from_secs(ttl.saturating_sub(90).max(1)));
    }
    pub fn refresh(&self) -> Instant {
        self.deadline
            .unwrap_or_else(|| Instant::now() + Duration::from_secs(86400))
    }
    pub fn refresh_due(&mut self) -> bool {
        if self.deadline.is_some_and(|d| d <= Instant::now()) {
            self.deadline = None;
            true
        } else {
            false
        }
    }
    pub fn drop_device(&mut self, id: &str) {
        self.jobs.remove(id);
    }
    pub async fn shutdown(&mut self) {
        for job in self.jobs.values() {
            job.task.abort();
        }
        for (_, mut job) in self.jobs.drain() {
            let _ = (&mut job.task).await;
        }
        self.credentials(&V::Null);
    }
    pub async fn offer(&mut self, hub: Arc<Hub>, peer: Peer, packet: V) {
        if hub.loopback
            || !self.enabled()
            || peer.route != Route::Gateway
            || !peer.verified
            || !hub.current(&peer)
        {
            return;
        }
        let sid = field(&packet, "sessionId").to_owned();
        if !lan::session_id(&sid) {
            return;
        }
        let device = peer.device_id.clone();
        self.jobs.retain(|_, j| !j.task.is_finished());
        if self
            .jobs
            .get(&device)
            .is_some_and(|j| j.starting.load(Ordering::Acquire))
            || (self.jobs.len() >= 4 && !self.jobs.contains_key(&device))
        {
            return;
        }
        let sdp = field(&packet["offer"], "sdp");
        if packet["offer"]["type"] != "offer" || !valid_sdp(sdp) {
            return;
        }
        if let Some(mut job) = self.jobs.remove(&device) {
            job.task.abort();
            let _ = (&mut job.task).await;
        }
        let ice = if self.expiry > now() + 30 {
            self.ice.clone()
        } else {
            json!([])
        };
        let handshake = json!({"session":sid,"verified":true,"sdp":sdp,"ice":ice}).to_string();
        let starting = Arc::new(AtomicBool::new(true));
        let init = starting.clone();
        let task = tokio::spawn(async move {
            if channel(hub.clone(), &peer, &sid, handshake, &init)
                .await
                .is_err()
                && hub.current(&peer)
            {
                let _ = hub
                    .send(
                        &peer,
                        json!({"type":"codex_webrtc_unavailable","sessionId":sid}),
                    )
                    .await;
            }
        });
        self.jobs.insert(device, Job { task, starting });
    }
}
struct Lease(Arc<Hub>, Peer);
impl Drop for Lease {
    fn drop(&mut self) {
        self.0.retire(&self.1)
    }
}
async fn write_frame(w: &mut (impl AsyncWrite + Unpin), data: &[u8]) -> Res<()> {
    w.write_u32_le(data.len() as u32)
        .await
        .map_err(|_| "管道关闭")?;
    w.write_all(data).await.map_err(|_| "管道关闭")?;
    w.flush().await.map_err(|_| "管道关闭".into())
}
async fn read_frame(r: &mut (impl AsyncRead + Unpin)) -> Res<(u8, Vec<u8>)> {
    let tag = r.read_u8().await.map_err(|_| "管道关闭")?;
    let len = r.read_u32_le().await.map_err(|_| "管道关闭")? as usize;
    if !matches!(
        (tag, len),
        (b'A', 1..=131072) | (b'D', 0) | (b'R', 1..=16384)
    ) {
        return Err("非法 RTC 帧".into());
    }
    let mut data = vec![0; len];
    r.read_exact(&mut data).await.map_err(|_| "管道关闭")?;
    Ok((tag, data))
}
async fn channel(
    hub: Arc<Hub>,
    parent: &Peer,
    sid: &str,
    handshake: String,
    starting: &AtomicBool,
) -> Res<()> {
    if handshake.len() > 128 * 1024 || !hub.current(parent) {
        return Err("信令失效".into());
    }
    let exe = std::env::current_exe().map_err(|_| "无法确定程序目录")?;
    let dir = exe.parent().ok_or("无法确定程序目录")?;
    let path = dir.join("starly_channel.exe");
    let _bound = profile::regular(&path)?;
    let mut cmd = Command::new(&path);
    cmd.arg("--channel-v1")
        .current_dir(dir)
        .env_clear()
        .creation_flags(0x08000000)
        .kill_on_drop(true)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    for k in ["WINDIR", "SYSTEMROOT", "TEMP", "TMP", "LOCALAPPDATA"] {
        if let Some(v) = std::env::var_os(k) {
            cmd.env(k, v);
        }
    }
    let mut child = cmd.spawn().map_err(|_| "无法启动 RTC 模块")?;
    let mut w = child.stdin.take().ok_or("无法访问管道")?;
    let mut r = child.stdout.take().ok_or("无法访问管道")?;
    let (tag, bytes) = timeout(Duration::from_secs(15), async {
        write_frame(&mut w, handshake.as_bytes()).await?;
        read_frame(&mut r).await
    })
    .await
    .map_err(|_| "协商超时")??;
    if tag != b'A' || !hub.current(parent) {
        return Err("协商失败".into());
    }
    let sdp = String::from_utf8(bytes).map_err(|_| "无效的协商数据")?;
    let (tx, mut rx) = mpsc::channel::<Outgoing>(4);
    let (peer, mut closed) = hub
        .register(parent.device_id.clone(), Route::Rtc, Some(tx), None)
        .await?;
    let _guard = Lease(hub.clone(), peer.clone());
    hub.send(
        parent,
        json!({"type":"codex_webrtc_answer","sessionId":sid,"answer":{"type":"answer","sdp":sdp}}),
    )
    .await?;
    starting.store(false, Ordering::Release);
    let (done, mut ack) = mpsc::channel::<()>(1);
    let pending = AtomicBool::new(false);
    let reader = async {
        loop {
            let (tag, body) = read_frame(&mut r).await?;
            match tag {
                b'D' if pending.swap(false, Ordering::AcqRel) => {
                    done.try_send(()).map_err(|_| "意外的回执")?
                }
                b'R' => {
                    let packet: V = profile::strict(&body)?;
                    if !readonly(&packet) || !hub.current(parent) {
                        return Err::<(), String>("非只读请求".into());
                    }
                    hub.dispatch(peer.clone(), packet).await?;
                }
                _ => return Err("非法 RTC 事件".into()),
            }
        }
    };
    let writer = async {
        while let Some(item) = rx.recv().await {
            if !hub.current(&peer) || !hub.current(parent) {
                break;
            }
            pending.store(true, Ordering::Release);
            timeout(Duration::from_secs(30), async {
                write_frame(&mut w, item.wire.as_bytes()).await?;
                ack.recv()
                    .await
                    .ok_or_else(|| String::from("回执通道已关闭"))
            })
            .await
            .map_err(|_| "传输超时")??;
        }
        Ok::<_, String>(())
    };
    tokio::select! {_=closed.changed()=>(),_=reader=>(),_=writer=>(),_=hub.stopping()=>(),_=child.wait()=>()}
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn signaling_policy() {
        assert!(valid_sdp(
            "v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
        ));
        assert!(!valid_sdp("m=application 9\r\nm=audio 1"));
        assert!(!valid_sdp("m=application 9\rm=audio 1"));
        for t in [
            "codex_send",
            "codex_user_input",
            "codex_snapshot_request",
            "codex_queue_snapshot_request",
            "input",
        ] {
            assert!(!readonly(&json!({"type":t})));
        }
        assert!(readonly(&json!({"type":"codex_resource_request"})));
        let mut x = Rtc::default();
        let mut packet = json!({"type":"gateway_turn_credentials","iceServers":[{"urls":["turn:example.invalid:3478"],"username":"u","credential":"c"}],"expiresAt":now()+300});
        x.credentials(&packet);
        assert!(x.deadline.is_some());
        packet["iceServers"][0]["urls"][0] = json!("http://example.invalid");
        x.credentials(&packet);
        assert!(x.ice.is_null());
    }
    #[tokio::test]
    async fn private_pipe_rejects_oversize_and_forged_done() {
        for frame in [
            &b"R\x01\x40\x00\x00"[..],
            &b"D\x01\x00\x00\x00X"[..],
            &b"X\0\0\0\0"[..],
        ] {
            assert!(read_frame(&mut &frame[..]).await.is_err());
        }
        assert_eq!(read_frame(&mut &b"D\0\0\0\0"[..]).await.unwrap().0, b'D');
    }
}
