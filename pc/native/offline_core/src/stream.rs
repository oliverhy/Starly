//! One reducer per thread. Host owns the 80 ms timer, replay journal and sockets.
//! A flush includes only the changed public rows. End-of-turn snapshots replace
//! rather than append to a partially streamed assistant message.
use crate::{json, list, n, phase, s, Result, V};
use std::collections::{HashMap, HashSet, VecDeque};

const LIMIT: usize = 100;
#[derive(Default)]
pub struct Stream {
    meta: V,
    rows: Vec<V>,
    positions: HashMap<String, usize>,
    dirty: HashSet<String>,
    sent: HashMap<String, V>,
    last_meta: V,
    version: u64,
    finished_turns: VecDeque<String>,
    finished_items: VecDeque<(String, String)>,
}

fn comparable_state(m: &V) -> &str {
    match (s(m, "role"), s(m, "turnState")) {
        ("user", "active" | "inProgress" | "completed") => "",
        (_, state) => state,
    }
}

fn equivalent(a: &V, b: &V) -> bool {
    [
        "id",
        "role",
        "phase",
        "text",
        "activityKind",
        "activityStatus",
        "activityDetail",
        "turnId",
    ]
    .iter()
    .all(|k| s(a, k) == s(b, k))
        && ["images", "resources", "aliases"]
            .iter()
            .all(|k| list(a, k) == list(b, k))
        && comparable_state(a) == comparable_state(b)
        && n(a, "activityDetailVersion") == n(b, "activityDetailVersion")
        && n(a, "imageCount") == n(b, "imageCount")
}

impl Stream {
    pub fn from_view(mut detail: V) -> Result<Self> {
        if !detail.is_object() || s(&detail, "id").is_empty() || !detail["messages"].is_array() {
            return Err("invalid stream seed");
        }
        let V::Array(rows) = detail["messages"].take() else {
            unreachable!()
        };
        detail.as_object_mut().unwrap().remove("messages");
        if rows.len() > LIMIT {
            return Err("unpaged seed");
        }
        let mut stream = Self {
            meta: detail,
            ..Self::default()
        };
        for row in rows {
            let id = s(&row, "id");
            if id.is_empty() || stream.positions.contains_key(id) {
                return Err("ambiguous seed ids");
            }
            stream.insert(row, false);
        }
        Ok(stream)
    }
    fn insert(&mut self, mut row: V, is_activity: bool) {
        let id = s(&row, "id").to_owned();
        self.dirty.insert(id.clone());
        if let Some(&j) = self.positions.get(&id) {
            let old = &self.rows[j];
            if let Some(stamp) = old.get("timestamp") {
                row["timestamp"] = stamp.clone()
            }
            if is_activity {
                if s(&row, "turnState").is_empty() && !s(old, "turnState").is_empty() {
                    row["turnState"] = old["turnState"].clone();
                }
                if s(&row, "activityDetail").is_empty() {
                    row["activityDetail"] = s(old, "activityDetail").into()
                }
            } else {
                if s(&row, "turnState").is_empty() {
                    row["turnState"] = s(old, "turnState").into()
                }
                if s(&row, "role") == "assistant"
                    && phase(&row).is_empty()
                    && !phase(old).is_empty()
                {
                    row["phase"] = old["phase"].clone()
                }
            }
            self.rows[j] = row;
        } else {
            self.positions.insert(id, self.rows.len());
            self.rows.push(row);
            if self.rows.len() > LIMIT {
                let removed = self.rows.remove(0);
                self.positions.remove(s(&removed, "id"));
                self.dirty.remove(s(&removed, "id"));
                for pos in self.positions.values_mut() {
                    *pos -= 1;
                }
                self.meta["hasMoreBefore"] = true.into();
            }
        }
    }

