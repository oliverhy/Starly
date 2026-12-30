//! Starly Bridge live backends: Codex private stdio server and explicit
//! Windows foreground composer delivery. There is no PATH/shell fallback.
use serde_json::{json, Value as V};
use std::{
    collections::{HashMap, HashSet, VecDeque},
    future::Future,
    path::{Path, PathBuf},
    pin::Pin,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex as StdMutex, OnceLock, RwLock,
    },
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use tokio::sync::{mpsc, oneshot, Mutex};
type R<T> = Result<T, &'static str>;
const OFFLINE: &str = "Codex 本机后台服务暂不可用";
const STALE: &str = "设备已断开或操作已过期，请重新核对";
const INVALID: &str = "操作参数无效，请刷新核对";
const UNCERTAIN: &str = "提交结果无法核对，请在电脑查看原任务，不会自动重发";

fn ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
fn field<'a>(v: &'a V, k: &str) -> &'a str {
    v.get(k).and_then(V::as_str).unwrap_or("")
}
fn uuid(t: &str) -> bool {
    t.len() == 36
        && t.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        })
}
fn id(s: &str) -> bool {
    !s.is_empty() && s.chars().count() <= 256 && s.trim() == s && !s.chars().any(char::is_control)
}
fn nonce() -> String {
    let mut b = [0u8; 16];
    getrandom::getrandom(&mut b).expect("OS randomness required");
    hex::encode(b)
}
fn ack(p: &V, message: &str) -> V {
    json!({"type":"ack","id":field(p,"id"),"operation":field(p,"type"),"message":message})
}
fn err(p: &V, message: &str) -> V {
    json!({"type":"error","id":field(p,"id"),"operation":field(p,"type"),"message":message})
}
fn delivery(state: &str, error: &str) -> V {
    json!({"state":state,"error":error})
}

pub enum BackendEvent {
    Broadcast(V),
    Reply(String, V),
    Native(String, V),
    Terminal {
        thread: String,
        turn: String,
        status: String,
    },
}
pub type Roots = Arc<dyn Fn() -> Pin<Box<dyn Future<Output = Vec<PathBuf>> + Send>> + Send + Sync>;
pub type Info =
    Arc<dyn Fn(String) -> Pin<Box<dyn Future<Output = Option<V>> + Send>> + Send + Sync>;
pub type ReadRpc =
    Arc<dyn Fn(String, V) -> Pin<Box<dyn Future<Output = Result<V, String>> + Send>> + Send + Sync>;

mod approvals;
mod cdp;
mod desktop;
mod goals;
mod input;
mod session;
mod tasks;
#[cfg(test)]
mod tests;
mod wire;

