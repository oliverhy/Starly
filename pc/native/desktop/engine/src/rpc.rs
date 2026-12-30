//! Codex's managed proxy carries WebSocket frames over private stdio pipes.
//! No shell, TCP, PATH lookup, shared daemon shutdown, or mutation retry.
use crate::queue::Row;
use crate::{field, id, json, V};
use futures_util::{SinkExt, StreamExt};
use std::{
    collections::{HashMap, HashSet},
    path::PathBuf,
    process::Stdio,
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader},
    process::{Child, Command},
    sync::Mutex,
    time::timeout,
};
use tokio_tungstenite::{
    client_async_with_config,
    tungstenite::{
        protocol::{
            frame::{
                coding::{Data, OpCode},
                Frame,
            },
            WebSocketConfig,
        },
        Error as WsError, Message,
    },
    WebSocketStream,
};
const FRAME: usize = 17 * 1024 * 1024;
const DEADLINE: Duration = Duration::from_secs(12);

#[derive(Copy, Clone, PartialEq, Eq, Debug)]
pub(crate) enum Failure {
    Offline,
    Rejected,
    Uncertain,
    Oversized,
}
use Failure::*;
pub(crate) type Result<T> = std::result::Result<T, Failure>;
impl From<Failure> for &'static str {
    fn from(f: Failure) -> Self {
        match f {
            Offline => "Codex 本机后台服务未连接，尚未提交请求",
            Rejected => "Codex 拒绝原生请求，请在电脑核对",
            Uncertain => "Codex 本机通道中断或回执无法核对，不会重发",
            Oversized => "Codex 响应超出大小限制",
        }
    }
}
fn ws(e: WsError) -> Failure {
    if matches!(e, WsError::Capacity(_)) {
        Oversized
    } else {
        Uncertain
    }
}

