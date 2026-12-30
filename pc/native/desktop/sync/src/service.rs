//! Read-only bridge actor. All blocking I/O, projections and CPU-heavy
//! scans are dispatched to the blocking pool. No connection owns a writer.
use crate::{
    catalog, copy_fields,
    files::{self, Version},
    json, list, lock, metrics, n, native, now,
    reader::{self, Page, Request, Store},
    s, sqlite,
    state::{self, Delivery, State},
    valid_id, valid_key, ResourceMapper, Result, Rpc, V,
};
use std::{
    collections::HashMap,
    future::Future,
    path::PathBuf,
    pin::Pin,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex, Weak,
    },
    time::{Duration, Instant},
};
use tokio::{
    sync::{mpsc, Semaphore},
    task::spawn_blocking,
    time::{sleep, timeout},
};

pub type FrameMapper = Arc<dyn Fn(V) -> V + Send + Sync>;
pub type SettingsProbe =
    Arc<dyn Fn(String) -> Pin<Box<dyn Future<Output = Option<V>> + Send>> + Send + Sync>;
type Output = mpsc::Sender<(String, V)>;
pub fn handles(kind: &str) -> bool {
    matches!(
        kind,
        "codex_snapshot_request"
            | "codex_metrics_request"
            | "codex_watch"
            | "codex_thread_request"
            | "codex_thread_read_cancel"
            | "codex_activity_detail_request"
    )
}
#[derive(Clone)]
pub struct Service(Arc<Inner>);
struct CatalogRead {
    read_at: Instant,
    archived: bool,
    fallback: bool,
    revision: u64,
    generation: u64,
    rows: Vec<V>,
}
struct Inner {
    store: Arc<Store>,
    session: String,
    state: Mutex<State>,
    features: Mutex<V>,
    rpc: Mutex<Option<Rpc>>,
    mapper: Mutex<Option<ResourceMapper>>,
    frames: Mutex<Option<FrameMapper>>,
    probe: Mutex<Option<SettingsProbe>>,
    desktop: Mutex<Option<crate::DesktopProbe>>,
    host: Mutex<metrics::Host>,
    cache: Arc<Mutex<metrics::Cache>>,
    settings: Mutex<HashMap<String, (Instant, V)>>,
    catalog_busy: AtomicBool,
    actor: mpsc::Sender<(String, V)>,
    overflow: AtomicBool,
    read_slots: Semaphore,
    query: tokio::sync::Mutex<Option<CatalogRead>>,
    server_generation: AtomicU64,
    output: Output,
    bytes: AtomicU64,
    scans: AtomicU64,
    pages: AtomicU64,
}

struct Preview<'a> {
    peer: &'a str,
    id: &'a str,
    thread: &'a str,
    ticket: u64,
    revision: u64,
    sequence: u64,
    frames: bool,
    start: tokio::time::Instant,
}

