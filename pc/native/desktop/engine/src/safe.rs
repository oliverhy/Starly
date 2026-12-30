//! Windows current-user DPAPI v1, compatible with pc/secret_store.py.
//! Never use machine scope and do not emit OS errors containing file paths.
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use std::{
    fs::{self, File, OpenOptions},
    io::{BufWriter, Write},
    os::windows::{
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
    path::{Path, PathBuf},
    ptr::{null, null_mut},
};
use windows_sys::Win32::{
    Foundation::LocalFree, Security::Cryptography::*, Storage::FileSystem::*,
};
use zeroize::{Zeroize, Zeroizing};

const ENCRYPT: &str = "发送队列无法加解密；原文件已保留";
const IO: &str = "发送队列文件无法安全访问，原文件已保留";
pub(crate) type R<T> = Result<T, &'static str>;

fn dpapi(data: &[u8], encrypt: bool) -> R<Zeroizing<Vec<u8>>> {
    if data.is_empty() || data.len() > 32 * 1024 * 1024 {
        return Err(ENCRYPT);
    }
    let blob = |b: &[u8]| CRYPT_INTEGER_BLOB {
        cbData: b.len() as u32,
        pbData: b.as_ptr().cast_mut(),
    };
    let src = blob(data);
    let entropy = blob(b"StarlyBridge-DPAPI-v1");
    let mut result = CRYPT_INTEGER_BLOB::default();
    // SAFETY: All input slices remain valid until return. DPAPI owns output;
    // copy before zeroing and releasing. No description pointer is requested.
    unsafe {
        let ok = if encrypt {
            CryptProtectData(
                &src,
                windows_sys::w!("StarlyBridge"),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut result,
            )
        } else {
            CryptUnprotectData(
                &src,
                null_mut(),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut result,
            )
        };
        if ok == 0 || result.pbData.is_null() {
            return Err(ENCRYPT);
        }
        let slice = std::slice::from_raw_parts_mut(result.pbData, result.cbData as usize);
        let b = Zeroizing::new(slice.to_vec());
        slice.zeroize();
        LocalFree(result.pbData.cast());
        Ok(b)
    }
}
pub(crate) fn protect(data: &[u8]) -> R<String> {
    Ok(B64.encode(&dpapi(data, true)?[..]))
}
pub(crate) fn decrypt(data: &str) -> R<Zeroizing<Vec<u8>>> {
    if data.len() > 44 * 1024 * 1024 {
        return Err(ENCRYPT);
    }
    let b = B64.decode(data).map_err(|_| ENCRYPT)?;
    dpapi(&b, false)
}

#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub(crate) struct Stamp(pub u64, pub u64, pub u64);
pub(crate) fn stamp(f: &File) -> R<Stamp> {
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: The borrowed file handle is alive; the output is writable.
    if unsafe { GetFileInformationByHandle(f.as_raw_handle(), &mut info) } == 0
        || info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY) != 0
        || info.nNumberOfLinks != 1
    {
        return Err(IO);
    }
    let join = |hi: u32, lo: u32| ((hi as u64) << 32) | lo as u64;
    Ok(Stamp(
        join(info.nFileIndexHigh, info.nFileIndexLow),
        join(info.nFileSizeHigh, info.nFileSizeLow),
        join(
            info.ftLastWriteTime.dwHighDateTime,
            info.ftLastWriteTime.dwLowDateTime,
        ),
    ))
}
pub(crate) fn open(path: &Path) -> R<Option<(File, Stamp)>> {
    let dir = path
        .parent()
        .ok_or(IO)?
        .symlink_metadata()
        .map_err(|_| IO)?;
    if !dir.is_dir() || dir.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(IO);
    }
    let f = match OpenOptions::new()
        .read(true)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)
    {
        Ok(f) => f,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(IO),
    };
    let s = stamp(&f)?;
    Ok(Some((f, s)))
}
pub(crate) fn unchanged(path: &Path, old: Option<Stamp>) -> R<()> {
    if open(path)?.map(|(_, s)| s) != old {
        return Err("发送队列已发生外部变更，请先在电脑核对；不会覆盖");
    }
    Ok(())
}
pub(crate) fn save<T: serde::Serialize>(path: &Path, old: Option<Stamp>, v: &T) -> R<Stamp> {
    unchanged(path, old)?;
    let tmp = PathBuf::from(path).with_extension(format!("{}.tmp", crate::nonce()));
    let f = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&tmp)
        .map_err(|_| IO)?;
    let result = (|| {
        let mut w = BufWriter::new(f);
        serde_json::to_writer(&mut w, v).map_err(|_| IO)?;
        w.flush()
            .and_then(|_| w.get_ref().sync_all())
            .map_err(|_| IO)?;
        drop(w); // Windows updates mtime only after the writer is closed.
        let new = open(&tmp)?.ok_or(IO)?.1;
        unchanged(path, old)?;
        fs::rename(&tmp, path).map_err(|_| IO)?;
        Ok(new)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result
}