    fn end_turn(&mut self, turn_id: &str, status: &str) {
        if let Some(items) = self.meta.get_mut("activities").and_then(V::as_array_mut) {
            for item in items {
                if s(item, "turnId") == turn_id && matches!(s(item, "status"), "running" | "active")
                {
                    item["status"] = if status == "completed" {
                        "completed"
                    } else {
                        "incomplete"
                    }
                    .into();
                }
            }
        }
        self.meta["status"] = match status {
            "failed" => "systemError",
            "interrupted" => "interrupted",
            _ => "idle",
        }
        .into();
        self.meta["activeTurnId"] = "".into();
        self.meta["completedTurnId"] = turn_id.into();
        if turn_id.is_empty() {
            return;
        }
        self.finished_turns.push_back(turn_id.to_owned());
        if self.finished_turns.len() > 512 {
            self.finished_turns.pop_front();
        }
        for m in &mut self.rows {
            if s(m, "turnId") != turn_id {
                continue;
            }
            self.dirty.insert(s(m, "id").to_owned());
            m["turnState"] = status.into();
            if s(m, "role") == "activity" && s(m, "activityStatus") == "running" {
                let done =
                    matches!(s(m, "activityKind"), "plan" | "reasoning") && status == "completed";
                m["activityStatus"] = if done { "completed" } else { "incomplete" }.into();
                let title = s(m, "text");
                m["text"] = format!(
                    "{}{}",
                    if done {
                        "已完成 · "
                    } else {
                        "未确认完成 · "
                    },
                    title.strip_prefix("进行中 · ").unwrap_or(title)
                )
                .into();
            }
        }
    }

    fn consume(&mut self, event: &V) -> Result<()> {
        let method = s(event, "method");
        let p = &event["params"];
        let thread = s(p, "threadId");
        if thread.is_empty()
            || !(method.starts_with("turn/")
                || method.starts_with("item/")
                || method == "thread/status/changed")
        {
            return Ok(());
        }
        if self.meta.is_null() {
            self.meta = json!({"id":thread,"activities":[],"activeTurnId":"","hasMoreBefore":true});
        }
        if s(&self.meta, "id") != thread {
            return Err("different stream thread");
        }
        let now = n(event, "now");
        let turn = p["turn"]
            .get("id")
            .and_then(V::as_str)
            .unwrap_or(s(p, "turnId"));
        let item = &p["item"];
        let id = if s(item, "id").is_empty() {
            s(p, "itemId")
        } else {
            s(item, "id")
        };
        let current = s(&self.meta, "activeTurnId");
        let other = !current.is_empty() && !turn.is_empty() && current != turn;
        let finished = !turn.is_empty()
            && turn != current
            && self.finished_turns.iter().rev().any(|t| t == turn);
        let closed = finished || (!turn.is_empty() && s(&self.meta, "completedTurnId") == turn);
        let hint = p["status"]
            .as_str()
            .or_else(|| p["status"]["type"].as_str())
            .filter(|v| !v.is_empty())
            .unwrap_or("notLoaded");
        if (method == "turn/completed" && (finished || (!current.is_empty() && current != turn)))
            || (method == "turn/started" && closed)
            || ((closed || other)
                && matches!(
                    method,
                    "turn/plan/updated"
                        | "turn/diff/updated"
                        | "item/started"
                        | "item/agentMessage/delta"
                ))
            || (method == "thread/status/changed"
                && (other
                    || finished
                    || (!current.is_empty() && hint != "active")
                    || (matches!(hint, "idle" | "notLoaded")
                        && matches!(s(&self.meta, "status"), "systemError" | "interrupted"))))
        {
            return Ok(());
        }
        if matches!(method, "item/started" | "item/agentMessage/delta")
            && self
                .finished_items
                .iter()
                .rev()
                .any(|(t, i)| i == id && t == turn)
        {
            return Ok(());
        }
        if method == "item/completed" && other {
            let target = event.get("activity").map(|a| s(a, "id")).unwrap_or(id);
            if target.is_empty()
                || !self.rows.iter().any(|r| {
                    s(r, "turnId") == turn
                        && (s(r, "id") == target
                            || list(r, "aliases").iter().any(|key| key == target))
                })
            {
                return Ok(());
            }
        }
        if method == "item/completed"
            && !id.is_empty()
            && !self
                .finished_items
                .iter()
                .any(|(t, i)| i == id && t == turn)
        {
            self.finished_items
                .push_back((turn.to_owned(), id.to_owned()));
            if self.finished_items.len() > 1024 {
                self.finished_items.pop_front();
            }
        }
        self.meta["updatedAt"] = now.into();
        self.version += 1;
        match method {
            "turn/started" => {
                self.meta["status"] = "active".into();
                self.meta["completedTurnId"] = "".into();
                self.meta["activeTurnId"] = turn.into();
            }
            "turn/completed" => self.end_turn(
                turn,
                p["turn"]
                    .get("status")
                    .and_then(V::as_str)
                    .unwrap_or(if p["turn"].is_object() {
                        ""
                    } else {
                        "completed"
                    }),
            ),
            "thread/status/changed" => {
                self.meta["status"] = hint.into();
                if hint != "active" {
                    self.meta["activeTurnId"] = "".into();
                }
            }
            _ => (),
        }
        let state = if !turn.is_empty() && s(&self.meta, "activeTurnId") == turn {
            "active"
        } else {
            ""
        };
        // Complex item policy (rich text, redaction, attachments) is shared
        // with the host. It returns public fields, never raw command output.
        if let Some(row) = event.get("activity") {
            let mut value = row.clone();
            if !state.is_empty() {
                value["turnState"] = state.into()
            }
            self.insert(value, true);
        }
        if id.is_empty() {
            return Ok(());
        }
        if method == "item/agentMessage/delta" {
            if !self.positions.contains_key(id) {
                self.insert(
                    json!({"id":id,"role":"assistant","text":"","images":[],"resources":[],
                    "timestamp":now,"turnId":turn,"turnState":state,"phase":phase(p)}),
                    false,
                );
            }
            let m = &mut self.rows[self.positions[id]];
            if let V::String(text) = &mut m["text"] {
                text.push_str(s(p, "delta"))
            } else {
                return Err("invalid delta target");
            }
            self.dirty.insert(id.to_owned());
        } else if matches!(method, "item/started" | "item/completed") {
            let mut row = if let Some(v) = event.get("content") {
                v.clone()
            } else if s(item, "type") == "agentMessage" && !s(item, "text").trim().is_empty() {
                json!({"role":"assistant","text":s(item,"text").trim(),"images":[],"resources":[]})
            } else {
                return Ok(());
            };
            row["id"] = id.into();
            row["timestamp"] = now.into();
            row["turnId"] = turn.into();
            row["turnState"] = state.into();
            if s(&row, "role") == "assistant" {
                row["phase"] = phase(item).into();
            }
            self.insert(row, false);
        }
        Ok(())
    }