impl Service {
    pub fn new(home: PathBuf, output: Output) -> Self {
        let (tx, rx) = mpsc::channel(512);
        let mut host = metrics::Host::default();
        host.sample();
        let inner = Arc::new(Inner {
            store: Arc::new(Store::new(home)),
            session: state::session(),
            state: Mutex::default(),
            features: Mutex::new(json!({})),
            rpc: Mutex::default(),
            mapper: Mutex::default(),
            frames: Mutex::default(),
            probe: Mutex::default(),
            desktop: Mutex::default(),
            host: Mutex::new(host),
            cache: Arc::default(),
            settings: Mutex::default(),
            catalog_busy: AtomicBool::new(false),
            actor: tx,
            overflow: AtomicBool::new(false),
            read_slots: Semaphore::new(8),
            query: tokio::sync::Mutex::new(None),
            server_generation: AtomicU64::new(0),
            output,
            bytes: AtomicU64::new(0),
            scans: AtomicU64::new(0),
            pages: AtomicU64::new(0),
        });
        tokio::spawn(worker(Arc::downgrade(&inner), rx));
        tokio::spawn(desktop_worker(Arc::downgrade(&inner)));
        Self(inner)
    }
    pub fn set_rpc(&self, rpc: Rpc) {
        *lock(&self.0.rpc) = Some(rpc);
        self.0.server_generation.fetch_add(1, Ordering::AcqRel);
        lock(&self.0.state).retry = None
    }
    pub fn set_resource_mapper(&self, mapper: ResourceMapper) {
        *lock(&self.0.mapper) = Some(mapper)
    }
    pub fn set_frame_mapper(&self, mapper: FrameMapper) {
        *lock(&self.0.frames) = Some(mapper)
    }
    pub fn set_desktop_probe(&self, probe: crate::DesktopProbe) {
        *lock(&self.0.desktop) = Some(probe);
    }
    pub fn set_settings_probe(&self, probe: SettingsProbe) {
        *lock(&self.0.probe) = Some(probe)
    }
    pub fn set_capabilities(&self, features: V) {
        let mut approved = json!({});
        copy_fields(
            &features,
            &mut approved,
            &[
                "resourceReadControl",
                "imageChunkUpload",
                "imageBatchLimit",
                "imagePreupload",
                "fileStage",
                "nativeQueueImages",
                "nativeSettings",
                "codexPrediction",
                "dshProtocol",
                "dshHost",
            ],
        );
        *lock(&self.0.features) = approved;
    }
    pub fn session_id(&self) -> String {
        self.0.session.clone()
    }
    pub fn set_private(&self, peer: &str, verified: bool) {
        lock(&self.0.state)
            .peers
            .entry(peer.into())
            .or_default()
            .private = verified
    }
    pub fn set_push(&self, peer: &str, enabled: bool) {
        lock(&self.0.state)
            .peers
            .entry(peer.into())
            .or_default()
            .push = enabled
    }
    pub fn disconnect(&self, peer: &str) {
        lock(&self.0.state).peers.remove(peer);
    }
    pub fn watching(&self, peer: &str, id: &str) -> bool {
        valid_id(id)
            && lock(&self.0.state)
                .peers
                .get(peer)
                .is_some_and(|p| p.watch.as_deref() == Some(id))
    }
    pub fn desktop_watches(&self) -> Vec<String> {
        let state = lock(&self.0.state);
        let mut tasks: Vec<_> = state
            .peers
            .values()
            .filter(|p| p.desktop && p.push)
            .filter_map(|p| p.watch.clone())
            .filter(|t| !t.is_empty())
            .collect();
        tasks.sort_unstable();
        tasks.dedup();
        tasks
    }
    /// App Server events only. Never register this as a phone method.
    pub fn native_event(&self, method: &str, params: V) {
        if !valid_id(s(&params, "threadId")) || lock(&self.0.state).peers.is_empty() {
            return;
        }
        if !matches!(
            method,
            "turn/started"
                | "turn/completed"
                | "item/started"
                | "item/completed"
                | "item/agentMessage/delta"
                | "thread/status/changed"
                | "thread/name/updated"
                | "turn/plan/updated"
                | "turn/diff/updated"
        ) {
            return;
        }
        if self.0.actor.try_send((method.into(), params)).is_err() {
            self.0.overflow.store(true, Ordering::Release)
        }
    }
    pub async fn rollout_path(&self, id: &str) -> Option<PathBuf> {
        if !valid_id(id) {
            return None;
        }
        let store = self.0.store.clone();
        let id = id.to_string();
        spawn_blocking(move || store.path(&id)).await.ok()?
    }
    pub async fn recent_rollouts(&self) -> Vec<(String, PathBuf)> {
        let store = self.0.store.clone();
        spawn_blocking(move || {
            store
                .recent()
                .into_iter()
                .map(|(row, path)| (s(&row, "id").to_owned(), path))
                .collect()
        })
        .await
        .unwrap_or_default()
    }
    /// Cached local desktop metadata only. Never accept paths supplied by a phone.
    pub async fn workspace_roots(&self) -> Vec<PathBuf> {
        let candidates = lock(&self.0.state)
            .summaries
            .values()
            .filter_map(|row| {
                let cwd = s(row, "cwd");
                (!cwd.is_empty() && valid_id(s(row, "id"))).then(|| PathBuf::from(cwd))
            })
            .collect::<std::collections::BTreeSet<_>>();
        spawn_blocking(move || {
            candidates
                .into_iter()
                .filter(|path| files::local_root(path))
                .collect()
        })
        .await
        .unwrap_or_default()
    }
    pub async fn goal(&self, id: &str) -> Option<V> {
        if !valid_id(id) {
            return None;
        }
        let id = id.to_owned();
        let store = self.0.store.clone();
        let data = spawn_blocking(move || sqlite::goal(&store.home, &id))
            .await
            .ok()?;
        (!s(&data, "goalId").is_empty()).then_some(data)
    }
    pub async fn summary(&self, id: &str) -> Option<V> {
        if !valid_id(id) {
            return None;
        }
        if let Some(row) = lock(&self.0.state).summaries.get(id).cloned() {
            return Some(row);
        }
        let store = self.0.store.clone();
        let id = id.to_string();
        spawn_blocking(move || {
            let mut row = sqlite::rows(&store.home, true, Some(&id))
                .ok()
                .and_then(|mut r| r.pop());
            let path = store.path(&id);
            if row.is_none() && path.is_none() {
                return None;
            }
            let mut meta = catalog::normalize(
                &row.take()
                    .unwrap_or_else(|| json!({"id":id,"title":files::title(&store.home,&id)})),
            );
            if let Some(path) = path {
                augment(&store, &path, &mut meta)
            }
            Some(meta)
        })
        .await
        .ok()?
    }
    pub fn settings_applied(&self, id: &str, value: V) {
        if !valid_id(id) {
            return;
        }
        let data = metrics::settings(
            &value,
            if value["temporary"] == true {
                "saved"
            } else {
                "daemon"
            },
        );
        if data.get("model").is_none() {
            return;
        }
        let mut map = lock(&self.0.settings);
        map.retain(|_, (t, _)| t.elapsed().as_secs() < 12);
        if map.len() >= 48 {
            map.clear()
        }
        map.insert(id.into(), (Instant::now(), data));
    }
    pub async fn handle(&self, peer: &str, packet: V) -> bool {
        let kind = s(&packet, "type");
        if !handles(kind) {
            return false;
        }
        let id = s(&packet, "id");
        let (epoch, ticket, private, push) = {
            let mut state = lock(&self.0.state);
            state.token += 1;
            let token = state.token;
            let p = state.peers.entry(peer.into()).or_default();
            if kind == "codex_watch" {
                p.subscribe(&packet);
                return true;
            }
            if kind == "codex_thread_read_cancel" {
                p.reads.remove(s(&packet, "originalRequestId"));
                return true;
            }
            let ticket = if kind == "codex_thread_request" && p.reads.len() < 16 && id.len() <= 160
            {
                p.begin_read(id, s(&packet, "threadId"), token);
                Some(token)
            } else {
                None
            };
            (p.epoch.clone(), ticket, p.private, p.push)
        };
        let answer = if id.len() > 160 {
            Err("请求编号过长")
        } else {
            match kind {
                "codex_activity_detail_request" => self.detail(&packet, private),
                "codex_metrics_request" => self.metrics(&packet).await,
                "codex_snapshot_request" => {
                    self.snapshot(packet["includeArchived"] == true, private)
                        .await
                }
                "codex_thread_request" if ticket.is_some() => {
                    self.thread(peer, &packet, ticket.unwrap(), push).await
                }
                _ => Err("正在读取其他任务，请稍后重试"),
            }
        };
        let mut out = answer
            .unwrap_or_else(|reason| json!({"type":"error","operation":kind,"message":reason}));
        out["id"] = if id.len() <= 160 { id } else { "" }.into();
        let Ok(Ok(slot)) = timeout(Duration::from_secs(3), self.0.output.reserve()).await else {
            if let Some(peer) = lock(&self.0.state).peers.get_mut(peer) {
                if ticket.is_some() && peer.current_read(id) == ticket {
                    peer.reads.remove(id);
                }
            }
            return true;
        };
        let mut state = lock(&self.0.state);
        let Some(p) = state.peers.get_mut(peer).filter(|p| p.epoch == epoch) else {
            return true;
        };
        if let Some(t) = ticket {
            if p.current_read(id) != Some(t) {
                return true;
            }
            p.reads.remove(id);
        }
        if !p.private && out["type"] == "codex_activity_detail" {
            return true;
        }
        if !p.private && out["type"] == "codex_snapshot" {
            out["fileStage"] = 0.into()
        }
        slot.send((peer.into(), out));
        drop(state);
        if kind == "codex_snapshot_request" && push {
            self.refresh_catalog()
        }
        true
    }
    fn detail(&self, packet: &V, private: bool) -> Result<V> {
        if !private {
            return Err("执行详情仅向已核验的公网手机或已配对的局域网手机开放");
        }
        let (thread, turn, activity) = (
            s(packet, "threadId"),
            s(packet, "turnId"),
            s(packet, "activityId"),
        );
        if !valid_id(thread)
            || ![s(packet, "id"), turn, activity]
                .iter()
                .all(|k| valid_key(k, 160))
        {
            return Err("执行记录编号无效");
        }
        let detail = lock(&self.0.store.details)
            .get(thread, turn, activity)
            .ok_or("电脑没有这条记录的执行详情，请刷新任务或重新加载这页历史")?;
        Ok(
            json!({"type":"codex_activity_detail","operation":"codex_activity_detail_request","threadId":thread,"turnId":turn,"activityId":activity,"detail":detail}),
        )
    }
}
fn augment(store: &Store, path: &std::path::Path, row: &mut V) {
    let Some(version) = Version::of(path) else {
        return;
    };
    let Some((hint, turn)) = files::lifecycle(path) else {
        return;
    };
    let (status, event) = files::state(&store.home, s(row, "id"), &hint, version.stamp());
    row["updatedAt"] = version.stamp().into();
    row["status"] = status.into();
    row["statusEvent"] = event.into();
    row["statusSource"] = "local-history".into();
    row["statusObservedAt"] = now().into();
    row[if status == "active" {
        "activeTurnId"
    } else {
        "completedTurnId"
    }] = turn.into();
}

