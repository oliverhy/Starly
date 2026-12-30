//! Bounded reverse cursor. The order of the on-disk log is authoritative.
use crate::{
    incremental::{line, Index},
    row::{self, Policy},
    s, Result, V,
};
use serde::Deserialize;
use std::{
    collections::{BTreeSet, HashMap, VecDeque},
    fs::File,
    io::{BufReader, Read, Seek, SeekFrom},
    path::Path,
};

#[derive(Clone, Copy, Default, PartialEq, Eq)]
enum Kind {
    #[default]
    Unknown,
    Turn,
    Body,
    Other,
}
impl Kind {
    fn of(kind: &str, role: &str, phase: &str) -> Self {
        match kind {
            "task_started" | "task_complete" | "turn_aborted" => Self::Turn,
            "message" if role == "assistant" && phase == "commentary" => Self::Other,
            "message" | "agent_message" => Self::Body,
            _ => Self::Other,
        }
    }
}
// Classify only a known, top-level prefix. Never search arbitrary command
// output for strings that look like events. Fall back to reading the row if
// the field order or escaping is unfamiliar, just like the host reader.
fn short_header(mut bytes: &[u8]) -> Option<Kind> {
    fn token(s: &mut &[u8], pattern: &[u8]) -> Option<()> {
        *s = s.trim_ascii_start().strip_prefix(pattern)?;
        Some(())
    }
    fn string<'a>(s: &mut &'a [u8]) -> Option<&'a str> {
        token(s, b"\"")?;
        let end = s.iter().position(|b| *b == b'"' || *b == b'\\')?;
        let value = std::str::from_utf8(&s[..end]).ok()?;
        *s = s[end..].strip_prefix(b"\"")?;
        Some(value)
    }
    token(&mut bytes, b"{")?;
    if token(&mut bytes, b"\"timestamp\"").is_some() {
        token(&mut bytes, b":")?;
        string(&mut bytes)?;
        token(&mut bytes, b",")?;
    }
    if token(&mut bytes, b"\"ordinal\"").is_some() {
        token(&mut bytes, b":")?;
        let end = bytes.iter().position(|&b| b == b',')?;
        let ordinal = bytes[..end].trim_ascii();
        let number = ordinal
            .strip_prefix(b"\"")
            .and_then(|s| s.strip_suffix(b"\""))
            .unwrap_or(ordinal);
        if ordinal != b"null" && (number.is_empty() || !number.iter().all(u8::is_ascii_digit)) {
            return None;
        }
        bytes = &bytes[end + 1..];
    }
    token(&mut bytes, b"\"type\"")?;
    token(&mut bytes, b":")?;
    match string(&mut bytes)? {
        "compacted" => return Some(Kind::Other),
        "response_item" | "event_msg" => (),
        _ => return None,
    }
    for part in [
        b",".as_slice(),
        b"\"payload\"",
        b":",
        b"{",
        b"\"type\"",
        b":",
    ] {
        token(&mut bytes, part)?;
    }
    let kind = string(&mut bytes)?;
    if kind.is_empty() || !kind.bytes().all(|b| b.is_ascii_lowercase() || b == b'_') {
        return None;
    }
    Some(Kind::of(kind, "", ""))
}

