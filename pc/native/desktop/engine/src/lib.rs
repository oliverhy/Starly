//! Starly Bridge: durable queue, Codex proxy and ordinary questions.
use serde_json::{json, Value as V};
use std::time::{SystemTime, UNIX_EPOCH};
mod fence;
mod safe;
pub use fence::{WriteFence, WritePermit};
#[derive(Debug, Copy, Clone, Eq, PartialEq)]
pub enum DispatchCheck {
    Ready,
    Locked,
    Busy,
    Offline,
}
pub type BackendReady = Arc<dyn Fn(&str, &str) -> DispatchCheck + Send + Sync>;
mod actions;
mod prediction;
mod questions;
mod queue;
mod receipts;
mod rpc;
mod settings;
mod worker;
pub use questions::{ordinary_questions, question_answer_payload, QuestionOwner, Recent};
mod hook;
pub use hook::{configure_question_hook, inspect_question_hook};
#[cfg(test)]
mod trials;
pub use queue::inspect_queue;
fn ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
fn now() -> u64 {
    ms() / 1000
}
fn field<'v>(v: &'v V, k: &str) -> &'v str {
    v.get(k).and_then(V::as_str).unwrap_or("")
}
fn id(s: &str) -> bool {
    !s.is_empty() && s.trim() == s && s.chars().count() <= 256 && !s.chars().any(char::is_control)
}
fn thread_id(s: &str) -> bool {
    s.len() == 36
        && s.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        })
}
fn nonce() -> String {
    let mut n = [0u8; 16];
    getrandom::getrandom(&mut n).expect("OS random required");
    hex::encode(n)
}

use queue::*;
use rpc::{Endpoint, Rpc};
use safe::R;
use std::{
    collections::{HashMap, HashSet},
    future::Future,
    path::{Path, PathBuf},
    pin::Pin,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex as SyncMutex, OnceLock, RwLock, Weak,
    },
    time::{Duration, Instant},
};
use tokio::{
    sync::{mpsc, oneshot, Mutex, Notify},
    task::JoinHandle,
};

pub type Resolver =
    Arc<dyn Fn(String) -> Pin<Box<dyn Future<Output = Option<PathBuf>> + Send>> + Send + Sync>;
pub type ReadRpc =
    Arc<dyn Fn(String, V) -> Pin<Box<dyn Future<Output = Result<V, String>> + Send>> + Send + Sync>;
