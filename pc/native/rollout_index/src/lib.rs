//! Optional Windows accelerator for a cold Starly rollout index.
//! Indexes complete lines in a bounded byte window. Python owns JSON, the
//! final unterminated line, cache invalidation, and all on-disk index writes.
#![cfg(windows)]

use aho_corasick::AhoCorasick;
use memchr::{memchr, memchr2};
use std::ffi::OsString;
use std::fs::File;
use std::io::{self, BufRead, BufReader, Read};
use std::os::windows::ffi::OsStringExt;
use std::panic::catch_unwind;
use std::path::Path;
use std::sync::OnceLock;
use std::{ptr, slice};

const DETAIL: u8 = 1;
const ACTIVITY: u8 = 2;
const SETTINGS: u8 = 4;
const BOTH: u8 = DETAIL | ACTIVITY;
const MAX_LINE_BYTES: usize = 32 * 1024 * 1024;
// Keep the byte predicates identical to _rollout_line_categories.
const TAGS: &[(&[u8], u8)] = &[
    (b"task_started", BOTH),
    (b"task_complete", BOTH),
    (b"turn_aborted", BOTH),
    (b"custom_tool_call", BOTH),
    (b"function_call", BOTH),
    (b"agent_message", DETAIL),
    (b"\"item_completed\"", DETAIL),
    (b"\"item_started\"", DETAIL),
    (b"patch_apply_end", BOTH),
    (b"web_search_end", BOTH),
    (b"mcp_tool_call_end", BOTH),
    (b"agent_reasoning", BOTH),
    (b"\"role\":\"user\"", DETAIL),
    (b"\"role\": \"user\"", DETAIL),
    (b"\"role\":\"assistant\"", DETAIL),
    (b"\"role\": \"assistant\"", DETAIL),
    (b"image_generation_end", BOTH),
    (b"turn_context", SETTINGS),
];

#[repr(C)]
pub struct Offsets {
    data: *mut u64,
    len: usize,
}

impl From<Vec<u64>> for Offsets {
    fn from(values: Vec<u64>) -> Self {
        let len = values.len();
        let data = Box::into_raw(values.into_boxed_slice()) as *mut u64;
        Self { data, len }
    }
}

impl Drop for Offsets {
    fn drop(&mut self) {
        // SAFETY: data and len come from one Box<[u64]> above (also for len=0).
        unsafe {
            drop(Box::from_raw(ptr::slice_from_raw_parts_mut(
                self.data, self.len,
            )))
        }
    }
}

#[repr(C)]
pub struct ScanView {
    end: u64,
    detail: Offsets,
    activity: Offsets,
    settings: Offsets,
}

fn bounded_line(reader: &mut impl BufRead, row: &mut Vec<u8>) -> io::Result<bool> {
    row.clear();
    loop {
        let chunk = reader.fill_buf()?;
        if chunk.is_empty() {
            // Python alone determines whether an unterminated record is valid.
            return Ok(false);
        }
        let newline = memchr(b'\n', chunk);
        let consumed = newline.map_or(chunk.len(), |n| n + 1);
        if row.len() + consumed > MAX_LINE_BYTES {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "line exceeds native budget",
            ));
        }
        row.extend_from_slice(&chunk[..consumed]);
        reader.consume(consumed);
        if newline.is_some() {
            return Ok(true);
        }
    }
}

// Every tag contains either a quote or an underscore. Long stretches of
// ordinary base64 contain neither. SIMD-search for these candidate bytes,
// then run exactly the original matcher, with enough overlap on BOTH sides
// for a tag split by a block boundary. Never assume a row is an image.
const BLOCK: usize = 1024;
const OVERLAP: usize = 24;
const _: () = {
    let mut i = 0;
    while i < TAGS.len() {
        let tag = TAGS[i].0;
        assert!(tag.len() <= OVERLAP + 1);
        let mut j = 0;
        while j < tag.len() && tag[j] != b'"' && tag[j] != b'_' {
            j += 1;
        }
        assert!(j < tag.len());
        i += 1;
    }
};

