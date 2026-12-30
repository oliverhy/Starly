use crate::{data, response, Result};
use serde_json::Value;
use starly_offline_core::IndexedPage;
use std::{fs::File, path::Path, slice};

type Row = unsafe extern "C" fn(*const u8, usize, u64, *mut usize) -> *const u8;

#[cfg(windows)]
unsafe fn duplicate(id: isize) -> Result<File> {
    use std::os::windows::io::BorrowedHandle;
    let handle = unsafe { BorrowedHandle::borrow_raw(id as _) };
    handle
        .try_clone_to_owned()
        .map(File::from)
        .map_err(|_| "duplicate")
}
#[cfg(unix)]
unsafe fn duplicate(id: isize) -> Result<File> {
    use std::os::fd::BorrowedFd;
    let handle = unsafe { BorrowedFd::borrow_raw(id as _) };
    handle
        .try_clone_to_owned()
        .map(File::from)
        .map_err(|_| "duplicate")
}

#[no_mangle]
pub extern "C" fn starly_page_new() -> *mut IndexedPage {
    Box::into_raw(Box::<IndexedPage>::default())
}

/// # Safety
/// Host serializes calls on its per-file reader, and discards it after
/// failure. Inputs and the borrowed file remain valid during this call.
/// Callback data is borrowed until the next callback. Output size writable.
#[no_mangle]
pub unsafe extern "C" fn starly_page(
    reader: *mut IndexedPage,
    file_id: isize,
    input: *const u8,
    len: usize,
    positions: *const u64,
    count: usize,
    callback: Option<Row>,
    out: *mut usize,
) -> *mut u8 {
    unsafe {
        response(out, || {
            if reader.is_null()
                || file_id < 0
                || count > 2_000_000
                || (count != 0 && positions.is_null())
            {
                return Err("invalid reader");
            }
            let reader = &mut *reader;
            let file = duplicate(file_id)?;
            let args: Value =
                serde_json::from_slice(data(input, len)?).map_err(|_| "invalid request")?;
            let path = Path::new(args["path"].as_str().ok_or("path")?);
            let offsets = if count == 0 {
                &[]
            } else {
                slice::from_raw_parts(positions, count)
            };
            let mut policy = |line: &[u8], pos: u64| -> Result<Value> {
                let call = callback.ok_or("policy")?;
                let mut size = 0;
                let ptr = call(line.as_ptr(), line.len(), pos, &mut size);
                serde_json::from_slice(data(ptr, size)?).map_err(|_| "invalid row")
            };
            let state = reader.read(&file, path, &args, offsets, &mut policy)?;
            serde_json::to_vec(&state).map_err(|_| "invalid page")
        })
    }
}

/// # Safety
/// Drop exactly one reader outside any calls using it.
#[no_mangle]
pub unsafe extern "C" fn starly_page_close(reader: *mut IndexedPage) {
    if !reader.is_null() {
        unsafe { drop(Box::from_raw(reader)) }
    }
}
