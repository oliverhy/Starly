//! Windows PC task reader. Retains the production history reducer and its
//! immutable timeline ordering, with no FFI wrapper or synthetic lab service.
use serde_json::{json, Value as V};
mod activity;
mod catalog;
mod files;
mod metrics;
mod native;
mod reader;
mod rich;
mod service;
mod signature;
pub type DesktopProbe =
    Arc<dyn Fn(String) -> Pin<Box<dyn Future<Output = Option<String>> + Send>> + Send + Sync>;
mod sqlite;
mod state;
#[cfg(test)]
mod tests;
pub use service::{handles, FrameMapper, Service, SettingsProbe};
use std::{future::Future, pin::Pin, sync::Arc};
type Result<T> = std::result::Result<T, &'static str>;
pub type Rpc = Arc<
    dyn Fn(String, V) -> Pin<Box<dyn Future<Output = std::result::Result<V, String>> + Send>>
        + Send
        + Sync,
>;
pub type ResourceMapper = Arc<dyn Fn(&str, V) -> Option<V> + Send + Sync>;

// Use the shared reader source directly. The experiment's public Engine is
// fixture-only; its DLL ABI deliberately does not export a filesystem reader.
#[path = "../../../offline_core/src/budget.rs"]
mod budget;
#[path = "../../../offline_core/src/history.rs"]
mod history;
mod incremental;
#[path = "../../../offline_core/src/merge.rs"]
mod merge;
#[path = "../../../offline_core/src/row.rs"]
mod row;
// Its separate tokens(envelope) entry is only used by the offline CLI;
// this host coalesces adjacent parts directly in the read actor.
#[allow(dead_code)]
#[path = "../../../offline_core/src/stream.rs"]
mod stream;
#[path = "../../../offline_core/src/window.rs"]
mod window;

fn s<'a>(v: &'a V, k: &str) -> &'a str {
    v.get(k).and_then(V::as_str).unwrap_or_default()
}
fn n(v: &V, k: &str) -> i64 {
    v.get(k).and_then(V::as_i64).unwrap_or_default()
}
fn list<'a>(v: &'a V, k: &str) -> &'a [V] {
    v.get(k).and_then(V::as_array).map_or(&[], Vec::as_slice)
}
fn phase(v: &V) -> &str {
    match s(v, "phase") {
        p @ ("commentary" | "final_answer") => p,
        _ => "",
    }
}
fn valid_id(id: &str) -> bool {
    id.len() == 36
        && id.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        })
}
fn valid_key(key: &str, max: usize) -> bool {
    !key.is_empty() && key.len() <= max && !key.chars().any(char::is_control)
}
fn now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
fn lock<T>(v: &std::sync::Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    v.lock().unwrap_or_else(|x| x.into_inner())
}
fn copy_fields(a: &V, b: &mut V, keys: &[&str]) {
    for &key in keys {
        if let Some(v) = a.get(key) {
            b[key] = v.clone();
        }
    }
}
