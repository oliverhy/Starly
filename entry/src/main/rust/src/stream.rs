// Shared by the app and the offline reference harness.
//! Replay in memory. A consumer borrows each reconstructed string until the
//! next update. No need to keep all intermediate copies during live playback.
use crate::units;
use serde::{Deserialize, Serialize};
use std::{
    borrow::Cow,
    collections::{HashMap, VecDeque},
    sync::Arc,
};

#[derive(Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Row {
    id: String,
    role: String,
    text: String,
    render_key: String,
    text_append: Option<String>,
    text_base_length: Option<i64>,
    text_base_tail: String,
    text_base_render_key: Option<String>,
}

#[derive(Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Frame {
    id: String,
    update_mode: Option<String>,
    sync_stream_id: String,
    sync_stream_seq: u64,
    messages: Option<Vec<Row>>,
}

#[derive(Clone, Default)]
struct Base {
    text: String,
    len: usize,
    render_key: String,
}

#[derive(Clone, Default)]
pub struct Reducer {
    active: String,
    retired: VecDeque<String>,
    last: u64,
    // Replay probes share immutable bases. The first accepted append to a
    // given ID detaches that base, keeping the live reducer transactional.
    bases: HashMap<String, Arc<Base>>,
    order: VecDeque<String>,
    pub recoveries: usize,
    pub retry: bool,
    key: String,
}

#[derive(Serialize)]
pub struct Event<'a> {
    accepted: bool,
    valid: Option<bool>,
    recoveries: usize,
    retry: bool,
    texts: Vec<Cow<'a, str>>,
}

