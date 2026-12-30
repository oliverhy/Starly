//! Locate by a validated task ID only, beneath the configured Codex home.
//! Neither a path from the wire nor a path in an RPC reply is opened.
use crate::{s, sqlite, valid_id, Result, V};
use regex::Regex;
use std::sync::OnceLock;
use std::{
    collections::HashMap,
    fs::{self, File},
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    os::windows::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    time::{Duration, Instant, SystemTime},
};
fn path_id(path: &Path) -> Option<String> {
    static ID: OnceLock<Regex> = OnceLock::new();
    let name = path.file_name()?.to_str()?;
    let re = ID.get_or_init(|| Regex::new(r"([0-9A-Fa-f-]{36})(?:_[^/\\]+)?\.jsonl$").unwrap());
    let id = re.captures(name)?.get(1)?.as_str();
    valid_id(id).then(|| id.to_owned())
}
fn folder(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.is_dir() && m.file_attributes() & 0x400 == 0)
}
pub(crate) fn local_root(path: &Path) -> bool {
    use std::path::{Component, Prefix};
    let mut parts = path.components();
    let Some(Component::Prefix(prefix)) = parts.next() else {
        return false;
    };
    let letter = match prefix.kind() {
        Prefix::Disk(l) | Prefix::VerbatimDisk(l) => l,
        _ => return false,
    };
    if !matches!(parts.next(), Some(Component::RootDir)) {
        return false;
    }
    let drive = [letter as u16, 58, 92, 0];
    // SAFETY: a null-terminated local drive root. Reject mapped network drives
    // before opening any path segment, including a user-configured home.
    let kind = unsafe { windows_sys::Win32::Storage::FileSystem::GetDriveTypeW(drive.as_ptr()) };
    if !matches!(kind, 2 | 3 | 6) {
        return false;
    }
    let mut parent = PathBuf::from(prefix.as_os_str());
    parent.push("\\");
    for part in parts {
        let Component::Normal(seg) = part else {
            return false;
        };
        if seg.to_string_lossy().contains(':') {
            return false;
        }
        parent.push(seg);
        if !folder(&parent) {
            return false;
        }
    }
    true
}
pub(crate) fn allowed(home: &Path, path: &Path, id: &str) -> bool {
    use std::path::Component;
    if !valid_id(id) || path_id(path).as_deref() != Some(id) {
        return false;
    }
    let Ok(tail) = path.strip_prefix(home) else {
        return false;
    };
    let mut parts = tail.components().peekable();
    let Some(Component::Normal(root)) = parts.next() else {
        return false;
    };
    if (root != "sessions" && root != "archived_sessions")
        || tail.components().count() > 16
        || !tail.components().all(
            |seg| matches!(seg,Component::Normal(name) if !name.to_string_lossy().contains(':')),
        )
    {
        return false;
    }
    // Walk from the verified parent down. Stat on a child below a junction
    // before validating its parent could itself contact a remote machine.
    let mut here = home.join(root);
    while let Some(name) = parts.next() {
        if !folder(&here) {
            return false;
        }
        here.push(name);
    }
    sqlite::local_file(path)
}
pub(crate) fn owned(path: &Path, id: &str) -> bool {
    if path
        .file_name()
        .is_some_and(|f| f.to_string_lossy().ends_with(&format!("{id}.jsonl")))
    {
        return true;
    }
    let Some(f) = File::open(path).ok() else {
        return false;
    };
    for line in BufReader::new(f.take(1024 * 1024))
        .split(b'\n')
        .take(32)
        .flatten()
    {
        let Ok(record) = serde_json::from_slice::<V>(&line) else {
            continue;
        };
        if record["type"] == "session_meta" {
            let body = &record["payload"];
            return s(body, "id") == id
                || (s(body, "id").is_empty() && s(body, "session_id") == id);
        }
    }
    false
}

