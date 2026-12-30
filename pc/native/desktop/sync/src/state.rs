//! Volatile state and delivery fences. Nothing here is ever written to disk.
use crate::{
    activity, catalog, copy_fields, files::Version, json, list, s, stream::Stream, valid_id, V,
};
use std::{
    collections::{HashMap, VecDeque},
    time::Instant,
};
const EXPOSE: &[&str] = &[
    "id",
    "title",
    "preview",
    "cwd",
    "status",
    "archived",
    "updatedAt",
    "revision",
    "syncSession",
    "statusSource",
    "statusObservedAt",
    "statusEvent",
    "activeTurnId",
    "completedTurnId",
];
pub fn summary(data: &V) -> V {
    let mut out = json!({});
    copy_fields(data, &mut out, EXPOSE);
    out
}
pub(crate) fn session() -> String {
    let mut id = [0u8; 16];
    getrandom::getrandom(&mut id).expect("Windows random number provider unavailable");
    activity::digest(&id)[..32].to_owned()
}
pub struct Peer {
    pub push: bool,
    pub private: bool,
    pub watch: Option<String>,
    pub epoch: String,
    pub sequence: u64,
    pub reads: HashMap<String, (u64, String)>,
    pub explicit: bool,
    pub frames: bool,
    pub deltas: bool,
    pub desktop: bool,
    pub text: HashMap<String, (String, String)>,
}
impl Default for Peer {
    fn default() -> Self {
        Self {
            push: true,
            private: false,
            watch: None,
            epoch: session(),
            sequence: 0,
            reads: HashMap::new(),
            explicit: false,
            frames: false,
            deltas: false,
            desktop: false,
            text: HashMap::new(),
        }
    }
}
impl Peer {
    pub fn current_read(&self, id: &str) -> Option<u64> {
        self.reads.get(id).map(|(serial, _)| *serial)
    }
    pub fn begin_read(&mut self, id: &str, thread: &str, serial: u64) {
        if self.push && !self.explicit && valid_id(thread) && self.watch.as_deref() != Some(thread)
        {
            // Older peers do not send a watch packet. Treat their most
            // recent read as the current target, never the first one forever.
            self.watch = Some(thread.to_owned());
            self.text.clear();
            self.reads.retain(|_, (_, wanted)| wanted == thread);
        }
        self.reads
            .insert(id.to_owned(), (serial, thread.chars().take(160).collect()));
    }
    pub fn subscribe(&mut self, p: &V) {
        let id = s(p, "threadId");
        self.explicit = true;
        self.reads
            .retain(|_, (_, wanted)| valid_id(id) && wanted == id);
        self.watch = Some(if valid_id(id) {
            id.into()
        } else {
            String::new()
        });
        self.frames = p["acceptInlineFrames"] == true;
        self.deltas = p["acceptTextDeltas"] == true;
        self.desktop = p["desktopStreaming"] == true;
        self.text.clear();
    }
    fn compress(&mut self, body: &mut V) {
        if !self.deltas {
            return;
        }
        let Some(rows) = body["messages"].as_array_mut() else {
            return;
        };
        for row in rows {
            if row["role"] != "assistant" || s(row, "id").is_empty() {
                continue;
            }
            let text = s(row, "text");
            let id = s(row, "id");
            let count = text.chars().count();
            if count > 65536 {
                self.text.remove(id);
                continue;
            }
            if self.text.len() >= 64 && !self.text.contains_key(id) {
                self.text.clear()
            }
            let previous = self
                .text
                .insert(id.into(), (text.into(), s(row, "renderKey").into()));
            if let Some((prior, key)) = previous.filter(|(t, _)| {
                t.chars().count() >= 256 && text.len() > t.len() && text.starts_with(t)
            }) {
                let last = prior.char_indices().rev().nth(23).map_or(0, |v| v.0);
                row["textAppend"] = text[prior.len()..].into();
                row["text"] = "".into();
                row["textBaseLength"] = prior.encode_utf16().count().into();
                row["textBaseTail"] = prior[last..].into();
                if !key.is_empty() {
                    row["textBaseRenderKey"] = key.into()
                }
            }
        }
    }
    fn stamp(&mut self, mut p: V) -> V {
        self.sequence += 1;
        p["syncStreamId"] = self.epoch.clone().into();
        p["syncStreamSeq"] = self.sequence.into();
        p
    }
}