fn local_list(store: &Store, archive: bool) -> Result<Vec<V>> {
    let source = sqlite::rows(&store.home, archive, None)?;
    Ok(source
        .into_iter()
        .enumerate()
        .map(|(i, raw)| {
            let mut row = catalog::normalize(&raw);
            row["statusSource"] = "local-db".into();
            row["statusObservedAt"] = 0.into();
            // Avoid N recursive lookups for an old DB which lacks rollout_path.
            if i < 12 && !s(&raw, "path").is_empty() {
                let path = std::path::Path::new(s(&raw, "path"));
                if files::allowed(&store.home, path, s(&raw, "id")) {
                    augment(store, path, &mut row)
                }
            }
            row
        })
        .collect())
}
fn object_extend(target: &mut V, other: V) {
    if let (Some(left), V::Object(right)) = (target.as_object_mut(), other) {
        left.extend(right)
    }
}
impl Service {
    async fn metrics(&self, packet: &V) -> Result<V> {
        let thread = s(packet, "threadId");
        let mut data = json!({"type":"codex_metrics","threadId":"","host":lock(&self.0.host).sample(),"bridge":{
            "historyBytesRead":self.0.bytes.load(Ordering::Relaxed),"indexBytesRead":self.0.scans.load(Ordering::Relaxed),"historyReads":self.0.pages.load(Ordering::Relaxed)}});
        if !valid_id(thread) {
            return Ok(data);
        }
        let include = packet["queueSettings"] == true;
        let store = self.0.store.clone();
        let cache = self.0.cache.clone();
        let key = thread.to_owned();
        data["threadId"] = thread.into();
        let local = spawn_blocking(move || lock(&cache).read(&store, &key, include));
        let previous = lock(&self.0.settings)
            .get(thread)
            .cloned()
            .filter(|(t, _)| t.elapsed().as_secs() < 12);
        let task = if previous.is_none() && include {
            let probe = lock(&self.0.probe).clone();
            let weak = Arc::downgrade(&self.0);
            let key = thread.to_string();
            let start = Instant::now();
            probe.map(|read| {
                tokio::spawn(async move {
                    if let Ok(Some(value)) =
                        timeout(Duration::from_millis(1800), read(key.clone())).await
                    {
                        let value = metrics::settings(
                            &value,
                            match s(&value, "source") {
                                "desktop" => "desktop",
                                "saved" => "saved",
                                _ => "daemon",
                            },
                        );
                        if let Some(inner) = weak.upgrade() {
                            let mut cache = lock(&inner.settings);
                            if value.get("model").is_some()
                                && cache.get(&key).is_none_or(|row| row.0 < start)
                            {
                                if cache.len() >= 48 {
                                    cache.retain(|_, v| v.0.elapsed().as_secs() < 12)
                                }
                                if cache.len() < 48 {
                                    cache.insert(key, (Instant::now(), value));
                                }
                            }
                        }
                    }
                })
            })
        } else {
            None
        };
        let (local, _) = tokio::join!(timeout(Duration::from_millis(230), local), async {
            if let Some(job) = task {
                let _ = timeout(Duration::from_millis(220), job).await;
            }
        });
        if let Ok(Ok(detail)) = local {
            object_extend(&mut data, detail)
        }
        if include {
            if let Some((_, active)) = lock(&self.0.settings)
                .get(thread)
                .filter(|v| v.0.elapsed().as_secs() < 12)
            {
                data["queueSettings"] = active.clone()
            }
        }
        Ok(data)
    }
    pub fn counters(&self) -> V {
        let state = lock(&self.0.state);
        json!({"historyBytes":self.0.bytes.load(Ordering::Relaxed),"indexBytes":self.0.scans.load(Ordering::Relaxed),
            "pageReads":self.0.pages.load(Ordering::Relaxed),"trackedThreads":state.tracks.len(),"replayBytes":state.replay_bytes()})
    }
    async fn read_list(&self, archive: bool) -> Result<(bool, u64, Vec<V>)> {
        let mut cached = self.0.query.lock().await;
        let generation = self.0.server_generation.load(Ordering::Acquire);
        if let Some(last) = cached.as_ref().filter(|entry| {
            entry.read_at.elapsed() < Duration::from_millis(750)
                && entry.generation == generation
                && (!archive || entry.archived)
        }) {
            return Ok((
                last.fallback,
                last.revision,
                last.rows
                    .iter()
                    .filter(|row| archive || row["archived"] != true)
                    .cloned()
                    .collect(),
            ));
        }
        let (ready, at) = {
            let state = lock(&self.0.state);
            (
                state.retry.is_none_or(|t| t.elapsed().as_secs() > 15),
                state.revision,
            )
        };
        let rpc = lock(&self.0.rpc).clone();
        let result = match &rpc {
            Some(r) if ready => catalog::all(r, archive).await,
            _ => Err("Codex 本地服务暂不可用"),
        };
        let fallback = result.is_err();
        let rows = match result {
            Ok(data) => {
                lock(&self.0.state).retry = None;
                data
            }
            Err(_) => {
                if ready && rpc.is_some() {
                    lock(&self.0.state).retry = Some(Instant::now())
                }
                let store = self.0.store.clone();
                spawn_blocking(move || local_list(&store, archive))
                    .await
                    .map_err(|_| "本地任务库读取异常")??
            }
        };
        *cached = Some(CatalogRead {
            read_at: Instant::now(),
            archived: archive,
            fallback,
            revision: at,
            generation,
            rows: rows.clone(),
        });
        Ok((fallback, at, rows))
    }
    async fn snapshot(&self, archive: bool, private: bool) -> Result<V> {
        let catalog = self.read_list(archive).await;
        let mut out = lock(&self.0.features).clone();
        if !private {
            out["fileStage"] = 0.into()
        }
        let mut state = lock(&self.0.state);
        let session = &self.0.session;
        let Ok((fallback, at, mut rows)) = catalog else {
            // A temporary catalog outage is not a successfully empty task
            // list. Retain capabilities (including answering an approval)
            // without advancing the last known-good list sequence.
            object_extend(
                &mut out,
                json!({"type":"codex_snapshot","syncProtocol":2,"readLanes":1,
                "threadReadControl":1,"codexMetrics":true,"syncSession":session,"available":false,
                "error":"任务列表暂时无法读取，请稍后重试","quota":{},"threads":[]}),
            );
            return Ok(out);
        };
        let revision = state.tick();
        state.list_seq += 1;
        for row in &mut rows {
            let id = s(row, "id").to_string();
            row["syncSession"] = session.as_str().into();
            row["revision"] = revision.into();
            if let Some(old) = state.summaries.get(&id) {
                let inflight =
                    n(old, "revision") > at as i64 || n(old, "updatedAt") > n(row, "updatedAt");
                let comparable = n(old, "updatedAt") == n(row, "updatedAt");
                if inflight
                    || comparable
                        && (row["status"] == "notLoaded"
                            || old["status"] == row["status"]
                                && old["statusSource"] == "local-history")
                {
                    copy_fields(
                        old,
                        row,
                        &[
                            "updatedAt",
                            "status",
                            "statusSource",
                            "statusEvent",
                            "statusObservedAt",
                            "activeTurnId",
                            "completedTurnId",
                        ],
                    );
                }
                if inflight {
                    // A previously read detail is not proof of current
                    // archive membership. List membership is authoritative.
                    for key in ["title", "preview", "cwd"] {
                        if !s(old, key).is_empty() {
                            row[key] = old[key].clone()
                        }
                    }
                }
            }
            state.summaries.insert(id, row.clone());
        }
        if state.summaries.len() > 25000 {
            let known = rows
                .iter()
                .map(|r| s(r, "id"))
                .collect::<std::collections::HashSet<_>>();
            state.summaries.retain(|id, _| known.contains(id.as_str()));
        }
        object_extend(&mut out, state.cache.fields());
        object_extend(
            &mut out,
            json!({"type":"codex_snapshot","syncProtocol":2,"readLanes":1,
            "threadReadControl":1,"codexMetrics":true,"syncSession":session,"listSequence":state.list_seq,
            "catalogSequence":state.catalog_seq.max(1),"available":true,"error":"","localFallback":fallback,
            "listSource":if fallback {"local-db"} else {"app-server"}}),
        );
        out["threads"] = V::Array(rows);
        Ok(out)
    }
    fn refresh_catalog(&self) {
        let Some(rpc) = lock(&self.0.rpc).clone() else {
            return;
        };
        let due = lock(&self.0.state).cache.due();
        if !due.iter().any(|x| *x) || self.0.catalog_busy.swap(true, Ordering::AcqRel) {
            return;
        }
        let weak = Arc::downgrade(&self.0);
        tokio::spawn(async move {
            let updates = catalog::request(&rpc, due).await;
            let Some(inner) = weak.upgrade() else { return };
            inner.catalog_busy.store(false, Ordering::Release);
            if updates.iter().all(Option::is_none) {
                return;
            }
            let (packet, peers) = {
                let mut state = lock(&inner.state);
                state.cache.commit(updates);
                state.catalog_seq = state.catalog_seq.max(1) + 1;
                let mut out = state.cache.fields();
                object_extend(
                    &mut out,
                    json!({"type":"codex_catalog","syncSession":inner.session,"catalogSequence":state.catalog_seq}),
                );
                (
                    out,
                    state
                        .peers
                        .iter()
                        .filter(|(_, p)| p.push)
                        .map(|(key, p)| (key.clone(), p.epoch.clone()))
                        .collect::<Vec<_>>(),
                )
            };
            for (peer, epoch) in peers {
                inner.send_push(peer, &epoch, packet.clone()).await
            }
        });
    }
}

