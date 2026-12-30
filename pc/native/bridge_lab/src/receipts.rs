//! Per-thread receipt cursor. Ignore incomplete tail writes, rebuild on
//! replacement/truncation. Never infer execution from similar message text.
use crate::{node::field, queue::Phase, Result, V};
use std::{
    collections::HashMap,
    fs::File,
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    path::PathBuf,
    time::SystemTime,
};

#[derive(Default)]
struct Cursor {
    end: u64,
    anchor: Vec<u8>,
    stamp: Option<(u64, SystemTime)>,
    items: HashMap<String, (String, u64, u64)>,
    done: HashMap<String, (Phase, u64, u64)>,
}
impl Cursor {
    fn ingest(&mut self, raw: &[u8]) -> Result<()> {
        let Ok(event) = serde_json::from_slice::<V>(raw) else {
            return Ok(());
        };
        if event["type"] != "event_msg" {
            return Ok(());
        }
        let payload = &event["payload"];
        let turn = payload["turn_id"]
            .as_str()
            .unwrap_or_else(|| field(payload, "turnId"));
        if turn.trim().is_empty() || turn.len() > 256 {
            return Ok(());
        }
        let ts = chrono::DateTime::parse_from_rfc3339(field(&event, "timestamp"))
            .ok()
            .map(|t| t.timestamp().max(0) as u64)
            .unwrap_or_default();
        match field(payload, "type") {
            "item_completed" => {
                let item = &payload["item"];
                let client = item["client_id"]
                    .as_str()
                    .unwrap_or_else(|| field(item, "clientId"));
                if field(item, "type").eq_ignore_ascii_case("UserMessage")
                    && !client.is_empty()
                    && client.len() <= 256
                {
                    self.items
                        .entry(client.into())
                        .or_insert((turn.into(), ts, self.end));
                }
            }
            "task_complete" | "turn_aborted" => {
                let phase = if payload["type"] == "task_complete" {
                    Phase::Completed
                } else {
                    Phase::Canceled
                };
                self.done.insert(turn.into(), (phase, ts, self.end));
            }
            _ => {}
        }
        if self.items.len() + self.done.len() > 100_000 {
            return Err("receipt index limit");
        }
        Ok(())
    }

    fn advance(&mut self, path: &PathBuf) -> Result<()> {
        let meta = path.symlink_metadata().map_err(|_| "missing snapshot")?;
        let len = meta.len();
        if !meta.is_file() || len > 800 * 1024 * 1024 {
            return Err("invalid history");
        }
        let stamp = Some((len, meta.modified().map_err(|_| "history timestamp")?));
        if self.stamp == stamp {
            return Ok(());
        }
        let mut file = File::open(path).map_err(|_| "history unavailable")?;
        if self.end > 0 {
            let mut data = vec![0; self.anchor.len()];
            if len < self.end
                || self.stamp.is_some_and(|x| x.0 >= len)
                || file
                    .seek(SeekFrom::Start(self.end - data.len() as u64))
                    .is_err()
                || file.read_exact(&mut data).is_err()
                || data != self.anchor
            {
                *self = Self::default();
            }
        }
        file.seek(SeekFrom::Start(self.end))
            .map_err(|_| "history seek")?;
        let mut reader = BufReader::new((&mut file).take(len - self.end));
        let mut buf = Vec::new();
        while self.end < len {
            buf.clear();
            let n = reader
                .by_ref()
                .take(24 * 1024 * 1024)
                .read_until(b'\n', &mut buf)
                .map_err(|_| "history read")?;
            if buf.last() != Some(&b'\n') {
                if n >= 24 * 1024 * 1024 {
                    return Err("receipt line limit");
                }
                break;
            }
            self.end += n as u64;
            if buf[..n.min(1024)].windows(9).any(|s| s == b"event_msg") {
                self.ingest(&buf)?;
            }
        }
        self.anchor.resize(self.end.min(128) as usize, 0);
        file.seek(SeekFrom::Start(self.end - self.anchor.len() as u64))
            .and_then(|_| file.read_exact(&mut self.anchor))
            .map_err(|_| "receipt cursor")?;
        self.stamp = stamp;
        Ok(())
    }
}
pub struct Receipts(HashMap<String, (PathBuf, Cursor)>);
impl Receipts {
    pub fn new(paths: HashMap<String, PathBuf>) -> Self {
        Self(
            paths
                .into_iter()
                .map(|(t, p)| (t, (p, Cursor::default())))
                .collect(),
        )
    }
    pub fn lookup(
        &mut self,
        t: &str,
        id: &str,
        since: u64,
        known: &str,
    ) -> Result<Option<(String, Phase)>> {
        let (path, c) = self.0.get_mut(t).ok_or("missing fixture")?;
        if let Err(err) = c.advance(path) {
            *c = Cursor::default();
            return Err(err);
        }
        let fresh = |stamp: u64| stamp == 0 || stamp.saturating_add(5) >= since;
        let (turn, offset) = match c.items.get(id) {
            Some((turn, ts, offset)) if fresh(*ts) && (known.is_empty() || turn == known) => {
                (turn.as_str(), *offset)
            }
            _ if !known.is_empty() => (known, 0),
            _ => return Ok(None),
        };
        let phase = c
            .done
            .get(turn)
            .filter(|(_, ts, pos)| fresh(*ts) && *pos > offset)
            .map(|r| r.0)
            .unwrap_or(Phase::Running);
        Ok(Some((turn.into(), phase)))
    }
}