#[derive(Clone)]
pub struct Backend(Arc<Inner>);
struct Replay {
    key: String,
    hash: [u8; 32],
    answer: Option<V>,
    time: Instant,
}
struct Inner {
    fence: starly_engine::WriteFence,
    home: PathBuf,
    launcher: wire::Launcher,
    events: mpsc::Sender<BackendEvent>,
    closed: AtomicBool,
    peers: RwLock<HashSet<String>>,
    state: StdMutex<session::State>,
    link: Mutex<Option<Arc<wire::Link>>>,
    writer: Mutex<()>,
    ui: Arc<Mutex<()>>,
    summary: OnceLock<Info>,
    goal: OnceLock<Info>,
    roots: OnceLock<Roots>,
    read_rpc: OnceLock<ReadRpc>,
    replay: StdMutex<VecDeque<Replay>>,
}
impl Backend {
    pub fn new(codex_home: &Path, codex: Option<PathBuf>) -> (Self, mpsc::Receiver<BackendEvent>) {
        let (events, output) = mpsc::channel(512);
        (
            Self(Arc::new(Inner {
                home: codex_home.to_path_buf(),
                launcher: wire::Launcher {
                    program: codex,
                    ..Default::default()
                },
                events,
                closed: AtomicBool::new(false),
                fence: Default::default(),
                peers: Default::default(),
                state: StdMutex::new(session::State::cold()),
                link: Default::default(),
                writer: Default::default(),
                ui: Default::default(),
                summary: OnceLock::new(),
                goal: OnceLock::new(),
                roots: OnceLock::new(),
                read_rpc: OnceLock::new(),
                replay: Default::default(),
            })),
            output,
        )
    }
    pub fn set_roots(&self, f: Roots) {
        let _ = self.0.roots.set(f);
    }
    /// Resolve the versioned desktop binary only when launching a new
    /// private app-server. This local host callback is never a wire option.
    pub fn set_program_resolver(&self, f: Arc<dyn Fn() -> Option<PathBuf> + Send + Sync>) {
        let _ = self.0.launcher.resolve.set(f);
    }
    pub fn set_goal(&self, f: Info) {
        let _ = self.0.goal.set(f);
    }
    pub fn set_summary(&self, f: Info) {
        let _ = self.0.summary.set(f);
    }
    pub fn set_read_rpc(&self, f: ReadRpc) {
        let _ = self.0.read_rpc.set(f);
    }
    fn closed(&self) -> bool {
        self.0.closed.load(Ordering::Acquire)
    }
    fn online(&self, peer: &str) -> bool {
        !self.closed() && self.0.peers.read().unwrap().contains(peer)
    }
    pub async fn set_peer(&self, peer: &str, online: bool) {
        let mut peers = self.0.peers.write().unwrap();
        if online && !self.closed() && id(peer) {
            peers.insert(peer.into());
        } else {
            peers.remove(peer);
        }
    }
    async fn emit(&self, event: BackendEvent) {
        if !self.closed() {
            let _ = self.0.events.send(event).await;
        }
    }
    pub async fn rpc(&self, method: &str, params: V) -> Result<V, String> {
        if !matches!(
            method,
            "thread/read"
                | "thread/list"
                | "thread/loaded/list"
                | "thread/turns/list"
                | "thread/goal/get"
                | "model/list"
                | "account/rateLimits/read"
                | "account/usage/read"
        ) {
            return Err(INVALID.into());
        }
        let link = self.connection().await.map_err(|e| <&str>::from(e))?;
        link.call(method, params)
            .await
            .map_err(|e| <&str>::from(e).to_owned())
    }
    fn claim(&self, p: &V) -> Option<V> {
        use sha2::{Digest, Sha256};
        let key = field(p, "id");
        if !id(key) {
            return Some(err(p, INVALID));
        }
        let hash: [u8; 32] = Sha256::digest(serde_json::to_vec(p).unwrap()).into();
        let mut cache = self.0.replay.lock().unwrap();
        if let Some(prev) = cache.iter().find(|r| r.key == key) {
            return Some(if prev.hash != hash {
                err(p, "请求编号已被使用，请检查原操作")
            } else {
                prev.answer
                    .clone()
                    .unwrap_or_else(|| err(p, "原操作尚未核对，不会重复执行"))
            });
        }
        if cache.len() >= 512 {
            let Some(i) = cache
                .iter()
                .position(|r| r.answer.is_some() || r.time.elapsed() > Duration::from_secs(600))
            else {
                return Some(err(p, "操作繁忙，请稍后核对"));
            };
            cache.remove(i);
        }
        cache.push_back(Replay {
            key: key.into(),
            hash,
            answer: None,
            time: Instant::now(),
        });
        None
    }
    pub async fn handle(&self, peer: &str, p: V) -> Option<V> {
        let ty = field(&p, "type");
        if !matches!(
            ty,
            "input"
                | "enter"
                | "codex_create"
                | "codex_interrupt"
                | "codex_goal_update"
                | "codex_rename"
                | "codex_archive"
                | "codex_approval_decision"
                | "codex_user_input"
        ) || ty == "codex_user_input" && field(&p, "approvalId").starts_with("native-question-")
        {
            return None;
        }
        if !self.online(peer) {
            return Some(err(&p, STALE));
        }
        let Some(_permit) = self.0.fence.acquire() else {
            return Some(err(&p, STALE));
        };
        if let Some(answer) = self.claim(&p) {
            return Some(answer);
        }
        let response = match ty {
            "input" | "enter" => self.input(peer, &p).await,
            "codex_create" => self.create(peer, &p).await,
            "codex_interrupt" | "codex_rename" | "codex_archive" => {
                self.update_task(peer, &p).await
            }
            "codex_goal_update" => self.goal_update(peer, &p).await,
            "codex_approval_decision" | "codex_user_input" => self.answer(peer, &p).await,
            _ => unreachable!(),
        }
        .unwrap_or_else(|message| err(&p, message));
        if let Some(row) = self
            .0
            .replay
            .lock()
            .unwrap()
            .iter_mut()
            .find(|r| r.key == field(&p, "id"))
        {
            row.answer = Some(response.clone());
        }
        Some(response)
    }
    /// A UI should offer graceful exit once active private turns complete.
    pub fn has_active(&self) -> bool {
        let s = self.0.state.lock().unwrap();
        self.0.fence.active() || !s.running.is_empty() || !s.approvals.is_empty()
    }
    pub fn try_quiesce(&self) -> bool {
        if !self.0.fence.try_quiesce() {
            return false;
        }
        if self.has_active() {
            self.0.fence.resume();
            return false;
        }
        true
    }
    pub fn resume(&self) {
        self.0.fence.resume();
    }
    pub fn preflight(&self) -> starly_engine::BackendReady {
        use starly_engine::DispatchCheck::*;
        let weak = Arc::downgrade(&self.0);
        Arc::new(move |t, mode| {
            let Some(app) = weak.upgrade() else {
                return Offline;
            };
            if app.closed.load(Ordering::Acquire) {
                return Offline;
            }
            if app.state.lock().unwrap().busy(t) {
                return Busy;
            }
            if matches!(mode, "cdp" | "desktop") && input::locked() {
                return Locked;
            }
            Ready
        })
    }
    pub async fn shutdown(&self) {
        self.0.closed.store(true, Ordering::Release);
        self.0.peers.write().unwrap().clear();
        if let Some(link) = self.0.link.lock().await.take() {
            link.stop()
        }
        self.0.state.lock().unwrap().reset("");
    }
}