impl Inner {
    async fn send_push(&self, peer: String, epoch: &str, packet: V) {
        let Ok(Ok(slot)) = timeout(Duration::from_secs(2), self.output.reserve()).await else {
            return;
        };
        let state = lock(&self.state);
        let Some(p) = state
            .peers
            .get(&peer)
            .filter(|p| p.push && p.epoch == epoch)
        else {
            return;
        };
        if packet["type"] == "codex_thread"
            && p.watch.as_deref() != Some(s(&packet["thread"], "id"))
        {
            return;
        }
        if packet["type"] == "codex_desktop_stream"
            && (!p.desktop || p.watch.as_deref() != Some(s(&packet, "threadId")))
        {
            return;
        }
        slot.send((peer, packet));
    }
    async fn dispatch(&self, packets: Vec<Delivery>) {
        let mapper = lock(&self.frames).clone();
        for (peer, epoch, mut packet, frames) in packets {
            if let Some(encode) = mapper.clone().filter(|_| frames) {
                let data = packet["thread"].take();
                let Ok(small) = spawn_blocking(move || encode(data)).await else {
                    continue;
                };
                packet["thread"] = small;
            }
            self.send_push(peer, &epoch, packet).await;
        }
    }
    fn count(&self, page: &Page) {
        self.bytes.fetch_add(page.bytes_read, Ordering::Relaxed);
        self.scans.fetch_add(page.pub_bytes, Ordering::Relaxed);
        self.pages.fetch_add(1, Ordering::Relaxed);
    }
    async fn frame_page(&self, mut packet: V, enabled: bool) -> Result<V> {
        let encoder = lock(&self.frames).clone().filter(|_| enabled);
        if let Some(f) = encoder {
            packet = spawn_blocking(move || {
                if let Some(rows) = packet["contentReplay"].as_array_mut() {
                    for row in rows {
                        *row = f(row.take())
                    }
                } else {
                    packet["thread"] = f(packet["thread"].take())
                }
                packet
            })
            .await
            .map_err(|_| "无法准备预览")?;
        }
        Ok(packet)
    }
}

