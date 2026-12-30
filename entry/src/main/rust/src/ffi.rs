//! One Core per Node-API callback. No shared mutable table or cross-session
//! handles. All entry points are synchronous and never call back into ArkTS.
use crate::{markdown::Renderer, stream::Reducer};
use std::{
    panic::{catch_unwind, AssertUnwindSafe},
    ptr, slice, str,
};

#[derive(Default)]
pub struct Core {
    markdown: Renderer,
    stream: Reducer,
    history: crate::history::History,
    output: String,
}
impl Core {
    pub fn request(&mut self, op: &str, data: &str) -> Option<String> {
        match op {
            "markdown" => self.markdown.patch(data, false).ok(),
            "appendMarkdown" => self.markdown.patch(data, true).ok(),
            "resetText" => {
                self.stream.clear();
                Some("true".into())
            }
            "sequence" => self.stream.sequence(data).ok(),
            "progress" => Some(Reducer::progress(data.parse().ok()?).into()),
            "extend" => Some(self.stream.extend_visible(data).to_string()),
            "apply" => {
                let Ok(frame) = serde_json::from_str(data) else {
                    self.stream.clear();
                    return None;
                };
                let patches = self.stream.patches(&frame);
                // A single append on row 0 dominates live output. A leading
                // '+' distinguishes the raw body from null/[]/indexed JSON
                // without escaping and parsing the growing text every time.
                if let Some([(0, text)]) = patches.as_deref() {
                    let mut out = String::with_capacity(1 + text.len());
                    out.push('+');
                    out.push_str(text);
                    return Some(out);
                }
                serde_json::to_string(&patches).ok()
            }
            "probe" => {
                let frames: Vec<_> = serde_json::from_str(data).ok()?;
                Some(self.stream.validate(&frames).to_string())
            }
            "overlaps" => crate::history::overlaps(data),
            "insert" => crate::history::insert(data),
            "resolve" => crate::history::History::default().request(op, data),
            "dedup" | "latest" | "older" => self.history.request(op, data),
            _ => None,
        }
    }
}

#[no_mangle]
pub extern "C" fn starly_new() -> *mut Core {
    Box::into_raw(Box::default())
}

/// # Safety
/// Called exactly once by the finalizer of a callback created by starly_new.
#[no_mangle]
pub unsafe extern "C" fn starly_delete(core: *mut Core) {
    if !core.is_null() {
        drop(unsafe { Box::from_raw(core) });
    }
}

/// # Safety
/// The callback owns a live Core, an exclusive writable length, and both input
/// byte slices for the duration of this call. Result borrowed until next call.
#[no_mangle]
pub unsafe extern "C" fn starly_call(
    core: *mut Core,
    op: *const u8,
    op_len: usize,
    input: *const u8,
    len: usize,
    size: *mut usize,
) -> *const u8 {
    if core.is_null() || op.is_null() || input.is_null() || size.is_null() {
        return ptr::null();
    }
    let core = unsafe { &mut *core };
    let result = catch_unwind(AssertUnwindSafe(|| {
        let op = str::from_utf8(unsafe { slice::from_raw_parts(op, op_len) }).ok()?;
        let data = str::from_utf8(unsafe { slice::from_raw_parts(input, len) }).ok()?;
        core.request(op, data)
    }));
    match result {
        Ok(Some(out)) => {
            core.output = out;
            unsafe {
                *size = core.output.len();
            }
            core.output.as_ptr()
        }
        Ok(None) => ptr::null(),
        Err(_) => {
            *core = Core::default();
            ptr::null()
        }
    }
}