pub enum Event {
    Broadcast(V),
    Reply(String, V),
    Backend { item: V, answer: oneshot::Sender<V> },
}
const LATE: &str = "请求已过期或连接已变化，请核对原指令";
const STORE_ERROR: &str = "发送队列暂不可用；原文件已保留，未重发";
#[derive(Clone)]
pub struct Engine(Arc<Inner>);
struct Inner {
    fence: WriteFence,
    ready: OnceLock<BackendReady>,
    data_root: PathBuf,
    question_root: OnceLock<PathBuf>,
    monitor: questions::Monitor,
    home: PathBuf,
    endpoint: Endpoint,
    rpc: Rpc,
    reads: Rpc,
    events: mpsc::Sender<Event>,
    // Consolidate event overflow into a single ordered queue snapshot.
    resync: AtomicBool,
    online: RwLock<HashMap<String, String>>,
    store: Arc<SyncMutex<Store>>,
    session: OnceLock<String>,
    rollout: OnceLock<Resolver>,
    questions: AtomicBool,
    launched: AtomicBool,
    closed: AtomicBool,
    lanes: SyncMutex<HashMap<String, Weak<Mutex<()>>>>,
    cooldown: Mutex<Option<Instant>>,
    cursors: Arc<SyncMutex<receipts::Cursors>>,
    trigger: Notify,
    tasks: SyncMutex<Vec<JoinHandle<()>>>,
    initial: SyncMutex<HashSet<String>>,
    terminal: SyncMutex<HashMap<(String, String), (Instant, State)>>,
    settings: settings::Editor,
    predictor: SyncMutex<prediction::Scheduler>,
}
fn fresh(msg: &V, limit: u64, legacy: bool) -> bool {
    let expiry = match msg.get("expiresAt") {
        None => return legacy,
        Some(v) => match v.as_u64() {
            Some(n) => n,
            None => return false,
        },
    };
    if expiry == 0 {
        return legacy;
    }
    let rem = expiry.saturating_sub(ms());
    rem > 0 && rem <= limit
}
fn error(p: &V, msg: &str) -> V {
    let mut out =
        json!({"type":"error","id":field(p,"id"),"operation":field(p,"type"),"message":msg});
    if matches!(field(p, "type"), "codex_send" | "codex_image_send")
        && matches!(msg, STORE_ERROR | LATE | "设备未配对或已断开")
    {
        out["retryDelivery"] = true.into()
    }
    out
}
fn ack(p: &V, r: &Row, msg: &str) -> V {
    json!({"type":"ack","id":field(p,"id"),"operation":field(p,"type"),"threadId":r.thread_id,"queueId":r.queue_id,"message":msg})
}
impl Engine {
    pub fn open(
        root: &Path,
        codex_home: &Path,
        codex: Option<PathBuf>,
        questions: bool,
    ) -> Result<(Self, mpsc::Receiver<Event>), String> {
        let store = Store::read(root)?;
        let initial = SyncMutex::new(
            store
                .rows()
                .iter()
                .filter(|r| !r.state.terminal())
                .map(|r| r.queue_id.clone())
                .collect(),
        );
        let endpoint = Endpoint::managed(codex);
        let (events, rx) = mpsc::channel(512);
        let inner = Inner {
            home: codex_home.to_owned(),
            rpc: Rpc::new(endpoint.clone()),
            reads: Rpc::new(endpoint.clone()),
            endpoint,
            events,
            resync: AtomicBool::new(false),
            data_root: root.to_owned(),
            question_root: OnceLock::new(),
            monitor: Default::default(),
            fence: Default::default(),
            ready: OnceLock::new(),
            online: Default::default(),
            store: Arc::new(SyncMutex::new(store)),
            session: OnceLock::new(),
            rollout: OnceLock::new(),
            questions: AtomicBool::new(questions),
            launched: AtomicBool::new(false),
            closed: AtomicBool::new(false),
            lanes: Default::default(),
            cooldown: Default::default(),
            cursors: Default::default(),
            trigger: Notify::new(),
            tasks: Default::default(),
            initial,
            terminal: Default::default(),
            settings: Default::default(),
            predictor: Default::default(),
        };
        Ok((Self(Arc::new(inner)), rx))
    }
    pub fn set_session(&self, s: String) {
        if !s.is_empty() && !self.live() {
            let _ = self.0.session.set(s);
        }
    }
    pub fn set_rollout(&self, r: Resolver) {
        let _ = self.0.rollout.set(r);
    }
    pub fn set_backend_ready(&self, f: BackendReady) {
        let _ = self.0.ready.set(f);
    }
    pub fn try_quiesce(&self) -> bool {
        self.0.fence.try_quiesce()
    }
    pub fn resume(&self) {
        self.0.fence.resume();
        self.0.trigger.notify_one();
    }
    pub async fn set_peer(&self, peer: &str, online: bool) {
        if !id(peer) || self.0.closed.load(Ordering::Acquire) {
            return;
        }
        {
            let mut peers = self.0.online.write().unwrap();
            if online {
                peers.entry(peer.to_owned()).or_default();
            } else {
                peers.remove(peer);
            }
        }
        if !online {
            self.0.settings.detach(peer);
            self.0.predictor.lock().unwrap().detach(peer);
        }
        self.toggle_questions();
    }
    pub async fn set_questions(&self, enabled: bool) {
        if self.0.questions.swap(enabled, Ordering::AcqRel) != enabled {
            self.toggle_questions();
            self.refresh_question_state();
        }
    }
    pub async fn watch(&self, peer: &str, thread: &str) {
        let changed = {
            let mut peers = self.0.online.write().unwrap();
            if let Some(v) = peers.get_mut(peer) {
                let changed = v != thread;
                *v = if thread_id(thread) {
                    thread.to_owned()
                } else {
                    String::new()
                };
                changed
            } else {
                false
            }
        };
        if changed {
            self.0.settings.detach(peer);
            self.0.predictor.lock().unwrap().detach(peer);
        }
    }
    fn live(&self) -> bool {
        self.0.launched.load(Ordering::Acquire) && !self.0.closed.load(Ordering::Acquire)
    }
    fn online(&self, peer: &str) -> bool {
        !self.0.closed.load(Ordering::Acquire) && self.0.online.read().unwrap().contains_key(peer)
    }
    fn watching(&self, peer: &str, thread: &str) -> bool {
        self.online(peer)
            && thread_id(thread)
            && self
                .0
                .online
                .read()
                .unwrap()
                .get(peer)
                .is_some_and(|v| v == thread)
    }
    fn authorized(&self, peer: &str, p: &V) -> bool {
        self.watching(peer, field(p, "threadId"))
            && fresh(p, 60_000, false)
            && self
                .0
                .session
                .get()
                .is_some_and(|s| s == field(p, "syncSession"))
    }
    fn lane(&self, thread: &str) -> Arc<Mutex<()>> {
        let mut lanes = self.0.lanes.lock().unwrap();
        if let Some(l) = lanes.get(thread).and_then(Weak::upgrade) {
            return l;
        }
        lanes.retain(|_, v| v.strong_count() > 0);
        let l = Arc::new(Mutex::new(()));
        lanes.insert(thread.to_owned(), Arc::downgrade(&l));
        l
    }
    async fn store<T: Send + 'static>(
        &self,
        f: impl FnOnce(&mut Store) -> R<T> + Send + 'static,
    ) -> R<T> {
        let shared = self.0.store.clone();
        tokio::task::spawn_blocking(move || {
            let mut db = shared.lock().map_err(|_| STORE_ERROR)?;
            f(&mut db)
        })
        .await
        .map_err(|_| STORE_ERROR)?
    }
    /// A dropped connection can cancel the awaiting task, but Windows writes
    /// already handed to spawn_blocking are not cancellable. Keep the shutdown
    /// barrier held *inside* the worker until the atomic replace is finished.
    async fn store_write<T: Send + 'static>(
        &self,
        f: impl FnOnce(&mut Store) -> R<T> + Send + 'static,
    ) -> R<T> {
        let permit = self.0.fence.acquire().ok_or(LATE)?;
        let me = self.clone();
        self.store(move |db| {
            let _permit = permit;
            if me.0.closed.load(Ordering::Acquire) {
                return Err(LATE);
            }
            f(db)
        })
        .await
    }
    async fn row(&self, key: &str) -> R<Row> {
        let key = key.to_owned();
        self.store(move |db| db.get(&key).cloned()).await
    }
    async fn change(
        &self,
        key: &str,
        reason: &'static str,
        f: impl FnOnce(&mut Row) -> R<()> + Send + 'static,
    ) -> R<Row> {
        let key = key.to_owned();
        let me = self.clone();
        self.store_write(move |db| {
            let old = db.get(&key)?.public(0);
            let r = db.update(&key, f)?;
            if r.public(0) != old || reason == "settings_changed" {
                me.queue_events(
                    db,
                    &r,
                    if reason.is_empty() {
                        r.state.as_str()
                    } else {
                        reason
                    },
                );
            }
            Ok(r)
        })
        .await
    }
    pub async fn protected_files(&self) -> Vec<String> {
        self.store(|db| {
            Ok(db
                .rows()
                .iter()
                .filter(|r| r.referenced())
                .flat_map(|r| [r.body.text.clone(), r.body.pending_text.clone()])
                .filter(|s| !s.is_empty())
                .collect())
        })
        .await
        .unwrap_or_default()
    }
    // Called with the store locked. Never wait for outbound capacity here:
    // the consumer itself may be making an operation on the same store.
    fn queue_events(&self, db: &mut Store, row: &Row, reason: &str) {
        let events = db.events(row, reason);
        if self.0.resync.load(Ordering::Acquire) {
            return;
        }
        for event in events {
            match self.0.events.try_send(Event::Broadcast(event)) {
                Ok(()) => (),
                Err(mpsc::error::TrySendError::Closed(_)) => return,
                Err(mpsc::error::TrySendError::Full(_)) => {
                    self.0.resync.store(true, Ordering::Release);
                    let me = self.clone();
                    self.track(tokio::spawn(async move {
                        if let Ok(permit) = me.0.events.clone().reserve_owned().await {
                            let sender = me.clone();
                            // Both clearing resync and consuming the reserved
                            // slot happen under the revision lock in one step.
                            let _ = me
                                .store(move |db| {
                                    if !sender.0.closed.load(Ordering::Acquire) {
                                        permit.send(Event::Broadcast(
                                            sender.snapshot_locked(db, String::new()),
                                        ));
                                    }
                                    sender.0.resync.store(false, Ordering::Release);
                                    Ok(())
                                })
                                .await;
                        }
                    }));
                    return;
                }
            }
        }
    }
    pub async fn rpc(&self, method: &str, params: V) -> Result<V, String> {
        if !self.live()
            || !matches!(
                method,
                "thread/read"
                    | "thread/list"
                    | "thread/loaded/list"
                    | "thread/turns/list"
                    | "thread/goal/get"
                    | "account/rateLimits/read"
                    | "account/usage/read"
                    | "model/list"
                    | "thread/queue/list"
            )
        {
            return Err("只读请求未启用".into());
        }
        self.0
            .reads
            .call(method, params)
            .await
            .map_err(|e| <&str>::from(e).to_owned())
    }
    pub fn weak_rpc(&self) -> ReadRpc {
        let weak = Arc::downgrade(&self.0);
        Arc::new(move |method, p| {
            let inner = weak.upgrade();
            Box::pin(async move {
                let engine = Self(inner.ok_or_else(|| "Bridge 已断开".to_owned())?);
                engine.rpc(&method, p).await
            })
        })
    }
    async fn enqueue(&self, peer: &str, p: V) -> R<V> {
        let peer = peer.to_owned();
        let me = self.clone();
        let response = self
            .store_write(move |db| {
                let row = Row::create(&p)?;
                if !me.online(&peer) {
                    return Err(LATE);
                }
                let (r, new) =
                    db.enqueue(row)
                        .map_err(|e| if e == CONFLICT { CONFLICT } else { STORE_ERROR })?;
                let mut out = ack(
                    &p,
                    &r,
                    if new {
                        "任务已加入执行队列"
                    } else {
                        "已恢复原排队任务"
                    },
                );
                out["duplicate"] = (!new).into();
                out["queueItem"] = db.item(&r);
                if new {
                    me.queue_events(db, &r, "enqueued");
                    me.0.trigger.notify_one();
                }
                Ok(out)
            })
            .await?;
        Ok(response)
    }
    async fn snapshot(&self, request: String) -> R<V> {
        let me = self.clone();
        self.store(move |db| Ok(me.snapshot_locked(db, request)))
            .await
    }
    fn snapshot_locked(&self, db: &Store, request: String) -> V {
        json!({"type":"codex_queue_snapshot","receiptLookup":1,"id":request,
            "error":"","items":db.snapshot(),"queueEpoch":db.epoch,"queueRevision":db.revision,
            "approvalsAvailable":false,"approvals":[],"approvalEpoch":"","approvalRevision":0,
            "nativeQuestions":self.questions_snapshot()
        })
    }
    async fn receipt(&self, p: V) -> R<V> {
        let request = field(&p, "id").to_owned();
        let key = field(&p, "queueId").to_owned();
        let t = field(&p, "threadId").to_owned();
        if !id(&key) || !id(&request) || !thread_id(&t) || key == request {
            return Err("无法核对该指令");
        }
        self.store(move|db|{
            let item=db.receipt(&t,&key);
            Ok(json!({"type":"codex_queue_receipt","id":request,"queueId":key,"threadId":t,
                "queueEpoch":db.epoch,"queueRevision":db.revision,"status":if item.is_null(){"unknown"}else{"found"},"item":item}))
        }).await
    }
    pub async fn handle(&self, peer: &str, p: V) -> Option<V> {
        if !self.online(peer) {
            return Some(error(&p, "设备未配对或已断开"));
        }
        let Some(_permit) = self.0.fence.acquire() else {
            return Some(error(&p, LATE));
        };
        let owner = json!({"id":field(&p,"id"),"type":field(&p,"type")});
        let result = match field(&p, "type") {
            "codex_send" | "codex_image_send" => self.enqueue(peer, p).await,
            "codex_queue_snapshot_request" => self.snapshot(field(&p, "id").to_owned()).await,
            "codex_queue_receipt_request" => self.receipt(p).await,
            "codex_prediction_request" => return self.predict(peer, &p).await,
            "codex_question_seen" => {
                self.seen(field(&p, "approvalId"));
                return None;
            }
            "codex_user_input" if field(&p, "approvalId").starts_with("native-question-") => {
                self.answer_question(peer, &p).await
            }
            "codex_native_settings_get"
            | "codex_native_settings_apply"
            | "codex_queued_settings_get"
            | "codex_queued_settings_apply" => return self.edit_settings(peer, &p).await,
            "codex_queue_cancel"
            | "codex_queue_retry"
            | "codex_queue_edit"
            | "codex_queue_steer"
            | "codex_queue_continue" => self.action(peer, &p).await,
            _ => return None,
        };
        Some(result.unwrap_or_else(|msg| error(&owner, msg)))
    }
    pub async fn shutdown(&self) {
        self.0.closed.store(true, Ordering::Release);
        self.0.online.write().unwrap().clear();
        self.toggle_questions();
        let jobs = std::mem::take(&mut *self.0.tasks.lock().unwrap());
        for j in &jobs {
            j.abort()
        }
        for j in jobs {
            let _ = j.await;
        }
        self.0.rpc.close().await;
        self.0.reads.close().await;
    }
}
