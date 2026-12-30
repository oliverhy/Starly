use crate::{
    field, handles, id_valid, json, lock, rpc, stream, submission, view, wire::Wire, Arc, Error,
    Mutex, Output, Result, AUTH, UNSUPPORTED, V,
};
use std::{
    collections::{HashMap, HashSet},
    sync::Weak,
    time::Duration,
};
use tokio::{sync::Mutex as Gate, task::JoinHandle, time::timeout};

struct Watch {
    sid: String,
    id: String,
    serial: u64,
    job: JoinHandle<()>,
}
impl Drop for Watch {
    fn drop(&mut self) {
        self.job.abort()
    }
}
#[derive(Default)]
struct State {
    generation: u64,
    serial: u64,
    known: HashSet<String>,
    wire: Option<Arc<Wire>>,
    watches: HashMap<String, Watch>,
    stopping: bool,
    active: usize,
    switching: bool,
}
impl State {
    fn clear(&mut self) {
        self.generation = self.generation.wrapping_add(1);
        self.known.clear();
        self.watches.clear();
        if let Some(wire) = self.wire.take() {
            wire.close()
        }
    }
}
impl Drop for State {
    fn drop(&mut self) {
        self.clear()
    }
}
struct Inner {
    state: Mutex<State>,
    gate: Gate<()>,
    receipts: submission::Ledger,
    output: Output,
}
#[derive(Clone)]
pub struct Service(Arc<Inner>);
struct Lease(Arc<Inner>, bool);
impl Drop for Lease {
    fn drop(&mut self) {
        let mut state = lock(&self.0.state);
        state.active -= 1;
        if self.1 {
            state.switching = false
        }
    }
}

pub struct Sink {
    inner: Weak<Inner>,
    pub sid: String,
    pub id: String,
    peer: String,
    serial: u64,
}
impl Sink {
    pub async fn push(&self, mut msg: V) -> Result<()> {
        let ctx = self.inner.upgrade().ok_or("watch-ended")?;
        let output = ctx.output.clone();
        drop(ctx);
        let slot = timeout(Duration::from_secs(10), output.reserve())
            .await
            .map_err(|_| "slow-client")?
            .map_err(|_| "watch-ended")?;
        let ctx = self.inner.upgrade().ok_or("watch-ended")?;
        let state = lock(&ctx.state);
        if !state
            .watches
            .get(&self.peer)
            .is_some_and(|w| w.serial == self.serial)
        {
            return Err("watch-ended".into());
        }
        msg["sessionId"] = self.sid.clone().into();
        msg["watchId"] = self.id.clone().into();
        slot.send((self.peer.clone(), msg));
        Ok(())
    }
    pub fn finish(&self) {
        let Some(ctx) = self.inner.upgrade() else {
            return;
        };
        let mut state = lock(&ctx.state);
        if state
            .watches
            .get(&self.peer)
            .is_some_and(|w| w.serial == self.serial)
        {
            state.watches.remove(&self.peer);
        }
    }
}

impl Service {
    pub fn new(output: Output) -> Self {
        Self(Arc::new(Inner {
            state: Mutex::default(),
            gate: Gate::new(()),
            receipts: submission::Ledger::default(),
            output,
        }))
    }
    pub fn try_quiesce(&self) -> bool {
        let mut state = lock(&self.0.state);
        if state.active != 0 {
            return false;
        }
        state.stopping = true;
        true
    }
    pub fn resume(&self) {
        lock(&self.0.state).stopping = false;
    }
    pub async fn authorize(&self, launch_link: &str) -> std::result::Result<(), String> {
        let (port, token) = rpc::parse(launch_link).map_err(|e| e.code)?;
        let _gate = self.0.gate.lock().await;
        let _lease = {
            let mut state = lock(&self.0.state);
            if state.active != 0 || state.stopping {
                return Err("busy".into());
            }
            state.switching = true;
            state.active += 1;
            state.clear();
            Lease(self.0.clone(), true)
        };
        let client = Wire::open(port, &token).await.map_err(|e| e.code)?;
        lock(&self.0.state).wire = Some(client);
        Ok(())
    }
    pub fn ready(&self) -> bool {
        let state = lock(&self.0.state);
        !state.switching && !state.stopping && state.wire.as_ref().is_some_and(|wire| wire.ready())
    }
    pub fn disconnect(&self, peer: &str) {
        lock(&self.0.state).watches.remove(peer);
    }
    pub async fn close(&self) {
        let _gate = self.0.gate.lock().await;
        lock(&self.0.state).clear();
    }
    pub async fn handle(&self, peer: &str, p: V) -> bool {
        let op = field(&p, "type");
        let sid = field(&p, "sessionId");
        let rid = field(&p, "id");
        if !handles(op) {
            return false;
        }
        if !id_valid(rid, 120) || peer.is_empty() || peer.len() > 256 {
            return true;
        }
        let generation = lock(&self.0.state).generation;
        let mut out = match self.dispatch(peer, &p, generation).await {
            Ok(Some(v)) => v,
            Ok(None) => return true,
            Err(error) => json!({"type":"dsh_error","code":error.code,"operation":op}),
        };
        out["sessionId"] = view::cut(sid, 180).into();
        out["id"] = rid.into();
        let Ok(Ok(slot)) = timeout(Duration::from_secs(8), self.0.output.reserve()).await else {
            return true;
        };
        let state = lock(&self.0.state);
        if state.generation != generation {
            return true;
        }
        if out["type"] == "dsh_history"
            && !state
                .watches
                .get(peer)
                .is_some_and(|w| w.id == field(&p, "watchId") && w.sid == sid)
        {
            return true;
        }
        slot.send((peer.to_string(), out));
        true
    }
    fn follow(
        &self,
        peer: &str,
        sid: &str,
        id: &str,
        generation: u64,
        wire: Arc<Wire>,
    ) -> Result<()> {
        let mut state = lock(&self.0.state);
        if state.generation != generation || !state.known.contains(sid) {
            return Err("unknown-session".into());
        }
        if !state.watches.contains_key(peer) && state.watches.len() >= 64 {
            return Err("busy".into());
        }
        state.watches.remove(peer);
        state.serial = state.serial.wrapping_add(1);
        let serial = state.serial;
        let sink = Sink {
            inner: Arc::downgrade(&self.0),
            sid: sid.into(),
            id: id.into(),
            peer: peer.into(),
            serial,
        };
        let job = tokio::spawn(stream::run(wire, sink));
        state.watches.insert(
            peer.into(),
            Watch {
                sid: sid.into(),
                id: id.into(),
                serial,
                job,
            },
        );
        Ok(())
    }

