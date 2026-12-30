//! In-process network boundary used by the Win32 shell and dispatcher.
//! See ../API.md. Never route a remote packet to Network::control.
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::sync::oneshot;
mod check;
pub use check::{check_bundle, offline_checks};
mod crypto;
mod migration;
mod profile;
pub use migration::{Migration, QueueCheck};
mod gateway;
mod hub;
mod lan;
mod outbox;
mod quarantine;
mod rtc;
mod transport;
pub use hub::Network;
#[cfg(test)]
mod tests;
pub use crypto::{protect_secret, unprotect_secret};
pub use profile::Profile;
pub use transport::normalize_gateway_url;

type V = Value;
type Res<T> = Result<T, String>;
const FRAME: usize = 16 * 1024 * 1024;
fn field<'a>(v: &'a V, name: &str) -> &'a str {
    v[name].as_str().unwrap_or("")
}
fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
fn random<const N: usize>() -> Res<[u8; N]> {
    let mut b = [0; N];
    getrandom::getrandom(&mut b).map_err(|_| "系统随机源不可用")?;
    Ok(b)
}
fn rid() -> Res<String> {
    Ok(hex::encode(random::<16>()?))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Route {
    Lan,
    Gateway,
    Rtc,
}

#[derive(Clone)]
pub struct Peer {
    pub id: u64,
    pub device_id: String,
    pub route: Route,
    pub verified: bool,
    // Request lifetime extends into the per-peer command queue. A channel
    // slot alone cannot bound memory for large image or file chunks.
    input_credit: Option<Arc<tokio::sync::OwnedSemaphorePermit>>,
    receipt: Option<Arc<Mutex<Option<oneshot::Sender<bool>>>>>,
}
impl Peer {
    /// Complete the durable gateway transaction associated with this request.
    pub fn finish(&self, ok: bool) {
        if let Some(receipt) = &self.receipt {
            if let Ok(mut guard) = receipt.lock() {
                if let Some(tx) = guard.take() {
                    let _ = tx.send(ok);
                }
            }
        }
    }
    fn with_receipt(&self) -> (Self, oneshot::Receiver<bool>) {
        let (tx, rx) = oneshot::channel();
        (
            Self {
                receipt: Some(Arc::new(Mutex::new(Some(tx)))),
                ..self.clone()
            },
            rx,
        )
    }
}

pub enum Event {
    Connected(Peer),
    Disconnected(Peer),
    Message(Peer, Value),
    /// Local-only, potentially includes a one-time QR or fingerprints. Never log or relay raw.
    Status(Value),
}
