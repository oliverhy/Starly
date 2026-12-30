//! Starly PC data plane. Real I/O remains owned by the existing single-writer host.
#![deny(unsafe_op_in_unsafe_fn)]
use std::{
    panic::{catch_unwind, AssertUnwindSafe},
    ptr, slice,
};
mod page;
mod queue;
mod relay;
mod replay;
mod wire;

pub const ABI: u32 = 2;
#[no_mangle]
pub extern "C" fn starly_abi() -> u32 {
    ABI
}

type Result<T> = std::result::Result<T, &'static str>;
const LIMIT: usize = 64 * 1024 * 1024;

unsafe fn data<'a>(p: *const u8, len: usize) -> Result<&'a [u8]> {
    if p.is_null() || len > LIMIT {
        return Err("invalid buffer");
    }
    Ok(unsafe { slice::from_raw_parts(p, len) })
}

// The caller owns one byte slice until starly_release. In particular, do
// not pin a large response in every cached timeline reader between updates.
unsafe fn response(len: *mut usize, make: impl FnOnce() -> Result<Vec<u8>>) -> *mut u8 {
    if len.is_null() {
        return ptr::null_mut();
    }
    unsafe {
        *len = 0;
    }
    match catch_unwind(AssertUnwindSafe(make)) {
        Ok(Ok(v)) if v.len() <= LIMIT => {
            unsafe {
                *len = v.len();
            }
            Box::into_raw(v.into_boxed_slice()) as *mut u8
        }
        _ => ptr::null_mut(),
    }
}

/// # Safety
/// Exactly one return value and its unmodified length, once only.
#[no_mangle]
pub unsafe extern "C" fn starly_release(ptr: *mut u8, len: usize) {
    if !ptr.is_null() {
        unsafe { drop(Box::from_raw(ptr::slice_from_raw_parts_mut(ptr, len))) }
    }
}
