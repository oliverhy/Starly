//! Starly native desktop attachment transport, preview and staging.
use serde_json::{json, Value as V};
mod codec;
mod disk;
mod document;
mod frames;
mod images;
mod office;
mod resources;
mod service;
mod stages;
mod stream_file;
#[cfg(test)]
mod tests;
pub use service::{handles, Protected, Restore, Service};
use std::sync::{Arc, Mutex};
pub type Signer = Arc<dyn Fn(&[u8]) -> String + Send + Sync>;
type Result<T> = std::result::Result<T, &'static str>;
const MIB: usize = 1024 * 1024;
const MAX: usize = 6 * MIB;
fn lock<T>(mu: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mu.lock().unwrap_or_else(|p| p.into_inner())
}
fn s<'a>(v: &'a V, k: &str) -> &'a str {
    v.get(k).and_then(V::as_str).unwrap_or_default()
}
fn integer(v: &V, key: &str, cap: u64) -> Result<u64> {
    v.get(key)
        .and_then(V::as_u64)
        .filter(|x| *x <= cap)
        .ok_or("长度或偏移无效")
}
fn safe(v: &str, cap: usize) -> bool {
    !v.is_empty() && v.len() <= cap && !v.chars().any(char::is_control)
}
fn hex(v: &str, size: usize) -> bool {
    v.len() == size
        && v.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}
fn digest(bytes: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    format!("{:x}", Sha256::digest(bytes))
}
fn b64(data: &[u8]) -> String {
    use base64::Engine;
    base64::engine::general_purpose::STANDARD.encode(data)
}
fn decode(source: &str) -> Result<Vec<u8>> {
    use base64::Engine;
    base64::engine::general_purpose::STANDARD
        .decode(source)
        .map_err(|_| "分块编码无效")
}
