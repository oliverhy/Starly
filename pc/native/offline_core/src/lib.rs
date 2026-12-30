//! Shared, read-only timeline reducers. The snapshot experiment and its FFI
//! exports are not built into the packaged indexed reader.

use serde_json::{json, Value as V};
type Result<T> = std::result::Result<T, &'static str>;
mod budget;
mod history;
#[cfg_attr(not(feature = "lab"), allow(dead_code))]
mod incremental;
#[cfg(feature = "lab")]
mod merge;
mod row;
#[cfg(feature = "lab")]
mod stream;
#[cfg_attr(not(feature = "lab"), allow(dead_code))]
mod window;
#[cfg(feature = "indexed-page")]
mod indexed;
#[cfg(feature = "indexed-page")]
pub use indexed::IndexedPage;

fn s<'a>(v: &'a V, k: &str) -> &'a str {
    v.get(k).and_then(V::as_str).unwrap_or("")
}
fn n(v: &V, k: &str) -> i64 {
    v.get(k).and_then(V::as_i64).unwrap_or(0)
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

#[cfg(feature = "lab")]
use std::{
    fs::File,
    panic::{catch_unwind, AssertUnwindSafe},
    path::PathBuf,
    ptr, slice,
};

/// Local-only adapter: a handle has one file, one native conversation and one
/// reader. No global mutable state. No code path opens a socket or a writer.
#[cfg(feature = "lab")]
#[derive(Default)]
pub struct Engine {
    path: PathBuf,
    index: incremental::Index,
    window: window::Window,
    stream: stream::Stream,
    response: Vec<u8>,
    poisoned: bool,
}

#[cfg(feature = "lab")]
impl Engine {
    /// In-process lab entry point. Use the same snapshot constraints and reducer
    /// as the Python adapter without exposing pointers or unwinding across FFI.
    pub fn run_lab(&mut self, args: V, policy: &mut row::Policy) -> Result<V> {
        self.run(args, policy)
    }

    fn run(&mut self, mut args: V, policy: &mut row::Policy) -> Result<V> {
        match s(&args, "op") {
            "init" => {
                let path = PathBuf::from(s(&args, "path"));
                if !path.is_absolute()
                    || path.extension().is_none_or(|e| e != "jsonl")
                    || path.file_name().is_none_or(|n| n != "snapshot.jsonl")
                {
                    return Err("fixture expected");
                }
                self.path = path;
                self.stream = stream::Stream::default();
                self.window = window::Window::default();
                self.index = incremental::Index::default();
                Ok(json!({"abi":1}))
            }
            "index" => Ok(json!({"offsets":self.index.offsets,"end":self.index.end})),
            "refresh" | "page" => {
                let mut file = File::open(&self.path).map_err(|_| "missing fixture")?;
                let change = self.index.refresh(&mut file, &self.path)?;
                if change.reset {
                    self.window = window::Window::default();
                }
                let mut out = if s(&args, "op") == "page" {
                    let mut cursor = window::Cursor::new(
                        &mut self.window,
                        &self.index,
                        &file,
                        &self.path,
                        policy,
                    );
                    let mut data = history::page(&mut cursor, &args)?;
                    let settings = self.window.settings(&self.index, &file)?;
                    if let V::Object(map) = settings {
                        data["page"].as_object_mut().unwrap().extend(map);
                    }
                    self.index.validate(&file, &self.path)?;
                    if args["mergeLive"] == true {
                        // Page stays on this side of the ABI through the join.
                        let mut native = args["native"].take();
                        if native.is_null() {
                            native = self.stream.snapshot();
                        }
                        if !native.is_object() {
                            return Err("missing native view");
                        }
                        data["page"] = merge::timeline(native, &data["page"]);
                    }
                    data
                } else {
                    json!({})
                };
                out["scanned"] = change.scanned.into();
                out["rebuild"] = change.reset.into();
                out["end"] = self.index.end.into();
                out["size"] = self.index.size().into();
                out["count"] = self.index.offsets.detail_offsets.len().into();
                Ok(out)
            }
            "merge" => {
                let live = args["native"].take();
                if !live.is_object() {
                    return Err("bad live view");
                }
                Ok(merge::timeline(live, &args["local"]))
            }
            "tokens" => self.stream.tokens(args),
            "stream" => self
                .stream
                .flush(list(&args, "events"), args["snapshot"] == true),
            "stream_reset" => {
                self.stream = if args["seed"].is_null() {
                    stream::Stream::default()
                } else {
                    stream::Stream::from_view(args["seed"].take())?
                };
                Ok(json!(true))
            }
            _ => Err("unknown operation"),
        }
    }
}

#[cfg(feature = "lab")]
type Callback = unsafe extern "C" fn(*const u8, usize, u64, *mut usize) -> *const u8;
#[cfg(feature = "lab")]
const MAX_REQUEST: usize = 64 * 1024 * 1024;
#[cfg(feature = "lab")]
#[no_mangle]
pub extern "C" fn offline_open() -> *mut Engine {
    Box::into_raw(Box::<Engine>::default())
}

/// # Safety
/// Single-threaded, non-reentrant owner only. engine is from offline_open;
/// data is valid for len bytes and out_len is writable. Policy may borrow a
/// line for its call; its reply lives until the next callback. The returned
/// slice belongs to engine until the next call or drop. Never unwind into Rust.
#[cfg(feature = "lab")]
#[no_mangle]
pub unsafe extern "C" fn offline_call(
    engine: *mut Engine,
    data: *const u8,
    len: usize,
    callback: Option<Callback>,
    out_len: *mut usize,
) -> *const u8 {
    if engine.is_null() || data.is_null() || out_len.is_null() || len > MAX_REQUEST {
        return ptr::null();
    }
    // SAFETY: pointers and exclusive access are preconditions of this private ABI.
    let engine = unsafe { &mut *engine };
    if engine.poisoned {
        return ptr::null();
    }
    let bytes = unsafe { slice::from_raw_parts(data, len) };
    let result = catch_unwind(AssertUnwindSafe(|| -> Result<Vec<u8>> {
        let mut policy = |raw: &[u8], pos: u64| -> Result<V> {
            let mut size = 0;
            let call = callback.ok_or("policy required")?;
            // SAFETY: raw and size live through this callback; copy out by
            // deserializing before any further callback can reuse the buffer.
            let ptr = unsafe { call(raw.as_ptr(), raw.len(), pos, &mut size) };
            if ptr.is_null() || size > MAX_REQUEST {
                return Err("policy failed");
            }
            serde_json::from_slice(unsafe { slice::from_raw_parts(ptr, size) })
                .map_err(|_| "bad policy response")
        };
        let args = serde_json::from_slice(bytes).map_err(|_| "invalid input")?;
        let result = engine.run(args, &mut policy)?;
        serde_json::to_vec(&result).map_err(|_| "encode failed")
    }));
    engine.response = match result {
        Ok(Ok(msg)) => msg,
        Ok(Err(reason)) => serde_json::to_vec(&json!({"offlineError":reason})).unwrap(),
        Err(_) => {
            engine.poisoned = true;
            return ptr::null();
        }
    };
    unsafe { *out_len = engine.response.len() };
    engine.response.as_ptr()
}

/// # Safety
/// Release an offline_open handle exactly once, outside of offline_call.
#[cfg(feature = "lab")]
#[no_mangle]
pub unsafe extern "C" fn offline_close(engine: *mut Engine) {
    if !engine.is_null() {
        unsafe { drop(Box::from_raw(engine)) }
    }
}