impl Service {
    fn current(&self, peer: &str, id: &str, ticket: u64) -> bool {
        lock(&self.0.state)
            .peers
            .get(peer)
            .and_then(|p| p.current_read(id))
            == Some(ticket)
    }
    async fn replay(&self, req: &Request, packet: &V) -> Option<V> {
        let id = &req.thread;
        let at = packet["afterContentSequence"].as_u64().filter(|n| *n > 0)?;
        if !req.anchor.is_empty() || packet["contentSession"] != self.0.session {
            return None;
        }
        let key = id.clone();
        let store = self.0.store.clone();
        let version = spawn_blocking(move || store.path(&key).and_then(|p| Version::of(&p)))
            .await
            .ok()?;
        let state = lock(&self.0.state);
        let track = state.tracks.get(id)?;
        if !track.initialized || track.missing || track.version != version || version.is_none() {
            return None;
        }
        let replay = state.replay(id, at)?;
        Some(
            json!({"type":"codex_thread","thread":{"id":id,"updateMode":"replay","syncSession":self.0.session,"contentBase":at,"contentSequence":track.sequence},"contentReplay":replay}),
        )
    }
    async fn read(&self, req: Request, meta: V, local_only: bool) -> Result<Page> {
        self.read_window(req, meta, local_only, None).await
    }
    async fn read_window(
        &self,
        req: Request,
        meta: V,
        local_only: bool,
        preview: Option<&Preview<'_>>,
    ) -> Result<Page> {
        let id = req.thread.clone();
        let latest = req.anchor.is_empty();
        let store = self.0.store.clone();
        let request = req.clone();
        // Only active App Server sessions need a concurrent native overlay.
        // Inactive pages and the 550ms watcher never poll RPC. Local history
        // is authoritative if the optional native read stalls or is stale.
        let active = latest
            && !local_only
            && meta["status"] == "active"
            && (meta["statusSource"] != "local-history"
                || lock(&self.0.state)
                    .tracks
                    .get(&id)
                    .is_some_and(|t| t.live.is_some()));
        let rpc = lock(&self.0.rpc).clone();
        let concurrent = active && rpc.is_some();
        let local = async {
            if request.native {
                return Err("需要读取桌面任务");
            }
            let disk = spawn_blocking(move || store.read(&request, &meta));
            tokio::pin!(disk);
            let result = if let Some(p) = preview {
                tokio::select! {
                    biased;
                    value=&mut disk=>value,
                    _=self.preview(p,None)=>disk.await,
                }
            } else {
                disk.await
            };
            result.map_err(|_| "任务读取异常")?
        };
        let remote = async {
            if let Some(r) = rpc.as_ref().filter(|_| concurrent) {
                native::page(self.0.store.clone(), r, req.clone()).await
            } else {
                Err("未订阅")
            }
        };
        tokio::pin!(local, remote);
        let (local, overlay) = if concurrent {
            tokio::select! {
                biased;
                cloud=&mut remote=>(local.await,Some(cloud)),
                disk=&mut local=>{
                    let cloud=if let Ok(page)=&disk{
                        let wait=async{
                            if let Some(p)=preview{
                                tokio::select!{
                                    biased;
                                    value=&mut remote=>value,
                                    _=self.preview(p,Some(&page.data))=>remote.await,
                                }
                            }else{remote.await}
                        };
                        timeout(Duration::from_millis(900),wait).await.ok()
                    }else{Some(remote.await)};
                    (disk,cloud)
                },
            }
        } else {
            (local.await, None)
        };
        let mut overlay = overlay;
        let mut page = match local {
            Ok(page) => page,
            Err(reason) if local_only => return Err(reason),
            Err(reason) => {
                let value = if req.rollout {
                    // A disk cursor is not a native cursor, including after
                    // an archive move or truncation. Force a new head read.
                    json!({"id":id,"messages":[],"historyCursorStale":true,"hasMoreBefore":false,"updateMode":"older"})
                } else if concurrent {
                    overlay.take().transpose()?.ok_or(reason)?
                } else {
                    native::page(
                        self.0.store.clone(),
                        rpc.as_ref().ok_or(reason)?,
                        req.clone(),
                    )
                    .await?
                };
                Page {
                    data: value,
                    version: None,
                    reset: false,
                    bytes_read: 0,
                    pub_bytes: 0,
                }
            }
        };
        self.0.count(&page);
        if !latest && page.data["historyCursorStale"] == true {
            let store = self.0.store.clone();
            let res = if req.native {
                let rpc = lock(&self.0.rpc).clone().ok_or("需要读取桌面任务")?;
                native::page(store, &rpc, Request::recent(&id)).await.ok()
            } else {
                let key = id.clone();
                spawn_blocking(move || store.read(&Request::recent(&key), &V::Null))
                    .await
                    .ok()
                    .and_then(Result::ok)
                    .map(|page| page.data)
            };
            if let Some(snapshot) = res {
                page.data["historyCursor"] = snapshot["historyCursor"].clone()
            }
        }
        let live = if latest && !page.reset {
            lock(&self.0.state)
                .tracks
                .get(&id)
                .and_then(|x| x.live.clone())
        } else {
            None
        };
        let store = self.0.store.clone();
        let mapper = lock(&self.0.mapper).clone();
        let req = req.clone();
        spawn_blocking(move || {
            if let Some(Ok(current)) = overlay.filter(|_| !page.reset) {
                // A header without the current turn (or its terminal
                // receipt) must not replace a newer persisted start.
                let persisted = s(&page.data, "activeTurnId");
                if persisted.is_empty()
                    || persisted == s(&current, "activeTurnId")
                    || persisted == s(&current, "completedTurnId")
                    || n(&current, "updatedAt") > n(&page.data, "updatedAt")
                {
                    page.data = merge_active(current, page.data, &req)
                }
            }
            if let Some(active) = live {
                page.data = merge_active(active, page.data, &req)
            }
            if latest && !local_only {
                page.data["goal"] = sqlite::goal(&store.home, &id)
            }
            reader::project(&mut page.data, mapper.as_ref());
            page
        })
        .await
        .map_err(|_| "任务投影失败")
    }
    async fn preview(&self, p: &Preview<'_>, body: Option<&V>) {
        let Preview {
            peer,
            id,
            thread,
            ticket,
            revision,
            sequence,
            frames,
            start,
        } = *p;
        tokio::time::sleep_until(
            start + Duration::from_millis(if body.is_some() { 160 } else { 80 }),
        )
        .await;
        if !self.current(peer, id, ticket) {
            return;
        }
        let store = self.0.store.clone();
        let key = thread.to_string();
        let job = if let Some(page) = body {
            if page["id"] != key || list(page, "messages").is_empty() {
                return;
            }
            let mut page = page.clone();
            let mapper = lock(&self.0.mapper).clone();
            let frame = lock(&self.0.frames).clone().filter(|_| frames);
            let session = self.0.session.clone();
            spawn_blocking(move || {
                reader::project(&mut page, mapper.as_ref());
                page["syncSession"] = session.into();
                page["revision"] = revision.into();
                if let Some(f) = frame {
                    page = f(page)
                }
                Some(json!({"page":page}))
            })
        } else {
            spawn_blocking(move || store.preview(&key))
        };
        let Ok(Ok(Some(mut short))) = timeout(
            Duration::from_millis(if body.is_some() { 120 } else { 80 }),
            job,
        )
        .await
        else {
            return;
        };
        let state = lock(&self.0.state);
        if state
            .tracks
            .get(thread)
            .is_none_or(|t| t.revision != revision || t.sequence != sequence)
            || !state.peers.get(peer).is_some_and(|p| {
                p.push && p.watch.as_deref() == Some(thread) && p.current_read(id) == Some(ticket)
            })
        {
            return;
        }
        // The list may already have assigned a newer status revision than
        // this conversation's (initially zero) content cursor. Phones reject
        // a preview behind their list revision even on the very first open.
        if short["page"].is_object() {
            let active = state
                .summaries
                .get(thread)
                .and_then(|meta| meta["revision"].as_u64())
                .unwrap_or_default();
            short["page"]["revision"] = revision.max(active).into();
        }
        object_extend(
            &mut short,
            json!({"type":"codex_thread_preview","previewFor":id,"threadId":thread}),
        );
        let _ = self.0.output.try_send((peer.to_owned(), short));
    }
    async fn thread(&self, peer: &str, packet: &V, ticket: u64, push: bool) -> Result<V> {
        let req = Request::parse(packet)?;
        let thread = &req.thread;
        let id = s(packet, "id");
        let frames = packet["acceptInlineFrames"] == true;
        let _permit = self
            .0
            .read_slots
            .try_acquire()
            .map_err(|_| "正在读取其他任务，请稍后重试")?;
        if let Some(replay) = self.replay(&req, packet).await {
            return self.0.frame_page(replay, frames).await;
        }
        let (meta, revision, seq) = {
            let mut state = lock(&self.0.state);
            let meta = state.summaries.get(thread).cloned().unwrap_or(V::Null);
            let revision = state.track(thread).revision;
            (meta, revision, state.cursor(thread))
        };
        let preview = (push
            && packet["acceptFirstPreview"] == true
            && req.anchor.is_empty()
            && req.text
            && !id.is_empty())
        .then(|| Preview {
            peer,
            id,
            thread,
            ticket,
            revision,
            sequence: seq,
            frames,
            start: tokio::time::Instant::now(),
        });
        let mut page = self
            .read_window(req.clone(), meta, false, preview.as_ref())
            .await?;
        if !self.current(peer, id, ticket) {
            return Err("已取消读取");
        }
        {
            let mut state = lock(&self.0.state);
            let latest = req.anchor.is_empty();
            let previous = state.track(thread);
            // Keep the original cursor when a stream advanced during a read.
            // Any concurrent delta remains replayable instead of being lost.
            if latest
                && previous.revision == revision
                && (!previous.initialized
                    || (!page.reset && previous.version == page.version)
                    || !state.peers.iter().any(|(other, p)| {
                        other != peer && p.push && p.watch.as_ref() == Some(thread)
                    }))
            {
                state.baseline(
                    thread,
                    &mut page.data,
                    page.version,
                    &self.0.session,
                    page.reset,
                );
                if let Some(p) = state.peers.get_mut(peer) {
                    p.text.clear()
                }
            } else {
                page.data["syncSession"] = self.0.session.clone().into();
                page.data["revision"] = revision.into();
                if latest {
                    page.data["contentSequence"] = seq.into()
                }
            }
        }
        self.0
            .frame_page(json!({"type":"codex_thread","thread":page.data}), frames)
            .await
    }
    /// Restore evicted inline previews. Only allow the watched task and an
    /// anchor already bound to the same sender's resource request.
    pub async fn restore_frame(&self, peer: &str, thread: &str, anchor: &str) -> bool {
        if !self.watching(peer, thread) || !valid_key(anchor, 256) {
            return false;
        }
        let Ok(_slot) = self.0.read_slots.try_acquire() else {
            return false;
        };
        let mut req = Request::recent(thread);
        req.anchor = anchor.to_owned();
        req.inclusive = true;
        req.limit = 1;
        req.text = false;
        let Ok(page) = self.read(req, V::Null, true).await else {
            return false;
        };
        if !self.watching(peer, thread)
            || !list(&page.data, "messages")
                .iter()
                .any(|row| row["id"] == anchor)
        {
            return false;
        }
        self.0
            .frame_page(json!({"thread":page.data}), true)
            .await
            .is_ok()
    }
}

