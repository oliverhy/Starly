# starly_engine · assembly contract

This is an internal Rust API. Never pass unauthenticated or WebRTC read-only clients to set_peer or handle. Bind online state once per authenticated local/verified remote device connection, with a **unique string key for the connection**, not its reusable account. No PII in diagnostic logs.

```rust
pub fn inspect_queue(root:&Path) -> Result<serde_json::Value,String>; // reads root/codex_queue.json, no writes
pub type Resolver=Arc<dyn Fn(String)->Pin<Box<dyn Future<Output=Option<PathBuf>> + Send>> + Send + Sync>;
#[derive(Clone)]
pub struct Engine { /* shared */ }
impl Engine {
  pub fn open(root:&Path, codex_home:&Path, codex:Option<PathBuf>, questions:bool)
    ->Result<(Engine,tokio::sync::mpsc::Receiver<Event>),String>;
  pub fn set_rollout(&self, resolve:Resolver); // inject starly_sync::Service::rollout_path before start
  pub fn set_session(&self, session:String); // inject Service::session_id() before start
  pub fn set_backend_ready(&self, f:BackendReady); // backend.preflight() advisory, must recheck at dispatch
  pub fn set_question_root(&self, root:PathBuf)->Result<(),String>; // LOCALAPPDATA/StarlyBridge, separate from APPDATA
  pub fn try_quiesce(&self)->bool; // seal only when no active submission; acquire before backend.try_quiesce()
  pub fn resume(&self); // undo successful try_quiesce on a canceled shutdown
  pub fn start(&self); // explicit, from a running tokio runtime after takeover and exclusive port bind
  pub async fn set_peer(&self, peer:&str, online:bool);
  pub async fn set_questions(&self, enabled:bool);
  pub async fn watch(&self, peer:&str, thread:&str); // relay codex_watch; "" on unwatch
  pub async fn handle(&self, peer:&str, packet:Value)->Option<Value>; // None = not handled or no reply
  pub async fn protected_files(&self)->Vec<String>; // active texts, for file path protection
  pub async fn rpc(&self, method:&str, params:Value)->Result<Value,String>; // whitelist reads
  pub fn weak_rpc(&self)->ReadRpc; // weak callback for sync.set_rpc(), backend.set_read_rpc()
  pub async fn terminal(&self, thread:&str, turn:&str, status:&str); // non-native completion
  pub async fn shutdown(&self);
}
pub enum Event {
  Broadcast(Value), // to paired private clients only
  Reply(String,Value), // unsolicited private result to peer key
  Backend { item:Value, answer:tokio::sync::oneshot::Sender<Value> },
}
```

- root = legacy StarlyBridge directory. codex = absolute native Codex executable (not npm shim); None disables daemon launch. No autorun in open; no queue file creation in inspect. inspect_queue returns {queue: {state:count},pending,unconfirmed,dedup}. Queue remains version 1 DPAPI. First takeover requires pending=0. Keep the original lock for the process lifetime.
- handle: codex_send, codex_image_send, codex_queue_* requests, codex_native_settings_get/apply, codex_queued_settings_get/apply, codex_prediction_request, codex_question_seen, codex_user_input (approvalId starts with native-question- only). Resolve staged attachments, validate byte formats and translate to **text** and **images** (array of inline data URL strings, no URLs or local paths) before passing sends. Preserve original id. Never forward unknown queue sends elsewhere. Enrich codex_queue_snapshot with app-server approvals and epoch in the assembly layer as needed.
- Event::Backend: item fields queueId,threadId,text,images (array),submitMode,permissionMode,model,effort,serviceTier,deliveryMode; non-native only: desktop,cdp,background. Respond exactly once {state:"running"|"completed"|"failed"|"unconfirmed"|"waiting_unlock"|"waiting_user"|"deferred"|"canceled",turnId,error}. "waiting_unlock" only when no attempt was made; "waiting_user" only for explicitly unsent; "deferred" only for definitive pre-submit busy. Ambiguity means unconfirmed. Correlate terminal by exact turn id after running. No retry on dropped oneshot.
- Engine::rpc includes thread/read, thread/list, account/rateLimits/read, account/usage/read and model/list. No app-server write API. Native settings & prediction requests require watch and active peer. Drain events concurrently; never block the receiver on a backend call.

