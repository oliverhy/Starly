//! Single-reader JSON-RPC over a private child. Reply correlation and prompts
//! stay bound to this connection. A failed write poisons the pipe; the next
//! request may open a new pipe, but is never a replay of the failed one.
use super::*;
use std::{process::Stdio, sync::Weak};
use tokio::{
    io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader},
    process::{Child, Command},
    task::JoinHandle,
    time::timeout,
};
const MAX: usize = 32 * 1024 * 1024;
type Reader = Box<dyn AsyncRead + Unpin + Send>;
type Writer = Box<dyn AsyncWrite + Unpin + Send>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Fault {
    Offline,
    Rejected,
    Active,
    Writer,
    Uncertain,
    Invalid,
}
impl From<Fault> for &'static str {
    fn from(e: Fault) -> Self {
        match e {
            Fault::Offline => OFFLINE,
            Fault::Rejected => "Codex 拒绝了请求，请在电脑核对",
            Fault::Active => "该任务仍有运行中的轮次",
            Fault::Writer => "桌面或其他程序正在使用该任务",
            Fault::Uncertain => UNCERTAIN,
            Fault::Invalid => INVALID,
        }
    }
}
pub(super) type Result<T> = std::result::Result<T, Fault>;
fn rejected(v: &V) -> Fault {
    let s = field(v, "message").to_ascii_lowercase();
    if s.contains("active turn") || s.contains("turn already") || s.contains("already in progress")
    {
        Fault::Active
    } else if s.contains("active writer")
        || s.contains("already has a writer")
        || s.contains("another writer")
        || s.contains("another app")
        || s.contains("writer lock")
        || s.contains("writer is active")
    {
        Fault::Writer
    } else {
        Fault::Rejected
    }
}
#[derive(Default)]
pub(super) struct Launcher {
    pub program: Option<PathBuf>,
    pub resolve: OnceLock<Arc<dyn Fn() -> Option<PathBuf> + Send + Sync>>,
    #[cfg(test)]
    pub fixture: Option<mpsc::UnboundedSender<tokio::io::DuplexStream>>,
}
impl Launcher {
    fn program(&self) -> Result<PathBuf> {
        let path = match self.resolve.get() {
            Some(resolve) => resolve(),
            None => self.program.clone(),
        };
        path.filter(|p|{
            p.is_absolute()
                && matches!(p.components().next(),Some(std::path::Component::Prefix(prefix)) if matches!(prefix.kind(),std::path::Prefix::Disk(_)|std::path::Prefix::VerbatimDisk(_)))
                && p.file_name().is_some_and(|n|n.eq_ignore_ascii_case("codex.exe"))
                && p.is_file()
        }).ok_or(Fault::Offline)
    }
    fn launch(&self) -> Result<(Reader, Writer, Option<Child>)> {
        #[cfg(test)]
        if let Some(tx) = &self.fixture {
            let (app, mock) = tokio::io::duplex(65536);
            tx.send(mock).map_err(|_| Fault::Offline)?;
            let (input, output) = tokio::io::split(app);
            return Ok((Box::new(input), Box::new(output), None));
        }
        let launch = |exe: PathBuf| {
            Command::new(exe)
                .arg("app-server")
                .creation_flags(0x08000000)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .kill_on_drop(true)
                .spawn()
        };
        let mut child = match launch(self.program()?) {
            // A desktop upgrade can replace a version folder between
            // discovery and CreateProcess. No process/packet existed yet.
            Err(e) if e.kind() == std::io::ErrorKind::NotFound && self.resolve.get().is_some() => {
                launch(self.program()?).map_err(|_| Fault::Offline)?
            }
            result => result.map_err(|_| Fault::Offline)?,
        };
        let (input, output) = (
            child.stdout.take().ok_or(Fault::Offline)?,
            child.stdin.take().ok_or(Fault::Offline)?,
        );
        Ok((Box::new(input), Box::new(output), Some(child)))
    }
}
pub(super) struct Link {
    pub epoch: String,
    live: AtomicBool,
    stopped: Arc<tokio::sync::Notify>,
    sequence: AtomicU64,
    output: Mutex<Writer>,
    waiting: StdMutex<HashMap<u64, oneshot::Sender<Result<V>>>>,
    reader: OnceLock<JoinHandle<()>>,
    _child: Option<Child>,
    pub uncertain: AtomicBool,
}
impl Drop for Link {
    fn drop(&mut self) {
        if let Some(h) = self.reader.take() {
            h.abort()
        }
    }
}
struct Ticket<'a> {
    link: &'a Link,
    id: u64,
    writer: bool,
    may_have_sent: bool,
}
impl Drop for Ticket<'_> {
    fn drop(&mut self) {
        self.link.waiting.lock().unwrap().remove(&self.id);
        if self.writer && self.may_have_sent {
            self.link.uncertain.store(true, Ordering::Release)
        }
    }
}
struct Writing<'a> {
    link: &'a Link,
    safe: bool,
}
impl Drop for Writing<'_> {
    fn drop(&mut self) {
        if !self.safe {
            self.link.stop()
        }
    }
}
impl Link {
    #[cfg(test)]
    pub async fn hold_output(&self) -> impl Drop + '_ {
        self.output.lock().await
    }
    pub fn alive(&self) -> bool {
        self.live.load(Ordering::Acquire)
    }
    pub fn stop(&self) {
        self.live.store(false, Ordering::Release);
        self.stopped.notify_one();
        self.waiting.lock().unwrap().clear()
    }
    pub fn writable(&self) -> bool {
        self.alive() && !self.uncertain.load(Ordering::Acquire)
    }
    pub async fn send(&self, packet: &V) -> Result<()> {
        if !self.alive() {
            return Err(Fault::Offline);
        }
        let mut writer = timeout(Duration::from_secs(5), self.output.lock())
            .await
            .map_err(|_| Fault::Offline)?;
        if !self.alive() {
            return Err(Fault::Offline);
        }
        self.send_locked(&mut writer, packet).await
    }
    /// A permission decision or question response can expire while another
    /// frame is writing. Claim the prompt only after acquiring the output
    /// slot. On timeout/disconnect before the claim, the original remains
    /// answerable; after a partial frame we must never replay it.
    pub async fn send_prompt(
        &self,
        claim: impl FnOnce() -> R<(V, BackendEvent)>,
    ) -> R<(BackendEvent, bool)> {
        let mut writer = timeout(Duration::from_secs(5), self.output.lock())
            .await
            .map_err(|_| "电脑通道繁忙，尚未提交，请重新确认")?;
        if !self.alive() {
            return Err(OFFLINE);
        }
        let (reply, notice) = claim()?;
        let sent = self.send_locked(&mut writer, &reply).await.is_ok();
        Ok((notice, sent))
    }
    async fn send_locked(&self, writer: &mut Writer, packet: &V) -> Result<()> {
        let mut body = serde_json::to_vec(packet).map_err(|_| Fault::Invalid)?;
        if body.len() >= MAX {
            return Err(Fault::Invalid);
        }
        body.push(b'\n');
        let mut guard = Writing {
            link: self,
            safe: false,
        };
        let written = timeout(Duration::from_secs(10), async {
            writer.write_all(&body).await?;
            writer.flush().await
        })
        .await;
        if !matches!(written, Ok(Ok(()))) {
            return Err(Fault::Uncertain);
        }
        guard.safe = true;
        Ok(())
    }
    pub async fn call(&self, method: &str, params: V) -> Result<V> {
        let writer = matches!(
            method,
            "thread/start" | "thread/resume" | "turn/start" | "turn/steer"
        );
        if writer && !self.writable() {
            return Err(Fault::Uncertain);
        }
        let id = self.sequence.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = oneshot::channel();
        {
            let mut map = self.waiting.lock().unwrap();
            if map.len() >= 128 || !self.alive() {
                return Err(Fault::Offline);
            }
            map.insert(id, tx);
        }
        let mut ticket = Ticket {
            link: self,
            id,
            writer,
            may_have_sent: true,
        };
        let request = json!({"id":id,"method":method,"params":params});
        if let Err(e) = self.send(&request).await {
            ticket.may_have_sent = e == Fault::Uncertain;
            return Err(e);
        }
        let result = timeout(Duration::from_secs(if writer { 30 } else { 12 }), rx)
            .await
            .map_err(|_| Fault::Uncertain)?
            .map_err(|_| Fault::Uncertain)?;
        ticket.may_have_sent = matches!(result, Err(Fault::Uncertain));
        result
    }
    fn response(&self, mut packet: V) {
        let Some(id) = packet["id"].as_u64() else {
            return;
        };
        let Some(tx) = self.waiting.lock().unwrap().remove(&id) else {
            return;
        };
        let r = if let Some(e) = packet.get("error") {
            Err(rejected(e))
        } else if let Some(v) = packet.get_mut("result") {
            Ok(v.take())
        } else {
            Err(Fault::Uncertain)
        };
        let _ = tx.send(r);
    }
    async fn reader(parent: Weak<Inner>, link: Weak<Link>, input: Reader) {
        let mut reader = BufReader::with_capacity(64 * 1024, input);
        let mut bytes = Vec::new();
        loop {
            bytes.clear();
            let stop = async {
                if let Some(signal) = link.upgrade().map(|l| l.stopped.clone()) {
                    signal.notified().await;
                }
            };
            let mut frame = (&mut reader).take(MAX as u64 + 1);
            let result = tokio::select! {
                _=stop=>break,
                r=frame.read_until(b'\n',&mut bytes)=>r,
            };
            if result.is_err() || bytes.len() > MAX || !bytes.ends_with(b"\n") {
                break;
            }
            let packet = serde_json::from_slice::<V>(&bytes);
            // A large thread/read or media response may be followed by
            // hours of idle time. Do not pin its frame in the reader.
            if bytes.capacity() > 1024 * 1024 {
                bytes = Vec::new()
            }
            let Ok(packet) = packet else {
                continue;
            };
            let (Some(me), Some(wire)) = (parent.upgrade(), link.upgrade()) else {
                return;
            };
            if !wire.alive() {
                break;
            }
            if packet.get("method").is_none() {
                wire.response(packet);
                continue;
            }
            Backend(me).server_packet(&wire, packet).await;
        }
        if let Some(wire) = link.upgrade() {
            wire.stop();
            if let Some(app) = parent.upgrade() {
                Backend(app).disconnected(&wire.epoch).await
            }
        }
    }
    async fn attach(me: &Backend) -> Result<Arc<Self>> {
        let (input, output, child) = me.0.launcher.launch()?;
        let link = Arc::new(Self {
            epoch: nonce(),
            live: AtomicBool::new(true),
            stopped: Default::default(),
            sequence: AtomicU64::new(1),
            output: Mutex::new(output),
            waiting: Default::default(),
            reader: OnceLock::new(),
            _child: child,
            uncertain: AtomicBool::new(false),
        });
        let reader = tokio::spawn(Self::reader(
            Arc::downgrade(&me.0),
            Arc::downgrade(&link),
            input,
        ));
        let _ = link.reader.set(reader);
        let result=link.call("initialize",json!({"clientInfo":{"name":"starly","title":"Starly","version":"2.1.0"},"capabilities":{"experimentalApi":true}})).await?;
        if !result.is_object() {
            return Err(Fault::Offline);
        }
        link.send(&json!({"method":"initialized","params":{}}))
            .await?;
        Ok(link)
    }
}
impl Backend {
    pub(super) async fn connection(&self) -> Result<Arc<Link>> {
        let mut slot = self.0.link.lock().await;
        if self.closed() {
            return Err(Fault::Offline);
        }
        if let Some(link) = slot.as_ref().filter(|l| l.alive()) {
            return Ok(link.clone());
        }
        if let Some(old) = slot.take() {
            self.disconnected(&old.epoch).await
        }
        let link = Link::attach(self).await?;
        if !link.alive() || self.closed() {
            return Err(Fault::Offline);
        }
        self.0.state.lock().unwrap().reset(&link.epoch);
        *slot = Some(link.clone());
        Ok(link)
    }
}
