//! Absolute byte offsets, including the last line only once it parses.
//! Adapted from offline_core/incremental.rs. A growing file is a valid
//! snapshot when both handles still name the same object and the old prefix
//! probes are unmodified. Immutable lab checks remain unchanged.
use crate::Result;
use aho_corasick::AhoCorasick;
use memchr::memchr;
use serde::Serialize;
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::Path;
use std::sync::OnceLock;
use std::time::SystemTime;

const DETAIL: u8 = 1;
const ACTIVITY: u8 = 2;
const SETTINGS: u8 = 4;
const BOTH: u8 = DETAIL | ACTIVITY;
// Keep in lockstep with pc.codex_client._rollout_line_categories.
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
const MAX_LINE: usize = 32 * 1024 * 1024;

#[derive(PartialEq, Eq, Clone, Copy, Debug)]
pub(crate) struct Stamp {
    pub(crate) id: (u64, u64),
    pub(crate) size: u64,
    modified: SystemTime,
}

#[cfg(windows)]
fn identity(file: &File) -> Result<(u64, u64)> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
    };
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: file owns the handle during this call, info is writable on the stack.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0 {
        return Err("stat file id");
    }
    Ok((
        info.dwVolumeSerialNumber.into(),
        ((info.nFileIndexHigh as u64) << 32) | info.nFileIndexLow as u64,
    ))
}
#[cfg(unix)]
fn identity(file: &File) -> Result<(u64, u64)> {
    use std::os::unix::fs::MetadataExt;
    let meta = file.metadata().map_err(|_| "stat failed")?;
    Ok((meta.dev(), meta.ino()))
}

pub(crate) fn stamp(file: &File) -> Result<Stamp> {
    let st = file.metadata().map_err(|_| "stat failed")?;
    if !st.is_file() {
        return Err("not a regular file");
    }
    Ok(Stamp {
        id: identity(file)?,
        size: st.len(),
        modified: st.modified().map_err(|_| "mtime")?,
    })
}

#[derive(Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Offsets {
    pub detail_offsets: Vec<u64>,
    pub activity_offsets: Vec<u64>,
    pub settings_offsets: Vec<u64>,
}

#[derive(Default)]
pub struct Index {
    pub offsets: Offsets,
    pub end: u64,
    state: Option<Stamp>,
    edges: [u8; 32],
}

// An editor can truncate and rewrite a longer history without changing its
// file id. Check both sides of the OLD prefix before trusting append-only
// offsets. Bounded guard, not a proof against arbitrary middle edits.
pub(crate) fn edge_digest(file: &mut File, len: u64) -> Result<[u8; 32]> {
    use sha2::{Digest, Sha256};
    let mut hash = Sha256::new();
    let mut buf = [0u8; 512];
    let width = len.min(buf.len() as u64);
    for pos in [0, len - width] {
        file.seek(SeekFrom::Start(pos)).map_err(|_| "guard seek")?;
        file.read_exact(&mut buf[..width as usize])
            .map_err(|_| "guard truncated")?;
        hash.update(&buf[..width as usize]);
        if width == len {
            break;
        }
    }
    Ok(hash.finalize().into())
}

pub struct Change {
    pub reset: bool,
    pub scanned: u64,
}

pub fn line(reader: &mut impl BufRead, dst: &mut Vec<u8>) -> Result<()> {
    dst.clear();
    loop {
        let buf = reader.fill_buf().map_err(|_| "read failed")?;
        if buf.is_empty() {
            return Ok(());
        }
        let split = memchr(b'\n', buf);
        let n = split.map_or(buf.len(), |i| i + 1);
        if dst.len() + n > MAX_LINE {
            return Err("line too large");
        }
        dst.extend_from_slice(&buf[..n]);
        reader.consume(n);
        if split.is_some() {
            return Ok(());
        }
    }
}

// All search literals contain '_' or ':'. Skip large binary/base64 spans
// without running the full automaton there. Overlap by the longest literal
// on BOTH sides so tags straddling a block boundary cannot disappear.
fn classify(matcher: &AhoCorasick, raw: &[u8]) -> u8 {
    const BLOCK: usize = 1024;
    let mut mask = 0;
    for (i, part) in raw.chunks(BLOCK).enumerate() {
        if memchr::memchr2(b'_', b':', part).is_none() {
            continue;
        }
        let overlap = matcher.max_pattern_len() - 1;
        let begin = (i * BLOCK).saturating_sub(overlap);
        let end = (i * BLOCK + part.len() + overlap).min(raw.len());
        for hit in matcher.find_overlapping_iter(&raw[begin..end]) {
            mask |= TAGS[hit.pattern().as_usize()].1;
            if mask == BOTH | SETTINGS {
                return mask;
            }
        }
    }
    mask
}

fn scan(file: &mut File, start: u64, size: u64) -> Result<(Offsets, u64)> {
    static MATCH: OnceLock<AhoCorasick> = OnceLock::new();
    let matcher = MATCH.get_or_init(|| AhoCorasick::new(TAGS.iter().map(|t| t.0)).unwrap());
    file.seek(SeekFrom::Start(start))
        .map_err(|_| "invalid position")?;
    let mut reader = BufReader::with_capacity(128 * 1024, file.take(size - start));
    let mut offset = start;
    let mut result = Offsets::default();
    let mut raw = Vec::new();
    while offset < size {
        line(&mut reader, &mut raw)?;
        if raw.is_empty() {
            return Err("truncated source");
        }
        if raw.last() != Some(&b'\n')
            && (std::str::from_utf8(&raw).is_err()
                || serde_json::from_slice::<serde::de::IgnoredAny>(&raw).is_err())
        {
            break;
        }
        let mask = classify(matcher, &raw);
        if mask & DETAIL != 0 {
            result.detail_offsets.push(offset)
        }
        if mask & ACTIVITY != 0 {
            result.activity_offsets.push(offset)
        }
        if mask & SETTINGS != 0 {
            result.settings_offsets.push(offset)
        }
        offset += raw.len() as u64;
    }
    Ok((result, offset))
}
impl Index {
    pub fn size(&self) -> u64 {
        self.state.map_or(0, |s| s.size)
    }

