//! Bounded, immutable reads. A token count is not a timing sample: expose
//! throughput only when the producer provides complete output item timings.
use crate::{
    copy_fields,
    files::Version,
    incremental::{edge_digest, Index, Stamp},
    json, n,
    reader::Store,
    s, sqlite, V,
};
use std::{
    collections::HashMap,
    fs::File,
    io::{Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    time::{Instant, SystemTime, UNIX_EPOCH},
};
use windows_sys::Win32::{
    Foundation::FILETIME,
    System::{
        SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX},
        Threading::GetSystemTimes,
    },
};

#[derive(Default)]
pub struct Host {
    last: Option<(u64, u64)>,
    sampled: Option<Instant>,
    cached: V,
}
fn ticks(t: FILETIME) -> u64 {
    ((t.dwHighDateTime as u64) << 32) | t.dwLowDateTime as u64
}
fn percent(total: u64, remaining: u64) -> Option<f64> {
    (total > 0 && remaining <= total)
        .then(|| ((total - remaining) as f64 * 1000.0 / total as f64).round() / 10.0)
}
impl Host {
    pub fn sample(&mut self) -> V {
        if self.sampled.is_some_and(|at| at.elapsed().as_secs() < 1) {
            return self.cached.clone();
        }
        self.sampled = Some(Instant::now());
        let mut result = json!({"sampledAt":SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis()as u64});
        let (mut idle, mut kernel, mut user) = (
            FILETIME::default(),
            FILETIME::default(),
            FILETIME::default(),
        );
        let mut status = MEMORYSTATUSEX {
            dwLength: std::mem::size_of::<MEMORYSTATUSEX>() as u32,
            ..Default::default()
        };
        // SAFETY: writable stack-owned buffers of exactly the Win32 types.
        unsafe {
            if GetSystemTimes(&mut idle, &mut kernel, &mut user) != 0 {
                let next = (ticks(idle), ticks(kernel) + ticks(user));
                if let Some((i, t)) = self.last.replace(next) {
                    if let Some(cpu) = next
                        .1
                        .checked_sub(t)
                        .zip(next.0.checked_sub(i))
                        .and_then(|(a, b)| percent(a, b))
                    {
                        result["cpuPercent"] = cpu.into()
                    }
                }
            }
            if GlobalMemoryStatusEx(&mut status) != 0 {
                if let Some(mem) = percent(status.ullTotalPhys, status.ullAvailPhys) {
                    result["memoryPercent"] = mem.into()
                }
            }
        }
        self.cached = result.clone();
        result
    }
}
fn stamp(v: &V) -> i64 {
    chrono::DateTime::parse_from_rfc3339(s(v, "timestamp"))
        .map(|d| d.timestamp_millis())
        .unwrap_or(0)
}
pub fn settings(row: &V, source: &str) -> V {
    let nested = &row["collaboration_mode"]["settings"];
    let pick = |key: &str, other: &str| {
        [s(row, key), s(row, other), s(nested, other)]
            .into_iter()
            .find(|x| !x.trim().is_empty())
            .unwrap_or("")
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .chars()
            .take(96)
            .collect::<String>()
    };
    let model = pick("model", "model");
    let effort = pick("effort", "reasoning_effort");
    let raw = row
        .get("speedTier")
        .or_else(|| row.get("serviceTier"))
        .or_else(|| row.get("service_tier"));
    let speed = match raw
        .and_then(V::as_str)
        .unwrap_or("")
        .chars()
        .filter(char::is_ascii_alphabetic)
        .collect::<String>()
        .to_ascii_lowercase()
        .as_str()
    {
        "standard" | "normal" | "default" => "standard",
        "priority" | "fast" => "fast",
        "ultrafast" => "ultrafast",
        "auto" => "auto",
        "flex" => "flex",
        _ if raw.is_some_and(V::is_null) && source == "lastTurn" => "standard",
        _ => "",
    };
    if model.is_empty() && effort.is_empty() && speed.is_empty() {
        json!({})
    } else {
        json!({"model":model,"effort":effort,"speedTier":speed,"source":source})
    }
}
fn breakdown(raw: &V) -> V {
    let count = |key: &str, other: &str| {
        raw.get(key)
            .or_else(|| raw.get(other))
            .and_then(V::as_u64)
            .filter(|v| *v < 1 << 53)
    };
    let input = count("input_tokens", "inputTokens");
    let output = count("output_tokens", "outputTokens");
    let total = count("total_tokens", "totalTokens").or_else(|| {
        input
            .zip(output)
            .map(|(a, b)| a + b)
            .filter(|x| *x < 1 << 53)
    });
    let mut row = json!({});
    for (key, v) in [
        ("inputTokens", input),
        ("outputTokens", output),
        ("totalTokens", total),
    ] {
        if let Some(x) = v {
            row[key] = x.into()
        }
    }
    row
}
#[derive(Default)]
struct Window {
    first: i64,
    last: i64,
    partial: bool,
    tool: bool,
    output: bool,
}
impl Window {
    fn output(&mut self, at: i64) {
        self.partial |= self.tool;
        self.last = self.last.max(at);
        self.output = true;
    }
    fn item(&mut self, kind: &str, start: i64, end: i64, at: i64) {
        let valid = start > 0 && end >= start && end < 100_000_000_000_000;
        match kind {
            "AgentMessage" | "Reasoning" => {
                self.partial |= !valid || (self.first == 0 && self.last > 0 && self.last < start);
                if valid {
                    self.first = if self.first == 0 {
                        start
                    } else {
                        self.first.min(start)
                    };
                    self.last = self.last.max(end)
                }
                self.output(at)
            }
            "CommandExecution" | "McpToolCall" | "WebSearch" | "DynamicToolCall"
                if self.output && !(valid && start < self.first) =>
            {
                self.tool = true
            }
            _ => (),
        }
    }
    fn finish(&mut self) -> i64 {
        let span = self.last.saturating_sub(self.first);
        let valid = self.first > 0 && self.output && !self.partial && span >= 50;
        *self = Self::default();
        if valid {
            span
        } else {
            0
        }
    }
}
#[derive(Default, Clone)]
struct Stats {
    usage: V,
    turn: V,
    applied: V,
}
// Cached facts must never retain tool payloads, prompts or filenames.
struct Fact {
    offset: u64,
    turn: String,
    at: i64,
    kind: Kind,
}
enum Kind {
    Boundary,
    Applied(V),
    Context(V),
    Item(String, i64, i64),
    Output,
    Usage {
        modern: bool,
        last: V,
        total: V,
        key: String,
    },
}
impl Fact {
    fn read(id: &str, raw: &[u8], offset: u64) -> Option<Self> {
        if raw.len() > 512 * 1024 {
            return None;
        }
        let row: V = serde_json::from_slice(raw).ok()?;
        let p = &row["payload"];
        let tag = if row["type"] == "event_msg" {
            s(p, "type")
        } else {
            s(&row, "type")
        };
        let bounded = |key: &str| {
            p[key]
                .as_str()
                .filter(|v| v.len() <= 256)
                .unwrap_or_default()
                .to_string()
        };
        let kind = match tag {
            "task_started" | "task_complete" | "turn_aborted" => Kind::Boundary,
            "thread_settings_applied" if p["thread_id"] == id => {
                Kind::Applied(settings(&p["thread_settings"], "saved"))
            }
            "turn_context" => Kind::Context(settings(p, "lastTurn")),
            "item_completed" => {
                let name = s(&p["item"], "type");
                if !matches!(
                    name,
                    "AgentMessage"
                        | "Reasoning"
                        | "CommandExecution"
                        | "McpToolCall"
                        | "WebSearch"
                        | "DynamicToolCall"
                ) {
                    return None;
                }
                Kind::Item(
                    name.to_owned(),
                    n(p, "started_at_ms"),
                    n(p, "completed_at_ms"),
                )
            }
            "response_item"
                if matches!(
                    s(p, "type"),
                    "reasoning" | "function_call" | "custom_tool_call" | "web_search_call"
                ) || (p["type"] == "message" && p["role"] == "assistant") =>
            {
                Kind::Output
            }
            "token_usage_record" | "token_count" => {
                let modern = tag == "token_usage_record";
                if modern
                    && [s(p, "thread_id"), s(p, "session_id")]
                        .into_iter()
                        .find(|k| !k.is_empty())
                        .is_some_and(|owner| owner != id)
                {
                    return None;
                }
                let last = breakdown(if modern {
                    &p["usage"]
                } else {
                    &p["info"]["last_token_usage"]
                });
                let total = breakdown(if modern {
                    &p["thread_token_usage"]
                } else {
                    &p["info"]["total_token_usage"]
                });
                Kind::Usage {
                    modern,
                    last,
                    total,
                    key: bounded("response_id"),
                }
            }
            _ => return None,
        };
        Some(Self {
            offset,
            turn: bounded("turn_id"),
            at: stamp(&row),
            kind,
        })
    }
}
fn scan(records: &[Fact], partial: bool) -> Stats {
    let modern = records
        .iter()
        .any(|r| matches!(r.kind, Kind::Usage { modern: true, .. }));
    let mut w = Window {
        partial,
        ..Window::default()
    };
    let mut usage = json!({});
    let mut latest = json!({});
    let mut turn = json!({});
    let mut applied = json!({});
    let mut timings = std::collections::VecDeque::new();
    let mut current = "";
    for record in records {
        let tid = record.turn.as_str();
        if let Kind::Applied(value) = &record.kind {
            applied = value.clone();
            continue;
        }
        if !tid.is_empty() && tid != current {
            w = Window {
                partial: w.partial && current.is_empty(),
                ..Window::default()
            };
            current = tid;
        }
        match &record.kind {
            Kind::Boundary => w = Window::default(),
            Kind::Context(value) => {
                turn = value.clone();
                if !tid.is_empty() && turn.get("model").is_some() {
                    turn["turnId"] = tid.into()
                }
            }
            Kind::Item(kind, start, end) => w.item(kind, *start, *end, record.at),
            Kind::Output => w.output(record.at),
            Kind::Usage {
                modern: own,
                last,
                total,
                key,
            } if *own == modern => {
                if total.get("totalTokens").is_some() {
                    usage = total.clone();
                    usage["usageSource"] = if modern { "rollout" } else { "legacy" }.into();
                }
                if last.as_object().is_none_or(|v| v.is_empty()) {
                    continue;
                }
                let mut duration = w.finish();
                if !key.is_empty() {
                    if duration > 0 {
                        timings.push_back((key, duration));
                        if timings.len() > 48 {
                            timings.pop_front();
                        }
                    } else if let Some((_, d)) = timings.iter().rev().find(|(k, _)| *k == key) {
                        duration = *d;
                    }
                }
                latest = json!({});
                if record.at > 0 {
                    latest["latestResponseAt"] = record.at.into()
                }
                if duration > 0 && n(last, "outputTokens") > 0 {
                    let rate =
                        (n(last, "outputTokens") as f64 * 10000. / duration as f64).round() / 10.;
                    if rate < 1e6 {
                        latest["outputTokensPerSecond"] = rate.into()
                    }
                }
            }
            _ => (),
        }
    }
    copy_fields(
        &latest,
        &mut usage,
        &["latestResponseAt", "outputTokensPerSecond"],
    );
    Stats {
        usage,
        turn,
        applied,
    }
}
const MAX_TAIL: u64 = 4 * 1024 * 1024;
const MAX_FACTS: usize = 3072;
const HOT: usize = 6;