impl Reducer {
    // Called after matching a non-empty channel and validating positive,
    // safe-integer cursors. The difference fits in an i64 exactly.
    pub fn progress(delta: i64) -> &'static str {
        match delta {
            1 => "next",
            2.. => "gap",
            _ => "stale",
        }
    }

    fn accept(&mut self, f: &Frame) -> bool {
        let seq = f.sync_stream_seq;
        if f.sync_stream_id.is_empty() || seq == 0 || seq > 9_007_199_254_740_991 {
            return true;
        }
        if self.active != f.sync_stream_id {
            if self.retired.contains(&f.sync_stream_id) {
                return false;
            }
            if !self.active.is_empty() || seq > 1 {
                self.recoveries += 1;
            }
            if !self.active.is_empty() {
                self.retry = true;
                self.retired.push_back(std::mem::take(&mut self.active));
                if self.retired.len() > 16 {
                    self.retired.pop_front();
                }
            }
            self.active.clone_from(&f.sync_stream_id);
            self.last = 0;
        }
        let progress = Self::progress(seq as i64 - self.last as i64);
        if progress == "stale" {
            return false;
        }
        if self.last > 0 && progress == "gap" {
            self.recoveries += 1;
        }
        self.last = seq;
        true
    }

    pub fn clear(&mut self) {
        self.bases.clear();
        self.order.clear();
    }

    fn apply<'a>(&mut self, f: &'a Frame, texts: &mut Vec<Cow<'a, str>>, emit: bool) -> bool {
        let mode = f.update_mode.as_deref().unwrap_or("latest");
        if mode == "latest" {
            self.clear();
        }
        let rows = f.messages.as_deref().unwrap_or_default();
        if f.id.is_empty() || !matches!(mode, "latest" | "delta") {
            if emit {
                texts.extend(rows.iter().map(|r| Cow::Borrowed(r.text.as_str())));
            }
            return true;
        }
        for row in rows {
            self.key.clear();
            self.key.push_str(&f.id);
            self.key.push('\0');
            self.key.push_str(&row.id);
            if let Some(append) = &row.text_append {
                if mode != "delta"
                    || row.role != "assistant"
                    || row.id.is_empty()
                    || !row.text.is_empty()
                    || row.text_base_tail.is_empty()
                    || append.is_empty()
                {
                    return false;
                }
                let Some(base) = self.bases.get_mut(&self.key) else {
                    return false;
                };
                let next_len = base.len + units(append);
                if row.text_base_length != Some(base.len as i64)
                    || next_len > 131072
                    || !base.text.ends_with(&row.text_base_tail)
                    || row
                        .text_base_render_key
                        .as_ref()
                        .is_some_and(|k| k.is_empty() || k != &base.render_key)
                {
                    return false;
                }
                let base = Arc::make_mut(base);
                base.text.push_str(append);
                base.len = next_len;
                base.render_key.clone_from(&row.render_key);
                // In a replay one packet can touch the same ID twice.
                // Preserve the first value before mutating that base again.
                if emit && rows.len() > 1 {
                    texts.push(Cow::Owned(base.text.clone()));
                }
                continue;
            }
            if emit {
                texts.push(Cow::Borrowed(row.text.as_str()));
            }
            if row.role == "assistant" && !row.id.is_empty() {
                let len = units(&row.text);
                if len > 131072 {
                    self.bases.remove(&self.key);
                    self.order.retain(|s| s != &self.key);
                    continue;
                }
                if !self.bases.contains_key(&self.key) {
                    if self.order.len() >= 64 {
                        self.bases.remove(&self.order.pop_front().unwrap());
                    }
                    self.order.push_back(self.key.clone());
                }
                self.bases.insert(
                    self.key.clone(),
                    Arc::new(Base {
                        text: row.text.clone(),
                        len,
                        render_key: row.render_key.clone(),
                    }),
                );
            }
        }
        true
    }

    // An entire replay must validate before a single live cursor moves.
    pub fn validate(&self, updates: &[Frame]) -> bool {
        let mut probe = self.clone();
        updates
            .iter()
            .all(|frame| probe.apply(frame, &mut Vec::new(), false))
    }

    // The caller still holds the last materialized row. Validate and mutate
    // the authoritative Rust base just as for a batch, but return no body.
    pub fn extend_visible(&mut self, data: &str) -> bool {
        #[derive(Deserialize)]
        struct Delta(String, String, String, i64, String, Option<String>, String);
        if let Ok(Delta(thread, id, key, len, tail, expected, append)) = serde_json::from_str(data)
        {
            if !thread.is_empty() {
                let frame = Frame {
                    id: thread,
                    update_mode: Some("delta".into()),
                    messages: Some(vec![Row {
                        id,
                        role: "assistant".into(),
                        render_key: key,
                        text_append: Some(append),
                        text_base_length: Some(len),
                        text_base_tail: tail,
                        text_base_render_key: expected,
                        ..Row::default()
                    }]),
                    ..Frame::default()
                };
                if self.apply(&frame, &mut Vec::new(), false) {
                    return true;
                }
            }
        }
        self.clear();
        false
    }

    // Only return materialized appends. Full bodies are already in ArkTS.
    pub fn patches<'a>(&'a mut self, frame: &Frame) -> Option<Vec<(usize, Cow<'a, str>)>> {
        let mut texts = vec![];
        if !self.apply(frame, &mut texts, true) {
            self.clear();
            return None;
        }
        let mut output = Vec::new();
        if let Some(rows) = &frame.messages {
            for (i, row) in rows.iter().enumerate() {
                if row.text_append.is_none() {
                    continue;
                }
                let text = if texts.is_empty() {
                    Cow::Borrowed(self.bases.get(&self.key)?.text.as_str())
                } else {
                    Cow::Owned(std::mem::take(&mut texts[i]).into_owned())
                };
                output.push((i, text));
            }
        }
        Some(output)
    }

    pub fn sequence(&mut self, input: &str) -> serde_json::Result<String> {
        // Mirror the connection cursor, not the text cache. Device switches
        // can reset the head without forgetting retired stream identities.
        let (active, last, retired, stream, seq): (String, u64, VecDeque<String>, String, u64) =
            serde_json::from_str(input)?;
        self.active = active;
        self.last = last;
        self.retired = retired;
        self.retry = false;
        self.recoveries = 0;
        let accepted = self.accept(&Frame {
            sync_stream_id: stream,
            sync_stream_seq: seq,
            ..Frame::default()
        });
        serde_json::to_string(
            &serde_json::json!({"accepted":accepted,"id":self.active,"seq":self.last,
            "retired":self.retired,"retry":self.retry,"recover":self.recoveries>0}),
        )
    }

    pub fn step<'a>(&'a mut self, frame: &'a Frame) -> Event<'a> {
        let accepted = self.accept(frame);
        let mut texts = Vec::new();
        let valid = accepted.then(|| self.apply(frame, &mut texts, true));
        if valid == Some(false) {
            self.clear();
            texts.clear();
        }
        if valid == Some(true)
            && texts.is_empty()
            && frame.messages.as_ref().is_some_and(|r| r.len() == 1)
        {
            texts.push(Cow::Borrowed(&self.bases[&self.key].text));
        }
        Event {
            accepted,
            valid,
            recoveries: self.recoveries,
            retry: self.retry,
            texts,
        }
    }
}