## Desktop questions

- `pub fn inspect_question_hook(codex_home:&Path, helper:&Path)->Result<Value,String>` — read-only, local GUI only. Returns {configured:bool,current:bool,helperAvailable:bool,manualTrustRequired:bool}. "configured" includes our recognized legacy helper. "current" means configured to the supplied helper, not an assertion of trust.
- `pub fn configure_question_hook(codex_home:&Path, helper:&Path, enable:bool)->Result<bool,String>` — synchronous filesystem operation, GUI only on explicit confirmation. Returns whether hooks.json changed (existing JSON backed up before replacement); helper MUST be absolute path to StarlyQuestion.exe beside StarlyBridge.exe. Never edits trust or config.toml. After enabling, show user the helper path and ask them to verify/trust via /hooks before using *new* sessions. No installation at startup.
- `pub fn Engine::question_status(&self)->String` — local GUI status, no question bodies or secrets.
- Phone-first helper remains opt-in. Whenever disabled, disconnected, uncertain, expired, unacknowledged or sensitive, do not claim desktop answer-routing. The native listener enabled flag remains distinct from hooks.json registration.
- Before Engine::start call set_question_root with the validated Windows LOCALAPPDATA/StarlyBridge directory; this is the fixed endpoint of the distributed StarlyQuestion binary. Missing, unsafe or roaming directories disable the broker only. No fallback, duplicated secret, or filesystem side effects during construction/preflight.

- Engine::set_recent(Recent) where Recent = Arc<dyn Fn()->Pin<Box<dyn Future<Output=Vec<(String,PathBuf)>>+Send>>+Send+Sync> calls sync.recent_rollouts() on recent history candidates only.
- Engine::set_question_owner(QuestionOwner) before start: use backend.question_owner(). A read checks ownership of the exact background turn. A submission takes a form key and formatted reply; no alternate writer if the outcome is uncertain.
- On enqueue error only, top-level retryDelivery:true is an internal transport signal for transient write/disconnect failures. Strip this before forwarding an error; the gateway must not acknowledge such a packet. Retry with the exact original message ID only.

## Takeover and shutdown

- Do not start a second live copy against the same profile. Read-only migration inspection intentionally accepts the legacy ledger, validates its encrypted rows, tombstones and unique IDs, and never prunes. New sends and actions require canonical UUID-shaped task IDs. A failed verification is a hard stop, not permission to create a fresh queue.
- Queue submission is persist-before-write. If an RPC outcome is uncertain, observe the original ID, queue membership and receipt, never blindly send the text again. Original signatures are retained across edits. Receipt-less desktop or background runs interrupted by a restart remain unconfirmed. Old desktop sends with ambiguous readiness require user review.
- A running non-native operation may add an optional `backgroundTurn` field to the v1 queue, distinct from `nativeReceiptTurnId`. Legacy readers ignore this metadata. Recovery is read-only against the same thread's rollout: require an exact previously acknowledged turn ID or the original user-message client ID, followed by that turn's explicit completion/abort. Unknown, missing or mismatched evidence never authorizes a resend.
- During shutdown, freeze the Engine before the Backend. Non-cancellable file-replacement workers keep a separate permit until completion even if the caller disconnects. When outbound capacity is full, a reserved slot delivers the latest authoritative snapshot after commit instead of silently dropping terminal updates. Drain the event receiver independently of all requests.
- Offline fixtures do not launch a real Codex process or claim a real session. They exercise the app-server wire protocol, local DPAPI files in temporary directories and loopback-only helper connections.