trait Pipe: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Pipe for T {}
type Duplex = Box<dyn Pipe>;
enum Wire {
    Ws(WebSocketStream<Duplex>),
    Local(BufReader<Duplex>),
}
pub(crate) struct Session {
    wire: Wire,
    // Only the process WE spawned is a child. Never send daemon stop/kill.
    _process: Option<Child>,
    counter: u64,
    settings: HashMap<String, (Instant, V)>,
}
#[derive(Clone, Default)]
pub(crate) struct Endpoint {
    pub(super) program: Option<PathBuf>,
    #[cfg(test)]
    pub fixture: Option<tokio::sync::mpsc::UnboundedSender<(bool, tokio::io::DuplexStream)>>,
}
impl Endpoint {
    pub fn managed(program: Option<PathBuf>) -> Self {
        Self {
            program,
            ..Self::default()
        }
    }
    fn command(&self) -> Result<Command> {
        let exe = self
            .program
            .as_ref()
            .filter(|path| {
                path.is_absolute()
                    && path.is_file()
                    && path
                        .file_name()
                        .is_some_and(|name| name.eq_ignore_ascii_case("codex.exe"))
            })
            .ok_or(Offline)?;
        let mut c = Command::new(exe);
        c.creation_flags(0x08000000)
            .kill_on_drop(true)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        Ok(c)
    }
    async fn pipes(&self, temporary: bool) -> Result<(Duplex, Option<Child>)> {
        #[cfg(test)]
        if let Some(out) = &self.fixture {
            let (a, b) = tokio::io::duplex(65536);
            out.send((temporary, b)).map_err(|_| Offline)?;
            return Ok((Box::new(a), None));
        }
        let mut c = self.command()?;
        let mut child = c
            .args(["app-server", if temporary { "--stdio" } else { "proxy" }])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|_| Offline)?;
        let stream = tokio::io::join(
            child.stdout.take().ok_or(Offline)?,
            child.stdin.take().ok_or(Offline)?,
        );
        Ok((Box::new(stream), Some(child)))
    }
    async fn init(&self, temporary: bool, name: &str) -> Result<Session> {
        let (pipe, child) = self.pipes(temporary).await?;
        let wire = if temporary {
            Wire::Local(BufReader::new(pipe))
        } else {
            let cfg = WebSocketConfig::default()
                .max_message_size(Some(FRAME))
                .max_frame_size(Some(FRAME));
            let (socket, _) = client_async_with_config("ws://localhost/", pipe, Some(cfg))
                .await
                .map_err(ws)?;
            Wire::Ws(socket)
        };
        let mut session = Session {
            wire,
            _process: child,
            counter: 0,
            settings: HashMap::new(),
        };
        session.call("initialize",json!({"clientInfo":{"name":name,"version":"1.0"},"capabilities":{"experimentalApi":true}})).await?;
        session
            .send(&json!({"method":"initialized","params":{}}))
            .await?;
        Ok(session)
    }
    pub async fn open(&self, temporary: bool, name: &str) -> Result<Session> {
        match timeout(DEADLINE, self.init(temporary, name)).await {
            Ok(Ok(s)) => Ok(s),
            _ => Err(Offline),
        }
    }
    async fn probe(&self) -> Option<bool> {
        let mut c = self.command().ok()?;
        let mut child = c
            .args(["app-server", "daemon", "version"])
            .stderr(Stdio::piped())
            .spawn()
            .ok()?;
        let mut error = child.stderr.take()?.take(4096);
        let (ok, raw) = timeout(Duration::from_secs(3), async move {
            let mut raw = Vec::new();
            error.read_to_end(&mut raw).await.ok()?;
            Some((child.wait().await.ok()?.success(), raw))
        })
        .await
        .ok()??;
        if ok {
            return Some(true);
        }
        let err = String::from_utf8_lossy(&raw).to_ascii_lowercase();
        (err.contains("app-server-control")
            && regex::Regex::new(r"\bos error (?:2|3|61|111|10061)\b")
                .unwrap()
                .is_match(&err))
        .then_some(false)
    }
    // This path is never entered by polling, inspection, startup, or a replay.
    pub async fn wake(&self, gate: &Mutex<Option<Instant>>, live: impl Fn() -> bool) -> bool {
        let mut last = gate.lock().await;
        if !live() {
            return false;
        }
        match self.probe().await {
            Some(true) => return true,
            Some(false) => (),
            None => return false,
        }
        if !live() || last.is_some_and(|x| x.elapsed() < Duration::from_secs(60)) {
            return false;
        }
        let Ok(mut c) = self.command() else {
            return false;
        };
        *last = Some(Instant::now());
        let _ = timeout(
            Duration::from_secs(10),
            c.args(["app-server", "daemon", "start"]).status(),
        )
        .await;
        live() && self.probe().await == Some(true)
    }
}
impl Session {
    pub async fn send(&mut self, p: &V) -> Result<()> {
        let mut raw = serde_json::to_vec(p).map_err(|_| Uncertain)?;
        if raw.len() > FRAME {
            return Err(Oversized);
        }
        match &mut self.wire {
            Wire::Ws(socket) => {
                let n = 1024 * 1024;
                for (i, chunk) in raw.chunks(n).enumerate() {
                    let opcode = OpCode::Data(if i == 0 { Data::Text } else { Data::Continue });
                    let frame = Frame::message(chunk.to_vec(), opcode, (i + 1) * n >= raw.len());
                    socket.send(Message::Frame(frame)).await.map_err(ws)?;
                }
            }
            Wire::Local(stream) => {
                if !matches!(
                    field(p, "method"),
                    "initialize"
                        | "initialized"
                        | "thread/read"
                        | "thread/resume"
                        | "thread/settings/update"
                        | "thread/queue/list"
                        | "thread/turns/list"
                        | "thread/goal/get"
                ) {
                    return Err(Rejected);
                }
                raw.push(b'\n');
                stream
                    .get_mut()
                    .write_all(&raw)
                    .await
                    .map_err(|_| Uncertain)?;
                stream.get_mut().flush().await.map_err(|_| Uncertain)?;
            }
        }
        Ok(())
    }
    pub async fn recv(&mut self) -> Result<V> {
        let v: V = match &mut self.wire {
            Wire::Ws(socket) => loop {
                match socket.next().await.ok_or(Uncertain)?.map_err(ws)? {
                    Message::Text(s) => break serde_json::from_str(&s).map_err(|_| Uncertain)?,
                    Message::Ping(_) => socket.flush().await.map_err(ws)?,
                    Message::Pong(_) => continue,
                    _ => return Err(Uncertain),
                }
            },
            Wire::Local(stream) => {
                let mut b = Vec::new();
                stream
                    .take((FRAME + 1) as u64)
                    .read_until(b'\n', &mut b)
                    .await
                    .map_err(|_| Uncertain)?;
                if !b.ends_with(b"\n") {
                    return Err(Uncertain);
                }
                let p: V = serde_json::from_slice(&b).map_err(|_| Uncertain)?;
                if p.get("method").is_some() && p.get("id").is_some() {
                    return Err(Rejected);
                }
                p
            }
        };
        if v.is_object() {
            Ok(v)
        } else {
            Err(Uncertain)
        }
    }
    pub fn observe(&mut self, p: &V) {
        if p["method"] != "thread/settings/updated" {
            return;
        }
        let thread = field(&p["params"], "threadId");
        let settings = &p["params"]["threadSettings"];
        if !crate::thread_id(thread) || !settings.is_object() {
            return;
        }
        self.settings
            .retain(|_, (t, _)| t.elapsed() < Duration::from_secs(30));
        if self.settings.len() >= 32 && !self.settings.contains_key(thread) {
            return;
        }
        let mut snap = json!({});
        for k in ["model", "effort", "serviceTier"] {
            if let Some(v) = settings.get(k) {
                snap[k] = v.clone()
            }
        }
        self.settings
            .insert(thread.to_owned(), (Instant::now(), snap));
    }
    pub async fn call(&mut self, method: &str, params: V) -> Result<V> {
        self.counter += 1;
        let request = self.counter;
        self.send(&json!({"id":request,"method":method,"params":params}))
            .await?;
        loop {
            let mut p = self.recv().await?;
            if p.get("method").is_some() || p["id"] != request {
                self.observe(&p);
                continue;
            }
            if p.get("error").is_some() {
                return Err(Rejected);
            }
            return if p["result"].is_object() {
                Ok(p["result"].take())
            } else {
                Err(Uncertain)
            };
        }
    }
}