    pub fn snapshot(&self) -> V {
        if self.meta.is_null() {
            return V::Null;
        }
        let mut full = self.meta.clone();
        full["messages"] = V::Array(self.rows.clone());
        full
    }
    // Same timestamp, item, phase and turn. Only the first append can
    // introduce a message. Preserve the revision count of every event.
    pub fn tokens(&mut self, mut envelope: V) -> Result<V> {
        let parts = envelope["parts"].take();
        let deltas = parts.as_array().ok_or("bad token batch")?;
        let p = &envelope["event"]["params"];
        if deltas.is_empty()
            || s(p, "threadId").is_empty()
            || s(p, "itemId").is_empty()
            || s(&envelope["event"], "method") != "item/agentMessage/delta"
        {
            return Err("bad token batch");
        }
        let mut joined = String::new();
        for delta in deltas {
            joined.push_str(delta.as_str().ok_or("non-text delta")?);
        }
        envelope["event"]["params"]["delta"] = joined.into();
        let version = self.version;
        let mut out = self.flush(
            std::slice::from_ref(&envelope["event"]),
            envelope["snapshot"] == true,
        )?;
        if self.version != version {
            self.version += deltas.len() as u64 - 1;
        }
        out["version"] = self.version.into();
        Ok(out)
    }

    pub fn flush(&mut self, events: &[V], snapshot: bool) -> Result<V> {
        let mut owner = s(&self.meta, "id");
        for event in events {
            let id = s(&event["params"], "threadId");
            if !id.is_empty() {
                if !owner.is_empty() && id != owner {
                    return Err("mixed streams");
                }
                owner = id;
            }
        }
        for event in events {
            self.consume(event)?;
        }
        let mut changed = Vec::new();
        self.sent.retain(|k, _| self.positions.contains_key(k));
        for m in &self.rows {
            let key = s(m, "id");
            if self.dirty.contains(key) && self.sent.get(key).is_none_or(|old| !equivalent(old, m))
            {
                self.sent.insert(key.to_owned(), m.clone());
                changed.push(m.clone());
            }
        }
        self.dirty.clear();
        let mut delta = V::Null;
        if !self.meta.is_null() && (self.last_meta != self.meta || !changed.is_empty()) {
            self.last_meta = self.meta.clone();
            delta = self.meta.clone();
            delta["messages"] = V::Array(changed);
        }
        let mut out = json!({"version":self.version,"delta":delta});
        if snapshot && !self.meta.is_null() {
            out["snapshot"] = self.snapshot();
        }
        Ok(out)
    }
}
