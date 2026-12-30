//! Memory-only per-task replay. The last entry is canonical. Older entries
//! can borrow a run of bytes from their immediate successor. Dropping the
//! oldest entry is O(1); nobody depends on the dropped bytes. Limits apply
//! to uncompressed bytes, exactly as before. No disk or JSON interpretation.
use crate::{data, response, Result};
use std::{
    collections::VecDeque,
    panic::{catch_unwind, AssertUnwindSafe},
    ptr,
};
const MAX: usize = 8 * 1024 * 1024;

#[derive(Default)]
struct Entry {
    sequence: u64,
    len: usize,
    // original = stored[..at] + newer[at..at+common] + stored[at..]
    at: usize,
    stored: Box<[u8]>,
}
impl Entry {
    fn shrink(&mut self, newer: &[u8]) {
        let shared = self.len.min(newer.len());
        if shared < 512 {
            return;
        }
        let old = &self.stored[..shared];
        // Most messages grow at a stable offset. Also cover changed revision
        // and timestamp fields near the beginning of a canonical record.
        let mut best = 0;
        let mut start = 0;
        let mut run = 0;
        for (i, (a, b)) in old.chunks_exact(64).zip(newer.chunks_exact(64)).enumerate() {
            if a == b {
                run += 64;
                if run > best {
                    best = run;
                    start = (i + 1) * 64 - run;
                }
            } else {
                run = 0
            }
        }
        if best >= 512 {
            self.at = start;
            let mut v = Vec::with_capacity(self.len - best);
            v.extend_from_slice(&self.stored[..start]);
            v.extend_from_slice(&self.stored[start + best..]);
            self.stored = v.into_boxed_slice();
        }
    }
    fn restore(&self, newer: &[u8]) -> Result<Vec<u8>> {
        if self.len == self.stored.len() {
            return Ok(self.stored.to_vec());
        }
        let count = self
            .len
            .checked_sub(self.stored.len())
            .ok_or("bad length")?;
        let mut v = Vec::with_capacity(self.len);
        v.extend_from_slice(&self.stored[..self.at]);
        v.extend_from_slice(newer.get(self.at..self.at + count).ok_or("missing bytes")?);
        v.extend_from_slice(&self.stored[self.at..]);
        Ok(v)
    }
}

#[derive(Default)]
pub struct Window {
    entries: VecDeque<Entry>,
    logical: usize,
}
impl Window {
    fn push(
        &mut self,
        sequence: u64,
        encoded: &[u8],
        max_events: usize,
        max_bytes: usize,
    ) -> Result<usize> {
        if max_events == 0
            || max_events > 1024
            || max_bytes > MAX
            || encoded.len() > max_bytes
            || sequence == 0
            || self.entries.back().is_some_and(|e| e.sequence >= sequence)
        {
            return Err("invalid entry");
        }
        if encoded.is_empty() {
            self.entries.clear();
            self.logical = 0;
        }
        while self.entries.len() >= max_events || self.logical + encoded.len() > max_bytes {
            self.logical -= self.entries.pop_front().ok_or("invalid budget")?.len;
        }
        if let Some(last) = self.entries.back_mut() {
            last.shrink(encoded)
        }
        self.logical += encoded.len();
        self.entries.push_back(Entry {
            sequence,
            len: encoded.len(),
            at: 0,
            stored: encoded.into(),
        });
        Ok(self.logical)
    }
    // Output in reverse order; caller validates contentBase before delivery.
    fn export(&self, cursor: u64) -> Result<Vec<u8>> {
        let mut out = Vec::new();
        let mut newer: &[u8] = &[];
        for e in self
            .entries
            .iter()
            .rev()
            .take_while(|e| e.sequence > cursor)
        {
            let bytes = e.restore(newer)?;
            out.extend_from_slice(&e.sequence.to_le_bytes());
            out.extend_from_slice(&(e.len as u32).to_le_bytes());
            let at = out.len();
            out.extend_from_slice(&bytes);
            newer = &out[at..];
        }
        Ok(out)
    }
}
#[no_mangle]
pub extern "C" fn starly_replay_new() -> *mut Window {
    Box::into_raw(Box::<Window>::default())
}
/// # Safety
/// Valid window uniquely borrowed by caller. Input alive during this call.
#[no_mangle]
pub unsafe extern "C" fn starly_replay_push(
    w: *mut Window,
    seq: u64,
    p: *const u8,
    n: usize,
    events: usize,
    max: usize,
) -> usize {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        w.as_mut()
            .ok_or("no window")?
            .push(seq, data(p, n)?, events, max)
    }))
    .ok()
    .and_then(|r| r.ok())
    .unwrap_or(usize::MAX)
}
/// # Safety
/// Caller owns window. Output length writable, result freed by starly_release.
#[no_mangle]
pub unsafe extern "C" fn starly_replay_read(
    w: *const Window,
    cursor: u64,
    out: *mut usize,
) -> *mut u8 {
    if w.is_null() {
        return ptr::null_mut();
    }
    unsafe { response(out, || (*w).export(cursor)) }
}
/// # Safety
/// Only a live handle, no concurrent calls. Diagnostic bytes, excluding allocator overhead.
#[no_mangle]
pub unsafe extern "C" fn starly_replay_stored(w: *const Window) -> usize {
    unsafe { w.as_ref() }.map_or(0, |v| v.entries.iter().map(|e| e.stored.len()).sum())
}
/// # Safety
/// Only a live handle, no concurrent calls, exactly once.
#[no_mangle]
pub unsafe extern "C" fn starly_replay_close(w: *mut Window) {
    if !w.is_null() {
        unsafe { drop(Box::from_raw(w)) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn evict_and_restore() {
        let mut w = Window::default();
        let mut rows = Vec::new();
        for i in 1..500u64 {
            let mut b = vec![12; 3200 + i as usize];
            b[..8].copy_from_slice(&i.to_le_bytes());
            b[3175..].fill(i as u8);
            w.push(i, &b, 7, 25000).unwrap();
            rows.push(b);
            let raw = w.export(i.saturating_sub(3)).unwrap();
            let mut src = raw.as_slice();
            for j in (1..=i).rev().take(3) {
                assert_eq!(&src[..8], &j.to_le_bytes());
                let b = &rows[j as usize - 1];
                assert_eq!(&src[12..12 + b.len()], b);
                src = &src[12 + b.len()..];
            }
            assert!(src.is_empty());
        }
        let physical: usize = w.entries.iter().map(|e| e.stored.len()).sum();
        assert!(physical * 2 < w.logical);
        w.push(500, &[], 7, 25000).unwrap();
        assert_eq!(w.entries.len(), 1);
        assert_eq!(w.logical, 0);
        assert!(w.push(500, &[1], 7, 25000).is_err());
        assert!(w.push(501, &[1], 7, 0).is_err());
        assert!(w.export(500).unwrap().is_empty());
    }
}