fn merge_active(mut live: V, local: V, req: &Request) -> V {
    let active = s(&live, "activeTurnId");
    let persisted = s(&local, "activeTurnId");
    let completed = s(&local, "completedTurnId");
    if !active.is_empty()
        && (active == completed
            || (!persisted.is_empty()
                && active != persisted
                && n(&local, "updatedAt") >= n(&live, "updatedAt")))
    {
        return local;
    }
    if active.is_empty()
        && !s(&live, "completedTurnId").is_empty()
        && s(&live, "completedTurnId") != persisted
        && n(&local, "updatedAt") >= n(&live, "updatedAt")
    {
        return local;
    }
    for key in [
        "id",
        "title",
        "cwd",
        "archived",
        "preview",
        "model",
        "effort",
        "permissionMode",
        "serviceTier",
        "goal",
    ] {
        if let Some(x) = local.get(key) {
            live[key] = x.clone()
        }
    }
    if live.get("status").is_none() {
        copy_fields(
            &local,
            &mut live,
            &["status", "activeTurnId", "completedTurnId"],
        )
    }
    reader::merge(live, &local, req)
}

#[derive(Clone)]
struct Watch {
    id: String,
    revision: u64,
    version: Option<Version>,
    meta: V,
    active: bool,
    initialized: bool,
}
async fn poll(service: Service, watched: Vec<Watch>, tx: mpsc::Sender<(Watch, Page)>) {
    let store = service.0.store.clone();
    // Check size + timestamp before touching JSONL. Stable watched tasks do
    // not cause history reads, database queries or any checkpoint writes.
    let updates = spawn_blocking(move || {
        let mut modified = Vec::new();
        for mut old in watched {
            let Some(path) = store.path(&old.id) else {
                continue;
            };
            let Some(version) = Version::of(&path) else {
                continue;
            };
            if old.version == Some(version) && !old.active {
                continue;
            }
            if old.version == Some(version) && old.active {
                // Active can become interrupted even if the file stops
                // growing and only the writer's lock disappears.
                if now().saturating_sub(version.stamp()) <= 5
                    || files::state(&store.home, &old.id, "task_started", version.stamp()).0
                        != "interrupted"
                {
                    continue;
                }
                old.active = false;
            }
            modified.push(old);
        }
        modified
    })
    .await
    .unwrap_or_default();
    for old in updates {
        if !lock(&service.0.state)
            .peers
            .values()
            .any(|p| p.push && p.watch.as_ref() == Some(&old.id))
        {
            continue;
        }
        let Ok(_permit) = service.0.read_slots.try_acquire() else {
            break;
        };
        if let Ok(page) = service
            .read(Request::recent(&old.id), old.meta.clone(), true)
            .await
        {
            if tx.send((old, page)).await.is_err() {
                break;
            }
        }
    }
}

