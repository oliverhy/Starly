//! Versioned inline frames. The wire ID encodes no local path and remains
//! scoped to the thread, even when two messages use identical image data.
use crate::{b64, codec, decode, digest, hex, json, lock, s, Result, Signer, MIB, V};
use std::{collections::VecDeque, sync::Mutex};
const MAX_ENTRIES: usize = 512;
const MAX_CHARS: usize = 24 * MIB;
const MAX_FRAME: usize = 256 * 1024;
struct Frame {
    id: String,
    thread: String,
    source: String,
    reference: String,
    encoded: String,
    size: usize,
}
#[derive(Default)]
pub struct Frames {
    slots: VecDeque<Frame>,
    chars: usize,
}
impl Frames {
    fn get(&mut self, pos: usize) -> &Frame {
        let found = self.slots.remove(pos).unwrap();
        self.slots.push_back(found);
        self.slots.back().unwrap()
    }
    fn put(&mut self, item: Frame) {
        if let Some(pos) = self.slots.iter().position(|f| f.id == item.id) {
            self.chars -= self.slots.remove(pos).unwrap().encoded.len();
        }
        self.chars += item.encoded.len();
        self.slots.push_back(item);
        while self.slots.len() > MAX_ENTRIES || self.chars > MAX_CHARS {
            self.chars -= self.slots.pop_front().unwrap().encoded.len()
        }
    }
    pub fn read(&mut self, req: &V) -> Result<V> {
        let id = s(req, "resourceId");
        let thread = s(req, "threadId");
        if req["version"] != id || req["previewMode"] != "inlineFrame" || thread.is_empty() {
            return Err("图片预览已失效，请刷新任务");
        }
        let pos = self
            .slots
            .iter()
            .position(|f| f.thread == thread && f.id == id)
            .ok_or("图片预览已失效，请刷新任务")?;
        let f = self.get(pos);
        Ok(
            json!({"previewMode":"inlineFrame","version":id,"offset":0,"total":f.size,"size":f.size,"mimeType":"image/jpeg","data":f.encoded}),
        )
    }
}
fn reference(
    store: &Mutex<Frames>,
    sign: &Signer,
    thread: &str,
    src: &str,
) -> Option<(String, usize)> {
    if !src.starts_with("data:image/") || src.len() > 24 * MIB + 64 {
        return None;
    }
    let key = digest(src.as_bytes());
    {
        let mut cache = lock(store);
        if let Some(pos) = cache.slots.iter().position(|f| {
            f.thread == thread
                && (f.source == key
                    || src.strip_prefix("data:image/jpeg;base64,") == Some(f.encoded.as_str()))
        }) {
            let item = cache.get(pos);
            return Some((item.reference.clone(), item.encoded.len()));
        }
    }
    let (_, encoded) = src.split_once(";base64,")?;
    let bytes = decode(encoded).ok()?;
    let raster = codec::raster(&bytes, 720, MAX_FRAME).ok()?;
    let encoded = b64(&raster.bytes);
    let size = raster.bytes.len();
    let identity = format!("starly-frame\0{thread}\0data:image/jpeg;base64,{encoded}");
    let id = sign(identity.as_bytes());
    if !hex(&id, 32) {
        return None;
    }
    let reference = format!(
        "starly-frame:{id}:{size}:{}:{}",
        raster.width, raster.height
    );
    let len = encoded.len();
    lock(store).put(Frame {
        id,
        thread: thread.into(),
        source: key,
        reference: reference.clone(),
        encoded,
        size,
    });
    Some((reference, len))
}
pub fn prepare(store: &Mutex<Frames>, sign: &Signer, thread: &str, src: &str) -> Option<String> {
    let (id, _) = reference(store, sign, thread, src)?;
    let cache = lock(store);
    let item = cache
        .slots
        .iter()
        .rev()
        .find(|f| f.thread == thread && f.reference == id)?;
    Some(format!("data:image/jpeg;base64,{}", item.encoded))
}
pub fn project(store: &Mutex<Frames>, sign: &Signer, mut data: V) -> V {
    let thread = s(&data, "id").to_owned();
    if thread.is_empty() {
        return data;
    }
    let mut count = 0usize;
    let mut budget = MAX_CHARS;
    if let Some(messages) = data.get_mut("messages").and_then(V::as_array_mut) {
        for row in messages.iter_mut().rev() {
            if !matches!(s(row, "role"), "assistant" | "user") {
                continue;
            }
            if let Some(images) = row.get_mut("images").and_then(V::as_array_mut) {
                for source in images {
                    if count >= MAX_ENTRIES || budget < MAX_FRAME.div_ceil(3) * 4 {
                        break;
                    }
                    if let Some((id, len)) = source
                        .as_str()
                        .filter(|src| src.len() >= 4096)
                        .and_then(|src| reference(store, sign, &thread, src))
                    {
                        *source = id.into();
                        count += 1;
                        budget = budget.saturating_sub(len)
                    }
                }
            }
        }
    }
    data
}