    // Only commit a scan after checking the *open handle* AND the named source.
    // A failed scan leaves all old offsets paired with the old stamp.
    pub fn refresh(&mut self, file: &mut File, path: &Path) -> Result<Change> {
        let now = stamp(file)?;
        if Some(now) == self.state && self.edges == edge_digest(file, now.size)? {
            return Ok(Change {
                reset: false,
                scanned: 0,
            });
        }
        let reset = match self.state {
            Some(old) if old.id == now.id && old.size < now.size && self.end <= old.size => {
                self.edges != edge_digest(file, old.size)?
            }
            _ => true,
        };
        let start = if reset { 0 } else { self.end };
        let edges = edge_digest(file, now.size)?;
        let (new, end) = scan(file, start, now.size)?;
        Self::matches(file, path, now, edges)?;
        if reset {
            self.offsets = new;
        } else {
            self.offsets.detail_offsets.extend(new.detail_offsets);
            self.offsets.activity_offsets.extend(new.activity_offsets);
            self.offsets.settings_offsets.extend(new.settings_offsets);
        }
        self.state = Some(now);
        self.edges = edges;
        self.end = end;
        Ok(Change {
            reset,
            scanned: now.size - start,
        })
    }

    pub(crate) fn matches(
        file: &mut File,
        path: &Path,
        base: Stamp,
        edges: [u8; 32],
    ) -> Result<()> {
        let opened = stamp(file)?;
        let mut named = File::open(path).map_err(|_| "source moved")?;
        let current = stamp(&named)?;
        if [opened, current].iter().any(|v| {
            v.id != base.id
                || v.size < base.size
                || (v.size == base.size && v.modified != base.modified)
        }) {
            return Err("source changed during read");
        }
        // Writers may append without closing their handles; NTFS can defer
        // last-write changes in that case. Check the prefix even when stable.
        if edges != edge_digest(&mut named, base.size)? {
            return Err("prefix changed");
        }
        Ok(())
    }
    pub fn validate(&self, file: &mut File, path: &Path) -> Result<()> {
        Self::matches(file, path, self.state.ok_or("uninitialized")?, self.edges)
    }
    pub fn modified(&self) -> Option<SystemTime> {
        self.state.map(|st| st.modified)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    #[test]
    fn rewrite_growing_in_place_is_not_an_append() {
        let p = std::env::temp_dir().join(format!("starly-{}-rebuild.jsonl", std::process::id()));
        let mut file = File::options()
            .read(true)
            .write(true)
            .create_new(true)
            .open(&p)
            .unwrap();
        file.write_all(b"{\"type\":\"task_complete\"}\n").unwrap();
        let mut index = Index::default();
        index.refresh(&mut file, &p).unwrap();
        file.rewind().unwrap();
        file.write_all(b"{}\n{\"type\":\"agent_message\",\"message\":\"a longer rewrite\"}\n")
            .unwrap();
        assert!(index.refresh(&mut file, &p).unwrap().reset);
        assert_eq!(index.offsets.detail_offsets, vec![3]);
        assert!(index.offsets.activity_offsets.is_empty());
        drop(file);
        std::fs::remove_file(&p).unwrap();
    }
    #[test]
    fn literal_across_binary_blocks() {
        let matcher = AhoCorasick::new(TAGS.iter().map(|t| t.0)).unwrap();
        for (pattern, mask) in TAGS {
            assert!(memchr::memchr2(b'_', b':', pattern).is_some());
            for split in 0..=pattern.len() {
                let mut line = vec![b'A'; 2048 - split];
                line.extend_from_slice(pattern);
                line.extend_from_slice(&[b'B'; 2048]);
                assert_eq!(classify(&matcher, &line), *mask);
            }
        }
    }
    #[test]
    fn chunked_utf8_and_replacement() {
        let p =
            std::env::temp_dir().join(format!("starly-{}-chunk-test.jsonl", std::process::id()));
        let mut writer = File::options()
            .write(true)
            .create_new(true)
            .open(&p)
            .unwrap();
        let mut i = Index::default();
        let prefix = b"{\"type\":\"task_started\"}\r\n";
        writer.write_all(prefix).unwrap();
        writer
            .write_all(b"{\"type\":\"agent_message\",\"message\":\"\xe6")
            .unwrap();
        let refresh = |v: &mut Index| v.refresh(&mut File::open(&p).unwrap(), &p).unwrap();
        assert!(refresh(&mut i).reset);
        assert_eq!(i.end, prefix.len() as u64);
        assert_eq!(refresh(&mut i).scanned, 0);
        writer.write_all(b"\xb5\x8b\"}").unwrap();
        assert!(!refresh(&mut i).reset);
        assert_eq!(i.offsets.detail_offsets, vec![0, prefix.len() as u64]);
        let last = i.end;
        writer
            .write_all(b"\n{\"type\":\"turn_context\"}\n")
            .unwrap();
        assert_eq!(refresh(&mut i).scanned, 25);
        assert_eq!(i.offsets.settings_offsets, vec![last + 1]);
        writer.set_len(0).unwrap();
        assert!(refresh(&mut i).reset);
        assert!(i.offsets.detail_offsets.is_empty());
        drop(writer);
        std::fs::remove_file(p).unwrap();
    }
}
