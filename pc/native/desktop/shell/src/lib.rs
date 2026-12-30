//! Local Windows desktop console. No RPC listener. Only the GUI message loop
//! can emit administration requests; its action sender is never in a wire type.
use serde_json::{json, Value as V};
use std::{
    collections::VecDeque,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
};
use tokio::sync::mpsc;
mod log;
mod qr;
mod system;
mod view;

pub struct Console {
    root: PathBuf,
    command: mpsc::Sender<V>,
    answers: mpsc::Receiver<V>,
    snapshot: Arc<dyn Fn() -> V + Send + Sync>,
    log: Arc<log::Journal>,
}
#[derive(Clone)]
pub struct Feed {
    notices: mpsc::Sender<V>,
    log: Arc<log::Journal>,
}
pub fn channels(
    root: &Path,
    snapshot: Arc<dyn Fn() -> V + Send + Sync>,
) -> (Console, Feed, mpsc::Receiver<V>) {
    let (command, rx) = mpsc::channel(32);
    let (notices, answers) = mpsc::channel(48);
    let log = Arc::new(log::Journal::new(root));
    (
        Console {
            root: root.into(),
            command,
            answers,
            snapshot,
            log: log.clone(),
        },
        Feed { notices, log },
        rx,
    )
}
pub fn confirm_migration(report: &V) -> bool {
    view::confirm_migration(report)
}
pub fn report_failure(message: &str) {
    view::report_failure(message)
}
pub fn report_info(message: &str) {
    view::report_info(message)
}
pub fn check_pairing_qr() -> bool {
    ["starly://pair?host=127.0.0.1&port=8765&token=offline-only",
     "starly://public-pair?v=2&url=wss%3A%2F%2Fexample.invalid%2Fws&session=offline&secret=sample&expires=0"]
        .iter().all(|uri|qr::Matrix::encode(uri).is_some_and(|matrix|
            matrix.n>24&&matrix.rows().take(4).flatten().all(|value|*value==0)))
}
/// Let the host admit requests only after the window and the local control
/// timer are available. In particular a failed GUI cannot start a queue worker.
pub fn run_when_ready(
    console: Console,
    background: bool,
    ready: impl FnOnce() -> Result<(), String>,
) -> Result<(), String> {
    view::run(console, background, ready)
}
fn field<'a>(v: &'a V, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("")
}
fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(Some(0)).collect()
}
pub use system::Startup;
pub fn update_autostart(enabled: bool) -> Result<Startup, String> {
    system::autostart(enabled)
}
pub fn autostart_is_current() -> bool {
    system::is_current()
}
impl Feed {
    /// Control replies (especially an exit barrier) must not be dropped if
    /// a GUI prompt temporarily pauses consumption of asynchronous events.
    pub async fn reply(&self, value: V) -> bool {
        self.log.record(&value);
        self.notices.send(value).await.is_ok()
    }
    /// Events are system-only. The journal uses a fixed allow-list of event
    /// names and counters, never arbitrary arguments, paths or user messages.
    pub fn event(&self, value: V) {
        self.log.record(&value);
        if matches!(
            field(&value, "type"),
            "gateway_pairing_request"
                | "gateway_pairing_created"
                | "gateway_pairing_approved"
                | "gateway_disconnected"
                | "local_success"
                | "local_error"
                | "exit_ready"
        ) {
            let _ = self.notices.try_send(value);
        }
    }
    pub fn flush(&self) {
        self.log.flush();
    }
}