pub struct Track {
    pub meta: V,
    pub version: Option<Version>,
    pub revision: u64,
    pub stream: Stream,
    pub live: Option<V>,
    pub signatures: HashMap<String, String>,
    pub touched: Instant,
    pub missing: bool,
    pub sequence: u64,
    pub initialized: bool,
}
impl Default for Track {
    fn default() -> Self {
        Self {
            meta: json!({}),
            version: None,
            revision: 0,
            stream: Stream::default(),
            live: None,
            signatures: HashMap::new(),
            touched: Instant::now(),
            missing: false,
            sequence: 0,
            initialized: false,
        }
    }
}
impl Track {
    pub fn baseline(&mut self, row: &V, version: Option<Version>) {
        self.meta = summary(row);
        self.seed_active(row);
        self.signatures = signatures(row);
        if version.is_some() {
            self.version = version;
        }
        self.touched = Instant::now();
        self.initialized = true;
    }

    // A subscriber can arrive halfway through an assistant item. Seed the
    // stream from its current public text, so the first asynchronous token
    // extends that prefix rather than replacing the entire message. Do not
    // re-register already projected attachments as filesystem resources.
    fn seed_active(&mut self, page: &V) {
        let turn = s(page, "activeTurnId");
        if turn.is_empty()
            || page["status"] != "active"
            || self
                .live
                .as_ref()
                .is_some_and(|v| s(v, "activeTurnId") == turn)
        {
            return;
        }
        let mut messages = list(page, "messages")
            .iter()
            .rev()
            .filter(|v| {
                s(v, "turnId") == turn
                    && v["role"] == "assistant"
                    && !s(v, "id").is_empty()
                    && list(v, "images").is_empty()
                    && list(v, "resources").is_empty()
                    && !matches!(s(v, "turnState"), "completed" | "interrupted" | "failed")
            })
            .take(12)
            .cloned()
            .collect::<Vec<_>>();
        messages.reverse();
        let seed = json!({"id":page["id"],"status":"active","activeTurnId":turn,"messages":messages,"activities":[]});
        if let Ok(mut stream) = Stream::from_view(seed) {
            if stream.flush(&[], false).is_ok() {
                self.stream = stream;
                self.live = None;
            }
        }
    }
}
fn signatures(row: &V) -> HashMap<String, String> {
    list(row, "messages")
        .iter()
        .map(|m| (s(m, "id").into(), s(m, "renderKey").into()))
        .collect()
}
struct Record {
    id: String,
    base: u64,
    seq: u64,
    raw: Vec<u8>,
}
#[derive(Default)]
struct Replay {
    items: VecDeque<Record>,
    bytes: usize,
}
impl Replay {
    fn remove(&mut self, i: usize) {
        if let Some(old) = self.items.remove(i) {
            self.bytes -= old.raw.len()
        }
    }
    fn append(&mut self, id: &str, base: u64, seq: u64, value: &V) {
        let raw = serde_json::to_vec(value).unwrap_or_default();
        if raw.is_empty() || raw.len() > 512 * 1024 {
            return;
        }
        self.bytes += raw.len();
        self.items.push_back(Record {
            id: id.into(),
            base,
            seq,
            raw,
        });
        let mut count = 0;
        let mut bytes = 0;
        for i in (0..self.items.len()).rev() {
            if self.items[i].id == id {
                count += 1;
                bytes += self.items[i].raw.len();
                if count > 64 || bytes > 512 * 1024 {
                    self.remove(i)
                }
            }
        }
        while self.bytes > 8 * 1024 * 1024 || self.items.len() > 4096 {
            self.remove(0)
        }
    }
    fn after(&self, id: &str, at: u64, latest: u64) -> Option<Vec<V>> {
        if at == 0 || at > latest {
            return None;
        }
        let mut next = at;
        let mut items = Vec::new();
        for e in self.items.iter().filter(|e| e.id == id && e.seq > at) {
            if e.base != next {
                return None;
            }
            items.push(serde_json::from_slice(&e.raw).ok()?);
            next = e.seq;
        }
        (next == latest).then_some(items)
    }
}
#[derive(Default)]
pub struct State {
    pub peers: HashMap<String, Peer>,
    pub tracks: HashMap<String, Track>,
    pub summaries: HashMap<String, V>,
    pub cache: catalog::Cache,
    pub list_seq: u64,
    pub catalog_seq: u64,
    pub retry: Option<Instant>,
    pub token: u64,
    pub revision: u64,
    pub high: u64,
    replay: Replay,
}
impl State {
    pub fn replay_bytes(&self) -> usize {
        self.replay.bytes
    }
    pub fn track(&mut self, id: &str) -> &mut Track {
        if self.tracks.len() >= 64 && !self.tracks.contains_key(id) {
            let evict = self
                .tracks
                .iter()
                .filter(|(key, _)| !self.peers.values().any(|p| p.watch.as_ref() == Some(key)))
                .min_by_key(|(_, t)| t.touched)
                .map(|(k, _)| k.to_owned());
            if let Some(key) = evict {
                self.tracks.remove(&key);
            }
        }
        self.tracks.entry(id.to_owned()).or_default()
    }
    pub fn cursor(&mut self, id: &str) -> u64 {
        let current = self.track(id).sequence;
        if current != 0 {
            return current;
        }
        self.high += 1;
        let next = self.high;
        self.track(id).sequence = next;
        next
    }
    pub fn invalidate(&mut self, id: &str) {
        if let Some(t) = self.tracks.get_mut(id) {
            t.sequence = 0;
            t.live = None;
            t.stream = Stream::default();
            t.signatures.clear();
        }
    }
    pub fn replay(&self, id: &str, at: u64) -> Option<Vec<V>> {
        self.replay.after(id, at, self.tracks.get(id)?.sequence)
    }
}