    async fn dispatch(&self, peer: &str, p: &V, generation: u64) -> Result<Option<V>> {
        let op = field(p, "type");
        let sid = field(p, "sessionId");
        let id = field(p, "id");
        let wire = {
            let mut state = lock(&self.0.state);
            if state.generation != generation {
                return Ok(None);
            }
            if op == "dsh_unfollow" {
                if state
                    .watches
                    .get(peer)
                    .is_some_and(|w| w.id == field(p, "watchId"))
                {
                    state.watches.remove(peer);
                }
                return Ok(None);
            }
            if state.stopping || state.switching {
                return Err("busy".into());
            }
            state.wire.clone().ok_or(AUTH)?
        };
        if op == "dsh_list" {
            let data = wire.rpc("session/list", json!({"_request":{}})).await?;
            let rows = view::sessions(&data)?;
            let mut state = lock(&self.0.state);
            if state.generation != generation {
                return Ok(None);
            }
            state.known = rows.iter().map(|row| field(row, "id").to_owned()).collect();
            return Ok(Some(json!({"type":"dsh_sessions","sessions":rows})));
        }
        if !id_valid(sid, 180) {
            return Err("unknown-session".into());
        }
        if op == "dsh_follow" {
            self.follow(peer, sid, id, generation, wire)?;
            return Ok(None);
        }
        if op == "dsh_check" {
            if !lock(&self.0.state).known.contains(sid) {
                return Err("unknown-session".into());
            }
            let key = field(p, "requestId");
            if !id_valid(key, 120) {
                return Err("invalid-request".into());
            }
            return self.0.receipts.check(&wire, sid, key).await.map(Some);
        }
        let (watch, _lease) = {
            let mut state = lock(&self.0.state);
            if generation != state.generation {
                return Ok(None);
            }
            let watch = state
                .watches
                .get(peer)
                .filter(|w| w.sid == sid && w.id == field(p, "watchId"))
                .ok_or("watch-required")?
                .serial;
            let lease = if op == "dsh_send" {
                if state.switching || state.stopping {
                    return Err("busy".into());
                }
                state.active += 1;
                Some(Lease(self.0.clone(), false))
            } else {
                None
            };
            (watch, lease)
        };
        match op {
            "dsh_page" => {
                let before = view::seq(&p["before"]).ok_or("invalid-cursor")?;
                let frame = wire
                    .rpc(
                        "session/events",
                        json!({"request":view::history_request(sid,before)}),
                    )
                    .await?;
                let mut page = view::history(&frame);
                if !lock(&self.0.state)
                    .watches
                    .get(peer)
                    .is_some_and(|w| w.serial == watch)
                {
                    return Ok(None);
                }
                page["type"] = "dsh_history".into();
                page["watchId"] = field(p, "watchId").into();
                Ok(Some(page))
            }
            "dsh_send" => self.0.receipts.submit(&wire, sid, id, p).await.map(Some),
            _ => Err(Error::new(UNSUPPORTED)),
        }
    }
}