#[derive(Clone)]
pub(crate) struct Rpc {
    endpoint: Endpoint,
    pool: Arc<Mutex<Option<Session>>>,
    temporary: bool,
    large: Arc<Mutex<String>>,
}
impl Rpc {
    pub fn new(endpoint: Endpoint) -> Self {
        Self {
            endpoint,
            pool: Arc::new(Mutex::new(None)),
            temporary: false,
            large: Arc::new(Mutex::new(String::new())),
        }
    }
    pub fn temporary(endpoint: Endpoint) -> Self {
        Self {
            temporary: true,
            ..Self::new(endpoint)
        }
    }
    pub async fn close(&self) {
        self.pool.lock().await.take();
    }
    pub async fn observed(&self, thread: &str) -> Option<V> {
        self.pool
            .lock()
            .await
            .as_ref()?
            .settings
            .get(thread)
            .filter(|(t, _)| t.elapsed() <= Duration::from_secs(30))
            .map(|(_, s)| s.clone())
    }
    pub async fn call(&self, method: &str, params: V) -> Result<V> {
        // Own the session until a complete response is received. Cancellation,
        // including mid-fragment cancellation, discards it rather than reusing
        // a pipe with an ambiguous boundary.
        let mut slot = self.pool.lock().await;
        let mut saved = slot.take();
        if method == "thread/queue/add" {
            if let Some(c) = saved.as_mut() {
                if !matches!(timeout(Duration::from_secs(2),c.call("thread/loaded/list",json!({"limit":1}))).await,Ok(Ok(v)) if v["data"].is_array())
                {
                    saved = None
                }
            }
        }
        let mut session = match saved {
            Some(c) => c,
            None => {
                self.endpoint
                    .open(
                        self.temporary,
                        if self.temporary {
                            "starly_settings"
                        } else {
                            "starly_native_queue"
                        },
                    )
                    .await?
            }
        };
        let result = timeout(DEADLINE, session.call(method, params))
            .await
            .map_err(|_| Uncertain)?;
        if result.is_ok() || matches!(result, Err(Rejected)) {
            *slot = Some(session)
        }
        result
    }
    pub async fn list(&self, thread: &str, ids_only: bool) -> Result<Vec<V>> {
        let mut entries = Vec::new();
        let mut seen = HashSet::new();
        let mut ids = HashSet::new();
        let mut cursor = String::new();
        let mut limit = if self.large.lock().await.as_str() == thread {
            1
        } else {
            100
        };
        let mut bytes = 0;
        for _ in 0..100 {
            let mut params = json!({"threadId":thread,"limit":limit});
            if !cursor.is_empty() {
                params["cursor"] = json!(cursor)
            }
            let mut res = match self.call("thread/queue/list", params.clone()).await {
                Err(Oversized) if limit > 1 => {
                    *self.large.lock().await = thread.to_owned();
                    params["limit"] = 1.into();
                    limit = 1;
                    self.call("thread/queue/list", params).await?
                }
                other => other?,
            };
            let data = res["data"].as_array_mut().ok_or(Uncertain)?;
            for item in data.drain(..) {
                let iid = field(&item, "id");
                if !id(iid) || !ids.insert(iid.to_owned()) || ids.len() > 10_000 {
                    return Err(Uncertain);
                }
                if ids_only {
                    entries.push(json!({"id":iid}))
                } else {
                    if let Some(parts) = item["input"].as_array() {
                        bytes += parts
                            .iter()
                            .map(|v| field(v, "url").len() + field(v, "text").len())
                            .sum::<usize>();
                        if bytes > 128 * 1024 * 1024 {
                            return Err(Oversized);
                        }
                    }
                    entries.push(item)
                }
            }
            match res.get("nextCursor") {
                None | Some(V::Null) => return Ok(entries),
                Some(V::String(s)) if s.is_empty() => return Ok(entries),
                Some(V::String(s)) if s.len() <= 4096 && seen.insert(s.clone()) => {
                    cursor = s.to_owned()
                }
                _ => return Err(Uncertain),
            }
        }
        Err(Oversized)
    }
    pub async fn add(&self, r: &Row) -> Result<()> {
        let v=self.call("thread/queue/add",json!({"threadId":r.thread_id,"clientUserMessageId":r.queue_id,"input":r.body.native_input(&r.body.text)})).await?;
        let q = &v["queuedSubmission"];
        if !id(field(q, "id"))
            || q["clientUserMessageId"] != r.queue_id
            || ((q.get("input").is_some() || !r.body.urls().is_empty())
                && !r.body.matches(&q["input"], &r.body.text))
        {
            return Err(Uncertain);
        }
        Ok(())
    }
    pub async fn edit(&self, r: &Row, native: &str, text: &str) -> Result<()> {
        let v=self.call("thread/queue/update",json!({"threadId":r.thread_id,"queuedSubmissionId":native,"input":r.body.native_input(text)})).await?;
        let q = &v["queuedSubmission"];
        if q["id"] != native
            || q["clientUserMessageId"] != r.queue_id
            || !r.body.matches(&q["input"], text)
        {
            return Err(Uncertain);
        }
        Ok(())
    }
    pub async fn delete(&self, thread: &str, native: &str) -> Result<()> {
        let v = self
            .call(
                "thread/queue/delete",
                json!({"threadId":thread,"queuedSubmissionId":native}),
            )
            .await?;
        if v["deleted"] == true {
            Ok(())
        } else {
            Err(Uncertain)
        }
    }
    pub async fn status(&self, thread: &str) -> Result<String> {
        let v = self
            .call(
                "thread/read",
                json!({"threadId":thread,"includeTurns":false}),
            )
            .await?;
        let s = field(&v["thread"]["status"], "type");
        if v["thread"]["id"] != thread
            || !matches!(s, "idle" | "active" | "notLoaded" | "systemError")
        {
            return Err(Uncertain);
        }
        Ok(s.to_owned())
    }
    pub async fn latest(&self, thread: &str) -> Result<(String, String)> {
        let v = self
            .call(
                "thread/turns/list",
                json!({"threadId":thread,"limit":1,"sortDirection":"desc","itemsView":"notLoaded"}),
            )
            .await?;
        let data = v["data"].as_array().ok_or(Uncertain)?;
        if data.len() != 1 || !id(field(&data[0], "id")) || !id(field(&data[0], "status")) {
            return Err(Uncertain);
        }
        Ok((
            field(&data[0], "id").into(),
            field(&data[0], "status").into(),
        ))
    }
    pub async fn no_goal(&self, thread: &str) -> Result<bool> {
        let v = self
            .call("thread/goal/get", json!({"threadId":thread}))
            .await?;
        let goal = v.get("goal").ok_or(Uncertain)?;
        Ok(goal.is_null() || matches!(field(goal, "status"), "completed" | "complete"))
    }
    pub async fn start(&self, thread: &str, native: &str) -> Result<()> {
        if !id(native) {
            return Err(Rejected);
        }
        let v = self
            .call(
                "thread/queue/start",
                json!({"threadId":thread,"queuedSubmissionId":native}),
            )
            .await?;
        if id(field(&v["turn"], "id")) && v["turn"]["status"] == "inProgress" {
            Ok(())
        } else {
            Err(Uncertain)
        }
    }
    pub async fn steer(&self, r: &Row, turn: &str) -> Result<()> {
        if !r.body.urls().is_empty() || !id(turn) || r.body.text.trim().is_empty() {
            return Err(Rejected);
        }
        let v=self.call("turn/steer",json!({"threadId":r.thread_id,"clientUserMessageId":r.queue_id,"expectedTurnId":turn,"input":r.body.native_input(&r.body.text)})).await?;
        if v["turnId"] == turn {
            Ok(())
        } else {
            Err(Uncertain)
        }
    }
    pub async fn resume(&self, thread: &str) -> Result<()> {
        let v = self
            .call(
                "thread/resume",
                json!({"threadId":thread,"excludeTurns":true}),
            )
            .await?;
        if v["thread"]["id"] == thread {
            Ok(())
        } else {
            Err(Uncertain)
        }
    }
}
