//! FIFO of already-sealed frames. Every retry sends exactly the original wire
//! image and relay clientMessageId. Gateway ACKs are transport acknowledgements,
//! never queue receipts.
use crate::{
    crypto::{self, Session},
    field,
    hub::Hub,
    json, rid, Duration, Peer, Res, FRAME, V,
};
use std::{
    collections::{BTreeMap, VecDeque},
    sync::{Mutex, MutexGuard},
};
use tokio::sync::Notify;
use tokio::time::{sleep, timeout, Instant};
use tokio_tungstenite::tungstenite::Utf8Bytes;

const LIMIT: usize = 32 * 1024 * 1024;
struct Frame {
    wire: Utf8Bytes,
    target: String,
    id: String,
    bulk: bool,
    sent: Option<Instant>,
}
#[derive(Default)]
struct State {
    frames: VecDeque<Frame>,
    total: usize,
    next: u64,
    keys: BTreeMap<String, Session>,
    window: usize,
    resume: Option<Instant>,
    paused: Option<String>,
}

#[derive(Default)]
pub(crate) struct Outbox {
    state: Mutex<State>,
    pub wake: Notify,
}
impl Outbox {
    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }
    pub fn reset(&self) {
        *self.state() = State::default();
    }
    pub fn reconnect(&self, window: u64) {
        let mut s = self.state();
        s.window = window.clamp(1, 5) as usize;
        for f in &mut s.frames {
            f.sent = None;
        }
        self.wake.notify_one();
    }
    pub fn pause(&self, id: &str) {
        self.state().paused = Some(id.to_owned());
    }
    pub fn resume(&self) {
        self.state().paused = None;
        self.wake.notify_one();
    }
    pub fn forget(&self, device: &str) {
        let mut s = self.state();
        s.frames.retain(|v| v.target != device);
        s.total = s.frames.iter().map(|f| f.wire.len()).sum();
        s.keys.remove(device);
        self.wake.notify_one();
    }
    fn push(&self, hub: &Hub, peer: &Peer, packet: &V) -> Res<bool> {
        let mut s = self.state();
        if !hub.current(peer) || s.paused.as_deref() == Some(&peer.device_id) {
            return Err("设备已离线或撤销中".into());
        }
        let bulk = field(packet, "type") == "codex_resource_chunk";
        if bulk && s.frames.len() >= 4 {
            return Ok(false);
        }
        if s.frames.len() >= 256 {
            return Err("公网队列已满，请稍后再试".into());
        }
        let d = hub.profile.data();
        let id = &peer.device_id;
        let pin = d.verified.get(id).ok_or("未确认的公网设备")?;
        if !s.keys.get(id).is_some_and(|c| &c.pin == pin) {
            let key = Session::new(
                &d.device,
                &crypto::private(d.private.as_str())?,
                id,
                pin,
                &d.pair,
            )?;
            if s.keys.len() >= 64 {
                s.keys.clear();
            }
            s.keys.insert(id.clone(), key);
        }
        if s.next == 0 {
            s.next = d.reserved;
        }
        let counter = s.next.checked_add(1).ok_or("公网发送序号已到上限")?;
        if counter > d.reserved {
            let upto = counter.checked_add(63).ok_or("公网发送序号已到上限")?;
            // Reserve before sealing. Unused slots may be skipped after a crash
            // but counters can never go backwards or be reassigned.
            hub.profile.update(|cfg| {
                if cfg.reserved != d.reserved
                    || cfg.device != d.device
                    || cfg.pair != d.pair
                    || !cfg.verified(id)
                {
                    return Err("设备信息发生变化，未发送".into());
                }
                cfg.reserved = upto;
                Ok(())
            })?;
        }
        s.next = counter;
        let wire_id = format!("bridge-{}", rid()?);
        let payload = s.keys[id].seal(packet, counter)?;
        let wire=json!({"type":"gateway_send","clientMessageId":wire_id,"targetDeviceId":id,"payload":payload}).to_string();
        if wire.len() > FRAME || s.total + wire.len() > LIMIT {
            return Err("公网响应过大或队列已满".into());
        }
        s.total += wire.len();
        s.frames.push_back(Frame {
            wire: wire.into(),
            id: wire_id,
            target: id.clone(),
            bulk,
            sent: None,
        });
        self.wake.notify_one();
        Ok(true)
    }
    pub async fn admit(&self, hub: &Hub, peer: &Peer, packet: V) -> Res<()> {
        timeout(Duration::from_secs(20),async{
            loop{
                if self.push(hub,peer,&packet)?{return Ok(());}
                tokio::select!{_=hub.stopping()=>return Err("公网服务关闭".into()),_=sleep(Duration::from_millis(15))=>()}
            }
        }).await.map_err(|_|"公网传输等待超时")?
    }
    pub fn take(&self) -> Option<Utf8Bytes> {
        let mut s = self.state();
        let now = Instant::now();
        if s.resume.is_some_and(|x| x > now) {
            return None;
        }
        let paused = s.paused.clone();
        // Retry only the oldest unconfirmed envelope before growing the window.
        if let Some(head) = s.frames.front_mut() {
            if paused.as_ref() == Some(&head.target) {
                return None;
            }
            if head
                .sent
                .is_some_and(|t| now.duration_since(t) >= Duration::from_secs(3))
            {
                head.sent = Some(now);
                return Some(head.wire.clone());
            }
        }
        let window = s.window;
        for (i, f) in s.frames.iter_mut().enumerate() {
            if i >= window || paused.as_ref() == Some(&f.target) {
                return None;
            }
            if f.sent.is_none() {
                f.sent = Some(now);
                return Some(f.wire.clone());
            }
            if !f.bulk {
                return None;
            }
        }
        None
    }
    pub fn deadline(&self) -> Instant {
        let s = self.state();
        let now = Instant::now();
        if let Some(t) = s.resume {
            if t > now {
                return t;
            }
        }
        if let Some(head) = s.frames.front() {
            if s.paused.as_deref() != Some(head.target.as_str()) {
                if let Some(t) = head.sent {
                    return t + Duration::from_secs(3);
                }
            }
        }
        now + Duration::from_secs(120)
    }
    pub fn accepted(&self, id: &str) {
        let mut s = self.state();
        if let Some(i) = s.frames.iter().position(|f| f.id == id && f.sent.is_some()) {
            if let Some(frame) = s.frames.remove(i) {
                s.total -= frame.wire.len();
            }
            self.wake.notify_one();
        }
    }
    pub fn limited(&self, id: &str, ms: u64) {
        let mut s = self.state();
        if id.is_empty() || s.frames.iter().any(|f| f.sent.is_some() && f.id == id) {
            s.resume = Some(Instant::now() + Duration::from_millis(ms.clamp(100, 60_000)));
            // A rejecting gateway closes the ordered window; the same wire
            // will be replayed from the beginning of the remaining FIFO.
            for frame in &mut s.frames {
                frame.sent = None;
            }
        }
    }
    pub fn inflight_target(&self, id: &str) -> Option<String> {
        self.state()
            .frames
            .iter()
            .find(|f| f.sent.is_some() && (id.is_empty() || f.id == id))
            .map(|f| f.target.clone())
    }
}
