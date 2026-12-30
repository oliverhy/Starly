//! Passive DeepSeek Harness Web Host adapter. Explicit localhost authorization
//! only, never opens a browser, spawns a model process or loads a user profile.
use serde_json::{json, Value as V};
use std::sync::{Arc, Mutex};
mod rpc;
mod service;
mod stream;
mod submission;
mod view;
mod wire;
pub use service::Service;
#[cfg(test)]
mod tests;
const FRAME_LIMIT: usize = 16 * 1024 * 1024;
const MAX_TEXT: usize = 128 * 1024;
const HISTORY_BYTES: usize = 768 * 1024;
const TEXT_ROWS: usize = 15;
const OFFLINE: &str = "harness-offline";
const AUTH: &str = "authorization-required";
const UNSUPPORTED: &str = "unsupported-response";
const VERSION: &str = "unsupported-version";
type Result<T> = std::result::Result<T, Error>;
type Output = tokio::sync::mpsc::Sender<(String, V)>;
#[derive(Debug, Clone)]
struct Error {
    code: String,
    uncertain: bool,
}
impl Error {
    fn new(code: &str) -> Self {
        let valid = !code.is_empty()
            && code.len() <= 80
            && code
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"/_-".contains(&b));
        Self {
            code: if valid { code } else { UNSUPPORTED }.to_owned(),
            uncertain: false,
        }
    }
    fn uncertain(code: &str, uncertain: bool) -> Self {
        Self {
            uncertain,
            ..Self::new(code)
        }
    }
}
impl From<&str> for Error {
    fn from(code: &str) -> Self {
        Self::new(code)
    }
}
fn lock<T>(mu: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mu.lock().unwrap_or_else(|p| p.into_inner())
}
pub fn handles(ty: &str) -> bool {
    matches!(
        ty,
        "dsh_list" | "dsh_follow" | "dsh_unfollow" | "dsh_page" | "dsh_send" | "dsh_check"
    )
}
fn id_valid(id: &str, max: usize) -> bool {
    !id.is_empty()
        && id.len() <= max
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._:-".contains(&b))
}
fn field<'a>(v: &'a V, key: &str) -> &'a str {
    v.get(key).and_then(V::as_str).unwrap_or_default()
}
