//! Read-only incremental receipt lookup. Text, thread id alone, delivery ACK
//! or another turn ending are not proof of execution.
use super::*;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    fs::{File, OpenOptions},
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    os::windows::fs::OpenOptionsExt,
    path::Path,
};

#[derive(Deserialize)]
struct Receipt {
    #[serde(rename = "type")]
    kind: String,
    #[serde(default)]
    timestamp: V,
    payload: Payload,
}
#[derive(Deserialize)]
struct Payload {
    #[serde(rename = "type")]
    kind: String,
    #[serde(alias = "turnId", default)]
    turn_id: String,
    item: Option<User>,
}
#[derive(Deserialize)]
struct User {
    #[serde(rename = "type")]
    kind: String,
    #[serde(alias = "clientId", default)]
    client_id: String,
}
fn timestamp(value: &V) -> u64 {
    value
        .as_u64()
        .or_else(|| {
            chrono::DateTime::parse_from_rfc3339(value.as_str()?)
                .ok()?
                .timestamp()
                .try_into()
                .ok()
        })
        .unwrap_or(0)
}
#[derive(Default)]
struct Cursor {
    version: Option<safe::Stamp>,
    offset: u64,
    anchor: [u8; 32],
    evidence: Option<(State, String)>,
}
fn anchor(file: &mut File, offset: u64) -> Option<[u8; 32]> {
    let size = offset.min(128);
    file.seek(SeekFrom::Start(offset - size)).ok()?;
    let mut buf = [0u8; 128];
    file.read_exact(&mut buf[..size as usize]).ok()?;
    Some(Sha256::digest(&buf[..size as usize]).into())
}
fn initial(file: &mut File, end: u64, since: u64) -> u64 {
    // Binary-search the timestamp prefix of complete rows, conservatively
    // widening if an inline image or a nonstandard record obscures the time.
    let mut lo = 0;
    let mut hi = end;
    while since > 0 && hi.saturating_sub(lo) > 512 * 1024 {
        let mid = (hi + lo) / 2;
        if file.seek(SeekFrom::Start(mid)).is_err() {
            break;
        }
        let mut reader = BufReader::new(file.by_ref().take(hi - mid));
        let Ok(n) = reader.skip_until(b'\n') else {
            break;
        };
        let pos = mid + n as u64;
        if n == 0 || pos >= hi {
            hi = mid;
            continue;
        }
        let mut prefix = [0u8; 192];
        let Ok(n) = reader.read(&mut prefix) else {
            break;
        };
        let line = String::from_utf8_lossy(&prefix[..n]);
        let stamp = line
            .split_once("\"timestamp\"")
            .and_then(|(_, rest)| rest.trim_start().strip_prefix(':'))
            .and_then(|r| r.trim_start().strip_prefix('"'))
            .and_then(|r| r.split_once('"'))
            .and_then(|(s, _)| chrono::DateTime::parse_from_rfc3339(s).ok());
        if stamp.is_some_and(|ts| {
            ts.timestamp() > 0 && (ts.timestamp() as u64).saturating_add(60) < since
        }) {
            lo = pos
        } else {
            hi = mid
        }
    }
    lo
}
impl Cursor {
    fn observe(&mut self, raw: &[u8], r: &Row) -> bool {
        let Ok(event) = serde_json::from_slice::<Receipt>(raw) else {
            return false;
        };
        let turn = event.payload.turn_id;
        let stamp = timestamp(&event.timestamp);
        if event.kind != "event_msg"
            || !id(&turn)
            || (stamp > 0 && stamp.saturating_add(5) < r.enqueued_at)
        {
            return true;
        }
        let known = self
            .evidence
            .as_ref()
            .map(|(_, t)| t)
            .unwrap_or(if r.native() {
                &r.receipt
            } else {
                &r.background_turn
            });
        match event.payload.kind.as_str() {
            "item_completed"
                if self.evidence.is_none()
                    && (known.is_empty() || *known == turn)
                    && event.payload.item.is_some_and(|i| {
                        i.kind.eq_ignore_ascii_case("usermessage") && i.client_id == r.queue_id
                    }) =>
            {
                self.evidence = Some((Running, turn))
            }
            "task_complete" | "turn_aborted" if known == &turn => {
                self.evidence = Some((
                    if event.payload.kind == "task_complete" {
                        Completed
                    } else {
                        Canceled
                    },
                    turn,
                ))
            }
            "task_started"
                if known != &turn && self.evidence.as_ref().is_some_and(|(s, _)| *s == Running) =>
            {
                self.evidence = Some((Delivered, known.clone()))
            }
            _ => (),
        }
        true
    }
    fn read(&mut self, path: &Path, r: &Row) -> Option<(State, String)> {
        let (mut f, stamp) = safe::open(path).ok()??;
        let reset = match self.version {
            None => true,
            Some(old) if old == stamp => return self.evidence.clone(),
            Some(old) => {
                old.0 != stamp.0 || stamp.1 <= old.1 || anchor(&mut f, self.offset)? != self.anchor
            }
        };
        if reset {
            self.offset = initial(&mut f, stamp.1, r.enqueued_at);
            self.evidence = None;
        }
        if !r.receipt.is_empty() && self.evidence.as_ref().is_some_and(|(_, t)| *t != r.receipt) {
            return None;
        }
        f.seek(SeekFrom::Start(self.offset)).ok()?;
        let mut input = BufReader::with_capacity(65536, (&mut f).take(stamp.1 - self.offset));
        let mut buf = Vec::new();
        while self.offset < stamp.1 {
            buf.clear();
            let mut bytes = (&mut input).take(2048).read_until(b'\n', &mut buf).ok()?;
            if bytes == 0 {
                break;
            }
            let keep = buf.windows(11).any(|c| c == b"\"event_msg\"");
            if !buf.ends_with(b"\n") {
                if keep {
                    bytes += (&mut input)
                        .take(24 * 1024 * 1024)
                        .read_until(b'\n', &mut buf)
                        .ok()?;
                }
                if !buf.ends_with(b"\n") && self.offset + (bytes as u64) < stamp.1 {
                    let more = input.skip_until(b'\n').ok()?;
                    if more == 0 {
                        break;
                    }
                    self.offset += bytes as u64 + more as u64;
                    continue;
                }
            }
            let valid = keep && self.observe(&buf, r);
            if !buf.ends_with(b"\n") && !valid {
                break;
            }
            self.offset += bytes as u64;
        }
        drop(input);
        self.anchor = anchor(&mut f, self.offset)?;
        self.version = Some(stamp);
        self.evidence.clone()
    }
}
#[derive(Default)]
pub(super) struct Cursors(HashMap<(String, String, u64), Arc<SyncMutex<Cursor>>>);
fn active(home: &Path, thread: &str) -> Option<bool> {
    if !thread_id(thread) {
        return None;
    }
    let dir = home.join("thread-writer-locks");
    if !dir.join(".coordination.lock").is_file() {
        return None;
    }
    match OpenOptions::new()
        .read(true)
        .share_mode(0)
        .open(dir.join(format!("{thread}.lock")))
    {
        Ok(_) => Some(false),
        Err(e) => match e.raw_os_error() {
            Some(2) => Some(false),
            Some(32 | 33) => Some(true),
            _ => None,
        },
    }
}
impl Engine {
    pub(super) async fn writer(&self, t: &str) -> Option<bool> {
        let home = self.0.home.clone();
        let t = t.to_owned();
        tokio::task::spawn_blocking(move || active(&home, &t))
            .await
            .ok()
            .flatten()
    }
    pub(super) async fn resolve(&self, t: &str) -> Option<PathBuf> {
        if !thread_id(t) {
            return None;
        }
        (self.0.rollout.get()?)(t.to_owned()).await
    }
    pub(super) async fn evidence(&self, r: &Row) -> Option<(State, String)> {
        let path = self.resolve(&r.thread_id).await?;
        let pool = self.0.cursors.clone();
        let row = r.clone();
        let home = self.0.home.clone();
        tokio::task::spawn_blocking(move || {
            let key = (row.thread_id.clone(), row.queue_id.clone(), row.enqueued_at);
            let cursor = {
                let mut map = pool.lock().ok()?;
                if map.0.len() >= 128 && !map.0.contains_key(&key) {
                    let first = map.0.keys().min_by_key(|k| k.2).cloned()?;
                    map.0.remove(&first);
                }
                map.0.entry(key).or_default().clone()
            };
            let (state, turn) = cursor.lock().ok()?.read(&path, &row)?;
            if state == Running
                && path
                    .metadata()
                    .ok()?
                    .modified()
                    .ok()?
                    .elapsed()
                    .is_ok_and(|d| d > Duration::from_secs(5))
                && active(&home, &row.thread_id) == Some(false)
            {
                Some((Delivered, turn))
            } else {
                Some((state, turn))
            }
        })
        .await
        .ok()
        .flatten()
    }
}
