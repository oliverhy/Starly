//! Local regular files only. Verify each component before traversing the
//! next, reject device/UNC paths, ADS, hard links and junctions. Keep
//! parent directory handles pinned while accessing an authorized file.
use crate::Result;
use std::{
    fs::{File, OpenOptions},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
    path::{Component, Path, PathBuf, Prefix},
    time::UNIX_EPOCH,
};
use windows_sys::Win32::Storage::FileSystem::{
    GetDiskFreeSpaceExW, GetDriveTypeW, GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
    FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_BACKUP_SEMANTICS,
    FILE_FLAG_OPEN_REPARSE_POINT, FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE,
};
const LOCATION: &str = "附件位置无效或不可用";
pub fn file_name_valid(value: &std::ffi::OsStr) -> bool {
    let Some(raw) = value.to_str() else {
        return false;
    };
    if raw.is_empty()
        || raw.len() > 1024
        || raw.ends_with(['.', ' '])
        || raw.chars().any(|v| {
            v.is_control() || matches!(v, ':' | '/' | '\\' | '?' | '*' | '<' | '>' | '"' | '|')
        })
    {
        return false;
    }
    let head = raw
        .split('.')
        .next()
        .unwrap_or_default()
        .trim_end()
        .to_uppercase();
    !matches!(
        head.as_str(),
        "CON" | "CONIN$" | "CONOUT$" | "PRN" | "AUX" | "NUL" | "CLOCK$"
    ) && !["LPT", "COM"].into_iter().any(|prefix| {
        head.strip_prefix(prefix)
            .is_some_and(|tail| tail.chars().count() == 1 && tail.chars().all(char::is_numeric))
    })
}
fn info(file: &File) -> Result<BY_HANDLE_FILE_INFORMATION> {
    let mut data = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: file remains alive; data has the exact written layout.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut data) } == 0
        || data.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0
    {
        return Err(LOCATION);
    }
    Ok(data)
}
#[derive(Debug)]
pub struct Dir {
    _parents: Vec<File>,
}
impl Dir {
    pub fn pin(path: &Path, create_final: bool) -> Result<Self> {
        if !path.is_absolute() {
            return Err(LOCATION);
        }
        let mut parts = path.components();
        let Some(Component::Prefix(p)) = parts.next() else {
            return Err(LOCATION);
        };
        let drive = match p.kind() {
            Prefix::Disk(v) | Prefix::VerbatimDisk(v) => v,
            _ => return Err(LOCATION),
        };
        if !matches!(parts.next(), Some(Component::RootDir)) {
            return Err(LOCATION);
        }
        let r = [drive as u16, 58, 92, 0];
        // SAFETY: verified drive letter, zero-terminated UTF-16 root.
        if !matches!(unsafe { GetDriveTypeW(r.as_ptr()) }, 2 | 3 | 6) {
            return Err(LOCATION);
        }
        let mut current = PathBuf::from(p.as_os_str());
        current.push("\\");
        let mut parents = Vec::new();
        let mut parts = parts.peekable();
        while let Some(c) = parts.next() {
            let Component::Normal(name) = c else {
                return Err(LOCATION);
            };
            if !file_name_valid(name) || parents.len() >= 128 {
                return Err(LOCATION);
            }
            current.push(name);
            if create_final && parts.peek().is_none() {
                match std::fs::create_dir(&current) {
                    Ok(()) => (),
                    Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => (),
                    _ => return Err(LOCATION),
                }
            }
            let f = OpenOptions::new()
                .read(true)
                .access_mode(0x80)
                .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
                .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS)
                .open(&current)
                .map_err(|_| LOCATION)?;
            if info(&f)?.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY == 0 {
                return Err(LOCATION);
            }
            parents.push(f);
        }
        Ok(Self { _parents: parents })
    }
}
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Stamp {
    pub volume: u32,
    pub inode: u64,
    pub size: u64,
    pub ns: u64,
}
impl Stamp {
    pub fn from_handle(f: &File) -> Result<Self> {
        let meta = info(f)?;
        if meta.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY != 0 || meta.nNumberOfLinks != 1 {
            return Err(LOCATION);
        }
        let join = |hi: u32, lo: u32| ((hi as u64) << 32) | lo as u64;
        let ns = f
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|v| v.duration_since(UNIX_EPOCH).ok())
            .map(|v| v.as_nanos() as u64)
            .ok_or(LOCATION)?;
        Ok(Self {
            volume: meta.dwVolumeSerialNumber,
            inode: join(meta.nFileIndexHigh, meta.nFileIndexLow),
            size: join(meta.nFileSizeHigh, meta.nFileSizeLow),
            ns,
        })
    }
    pub fn version(&self) -> String {
        use blake2::{digest::consts::U16, Blake2s, Digest};
        let marker = format!(
            "{:x}:{:x}:{:x}:{:x}",
            self.volume, self.inode, self.size, self.ns
        );
        format!("{:x}", Blake2s::<U16>::digest(marker.as_bytes()))
    }
}
pub struct Source {
    pub file: File,
    pub stamp: Stamp,
    _dir: Dir,
}
// NT volume paths come from the *opened* object, never a caller's spelling.
// This covers short names, SUBST drives, verbatim prefixes and case aliases.
fn normalized(file: &File) -> Result<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    use windows_sys::Win32::Storage::FileSystem::{GetFinalPathNameByHandleW, VOLUME_NAME_NT};
    let mut path = vec![0u16; 512];
    for _ in 0..2 {
        // SAFETY: the handle is retained by the caller; size is in UTF-16 units.
        let count = unsafe {
            GetFinalPathNameByHandleW(
                file.as_raw_handle(),
                path.as_mut_ptr(),
                path.len() as u32,
                VOLUME_NAME_NT,
            )
        } as usize;
        if count == 0 || count > 32768 {
            return Err(LOCATION);
        }
        if count < path.len() {
            return Ok(PathBuf::from(std::ffi::OsString::from_wide(&path[..count])));
        }
        path.resize(count + 1, 0);
    }
    Err(LOCATION)
}
pub fn opened_dir(path: &Path) -> Result<PathBuf> {
    let pinned = Dir::pin(path, false)?;
    normalized(pinned._parents.last().ok_or(LOCATION)?)
}
impl Source {
    pub fn opened_path(&self) -> Result<PathBuf> {
        normalized(&self.file)
    }
    pub fn open(path: &Path) -> Result<Self> {
        let dir = Dir::pin(path.parent().ok_or(LOCATION)?, false)?;
        if !file_name_valid(path.file_name().ok_or(LOCATION)?) {
            return Err(LOCATION);
        }
        let file = File::options()
            .read(true)
            .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE)
            .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
            .open(path)
            .map_err(|_| LOCATION)?;
        let stamp = Stamp::from_handle(&file)?;
        Ok(Self {
            file,
            stamp,
            _dir: dir,
        })
    }
    pub fn verify(&self, path: &Path) -> Result<()> {
        if Stamp::from_handle(&self.file)? != self.stamp || Source::open(path)?.stamp != self.stamp
        {
            return Err("附件已变化，请刷新后重新打开");
        }
        Ok(())
    }
}
pub fn regular_or_missing(path: &Path) -> Result<Option<Stamp>> {
    match std::fs::symlink_metadata(path) {
        Ok(meta)
            if meta.is_file() && meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0 =>
        {
            Ok(Some(Source::open(path)?.stamp))
        }
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(None),
        _ => Err(LOCATION),
    }
}
pub fn free(path: &Path) -> Result<u64> {
    let wide: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    let mut bytes = 0u64;
    // SAFETY: Pin is held by the caller. Null optional output pointers are
    // explicitly allowed; space available to the current account is returned.
    let ok = unsafe {
        GetDiskFreeSpaceExW(
            wide.as_ptr(),
            &mut bytes,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    if ok == 0 {
        return Err("无法检查磁盘空间");
    }
    Ok(bytes)
}