pub type Delivery = (String, String, V, bool);
fn transition(previous: &V, next: &V, known_live: bool) -> Option<&'static str> {
    let before = s(previous, "status");
    let after = s(next, "status");
    if after == "active"
        && (before != "active" || s(previous, "activeTurnId") != s(next, "activeTurnId"))
    {
        return Some("turn/started");
    }
    let turn = s(next, "completedTurnId");
    if before != "active"
        && (turn.is_empty()
            || s(previous, "completedTurnId") == turn
            || (!known_live && s(previous, "completedTurnId").is_empty()))
    {
        return None;
    }
    match after {
        "interrupted" => Some("turn/interrupted"),
        "systemError" => Some("turn/failed"),
        "idle" => Some("turn/completed"),
        _ => None,
    }
}
impl State {
    pub fn tick(&mut self) -> u64 {
        self.revision += 1;
        self.revision
    }
    pub fn baseline(
        &mut self,
        key: &str,
        data: &mut V,
        version: Option<Version>,
        session: &str,
        reset: bool,
    ) {
        if reset
            || self
                .tracks
                .get(key)
                .is_some_and(|old| old.initialized && old.version != version)
        {
            self.invalidate(key)
        }
        let sequence = self.cursor(key);
        let revision = self.tick();
        data["syncSession"] = session.into();
        data["contentSequence"] = sequence.into();
        data["revision"] = revision.into();
        let track = self.track(key);
        track.revision = revision;
        track.baseline(data, version);
        self.summaries.insert(key.into(), summary(data));
    }
    // Only the serial push worker calls this path. A page belongs to one
    // requester; its result cannot consume another subscriber's stream seq.
    pub fn publish(
        &mut self,
        mut data: V,
        version: Option<Version>,
        session: &str,
        is_full: bool,
        reset: bool,
        known_live: bool,
    ) -> Vec<Delivery> {
        let key = s(&data, "id").to_string();
        if !valid_id(&key) {
            return Vec::new();
        }
        let previous = self.summaries.get(&key).cloned().unwrap_or(V::Null);
        if reset {
            self.invalidate(&key)
        }
        let track = self.track(&key);
        if is_full {
            track.seed_active(&data)
        }
        let whole = if is_full {
            Some(signatures(&data))
        } else {
            None
        };
        if let Some(rows) = data["messages"].as_array_mut() {
            rows.retain(|m| {
                reset
                    || track
                        .signatures
                        .get(s(m, "id"))
                        .is_none_or(|v| v != s(m, "renderKey"))
            });
            for row in rows {
                track
                    .signatures
                    .insert(s(row, "id").into(), s(row, "renderKey").into());
            }
        }
        if let Some(all) = whole {
            track.signatures = all
        }
        if track.signatures.len() > 512 {
            track.signatures.clear()
        }
        if version.is_some() {
            track.version = version;
            track.missing = false;
        }
        track.touched = Instant::now();
        let changed = reset
            || !list(&data, "messages").is_empty()
            || [
                "status",
                "activeTurnId",
                "completedTurnId",
                "updatedAt",
                "title",
                "preview",
                "archived",
            ]
            .iter()
            .any(|k| data.get(k).is_some_and(|value| previous[*k] != *value));
        if !changed {
            return Vec::new();
        }
        for &k in EXPOSE {
            if data.get(k).is_none() && previous.get(k).is_some() {
                data[k] = previous[k].clone()
            }
        }
        if data["status"] == "active" {
            data["completedTurnId"] = "".into()
        } else {
            data["activeTurnId"] = "".into()
        }
        let revision = self.tick();
        data["revision"] = revision.into();
        data["syncSession"] = session.into();
        data["updateMode"] = if reset { "latest" } else { "delta" }.into();
        let mut meta = summary(&data);
        let event = transition(&previous, &meta, known_live);
        self.summaries.insert(key.clone(), meta.clone());
        let has_content = data["messages"].is_array();
        if has_content {
            let at = self.cursor(&key);
            if reset {
                data["contentSequence"] = at.into()
            } else {
                self.high += 1;
                let next = self.high;
                self.track(&key).sequence = next;
                data["contentBase"] = at.into();
                data["contentSequence"] = next.into();
                self.replay.append(&key, at, next, &data);
            }
        }
        let track = self.track(&key);
        track.meta = meta.clone();
        track.revision = revision;
        track.initialized |= has_content;
        meta["updateMode"] = "summary".into();
        let mut outgoing = Vec::new();
        for (id, peer) in self.peers.iter_mut().filter(|(_, p)| p.push) {
            let watching = peer.watch.as_deref() == Some(&key) && has_content;
            let packet = if watching {
                let mut body = data.clone();
                if reset {
                    peer.text.clear()
                } else {
                    peer.compress(&mut body)
                }
                json!({"type":"codex_thread","thread":body})
            } else {
                json!({"type":"codex_task_delta","thread":meta})
            };
            outgoing.push((
                id.clone(),
                peer.epoch.clone(),
                peer.stamp(packet),
                peer.frames && watching,
            ));
            if let Some(action) = event {
                let turn = if action == "turn/started" {
                    s(&meta, "activeTurnId")
                } else if !s(&meta, "completedTurnId").is_empty() {
                    s(&meta, "completedTurnId")
                } else {
                    s(&previous, "activeTurnId")
                };
                let packet = json!({"type":"codex_event","event":action,"params":{"threadId":key,"updatedAt":meta["updatedAt"],"turnId":turn,"revision":revision,"syncSession":session,"liveTurn":true}});
                outgoing.push((id.clone(), peer.epoch.clone(), peer.stamp(packet), false));
            }
        }
        outgoing
    }
}
