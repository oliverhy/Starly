# starly_backend · host contract

Only the local host may construct a Backend; never obtain the executable or environment from a mobile request. Construction is side-effect free. Attach only paired, verified clients. Mobile sends must first use starly_engine's durable queue. Existing mode values are background, desktop and cdp; native_queue never enters this crate. The CDP port comes solely from the local STARLY_CODEX_CDP_PORT environment (default 9222).

```rust
pub type Roots = Arc<dyn Fn()->Pin<Box<dyn Future<Output=Vec<PathBuf>>+Send>>+Send+Sync>;
pub type Info = Arc<dyn Fn(String)->Pin<Box<dyn Future<Output=Option<Value>>+Send>>+Send+Sync>;
pub type ReadRpc = Arc<dyn Fn(String, Value)->Pin<Box<dyn Future<Output=Result<Value,String>>+Send>>+Send+Sync>;
#[derive(Clone)]
pub struct Backend { /* shared */ }
impl Backend {
    pub fn new(codex_home:&Path,codex:Option<PathBuf>)->(Backend,mpsc::Receiver<BackendEvent>);
    pub fn set_program_resolver(&self, f:Arc<dyn Fn()->Option<PathBuf>+Send+Sync>); // local, live mode only; re-resolve versioned codex.exe when launching a new private process
    pub fn set_roots(&self, roots:Roots); // sync.workspace_roots()
    pub fn set_goal(&self, goal:Info); // sync.goal(thread)
    pub fn set_summary(&self, summary:Info); // sync.summary(thread)
    pub fn set_read_rpc(&self, rpc:ReadRpc); // Engine::rpc; optional for desktop receipts
    pub fn question_owner(&self)->starly_engine::QuestionOwner; // inject Engine::set_question_owner
    pub async fn read_stream(&self,thread:&str)->Result<String,String>; // CDP read-only, current task
    pub async fn read_settings(&self,thread:&str)->Result<Value,String>; // CDP read-only, current task
    pub async fn set_peer(&self,peer:&str,online:bool);
    pub async fn handle(&self,peer:&str,p:Value)->Option<Value>;
    pub async fn deliver(&self,item:Value)->Value; // only for Event::Backend{ item, answer }
    pub async fn snapshot(&self)->Value; // extend codex_queue_snapshot with all returned keys
    pub async fn rpc(&self,method:&str,params:Value)->Result<Value,String>; // read-only whitelist
    pub async fn shutdown(&self);
    pub fn has_active(&self)->bool;
    pub fn preflight(&self)->starly_engine::BackendReady; // inject Engine::set_backend_ready
    pub fn try_quiesce(&self)->bool;
    pub fn resume(&self);
}
pub enum BackendEvent{
    Broadcast(Value), Reply(String,Value), Native(String,Value),
    Terminal{thread:String,turn:String,status:String},
}
```

- Supported direct commands: input, enter, codex_create (resolve staged attachments before passing to Backend), codex_interrupt, codex_goal_update, codex_rename, codex_archive, codex_approval_decision, codex_user_input (non-native approval ids only).
- Pass Native to Sync::native_event and Terminal to Engine::terminal. Drain events independently of request execution. Broadcast/Reply carry private packets only to matching authenticated peers.
- Before interactive shutdown acquire engine.try_quiesce() then backend.try_quiesce(). If either reports busy, undo any acquired fence with resume() and keep the bridge running. On success shut down both components. A closing fence and active request count share a single atomic state, not a UI snapshot.
- This crate never writes to a conversation on startup. CDP never navigates. Do not load the backend in migration preflight, operate on real remote sessions or kill another app-server process.

## Safety and verification boundaries

- The private Codex process is spawned as an absolute local codex.exe with the single argument app-server. The host can re-resolve the executable on each launch after a desktop update. A launch may be retried only if Windows reports NotFound before creating a process. Existing child connections are not replaced on discovery.
- The foreground check opens the Windows input desktop with read-only access and requires its complete Default name. Secure, unreadable or custom desktops are treated as locked. Only explicit desktop mode may open a task; voice, CDP and background modes must not navigate the desktop. The browser expressions are static request payloads embedded in Rust; there is no separate scripting-runtime dependency.
- Desktop/CDP release the UI lock before waiting up to 45 seconds for the first receipt. Only a new immediate successor to the observed head with matching user text and image count qualifies. A failed shared history request may use the private App Server's read-only `thread/turns/list`; this never resumes or starts a task. Timeout is unconfirmed and never causes a second click.
- Offline approval snapshots keep the detached epoch and its incremented revision, or a fresh offline epoch at cold start. These versions are never used to authorize a reply; only the currently attached session may own an approval.
- An unresolved direct call stays in a bounded in-process replay cache. This cache is **not** a durable queue: never bypass Engine for a normal, image or attachment send. A disconnected device must verify the actual task list before manually resubmitting task creation after a process restart.
- Prompt claims are made after obtaining the write slot. Match the original connection, approval key, deadline and supplied nonempty thread/turn hints. A queued decision cannot be applied after a turn completes or the requesting device disconnects. A partial write is never auto-replayed.
- Unit tests use injected duplex streams, loopback-only browser fixtures and temporary workspace siblings. They do not validate physical UI Automation controls, UAC screens, clipboard restoration in third-party applications, or an installed Codex release. Require an explicit isolated acceptance session for those checks.