#[cfg(test)]
mod prefix_tests {
    use super::{short_header, Kind};
    #[test]
    fn known_headers_only_and_no_scanning_inside_tools() {
        let tool=br#"{"timestamp":"2026-12-21","ordinal":"78", "type":"response_item","payload":{"type":"function_call_output","output":"task_complete"}}"#;
        assert!(short_header(tool) == Some(Kind::Other));
        assert!(
            short_header(br#"{"type":"event_msg","payload":{"type":"task_complete"}}"#)
                == Some(Kind::Turn)
        );
        assert!(short_header(br#"{"ordinal":null,"type":"response_item","payload":{"type":"message","role":"assistant"}}"#)==Some(Kind::Body));
        assert!(short_header(br#"{"other":{"type":"compacted"},"type":"event_msg","payload":{"type":"task_complete"}}"#).is_none());
        assert!(
            short_header(br#"{"type":"response_item","payload":{"type":"mess\u0061ge"}}"#)
                .is_none()
        );
        for end in 0..tool.len() {
            let _ = short_header(&tool[..end]);
        }
    }
}

#[derive(Deserialize)]
struct Envelope {
    payload: Header,
}
#[derive(Deserialize)]
struct Header {
    #[serde(rename = "type")]
    name: String,
    #[serde(default)]
    phase: Option<String>,
    #[serde(default)]
    role: Option<String>,
}

#[derive(Default)]
pub struct Window {
    kinds: Vec<Kind>,
    // All entries in kinds[unknown_end..] have already been classified.
    unknown_end: usize,
    turns: BTreeSet<usize>,
    rows: HashMap<u64, (V, usize)>,
    order: VecDeque<u64>,
    cost: usize,
    anchors: VecDeque<(String, usize)>,
    settings: Option<(usize, Option<u64>, V)>,
}

impl Window {
    fn classify(&mut self, at: usize, kind: Kind) {
        if self.kinds[at] == kind {
            return;
        }
        if kind == Kind::Turn {
            self.turns.insert(at);
        } else if self.kinds[at] == Kind::Turn {
            self.turns.remove(&at);
        }
        self.kinds[at] = kind;
        while self.unknown_end > 0 && self.kinds[self.unknown_end - 1] != Kind::Unknown {
            self.unknown_end -= 1;
        }
    }

    pub fn position(&self, key: &str) -> Option<usize> {
        self.anchors.iter().find(|(k, _)| k == key).map(|v| v.1)
    }
    pub fn remember(&mut self, key: &str, pos: usize) {
        if let Some(i) = self.anchors.iter().position(|(k, _)| k == key) {
            self.anchors.remove(i);
        }
        self.anchors.push_back((key.to_string(), pos));
        if self.anchors.len() > 512 {
            self.anchors.pop_front();
        }
    }
    fn put(&mut self, key: u64, row: &V) {
        if row["cacheable"] == false {
            return;
        }
        #[cfg(not(feature = "indexed-page"))]
        if row.get("imageVersion").is_some() {
            // Offline callers don't supply a file-identity validator.
            return;
        }
        let cost = serde_json::to_vec(row).map_or(usize::MAX, |x| x.len());
        if cost > 512 * 1024 {
            return;
        }
        self.cost += cost;
        self.rows.insert(key, (row.clone(), cost));
        self.order.push_back(key);
        // Two adjacent activity-heavy pages can use >900 tiny rows. Keep
        // the same byte budget; don't let one page evict the entire other.
        while self.cost > 2 * 1024 * 1024 || self.rows.len() > 1536 {
            let oldest = self.order.pop_front().unwrap();
            self.cost -= self.rows.remove(&oldest).unwrap().1;
        }
    }

    pub fn settings(&mut self, index: &Index, file: &File) -> Result<V> {
        let offsets = &index.offsets.settings_offsets;
        let key = (offsets.len(), offsets.last().copied());
        if let Some((n, last, cached)) = &self.settings {
            if (*n, *last) == key {
                return Ok(cached.clone());
            }
        }
        let mut bytes = Vec::new();
        let mut handle = BufReader::new(file);
        let mut out = serde_json::json!({});
        for pos in offsets.iter().rev().take(20000) {
            handle
                .seek(SeekFrom::Start(*pos))
                .map_err(|_| "settings seek")?;
            line(&mut handle, &mut bytes)?;
            if ![
                b"\"type\":\"turn_context\"".as_slice(),
                b"\"type\": \"turn_context\"",
            ]
            .iter()
            .any(|k| memchr::memmem::find(&bytes, k).is_some())
            {
                continue;
            }
            let Ok(record) = serde_json::from_slice::<V>(&bytes) else {
                continue;
            };
            let p = &record["payload"];
            if !p.is_object()
                || (s(&record, "type") != "turn_context" && s(p, "type") != "turn_context")
            {
                continue;
            }
            let extra = &p["collaboration_mode"]["settings"];
            let sandbox: String = s(&p["sandbox_policy"], "type")
                .to_ascii_lowercase()
                .chars()
                .filter(char::is_ascii_lowercase)
                .collect();
            let mode = match sandbox.as_str() {
                "dangerfullaccess" => "fullAccess",
                "readonly" => "readOnly",
                "workspacewrite" if s(p, "approval_policy").eq_ignore_ascii_case("never") => {
                    "autoApprove"
                }
                _ => "default",
            };
            for (name, source, other, alt) in [
                ("model", "model", extra, "model"),
                ("effort", "effort", extra, "reasoning_effort"),
                ("serviceTier", "service_tier", p, "serviceTier"),
            ] {
                out[name] = match p.get(source).or_else(|| other.get(alt)) {
                    Some(V::Null) => "None".into(),
                    Some(x) => x.clone(),
                    None => "".into(),
                };
            }
            out["permissionMode"] = mode.into();
            break;
        }
        self.settings = Some((key.0, key.1, out.clone()));
        Ok(out)
    }
}

pub struct Cursor<'a, 'b> {
    pub window: &'a mut Window,
    reader: BufReader<&'a File>,
    offsets: &'a [u64],
    path: &'a Path,
    policy: &'a mut Policy<'b>,
    raw: Vec<u8>,
    block: Vec<u8>,
    block_at: u64,
    file_end: u64,
    pub end: usize,
    pub read: usize,
    pub hits: usize,
    pub decoded: usize,
}
impl<'a, 'b> Cursor<'a, 'b> {
    pub fn new(
        window: &'a mut Window,
        index: &'a Index,
        file: &'a File,
        path: &'a Path,
        policy: &'a mut Policy<'b>,
    ) -> Self {
        let offsets = &index.offsets.detail_offsets;
        if window.kinds.len() < offsets.len() {
            window.unknown_end = offsets.len();
        }
        window.kinds.resize(offsets.len(), Kind::Unknown);
        Self {
            window,
            reader: BufReader::new(file),
            offsets,
            path,
            policy,
            raw: Vec::new(),
            block: Vec::new(),
            block_at: 0,
            file_end: index.end,
            end: offsets.len(),
            read: 0,
            hits: 0,
            decoded: 0,
        }
    }
    // During a cursor seek only the newest boundary sets rolloutEvent;
    // once seen, the boundary closest to the anchor sets the turn state.
    // Do not jump over unclassified, newly appended records.
    pub fn seek_boundary(&mut self, stop: usize, newest_seen: bool) {
        if self.window.unknown_end > stop || self.end <= stop {
            return;
        }
        let mut known = self.window.turns.range(stop..self.end);
        let target = if newest_seen {
            known.next()
        } else {
            known.next_back()
        };
        self.end = target.map_or(stop, |i| i + 1);
    }

    fn hint(&mut self, at: usize) -> Result<Option<Kind>> {
        let pos = self.offsets[at];
        let end = self.offsets.get(at + 1).copied().unwrap_or(self.file_end);
        if end.saturating_sub(pos) <= 256 {
            return Ok(None);
        }
        let mut header = [0u8; 256];
        if pos >= self.block_at && pos + 256 <= self.block_at + self.block.len() as u64 {
            let start = (pos - self.block_at) as usize;
            header.copy_from_slice(&self.block[start..start + 256]);
        } else {
            self.reader
                .seek(SeekFrom::Start(pos))
                .map_err(|_| "header seek")?;
            // The explicit seek above retired the buffer. Do not prefetch
            // 8 KiB of tool output merely to classify 256 bytes.
            self.reader
                .get_mut()
                .read_exact(&mut header)
                .map_err(|_| "short header")?;
        }
        self.read += header.len();
        Ok(short_header(&header))
    }

    fn read_at(&mut self, at: usize) -> Result<()> {
        // Offsets are visited in descending order. A normal BufReader
        // discards all forward read-ahead on every backward seek.
        const BLOCK: u64 = 64 * 1024;
        let pos = self.offsets[at];
        let limit = self.offsets.get(at + 1).copied().unwrap_or(self.file_end);
        if limit.saturating_sub(pos) > BLOCK {
            // Large lines and gaps (such as attachments): keep the bounded
            // single-line path, not the whole gap between two offsets.
            self.reader
                .seek(SeekFrom::Start(pos))
                .map_err(|_| "detail seek")?;
            return line(&mut self.reader, &mut self.raw);
        }
        if pos < self.block_at || limit > self.block_at + self.block.len() as u64 {
            let min = limit.saturating_sub(BLOCK);
            let mut start = at;
            while start > 0
                && self.offsets[start - 1] >= min
                && self.offsets[start] - self.offsets[start - 1] <= 4096
            {
                start -= 1;
            }
            self.block_at = self.offsets[start];
            self.block.resize((limit - self.block_at) as usize, 0);
            self.reader
                .seek(SeekFrom::Start(self.block_at))
                .map_err(|_| "detail seek")?;
            self.reader
                .read_exact(&mut self.block)
                .map_err(|_| "truncated block")?;
        }
        let mut slice =
            &self.block[(pos - self.block_at) as usize..(limit - self.block_at) as usize];
        line(&mut slice, &mut self.raw)
    }
    pub fn previous(
        &mut self,
        turn_only: bool,
        bodies_only: bool,
        stop: usize,
    ) -> Result<Option<V>> {
        let skip = |kind: Kind| {
            (turn_only && kind == Kind::Body) || ((turn_only || bodies_only) && kind == Kind::Other)
        };
        while self.end > stop {
            self.end -= 1;
            let at = self.end;
            let pos = self.offsets[at];
            if skip(self.window.kinds[at]) {
                continue;
            }
            #[cfg(feature = "indexed-page")]
            if let Some(guard) = self
                .window
                .rows
                .get(&pos)
                .and_then(|(row, _)| row.get("imageVersion"))
            {
                // Use the host filesystem policy, with an impossible row
                // offset. Never open a resource named in a remote message.
                let request = serde_json::to_vec(guard).map_err(|_| "image guard")?;
                if (self.policy)(&request, u64::MAX)? != true {
                    if let Some((_, cost)) = self.window.rows.remove(&pos) {
                        self.window.cost -= cost;
                        self.window.order.retain(|v| *v != pos);
                    }
                }
            }
            if let Some((row, _)) = self.window.rows.get(&pos) {
                self.hits += 1;
                if let Some(k) = self.window.order.iter().position(|x| *x == pos) {
                    self.window.order.remove(k);
                    self.window.order.push_back(pos);
                }
                return Ok(Some(row.clone()));
            }
            if (turn_only || bodies_only) && self.window.kinds[at] == Kind::Unknown {
                if let Some(kind) = self.hint(at)? {
                    if skip(kind) {
                        self.window.classify(at, kind);
                        continue;
                    }
                }
            }
            self.read_at(at)?;
            self.read += self.raw.len();
            while matches!(self.raw.last(), Some(b'\r' | b'\n')) {
                self.raw.pop();
            }
            if (turn_only || bodies_only) && self.window.kinds[at] == Kind::Unknown {
                if let Ok(h) = serde_json::from_slice::<Envelope>(&self.raw) {
                    let p = h.payload;
                    self.window.classify(
                        at,
                        Kind::of(
                            &p.name,
                            p.role.as_deref().unwrap_or(""),
                            p.phase.as_deref().unwrap_or(""),
                        ),
                    );
                    if skip(self.window.kinds[at]) {
                        continue;
                    }
                }
            }
            let decoded = row::decode(&self.raw, self.path, pos, self.policy)?;
            let Some(row) = decoded else {
                self.window.classify(at, Kind::Other);
                continue;
            };
            let p = &row["payload"];
            self.window.classify(
                at,
                Kind::of(s(p, "type"), s(p, "role"), s(&row["visible"], "phase")),
            );
            if skip(self.window.kinds[at]) {
                continue;
            }
            self.decoded += 1;
            self.window.put(pos, &row);
            return Ok(Some(row));
        }
        Ok(None)
    }
}