fn classify(matcher: &AhoCorasick, row: &[u8]) -> u8 {
    let mut mask = 0;
    let mut cursor = 0;
    while cursor < row.len() {
        if row.len() - cursor > BLOCK {
            match memchr2(b'"', b'_', &row[cursor..]) {
                Some(skip) => cursor += skip,
                None => break,
            }
        }
        let end = (cursor + BLOCK).min(row.len());
        let region = &row[cursor.saturating_sub(OVERLAP)..(end + OVERLAP).min(row.len())];
        for hit in matcher.find_overlapping_iter(region) {
            mask |= TAGS[hit.pattern().as_usize()].1;
            if mask == DETAIL | ACTIVITY | SETTINGS {
                return mask;
            }
        }
        cursor = end;
    }
    mask
}

fn scan(path: &Path, expected_size: u64) -> io::Result<ScanView> {
    static MATCHER: OnceLock<AhoCorasick> = OnceLock::new();
    let matcher = MATCHER.get_or_init(|| AhoCorasick::new(TAGS.iter().map(|tag| tag.0)).unwrap());
    let file = File::open(path)?;
    if file.metadata()?.len() != expected_size {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "length changed before scan",
        ));
    }
    let mut reader = BufReader::with_capacity(256 * 1024, file.take(expected_size));
    let mut offset = 0;
    let (mut detail, mut activity, mut settings) = (Vec::new(), Vec::new(), Vec::new());
    let mut row = Vec::new();
    while bounded_line(&mut reader, &mut row)? {
        let mask = classify(matcher, &row);
        if mask & DETAIL != 0 {
            detail.push(offset);
        }
        if mask & ACTIVITY != 0 {
            activity.push(offset);
        }
        if mask & SETTINGS != 0 {
            settings.push(offset);
        }
        offset += row.len() as u64;
    }
    Ok(ScanView {
        end: offset,
        detail: detail.into(),
        activity: activity.into(),
        settings: settings.into(),
    })
}

#[no_mangle]
pub extern "C" fn starly_rollout_index_abi() -> u32 {
    1
}

/// # Safety
/// `path` must contain `units` valid UTF-16 code units for the duration of the call.
/// Free a non-null scan result with `starly_rollout_index_free`, exactly once.
#[no_mangle]
pub unsafe extern "C" fn starly_rollout_index_scan(
    path: *const u16,
    units: usize,
    expected_size: u64,
) -> *mut ScanView {
    if path.is_null() || units == 0 || units > 32767 || expected_size == 0 {
        return ptr::null_mut();
    }
    catch_unwind(|| {
        // SAFETY: the caller holds the UTF-16 slice until this call returns.
        let name = OsString::from_wide(unsafe { slice::from_raw_parts(path, units) });
        match scan(Path::new(&name), expected_size) {
            Ok(value) => Box::into_raw(Box::new(value)),
            Err(_) => ptr::null_mut(),
        }
    })
    .unwrap_or(ptr::null_mut())
}

/// # Safety
/// `result` must be null or a live result from `starly_rollout_index_scan`.
#[no_mangle]
pub unsafe extern "C" fn starly_rollout_index_free(result: *mut ScanView) {
    if !result.is_null() {
        unsafe { drop(Box::from_raw(result)) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn skipped_spans_and_overlaps_preserve_every_tag() {
        let matcher = AhoCorasick::new(TAGS.iter().map(|tag| tag.0)).unwrap();
        for (tag, _) in TAGS {
            for i in 0..=tag.len() {
                for anchor in [None, Some(b'_'), Some(b'"')] {
                    let mut row = vec![b'A'; BLOCK * 5 + 3];
                    if let Some(byte) = anchor {
                        row[BLOCK] = byte;
                    }
                    let at = BLOCK * 2 - i;
                    row[at..at + tag.len()].copy_from_slice(tag);
                    let exact = matcher
                        .find_overlapping_iter(&row)
                        .fold(0u8, |mask, hit| mask | TAGS[hit.pattern().as_usize()].1);
                    assert_eq!(classify(&matcher, &row), exact, "tag={tag:?}, split={i}");
                }
            }
        }
    }

    #[test]
    fn long_payload_may_still_contain_multiple_categories() {
        let matcher = AhoCorasick::new(TAGS.iter().map(|tag| tag.0)).unwrap();
        let mut row = vec![b'z'; 300_000];
        assert_eq!(classify(&matcher, &row), 0);
        row.extend_from_slice(b"function_call");
        row.resize(700_000, b'/');
        row.extend_from_slice(b"turn_context");
        assert_eq!(classify(&matcher, &row), BOTH | SETTINGS);
    }
}