fn watchlist(inner: &Inner) -> Vec<Watch> {
    let state = lock(&inner.state);
    let mut keys: Vec<_> = state
        .peers
        .values()
        .filter(|p| p.push)
        .filter_map(|p| p.watch.as_ref())
        .filter(|key| !key.is_empty())
        .collect();
    keys.sort_unstable();
    keys.dedup();
    keys.into_iter()
        .filter_map(|id| {
            let track = state.tracks.get(id);
            if track.is_none_or(|t| !t.initialized)
                && state
                    .peers
                    .values()
                    .any(|p| p.watch.as_ref() == Some(id) && !p.reads.is_empty())
            {
                return None;
            }
            let meta = state.summaries.get(id).cloned().unwrap_or(V::Null);
            Some(Watch {
                id: id.clone(),
                revision: track.map_or(0, |t| t.revision),
                version: track.and_then(|t| t.version),
                active: meta["status"] == "active" && meta["statusSource"] == "local-history",
                meta,
                initialized: track.is_some_and(|t| t.initialized),
            })
        })
        .collect()
}
/// Only a confirmed, matching boundary is an execution receipt. The phone
/// may also see a status transition inferred from summary refresh; this must
/// not settle outbox items or suppress a later authoritative completion.
pub(crate) fn mark_terminal(packets: &mut [Delivery], turn: &str, status: &str) {
    let expected = match status {
        "completed" => "turn/completed",
        "failed" => "turn/failed",
        "interrupted" => "turn/interrupted",
        _ => return,
    };
    if turn.is_empty() {
        return;
    }
    for (_, _, packet, _) in packets {
        if packet["type"] == "codex_event"
            && packet["event"] == expected
            && packet["params"]["liveTurn"] == true
            && packet["params"]["turnId"] == turn
        {
            packet["params"]["status"] = status.into();
        }
    }
}
fn publish_disk(inner: &Inner, old: Watch, page: Page) -> Vec<Delivery> {
    let mut state = lock(&inner.state);
    if !state
        .peers
        .values()
        .any(|p| p.push && p.watch.as_ref() == Some(&old.id))
    {
        return vec![];
    }
    let track = state.track(&old.id);
    if track.revision != old.revision || track.version != old.version {
        return vec![];
    }
    if page.data["status"] != "active"
        && track
            .live
            .as_ref()
            .is_some_and(|v| v["completedTurnId"] == page.data["completedTurnId"])
    {
        track.live = None
    }
    let has_live = old.initialized && (old.active || !s(&old.meta, "completedTurnId").is_empty());
    let turn = s(&page.data, "completedTurnId").to_owned();
    let previous = s(&old.meta, "activeTurnId");
    let boundary = if old.initialized
        && old.version.is_some()
        && !page.reset
        && page.data["inferredAbort"] != true
        && (previous.is_empty() || previous == turn)
    {
        match s(&page.data, "rolloutEvent") {
            "task_complete" => "completed",
            "turn_aborted" => "interrupted",
            _ => "",
        }
    } else {
        ""
    };
    let mut outgoing = state.publish(
        page.data,
        page.version,
        &inner.session,
        true,
        page.reset,
        has_live,
    );
    mark_terminal(&mut outgoing, &turn, boundary);
    outgoing
}
fn push_events(inner: &Inner, packets: Vec<(String, V)>) -> Vec<Delivery> {
    let mut groups: Vec<(String, Vec<V>)> = Vec::new();
    let mut outgoing = Vec::new();
    for (method, params) in packets {
        let id = s(&params, "threadId").to_string();
        if method == "thread/name/updated" {
            let mut state = lock(&inner.state);
            if let Some(name) = params["threadName"]
                .as_str()
                .or_else(|| params["name"].as_str())
                .filter(|v| !v.trim().is_empty())
            {
                outgoing.extend(state.publish(json!({"id":id,"title":name.chars().take(80).collect::<String>(),"updatedAt":now()}),None,&inner.session,false,false,false));
            }
            continue;
        }
        if !matches!(
            method.as_str(),
            "turn/started" | "turn/completed" | "thread/status/changed"
        ) && !lock(&inner.state)
            .peers
            .values()
            .any(|p| p.push && p.watch.as_deref() == Some(&id))
        {
            continue;
        }
        if let Some(event) = native::event(&inner.store, &method, params) {
            let boundary = matches!(method.as_str(), "turn/started" | "turn/completed");
            if !boundary
                && groups.last().is_some_and(|(key, v)| {
                    key == &id
                        && v.last().is_some_and(|e| {
                            !matches!(s(e, "method"), "turn/started" | "turn/completed")
                        })
                })
            {
                let tail = &mut groups.last_mut().unwrap().1;
                if let Some(prior) = tail.last_mut().filter(|last| {
                    method == "item/agentMessage/delta"
                        && last["method"] == method
                        && ["turnId", "itemId", "phase"]
                            .iter()
                            .all(|k| last["params"][k] == event["params"][k])
                }) {
                    if let V::String(x) = &mut prior["params"]["delta"] {
                        x.push_str(s(&event["params"], "delta"));
                        continue;
                    }
                }
                tail.push(event);
            } else {
                groups.push((id, vec![event]))
            }
        }
    }
    for (id, events) in groups {
        let (mut delta, live, watching) = {
            let mut state = lock(&inner.state);
            let watching = state
                .peers
                .values()
                .any(|p| p.push && p.watch.as_ref() == Some(&id));
            let track = state.track(&id);
            let Ok(mut out) = track.stream.flush(&events, false) else {
                continue;
            };
            if !out["delta"].is_object() {
                continue;
            }
            (
                out["delta"].take(),
                watching.then(|| track.stream.snapshot()),
                watching,
            )
        };
        let is_live = events.iter().any(|p| p["method"] == "turn/completed");
        if !watching {
            delta = state::summary(&delta)
        }
        delta["statusObservedAt"] = now().into();
        delta["statusSource"] = "app-server".into();
        let mapper = lock(&inner.mapper).clone();
        reader::project(&mut delta, mapper.as_ref());
        let mut state = lock(&inner.state);
        state.track(&id).live = live;
        let mut packets = state.publish(delta, None, &inner.session, false, false, is_live);
        if let Some(ev) = events.iter().find(|p| p["method"] == "turn/completed") {
            let turn = &ev["params"]["turn"];
            mark_terminal(&mut packets, s(turn, "id"), s(turn, "status"));
        }
        outgoing.extend(packets)
    }
    outgoing
}

