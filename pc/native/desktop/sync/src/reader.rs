use crate::{
    files::{self, Version},
    history,
    incremental::Index,
    json, list, lock, rich, row, s, sqlite, valid_id, valid_key,
    window::{Cursor, Window},
    Result, V,
};
use std::{
    collections::{HashMap, VecDeque},
    fs::File,
    io::{BufRead, BufReader, Read},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

#[derive(Clone)]
pub(crate) struct Request {
    pub thread: String,
    pub anchor: String,
    pub native: bool,
    pub rollout: bool,
    pub limit: usize,
    pub text: bool,
    pub inclusive: bool,
}
impl Request {
    pub fn parse(packet: &V) -> Result<Self> {
        let thread = s(packet, "threadId");
        let cursor = s(packet, "beforeMessageId");
        if !valid_id(thread) || (!cursor.is_empty() && !valid_key(cursor, 512)) {
            return Err("读取任务编号或历史游标无效");
        }
        let native = cursor.starts_with("native:");
        let anchor = cursor
            .strip_prefix("rollout:")
            .or_else(|| cursor.strip_prefix("native:"))
            .unwrap_or(cursor);
        if !cursor.is_empty() && anchor.is_empty() {
            return Err("历史游标无效");
        }
        Ok(Self {
            thread: thread.into(),
            anchor: anchor.into(),
            native,
            rollout: cursor.starts_with("rollout:"),
            limit: packet["limit"].as_u64().unwrap_or(15).clamp(1, 15) as usize,
            text: packet["historyMode"] == "text",
            inclusive: false,
        })
    }
    pub fn recent(thread: &str) -> Self {
        Self {
            thread: thread.into(),
            anchor: String::new(),
            native: false,
            rollout: false,
            limit: 15,
            text: true,
            inclusive: false,
        }
    }
}
#[derive(Default)]
struct Reader {
    path: PathBuf,
    index: Index,
    window: Window,
    meta: V,
}
pub(crate) struct Page {
    pub data: V,
    pub version: Option<Version>,
    pub reset: bool,
    pub bytes_read: u64,
    pub pub_bytes: u64,
}
struct Readers(VecDeque<(String, Arc<Mutex<Reader>>)>);
impl Readers {
    fn get(&mut self, key: &str) -> Arc<Mutex<Reader>> {
        let value = self
            .0
            .iter()
            .position(|(id, _)| *id == key)
            .and_then(|i| self.0.remove(i))
            .map(|v| v.1)
            .unwrap_or_default();
        self.0.push_back((key.to_owned(), value.clone()));
        while self.0.len() > 12 {
            self.0.pop_front();
        }
        value
    }
}
type ActivityId = (String, String, String);
#[derive(Default)]
pub(crate) struct Details {
    rows: HashMap<ActivityId, (Instant, V)>,
    order: VecDeque<ActivityId>,
}
impl Details {
    pub fn remember(&mut self, thread: &str, row: &mut V, d: &V) {
        let turn = s(row, "turnId");
        let id = s(row, "id");
        if !d.is_object() || !valid_key(turn, 160) || !valid_key(id, 160) {
            return;
        }
        let key = (thread.to_owned(), turn.to_owned(), id.to_owned());
        if self.rows.contains_key(&key) {
            self.order.retain(|x| x != &key)
        }
        self.rows.insert(key.clone(), (Instant::now(), d.clone()));
        self.order.push_back(key);
        while self.order.len() > 2048 {
            if let Some(old) = self.order.pop_front() {
                self.rows.remove(&old);
            }
        }
        row["activityDetailVersion"] = 1.into();
    }
    pub fn get(&self, thread: &str, turn: &str, id: &str) -> Option<V> {
        let (stamp, data) = self.rows.get(&(thread.into(), turn.into(), id.into()))?;
        (stamp.elapsed() < Duration::from_secs(1800)).then(|| data.clone())
    }
}
pub(crate) struct Store {
    pub home: PathBuf,
    recent: Mutex<Option<(Instant, Vec<V>)>>,
    paths: Mutex<files::Paths>,
    readers: Mutex<Readers>,
    pub details: Mutex<Details>,
}
impl Store {
    pub fn new(home: PathBuf) -> Self {
        Self {
            home,
            recent: Mutex::default(),
            paths: Mutex::default(),
            readers: Mutex::new(Readers(VecDeque::new())),
            details: Mutex::default(),
        }
    }
    pub fn recent(&self) -> Vec<(V, PathBuf)> {
        if !files::local_root(&self.home) {
            return vec![];
        }
        let mut cached = lock(&self.recent);
        if cached
            .as_ref()
            .is_none_or(|(time, _)| time.elapsed().as_secs() >= 4)
        {
            if let Ok(rows) = sqlite::recent(&self.home) {
                *cached = Some((Instant::now(), rows))
            }
        }
        let Some((_, rows)) = cached.as_ref() else {
            return vec![];
        };
        rows.iter()
            .filter_map(|raw| {
                let id = s(raw, "id");
                let hint = PathBuf::from(s(raw, "path"));
                let path = if files::allowed(&self.home, &hint, id) && files::owned(&hint, id) {
                    hint
                } else {
                    lock(&self.paths).cached(&self.home, id)?
                };
                Some((crate::catalog::normalize(raw), path))
            })
            .take(32)
            .collect()
    }
    pub fn path(&self, id: &str) -> Option<PathBuf> {
        lock(&self.paths).resolve(&self.home, id)
    }
    pub fn read(&self, req: &Request, meta: &V) -> Result<Page> {
        let path = self.path(&req.thread).ok_or("没有可用的本地历史")?;
        let reader = lock(&self.readers).get(&req.thread);
        let mut reader = lock(&reader);
        let previous = !reader.path.as_os_str().is_empty();
        let changed = reader.path != path;
        if changed {
            *reader = Reader {
                path: path.clone(),
                ..Reader::default()
            }
        }
        let mut result = Err("历史记录变化中，请刷新");
        for _ in 0..2 {
            result = reader.page(self, req, meta, previous && changed);
            if result.is_ok() {
                break;
            }
            // A file can grow between the handle stamp and the end of a
            // reverse read. Keep a good index for the next append retry.
        }
        result
    }
    pub fn preview(&self, id: &str) -> Option<V> {
        let path = self.path(id)?;
        let raw = files::tail(&path, 512 * 1024).ok()?;
        for line in raw.rsplit(|x| *x == b'\n') {
            if line.is_empty() || line.len() > 128 * 1024 {
                continue;
            }
            let Ok(record) = serde_json::from_slice::<V>(line) else {
                continue;
            };
            let p = &record["payload"];
            if !matches!(s(p, "type"), "message" | "agent_message") {
                continue;
            }
            let Ok(Some(r)) =
                row::decode(line, &path, 0, &mut |b, pos| rich::policy(&path, b, pos))
            else {
                continue;
            };
            let visible = &r["visible"];
            let role = s(visible, "role");
            if matches!(role, "user" | "assistant") && !s(visible, "text").is_empty() {
                return Some(
                    json!({"role":role,"text":s(visible,"text").chars().take(2048).collect::<String>()}),
                );
            }
        }
        None
    }
}
fn source_meta(path: &Path, home: &Path, id: &str) -> V {
    let mut meta = sqlite::rows(home, true, Some(id))
        .ok()
        .and_then(|v| v.into_iter().next())
        .unwrap_or_else(|| json!({"id":id}));
    if s(&meta, "name").trim().is_empty() {
        if let Some(title) = files::title(home, id) {
            meta["name"] = title.into()
        }
    }
    if s(&meta, "cwd").is_empty() {
        if let Ok(mut lines) = File::open(path).map(|f| BufReader::new(f.take(512 * 1024)).lines())
        {
            if let Some(Ok(line)) = lines.next() {
                if let Ok(first) = serde_json::from_str::<V>(&line) {
                    if first["type"] == "session_meta" {
                        meta["cwd"] = s(&first["payload"], "cwd").into()
                    }
                }
            }
        }
    }
    crate::catalog::normalize(&meta)
}

impl Reader {
    fn page(&mut self, store: &Store, req: &Request, meta: &V, path_reset: bool) -> Result<Page> {
        let path = &self.path;
        let id = &req.thread;
        if !files::allowed(&store.home, path, id) {
            return Err("历史记录已移动");
        }
        let mut file = File::open(path).map_err(|_| "无法读取任务历史")?;
        let version = Version::of(path).ok_or("任务已移动")?;
        let prior = self.index.size() > 0;
        let change = self.index.refresh(&mut file, path)?;
        if change.reset {
            self.window = Window::default();
            self.meta = if s(meta, "id") == id {
                meta.clone()
            } else {
                source_meta(path, &store.home, id)
            };
        }
        if !self.meta.is_object() {
            self.meta = source_meta(path, &store.home, id)
        }
        if s(meta, "id") == id {
            crate::copy_fields(
                meta,
                &mut self.meta,
                &["cwd", "title", "preview", "archived"],
            )
        }
        let mut policy = |bytes: &[u8], pos: u64| rich::policy(path, bytes, pos);
        let mut view = Cursor::new(&mut self.window, &self.index, &file, path, &mut policy);
        let args = json!({"before":req.anchor,"limit":req.limit,"textHistory":req.text,"includeAnchor":req.inclusive});
        let mut page = history::page(&mut view, &args)?;
        let mut data = page["page"].take();
        if let Some(m) = data["messages"].as_array_mut() {
            let mut details = lock(&store.details);
            for row in m {
                let metadata = &page["details"][s(row, "id")];
                details.remember(id, row, metadata);
            }
        }
        let settings = self.window.settings(&self.index, &file)?;
        self.index.validate(&mut file, path)?;
        let version = Version {
            size: self.index.size(),
            modified: self.index.modified().ok_or("任务已移动")?,
            ..version
        };
        crate::copy_fields(
            &self.meta,
            &mut data,
            &["id", "cwd", "title", "preview", "archived"],
        );
        crate::copy_fields(
            &settings,
            &mut data,
            &["model", "effort", "permissionMode", "serviceTier"],
        );
        let stamp = version.stamp();
        let (state, event) = files::state(&store.home, id, s(&data, "rolloutEvent"), stamp);
        if event == "turn_aborted" && s(&data, "rolloutEvent") == "task_started" {
            data["inferredAbort"] = true.into();
            data["completedTurnId"] = data["activeTurnId"].clone();
            data["activeTurnId"] = "".into();
        }
        data["id"] = id.as_str().into();
        data["updatedAt"] = stamp.into();
        data["status"] = state.into();
        data["rolloutEvent"] = event.into();
        data["statusSource"] = "local-history".into();
        data["statusEvent"] = event.into();
        data["statusObservedAt"] = crate::now().into();
        if !req.anchor.is_empty() && data["historyCursorStale"] == true {
            data["messages"] = json!([]);
        }
        let bytes_read = page["bytesRead"].as_u64().unwrap_or_default();
        Ok(Page {
            data,
            version: Some(version),
            reset: path_reset || (prior && change.reset),
            bytes_read,
            pub_bytes: change.scanned,
        })
    }
}

pub(crate) fn paginate(mut page: V, req: &Request, has_more: bool) -> V {
    let mut messages = if let V::Array(m) = page["messages"].take() {
        m
    } else {
        Vec::new()
    };
    let anchor = if !req.anchor.is_empty() {
        messages.iter().position(|m| {
            m["id"] == req.anchor || list(m, "aliases").iter().any(|x| *x == req.anchor)
        })
    } else {
        Some(messages.len())
    };
    let mut more = false;
    let mut gap = String::new();
    let mut keep: Vec<V> = Vec::new();
    if let Some(end) = anchor {
        messages.truncate(end + usize::from(req.inclusive));
        let initial = messages.first().map(|m| s(m, "id").to_string());
        let mut budget = crate::budget::Budget::new(req.limit, req.anchor.is_empty());
        for m in messages.into_iter().rev() {
            if req.text {
                match budget.accept(&m) {
                    crate::budget::Accept::End => {
                        more = true;
                        break;
                    }
                    crate::budget::Accept::Skip => {
                        if gap.is_empty() {
                            if let Some(last) = keep.last() {
                                gap = s(last, "id").into()
                            }
                        }
                        continue;
                    }
                    crate::budget::Accept::Keep => (),
                }
            } else if keep.len() >= req.limit {
                more = true;
                break;
            }
            keep.push(m);
        }
        keep.reverse();
        more |= has_more || initial.as_deref() != keep.first().map(|m| s(m, "id"));
    }
    if req.text && req.anchor.is_empty() {
        page["contextCursor"] =
            if !gap.is_empty() && keep.first().is_some_and(|m| s(m, "id") != gap) {
                format!("native:{gap}")
            } else {
                String::new()
            }
            .into();
    }
    page["historyCursor"] = if more && !keep.is_empty() {
        format!("native:{}", s(&keep[0], "id"))
    } else {
        String::new()
    }
    .into();
    page["historyCursorStale"] = anchor.is_none().into();
    page["hasMoreBefore"] = more.into();
    page["updateMode"] = if req.anchor.is_empty() {
        "latest"
    } else {
        "older"
    }
    .into();
    page["messages"] = keep.into();
    page
}

fn owns(row: &V, key: &str) -> bool {
    !key.is_empty() && (s(row, "id") == key || list(row, "aliases").iter().any(|v| v == key))
}
fn related(a: &V, b: &V) -> bool {
    owns(a, s(b, "id"))
        || list(b, "aliases")
            .iter()
            .filter_map(V::as_str)
            .any(|k| owns(a, k))
}
/// Live rows can push an existing page beyond the handset's budget. Re-clip
/// after weaving, retaining the namespace of the history row we actually kept.
/// Otherwise e.g. adding one new assistant body to 15 persisted bodies either
/// shows 16 or silently drops a body on the next "load older" request.
pub(crate) fn merge(mut live: V, local: &V, req: &Request) -> V {
    if local["hasMoreBefore"] == true || s(&live, "historyCursor").is_empty() {
        live["hasMoreBefore"] = local["hasMoreBefore"].clone();
        live["historyCursor"] = local["historyCursor"].clone();
    }
    let native_keys = list(&live, "messages")
        .iter()
        .map(|m| {
            let mut v = json!({"id":m["id"]});
            if let Some(aliases) = m.get("aliases") {
                v["aliases"] = aliases.clone()
            }
            v
        })
        .collect::<Vec<_>>();
    let merged = crate::merge::timeline(live, local);
    if !req.anchor.is_empty() || req.inclusive {
        return merged;
    }
    let earlier = merged["hasMoreBefore"] == true;
    let original = s(&merged, "historyCursor").to_owned();
    let native_gap = s(&merged, "contextCursor").to_owned();
    let mut data = paginate(merged, req, earlier);
    let items = list(&data, "messages");
    let Some(first) = items.first() else {
        return data;
    };
    let disk = list(local, "messages");
    let gap = [
        s(local, "contextCursor"),
        &native_gap,
        s(&data, "contextCursor"),
    ];
    let context = items.iter().skip(1).rev().find_map(|m| {
        gap.iter()
            .find(|key| key.split_once(':').is_some_and(|(_, id)| owns(m, id)))
            .map(|link| {
                disk.iter()
                    .find(|row| related(row, m))
                    .map(|row| format!("rollout:{}", s(row, "id")))
                    .unwrap_or_else(|| (*link).to_owned())
            })
    });
    if data["hasMoreBefore"] == true {
        let persisted = disk.iter().position(|row| related(row, first));
        let cursor = match persisted {
            Some(i) if i > 0 || local["hasMoreBefore"] == true || !earlier => {
                format!("rollout:{}", s(&disk[i], "id"))
            }
            _ => native_keys
                .iter()
                .find(|row| related(row, first))
                .map(|row| format!("native:{}", s(row, "id")))
                .or_else(|| original.starts_with("native:").then_some(original))
                .unwrap_or_else(|| format!("native:{}", s(first, "id"))),
        };
        data["historyCursor"] = cursor.into()
    }
    if let Some(cursor) = context {
        data["contextCursor"] = cursor.into()
    }
    data
}
pub(crate) fn project(data: &mut V, mapper: Option<&crate::ResourceMapper>) {
    let thread = s(data, "id").to_owned();
    if let Some(rows) = data["messages"].as_array_mut() {
        for row in rows {
            rich::project(&thread, row, mapper);
        }
    }
}