#[derive(Default)]
pub(crate) struct Paths {
    files: HashMap<String, Vec<PathBuf>>,
    misses: HashMap<String, Instant>,
    roots: Vec<(PathBuf, SystemTime)>,
    scan: Option<Instant>,
}
impl Paths {
    fn refresh_roots(&mut self, home: &Path) {
        // Cover a move to the flat archive or a newly created direct child
        // immediately, without recursively rescanning years of session files.
        for name in ["sessions", "archived_sessions"] {
            let path = home.join(name);
            if !folder(&path) {
                continue;
            }
            let Some(modified) = path.metadata().ok().and_then(|m| m.modified().ok()) else {
                continue;
            };
            if self.roots.iter().any(|(p, t)| p == &path && t == &modified) {
                continue;
            }
            self.roots.retain(|(p, _)| p != &path);
            self.roots.push((path.clone(), modified));
            if let Ok(items) = fs::read_dir(path) {
                for item in items.flatten() {
                    if let Some(id) = path_id(&item.path()) {
                        self.misses.remove(&id);
                        let bucket = self.files.entry(id).or_default();
                        if !bucket.contains(&item.path()) {
                            bucket.push(item.path())
                        }
                    }
                }
            }
        }
    }
    pub(crate) fn cached(&self, home: &Path, id: &str) -> Option<PathBuf> {
        self.files
            .get(id)
            .into_iter()
            .flatten()
            .filter(|p| allowed(home, p, id) && owned(p, id))
            .filter_map(|p| {
                let m = p.metadata().ok()?;
                Some((m.modified().ok()?, m.len(), p.clone()))
            })
            .max()
            .map(|x| x.2)
    }
    pub fn resolve(&mut self, home: &Path, id: &str) -> Option<PathBuf> {
        if !valid_id(id) || !local_root(home) {
            return None;
        }
        if let Some(p) = self.cached(home, id) {
            return Some(p);
        }
        if self.scan.is_some() {
            self.refresh_roots(home);
            if let Some(p) = self.cached(home, id) {
                return Some(p);
            }
        }
        if self
            .misses
            .get(id)
            .is_some_and(|t| t.elapsed() < Duration::from_secs(2))
        {
            return None;
        }
        if let Some(row) = sqlite::rows(home, true, Some(id))
            .ok()
            .and_then(|mut r| r.pop())
        {
            let hint = PathBuf::from(s(&row, "path"));
            if allowed(home, &hint, id) && owned(&hint, id) {
                self.files.insert(id.to_owned(), vec![hint.clone()]);
                self.misses.remove(id);
                return Some(hint);
            }
        }
        // Limit scans globally, not just by ID; a bad caller must not force
        // a recursive walk for every random thread it invents.
        let refresh = self
            .scan
            .is_none_or(|t| t.elapsed() > Duration::from_secs(30));
        if refresh {
            self.files.clear();
            let mut dirs = vec![
                (home.join("sessions"), 0),
                (home.join("archived_sessions"), 0),
            ];
            while let Some((dir, depth)) = dirs.pop() {
                if depth >= 16 || !folder(&dir) {
                    continue;
                }
                let Ok(entries) = fs::read_dir(dir) else {
                    continue;
                };
                for e in entries.flatten() {
                    let Ok(m) = e.metadata() else { continue };
                    if m.file_attributes() & 0x400 != 0 {
                        continue;
                    }
                    if m.is_dir() {
                        dirs.push((e.path(), depth + 1))
                    } else if m.is_file() {
                        if let Some(id) = path_id(&e.path()) {
                            self.files.entry(id).or_default().push(e.path())
                        }
                    }
                }
            }
            self.scan = Some(Instant::now());
            self.refresh_roots(home);
        }
        if let Some(p) = self.cached(home, id) {
            self.misses.remove(id);
            return Some(p);
        }
        if self.misses.len() >= 512 {
            self.misses.clear()
        }
        self.misses.insert(id.to_owned(), Instant::now());
        None
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Version {
    pub size: u64,
    pub modified: SystemTime,
    pub created: SystemTime,
}
impl Version {
    pub fn of(path: &Path) -> Option<Self> {
        let m = path.metadata().ok()?;
        Some(Self {
            size: m.len(),
            modified: m.modified().ok()?,
            created: m.created().ok()?,
        })
    }
    pub fn stamp(&self) -> u64 {
        self.modified
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs()
    }
}

pub(crate) fn state(
    home: &Path,
    id: &str,
    event: &str,
    stamp: u64,
) -> (&'static str, &'static str) {
    match event {
        "turn_aborted" => ("interrupted", "turn_aborted"),
        "task_started" if crate::now().saturating_sub(stamp) > 5 && writer_absent(home, id) => {
            ("interrupted", "turn_aborted")
        }
        "task_started" => ("active", "task_started"),
        "task_complete" => ("idle", "task_complete"),
        _ => ("idle", ""),
    }
}

fn writer_absent(home: &Path, id: &str) -> bool {
    let locks = home.join("thread-writer-locks");
    if !valid_id(id) || !folder(&locks) || !sqlite::local_file(&locks.join(".coordination.lock")) {
        return false;
    }
    // No creation, no writes. An ambiguous result must not interrupt a turn.
    match File::options()
        .read(true)
        .share_mode(0)
        .open(locks.join(format!("{id}.lock")))
    {
        Ok(_) => true,
        Err(e) => e.raw_os_error() == Some(2),
    }
}

/// Tail only. The first partial line is never trusted.
pub(crate) fn tail(path: &Path, cap: u64) -> Result<Vec<u8>> {
    let mut f = File::open(path).map_err(|_| "未找到历史记录")?;
    let len = f.metadata().map_err(|_| "历史记录不可用")?.len();
    let start = len.saturating_sub(cap);
    f.seek(SeekFrom::Start(start))
        .map_err(|_| "历史记录不可用")?;
    let mut buf = Vec::with_capacity((len - start) as usize);
    f.take(cap)
        .read_to_end(&mut buf)
        .map_err(|_| "历史记录不可用")?;
    if start != 0 {
        let skip = memchr::memchr(b'\n', &buf).map_or(buf.len(), |v| v + 1);
        buf.drain(..skip);
    }
    Ok(buf)
}
pub(crate) fn lifecycle(path: &Path) -> Option<(String, String)> {
    let buf = tail(path, 256 * 1024).ok()?;
    for line in buf.rsplit(|b| *b == b'\n') {
        if line.len() > 65536 || !(line.windows(5).any(|b| b == b"task_" || b == b"turn_")) {
            continue;
        }
        let Ok(r) = serde_json::from_slice::<V>(line) else {
            continue;
        };
        let p = &r["payload"];
        if r["type"] == "event_msg"
            && matches!(
                s(p, "type"),
                "task_complete" | "task_started" | "turn_aborted"
            )
        {
            return Some((s(p, "type").to_owned(), s(p, "turn_id").to_owned()));
        }
    }
    None
}
pub(crate) fn title(home: &Path, id: &str) -> Option<String> {
    let index = home.join("session_index.jsonl");
    if !sqlite::local_file(&index) {
        return None;
    }
    let buf = tail(&index, 8 * 1024 * 1024).ok()?;
    buf.rsplit(|b| *b == b'\n')
        .filter_map(|line| serde_json::from_slice::<V>(line).ok())
        .find(|r| s(r, "id") == id && !s(r, "thread_name").trim().is_empty())
        .map(|r| s(&r, "thread_name").chars().take(80).collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    const A: &str = "aaaaa111-1111-2222-3333-444444444444";
    const B: &str = "bbbbbbbb-1111-2222-3333-444444444444";
    #[test]
    fn hit_before_recursive_fallback() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let folder = home.join("sessions/2026/10/10");
        fs::create_dir_all(&folder).unwrap();
        let path = folder.join(format!("rollout-{A}.jsonl"));
        fs::write(&path, b"{}\n").unwrap();
        sqlite::fixture(&home.join("state_5.sqlite"),&[
            "create table threads(id TEXT PRIMARY KEY,cwd TEXT,updated_at INTEGER,archived INTEGER,rollout_path TEXT)",
            &format!("insert into threads values('{A}','x',22,0,'{}')",path.display().to_string().replace('\'',"''"))]);
        let mut paths = Paths::default();
        assert_eq!(paths.resolve(home, A), Some(path.clone()));
        assert!(paths.scan.is_none(), "found by DB hint, no recursive walk");
        assert_eq!(paths.resolve(home, A), Some(path));
        assert!(paths.scan.is_none());
    }
    #[test]
    fn negatives_new_files_and_moves() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let sessions = home.join("sessions");
        let archive = home.join("archived_sessions");
        fs::create_dir_all(&sessions).unwrap();
        let mut paths = Paths::default();
        assert!(paths.resolve(home, A).is_none());
        let first = paths.scan.unwrap();
        let miss = paths.misses[A];
        assert!(paths.resolve(home, A).is_none());
        assert_eq!(paths.misses[A], miss);
        assert!(paths.resolve(home, "../INVALID").is_none());
        assert!(!allowed(
            home,
            Path::new(r"\\bad.invalid\share\test.jsonl"),
            A
        ));
        let file = sessions.join(format!("rollout-{A}.jsonl"));
        fs::write(&file, b"{}\n").unwrap();
        assert_eq!(paths.resolve(home, A), Some(file.clone()));
        fs::create_dir_all(&archive).unwrap();
        let moved = archive.join(file.file_name().unwrap());
        fs::rename(file, &moved).unwrap();
        assert_eq!(paths.resolve(home, A), Some(moved));
        fs::write(
            archive.join(format!("rollout-{B}_spoof.jsonl")),
            format!("{{\"type\":\"session_meta\",\"payload\":{{\"id\":\"{A}\"}}}}\n"),
        )
        .unwrap();
        assert!(paths.resolve(home, B).is_none());
        assert_eq!(paths.scan.unwrap(), first);
    }
}