// Independent from the durable timeline: this is only an ephemeral display
// read for current viewers. No navigation, writers or replay journal entries.
async fn desktop_worker(weak: Weak<Inner>) {
    let mut last = HashMap::<String, (String, String)>::new();
    let mut delay = Duration::from_millis(500);
    loop {
        sleep(delay).await;
        let Some(inner) = weak.upgrade() else { break };
        let Some(probe) = lock(&inner.desktop).clone() else {
            continue;
        };
        let tasks = {
            let state = lock(&inner.state);
            let mut tasks = HashMap::<String, (bool, Vec<(String, String)>)>::new();
            for (peer, p) in state.peers.iter().filter(|(_, p)| p.push && p.desktop) {
                let Some(id) = p.watch.as_ref().filter(|id| !id.is_empty()) else {
                    continue;
                };
                let fallback = state.tracks.get(id).is_some_and(|track| {
                    track.meta["status"] == "active"
                        && (track.live.is_none()
                            || track.touched.elapsed() >= Duration::from_millis(950))
                });
                tasks
                    .entry(id.clone())
                    .or_insert_with(|| (fallback, vec![]))
                    .1
                    .push((peer.clone(), p.epoch.clone()));
            }
            tasks
        };
        last.retain(|epoch, (id, _)| {
            tasks
                .get(id)
                .is_some_and(|(_, clients)| clients.iter().any(|(_, key)| epoch == key))
        });
        delay = Duration::from_millis(500);
        for (id, (needed, clients)) in tasks {
            let text = if needed {
                match timeout(Duration::from_millis(1400), probe(id.clone())).await {
                    Ok(Some(data)) => crate::rich::public_text(&data)
                        .chars()
                        .take(65536)
                        .collect::<String>(),
                    _ => {
                        delay = Duration::from_secs(2);
                        String::new()
                    }
                }
            } else {
                String::new()
            };
            let digest = crate::activity::digest(text.as_bytes());
            for (peer, epoch) in clients {
                if last
                    .get(&epoch)
                    .is_some_and(|(key, hash)| key == &id && hash == &digest)
                    || (!last.contains_key(&epoch) && text.is_empty())
                {
                    continue;
                }
                inner
                    .send_push(
                        peer,
                        &epoch,
                        json!({"type":"codex_desktop_stream","threadId":id,"text":text}),
                    )
                    .await;
                last.insert(epoch, (id.clone(), digest.clone()));
            }
        }
    }
}

async fn worker(weak: Weak<Inner>, mut native: mpsc::Receiver<(String, V)>) {
    let mut list_tick = tokio::time::interval(Duration::from_millis(2200));
    list_tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut recent: HashMap<String, Version> = HashMap::new();
    let (recent_tx, mut recent_rx) = mpsc::channel::<(HashMap<String, Version>, Vec<V>)>(1);
    let mut reading_list = false;
    let mut heartbeat = tokio::time::interval(Duration::from_millis(550));
    heartbeat.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let (tx, mut rx) = mpsc::channel::<(Watch, Page)>(8);
    let mut pending: Option<tokio::task::JoinHandle<()>> = None;
    loop {
        tokio::select! {
            _=list_tick.tick(),if !reading_list=>{
                let Some(inner)=weak.upgrade()else{break};
                let (skip,watching)={
                    let state=lock(&inner.state);
                    let skip=state.list_seq==0||!state.peers.values().any(|p|p.push);
                    let ids=state.peers.values().filter(|p|p.push).filter_map(|p|p.watch.clone()).collect::<std::collections::HashSet<_>>();
                    (skip,ids)
                };
                if skip{recent.clear();continue}
                let prior=std::mem::take(&mut recent);
                let store=inner.store.clone();
                let tx=recent_tx.clone();
                reading_list=true;
                tokio::spawn(async move{
                    let update=spawn_blocking(move||{
                        let mut current=HashMap::new();
                        let mut rows=Vec::new();
                        for (mut row,path) in store.recent(){
                            let id=s(&row,"id").to_owned();
                            let Some(version)=Version::of(&path)else{continue};
                            current.insert(id.clone(),version);
                            if watching.contains(&id)||prior.get(&id)==Some(&version)||prior.is_empty(){continue}
                            augment(&store,&path,&mut row);
                            rows.push(row);
                        }
                        (current,rows)
                    }).await.unwrap_or_default();
                    let _=tx.send(update).await;
                });
            },
            Some((versions,rows))=recent_rx.recv()=>{
                reading_list=false;
                recent=versions;
                let Some(inner)=weak.upgrade()else{break};
                for row in rows{
                    let batch={
                        let mut state=lock(&inner.state);
                        let id=s(&row,"id");
                        if state.peers.values().any(|p|p.push&&p.watch.as_deref()==Some(id))||state.summaries.get(id).is_some_and(|old|n(old,"updatedAt")>n(&row,"updatedAt")){continue}
                        state.publish(row,None,&inner.session,false,false,false)
                    };
                    inner.dispatch(batch).await;
                }
            },
            event=native.recv()=>{
                let Some(event)=event else{break};
                let mut batch=vec![event];
                sleep(Duration::from_millis(72)).await;
                while batch.len()<512{
                    if let Ok(packet)=native.try_recv(){batch.push(packet)}else{break}
                }
                let Some(inner)=weak.upgrade()else{break};
                if inner.overflow.swap(false,Ordering::AcqRel){
                    let mut state=lock(&inner.state);
                    let keys:Vec<_>=state.tracks.keys().cloned().collect();
                    for id in keys{state.invalidate(&id);state.track(&id).version=None}
                    continue;
                }
                let shared=inner.clone();
                let deliveries=spawn_blocking(move||push_events(&shared,batch)).await.unwrap_or_default();
                inner.dispatch(deliveries).await;
            },
            _=heartbeat.tick()=>{
                let Some(inner)=weak.upgrade()else{break};
                if pending.as_ref().is_none_or(|task|task.is_finished()){
                    let watches=watchlist(&inner);
                    if !watches.is_empty(){pending=Some(tokio::spawn(poll(Service(inner),watches,tx.clone())))}
                }
            },
            update=rx.recv()=>{
                let Some(inner)=weak.upgrade()else{break};
                if let Some((old,page))=update{
                    let deliveries=publish_disk(&inner,old,page);
                    inner.dispatch(deliveries).await;
                }
            }
        }
    }
}
