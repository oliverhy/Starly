//! Encode the already authenticated envelope directly into the gateway wire.
//! No key/credential or unsent plaintext ever crosses this ABI.
use crate::{data, response, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use serde::Deserialize;

#[derive(Deserialize)]
struct Fields<'a> {
    version: u8,
    sender: &'a str,
    counter: u64,
    timestamp: u64,
    nonce: &'a str,
    id: &'a str,
    target: &'a str,
}
fn push(out: &mut Vec<u8>, bytes: &[u8]) -> Result<()> {
    let size = base64::encoded_len(bytes.len(), true).ok_or("size")?;
    let at = out.len();
    out.resize(at + size, 0);
    STANDARD
        .encode_slice(bytes, &mut out[at..])
        .map_err(|_| "encoding")?;
    Ok(())
}
fn encode(meta: &[u8], sealed: &[u8]) -> Result<Vec<u8>> {
    if meta.len() > 16384 || sealed.len() < 16 || sealed.len() > 32 * 1024 * 1024 {
        return Err("envelope limit");
    }
    let f: Fields<'_> = serde_json::from_slice(meta).map_err(|_| "invalid metadata")?;
    let mut out = Vec::with_capacity(meta.len() + 512 + sealed.len().div_ceil(3) * 4);
    out.extend_from_slice(br#"{"type":"gateway_send","clientMessageId":"#);
    serde_json::to_writer(&mut out, f.id).map_err(|_| "id")?;
    out.extend_from_slice(br#","payload":{"type":"e2ee","version":"#);
    out.extend_from_slice(f.version.to_string().as_bytes());
    out.extend_from_slice(br#","senderDeviceId":"#);
    serde_json::to_writer(&mut out, f.sender).map_err(|_| "sender")?;
    out.extend_from_slice(br#","counter":"#);
    out.extend_from_slice(f.counter.to_string().as_bytes());
    out.extend_from_slice(br#","timestamp":"#);
    out.extend_from_slice(f.timestamp.to_string().as_bytes());
    out.extend_from_slice(br#","nonce":"#);
    serde_json::to_writer(&mut out, f.nonce).map_err(|_| "nonce")?;
    out.extend_from_slice(br#","ciphertext":""#);
    let (ciphertext, tag) = sealed.split_at(sealed.len() - 16);
    push(&mut out, ciphertext)?;
    out.extend_from_slice(br#"","tag":""#);
    push(&mut out, tag)?;
    out.extend_from_slice(br#""}"#);
    if !f.target.is_empty() {
        out.extend_from_slice(br#","targetDeviceId":"#);
        serde_json::to_writer(&mut out, f.target).map_err(|_| "target")?;
    }
    out.push(b'}');
    Ok(out)
}

/// # Safety
/// Borrowed metadata and sealed bytes must remain valid throughout the call.
#[no_mangle]
pub unsafe extern "C" fn starly_relay(
    meta: *const u8,
    n: usize,
    body: *const u8,
    size: usize,
    out: *mut usize,
) -> *mut u8 {
    unsafe { response(out, || encode(data(meta, n)?, data(body, size)?)) }
}
