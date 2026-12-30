//! Seekable, local-only Media Foundation source. The COM reader owns an
//! already authorized file and a total read budget shared across seeks.
#![allow(non_snake_case)]
use crate::{disk::Source, lock, MIB};
use std::{
    ffi::c_void,
    io::{Read, Seek, SeekFrom},
    sync::Mutex,
    time::Instant,
};
use windows::{
    core::{implement, Ref, Result, HRESULT},
    Win32::{
        Foundation::{E_ACCESSDENIED, E_FAIL, E_INVALIDARG, E_NOTIMPL, E_POINTER, S_FALSE, S_OK},
        System::Com::*,
    },
};
struct State {
    file: Source,
    remaining: usize,
    deadline: Instant,
}
#[implement(IStream)]
struct Local(Mutex<State>);
pub fn stream(file: Source, deadline: Instant, cap: usize) -> IStream {
    Local(Mutex::new(State {
        file,
        remaining: cap,
        deadline,
    }))
    .into()
}
impl ISequentialStream_Impl for Local_Impl {
    fn Read(&self, dst: *mut c_void, size: u32, read: *mut u32) -> HRESULT {
        // SAFETY: the COM caller supplies writable buffers; cb bytes are
        // written at most, and the optional count pointer is null-checked.
        if !read.is_null() {
            unsafe { *read = 0 }
        }
        if size == 0 {
            return S_OK;
        }
        if dst.is_null() {
            return E_POINTER;
        }
        let mut state = lock(&self.0);
        if Instant::now() > state.deadline
            || size as usize > state.remaining
            || size as usize > 16 * MIB
        {
            return E_FAIL;
        }
        let mut buf = vec![0u8; (size as usize).min(128 * 1024)];
        let mut done = 0;
        while done < size as usize {
            let amount = buf.len().min(size as usize - done);
            match state.file.file.read(&mut buf[..amount]) {
                Ok(0) => break,
                Ok(n) => {
                    unsafe {
                        std::ptr::copy_nonoverlapping(buf.as_ptr(), dst.cast::<u8>().add(done), n)
                    }
                    done += n;
                    state.remaining -= n;
                }
                Err(_) => return E_FAIL,
            }
        }
        if !read.is_null() {
            unsafe { *read = done as u32 }
        }
        if done < size as usize {
            S_FALSE
        } else {
            S_OK
        }
    }
    fn Write(&self, _: *const c_void, _: u32, _: *mut u32) -> HRESULT {
        E_ACCESSDENIED
    }
}
impl IStream_Impl for Local_Impl {
    fn Seek(&self, offset: i64, origin: STREAM_SEEK, out: *mut u64) -> Result<()> {
        let mut state = lock(&self.0);
        let from = match origin {
            STREAM_SEEK_SET if offset >= 0 => SeekFrom::Start(offset as u64),
            STREAM_SEEK_CUR => SeekFrom::Current(offset),
            STREAM_SEEK_END => SeekFrom::End(offset),
            _ => return Err(E_INVALIDARG.into()),
        };
        let pos = state.file.file.seek(from).map_err(|_| E_FAIL)?;
        // SAFETY: caller may omit the result; otherwise a valid u64 slot.
        if !out.is_null() {
            unsafe { *out = pos }
        }
        Ok(())
    }
    fn Stat(&self, out: *mut STATSTG, _: &STATFLAG) -> Result<()> {
        if out.is_null() {
            return Err(E_POINTER.into());
        }
        // SAFETY: output points at a writable STATSTG, initialized here.
        unsafe {
            out.write(STATSTG {
                r#type: STGTY_STREAM.0 as u32,
                cbSize: lock(&self.0).file.stamp.size,
                ..Default::default()
            })
        }
        Ok(())
    }
    fn SetSize(&self, _: u64) -> Result<()> {
        Err(E_ACCESSDENIED.into())
    }
    fn CopyTo(&self, _: Ref<IStream>, _: u64, _: *mut u64, _: *mut u64) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn Commit(&self, _: &STGC) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn Revert(&self) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn LockRegion(&self, _: u64, _: u64, _: &LOCKTYPE) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn UnlockRegion(&self, _: u64, _: u64, _: u32) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn Clone(&self) -> Result<IStream> {
        Err(E_NOTIMPL.into())
    }
}