struct Anchor {
    offset: u64,
    size: usize,
    digest: [u8; 32],
}
impl Anchor {
    fn valid(&self, f: &mut File) -> bool {
        if self.size > 8192 {
            return false;
        }
        let mut data = vec![0; self.size];
        f.seek(SeekFrom::Start(self.offset)).is_ok()
            && f.read_exact(&mut data).is_ok()
            && hash(&data) == self.digest
    }
}
fn hash(data: &[u8]) -> [u8; 32] {
    use sha2::{Digest, Sha256};
    Sha256::digest(data).into()
}
struct Hint {
    edges: [u8; 32],
    end: u64,
    skip: bool,
    source: Stamp,
    records: Vec<Fact>,
    anchors: [Option<Anchor>; 3],
}
struct Entry {
    seen: Instant,
    path: PathBuf,
    version: Stamp,
    hint: Option<Hint>,
    data: Stats,
}
#[derive(PartialEq, Eq)]
struct DbState {
    path: PathBuf,
    main: Version,
    wal: Option<Version>,
}
impl DbState {
    fn read(store: &Store) -> Option<Self> {
        let path = sqlite::state_path(&store.home)?;
        let main = Version::of(&path)?;
        let wal_path = path.with_extension("sqlite-wal");
        let wal = sqlite::local_file(&wal_path)
            .then(|| Version::of(&wal_path))
            .flatten();
        Some(Self { path, main, wal })
    }
}
fn read_telemetry(
    path: &Path,
    id: &str,
    mut file: File,
    version: Stamp,
    old: Option<Hint>,
) -> crate::Result<(Entry, u64)> {
    let floor = version.size.saturating_sub(MAX_TAIL);
    let previous = old.filter(|hint| {
        hint.source.id == version.id
            && hint.source.size < version.size
            && hint.end >= floor
            && edge_digest(&mut file, hint.source.size).ok() == Some(hint.edges)
            && hint
                .anchors
                .iter()
                .flatten()
                .all(|guard| guard.valid(&mut file))
    });
    let (begin, skip, mut anchors, mut records) = match previous {
        Some(hint) => (hint.end, hint.skip, hint.anchors, hint.records),
        None => (floor, floor != 0, [None, None, None], Vec::new()),
    };
    records.retain(|r| floor == 0 || r.offset > floor);
    for a in &mut anchors {
        if a.as_ref().is_some_and(|a| a.offset < floor) {
            *a = None
        }
    }
    let edges = edge_digest(&mut file, version.size)?;
    let size = version.size - begin;
    let mut data = vec![0; size as usize];
    file.seek(SeekFrom::Start(begin))
        .map_err(|_| "读取指标失败")?;
    file.read_exact(&mut data).map_err(|_| "指标记录变化中")?;
    let mut pos = 0;
    let mut skipping = skip;
    while let Some(end) = memchr::memchr(b'\n', &data[pos..]).map(|i| pos + i) {
        let raw = &data[pos..end];
        if !skipping {
            if let Some(fact) = Fact::read(id, raw, begin + pos as u64) {
                let slot = match fact.kind {
                    Kind::Usage { .. } => Some(0),
                    Kind::Applied(_) => Some(1),
                    Kind::Context(_) => Some(2),
                    _ => None,
                };
                if let Some(i) = slot {
                    anchors[i] = Some(Anchor {
                        offset: fact.offset,
                        size: raw.len(),
                        digest: hash(raw),
                    });
                }
                records.push(fact);
            }
        }
        skipping = false;
        pos = end + 1;
    }
    // Leave a partial line for the next append. For an oversized item we
    // can skip its suffix until the next newline, without retaining bytes.
    if skipping || data.len() - pos > 512 * 1024 {
        pos = data.len();
        skipping = true;
    }
    Index::matches(&mut file, path, version, edges)?;
    let result = scan(&records, floor != 0);
    let hint = (records.len() <= MAX_FACTS).then_some(Hint {
        source: version,
        end: begin + pos as u64,
        skip: skipping,
        edges,
        records,
        anchors,
    });
    Ok((
        Entry {
            path: path.to_path_buf(),
            data: result,
            hint,
            version,
            seen: Instant::now(),
        },
        size,
    ))
}
#[derive(Default)]
pub struct Cache {
    entries: HashMap<String, Entry>,
    database: HashMap<String, (DbState, i64)>,
    #[cfg(test)]
    scanned: u64,
    #[cfg(test)]
    db_reads: u64,
}
impl Cache {
    // The steady path touches only metadata. Any replacement, same-size
    // rewrite or truncated source bypasses the append hint, as does a
    // changed usage/settings anchor in a file that grew in place.
    fn current(&mut self, path: &Path, id: &str) -> crate::Result<Entry> {
        let file = File::open(path).map_err(|_| "无法打开统计记录")?;
        let version = crate::incremental::stamp(&file)?;
        let prior = self.entries.remove(id).filter(|entry| entry.path == path);
        if prior.as_ref().is_some_and(|v| v.version == version) {
            return Ok(prior.unwrap());
        }
        let (next, _bytes) =
            read_telemetry(path, id, file, version, prior.and_then(|entry| entry.hint))?;
        #[cfg(test)]
        {
            self.scanned += _bytes;
        }
        Ok(next)
    }
    pub fn read(&mut self, store: &Store, id: &str, include: bool) -> V {
        let path = store.path(id);
        if path.is_none() {
            self.entries.remove(id);
        }
        let entry = path
            .as_ref()
            .and_then(|p| self.current(p, id).or_else(|_| self.current(p, id)).ok());
        let mut stats = entry.as_ref().map(|e| e.data.clone()).unwrap_or_default();
        if stats.usage["usageSource"] != "rollout" {
            let version = DbState::read(store);
            let cached = self
                .database
                .get(id)
                .filter(|(v, _)| Some(v) == version.as_ref());
            let total = if let Some((_, known)) = cached {
                Some(*known)
            } else if let Some(v) = version {
                #[cfg(test)]
                {
                    self.db_reads += 1;
                }
                let result = sqlite::usage(&store.home, id);
                if let Some(total) = result {
                    if self.database.len() >= 48 {
                        self.database.clear()
                    }
                    self.database.insert(id.to_owned(), (v, total));
                } else {
                    self.database.remove(id);
                }
                result
            } else {
                self.database.remove(id);
                None
            };
            if let Some(total) = total.filter(|t| *t > n(&stats.usage, "totalTokens")) {
                let mut usage = json!({"totalTokens":total,"usageSource":"local-db"});
                copy_fields(
                    &stats.usage,
                    &mut usage,
                    &["latestResponseAt", "outputTokensPerSecond"],
                );
                stats.usage = usage;
            }
        }
        if let Some(mut e) = entry {
            e.seen = Instant::now();
            if self.entries.len() >= 48 {
                if let Some(key) = self
                    .entries
                    .iter()
                    .min_by_key(|(_, e)| e.seen)
                    .map(|(k, _)| k.to_string())
                {
                    self.entries.remove(&key);
                }
            }
            if e.hint.is_some() {
                let retained = self
                    .entries
                    .values_mut()
                    .filter(|e| e.hint.is_some())
                    .collect::<Vec<_>>();
                if retained.len() >= HOT {
                    if let Some(old) = retained.into_iter().min_by_key(|e| e.seen) {
                        old.hint = None
                    }
                }
            }
            self.entries.insert(id.to_owned(), e);
        }
        let mut result = json!({"usage":stats.usage});
        if include {
            result["queueSettings"] = if stats.applied.get("model").is_some() {
                stats.applied
            } else {
                stats.turn.clone()
            };
            result["turnSettings"] = stats.turn
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, io::Write};
    const T: &str = "bbbbbbbb-1111-2222-3333-1234567890ab";
    fn bytes(v: V) -> Vec<u8> {
        let mut raw = serde_json::to_vec(&v).unwrap();
        raw.push(b'\n');
        raw
    }
    fn counter(total: i64) -> Vec<u8> {
        bytes(
            json!({"type":"event_msg","payload":{"type":"token_usage_record","thread_id":T,
            "thread_token_usage":{"total_tokens":total},"usage":{"output_tokens":100}}}),
        )
    }
    fn fixture() -> (tempfile::TempDir, PathBuf, Store) {
        let root = tempfile::tempdir().unwrap();
        let dir = root.path().join("sessions");
        fs::create_dir(&dir).unwrap();
        let path = dir.join(format!("rollout-{T}.jsonl"));
        let store = Store::new(root.path().into());
        (root, path, store)
    }
    fn append(path: &Path, raw: &[u8]) {
        File::options()
            .create(true)
            .append(true)
            .open(path)
            .unwrap()
            .write_all(raw)
            .unwrap()
    }
    #[test]
    fn long_task_idle_append_partial_and_tokens_match_cold_read() {
        let (_dir, path, store) = fixture();
        let mut cache = Cache::default();
        let filler = bytes(json!({"type":"note","payload":{"x":"*".repeat(65536)}}));
        let mut initial = filler.repeat(72);
        initial.extend(bytes(
            json!({"type":"event_msg","payload":{"type":"task_started","turn_id":"t"}}),
        ));
        initial.extend(bytes(
            json!({"type":"turn_context","payload":{"model":"r1","turn_id":"t","effort":"low"}}),
        ));
        initial.extend(counter(123));
        fs::write(&path, &initial).unwrap();
        let first = cache.read(&store, T, true);
        assert_eq!(first["usage"]["totalTokens"], 123);
        assert_eq!(first["turnSettings"]["model"], "r1");
        assert_eq!(cache.scanned, MAX_TAIL);
        assert_eq!(cache.read(&store, T, true), first);
        assert_eq!(cache.scanned, MAX_TAIL);
        assert_eq!(cache.db_reads, 0);
        let mut extra = bytes(
            json!({"type":"event_msg","payload":{"type":"item_completed","turn_id":"t","started_at_ms":1000,"completed_at_ms":1500,"item":{"type":"AgentMessage"}}}),
        );
        extra.extend(counter(456));
        append(&path, &extra);
        let changed = cache.read(&store, T, true);
        assert_eq!(changed["usage"]["totalTokens"], 456);
        assert_eq!(changed["usage"]["outputTokensPerSecond"], 200.);
        assert_eq!(changed, Cache::default().read(&store, T, true));
        let suffix = cache.scanned - MAX_TAIL;
        assert_eq!(suffix, extra.len() as u64);
        println!("telemetry: cold {MAX_TAIL} bytes, idle 0 bytes, parsed append {suffix} bytes plus bounded validation samples");
        let partial =
            bytes(json!({"type":"turn_context","payload":{"model":"模型😀","turn_id":"t2"}}));
        let split = partial.iter().position(|b| *b == 0xf0).unwrap() + 1;
        append(&path, &partial[..split]);
        assert_eq!(cache.read(&store, T, true), changed);
        append(&path, &partial[split..]);
        let fresh = cache.read(&store, T, true);
        assert_eq!(fresh["turnSettings"]["model"], "模型😀");
        assert_eq!(fresh, Cache::default().read(&store, T, true));
        let token = counter(712);
        append(&path, &token[..token.len() - 1]);
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 456);
        append(&path, b"\n");
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 712);
    }
    #[test]
    fn truncation_rotation_and_rewritten_counter_reset_the_stats() {
        let (_dir, path, store) = fixture();
        let mut cache = Cache::default();
        let padding = bytes(json!({"type":"note","payload":{"x":"-".repeat(2048)}}));
        let source = [padding.clone(), counter(111), padding.clone()].concat();
        fs::write(&path, &source).unwrap();
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 111);
        let changed = [
            padding.clone(),
            counter(222),
            padding.clone(),
            padding.clone(),
        ]
        .concat();
        fs::write(&path, &changed).unwrap();
        assert_eq!(
            cache.read(&store, T, false)["usage"]["totalTokens"],
            222,
            "same edges, rewritten usage in the middle"
        );
        fs::write(&path, counter(333)).unwrap();
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 333);
        fs::rename(&path, path.with_extension("old")).unwrap();
        fs::write(&path, counter(444)).unwrap();
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 444);
        fs::write(&path, b"unfinished").unwrap();
        assert!(cache.read(&store, T, false)["usage"]
            .get("totalTokens")
            .is_none());
    }
    #[test]
    fn fallback_database_is_not_requeried_while_stable_or_mixed_with_stale_breakdown() {
        let (dir, path, store) = fixture();
        let db = dir.path().join("state_5.sqlite");
        sqlite::fixture(
            &db,
            &[
                "CREATE TABLE threads(id TEXT PRIMARY KEY,tokens_used INTEGER)",
                &format!("INSERT INTO threads VALUES('{T}',77)"),
            ],
        );
        fs::write(&path,bytes(json!({"type":"event_msg","payload":{"type":"token_count","info":{"total_token_usage":{"input_tokens":2,"output_tokens":3}}}}))).unwrap();
        let mut cache = Cache::default();
        let first = cache.read(&store, T, false);
        assert_eq!(
            first["usage"],
            json!({"totalTokens":77,"usageSource":"local-db"})
        );
        assert_eq!(cache.read(&store, T, false), first);
        assert_eq!(cache.db_reads, 1);
        sqlite::fixture(
            &dir.path().join("state_6.sqlite"),
            &[
                "CREATE TABLE threads(id TEXT PRIMARY KEY,tokens_used INTEGER)",
                &format!("INSERT INTO threads VALUES('{T}',123)"),
            ],
        );
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 123);
        assert_eq!(cache.db_reads, 2);
        fs::rename(&path, path.with_extension("moved")).unwrap();
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 123);
        assert_eq!(cache.db_reads, 2);
        fs::rename(path.with_extension("moved"), &path).unwrap();
        append(&path, &counter(900));
        assert_eq!(cache.read(&store, T, false)["usage"]["totalTokens"], 900);
        assert_eq!(cache.db_reads, 2);
    }
}
