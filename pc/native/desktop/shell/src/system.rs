//! Local Windows integration. Registry changes only follow a user's direct
//! action. No startup-time reassignment, shell commands or background scripts.
use super::*;
use std::{
    os::windows::ffi::OsStrExt,
    ptr::{copy_nonoverlapping, null},
    time::Instant,
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        System::{
            DataExchange::*,
            Memory::*,
            ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS},
            Registry::*,
            Threading::{GetCurrentProcess, GetProcessTimes},
        },
        UI::{Shell::ShellExecuteW, WindowsAndMessaging::SW_SHOWNORMAL},
    },
};
use zeroize::Zeroizing;
const RUN: *const u16 = w!("Software\\Microsoft\\Windows\\CurrentVersion\\Run");
const NAME: *const u16 = w!("StarlyBridge");
#[derive(Clone, PartialEq)]
struct Entry {
    kind: u32,
    bytes: Vec<u8>,
}
fn query() -> Result<Option<Entry>, String> {
    let mut bytes = vec![0u8; 65536];
    let mut len = bytes.len() as u32;
    let mut kind = REG_NONE;
    // SAFETY: data points to a len-sized writable buffer, names are static UTF16.
    let result = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            RUN,
            NAME,
            RRF_NOEXPAND | RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ,
            &mut kind,
            bytes.as_mut_ptr().cast(),
            &mut len,
        )
    };
    if result == ERROR_FILE_NOT_FOUND {
        return Ok(None);
    }
    if result != ERROR_SUCCESS || !(2..=65536).contains(&len) || len % 2 != 0 {
        return Err("无法读取 Starly 开机启动项，原设置未改动".into());
    }
    bytes.truncate(len as usize);
    Ok(Some(Entry { kind, bytes }))
}
fn entry(path: &Path) -> Result<Entry, String> {
    if !path.is_absolute()
        || !path
            .file_name()
            .is_some_and(|name| name.eq_ignore_ascii_case("StarlyBridge.exe"))
    {
        return Err("只能将正式 StarlyBridge.exe 注册为开机启动项".into());
    }
    let cmd = std::iter::once(34u16)
        .chain(path.as_os_str().encode_wide())
        .chain(wide("\" --background"));
    let bytes = cmd.flat_map(u16::to_le_bytes).collect::<Vec<_>>();
    if bytes.len() > 520 {
        return Err("程序路径过长，请将发布包移至较短的本地路径".into());
    }
    Ok(Entry {
        kind: REG_SZ,
        bytes,
    })
}
fn current() -> Result<Entry, String> {
    entry(&std::env::current_exe().map_err(|_| "无法获取程序路径")?)
}
fn save(value: &Option<Entry>) -> Result<(), String> {
    // SAFETY: the only allowed key/value names are fixed and the optional
    // bytes outlive the synchronous API.
    let status = unsafe {
        match value {
            Some(v) => RegSetKeyValueW(
                HKEY_CURRENT_USER,
                RUN,
                NAME,
                v.kind,
                v.bytes.as_ptr().cast(),
                v.bytes.len() as u32,
            ),
            None => RegDeleteKeyValueW(HKEY_CURRENT_USER, RUN, NAME),
        }
    };
    if status == ERROR_SUCCESS || status == ERROR_FILE_NOT_FOUND && value.is_none() {
        Ok(())
    } else {
        Err("无法修改 Starly 开机启动项，请检查当前用户权限".into())
    }
}
pub(super) fn is_current() -> bool {
    matches!((query(),current()),(Ok(Some(old)),Ok(new)) if old==new)
}
#[must_use = "call commit only after saving the preference"]
pub struct Startup {
    old: Option<Entry>,
    new: Option<Entry>,
    committed: bool,
}
impl Startup {
    pub fn commit(mut self) {
        self.committed = true;
    }
}
impl Drop for Startup {
    fn drop(&mut self) {
        if !self.committed && matches!(query(),Ok(value) if value==self.new) {
            let _ = save(&self.old);
        }
    }
}
pub(super) fn autostart(enabled: bool) -> Result<Startup, String> {
    let old = query()?;
    let new = if enabled { Some(current()?) } else { None };
    let guard = Startup {
        committed: old == new,
        old,
        new,
    };
    if !guard.committed {
        save(&guard.new)?;
        if query()? != guard.new {
            return Err("开机启动项已被其他程序更改".into());
        }
    }
    Ok(guard)
}
pub(super) fn open_folder(owner: HWND, path: &Path) -> bool {
    if !path.is_absolute() || !path.is_dir() {
        return false;
    }
    let target = path
        .as_os_str()
        .encode_wide()
        .chain(Some(0))
        .collect::<Vec<_>>();
    // SAFETY: target is always the fixed local profile directory, never input.
    unsafe {
        ShellExecuteW(
            owner,
            w!("open"),
            target.as_ptr(),
            null(),
            null(),
            SW_SHOWNORMAL,
        ) as usize
            > 32
    }
}
pub(super) fn copy(owner: HWND, text: &str) -> bool {
    let input = Zeroizing::new(wide(text));
    // SAFETY: copy the entire NUL-terminated UTF16 string into an owned
    // movable allocation. Transfer ownership iff SetClipboardData succeeds.
    unsafe {
        let mem = GlobalAlloc(GMEM_MOVEABLE, input.len() * 2);
        if mem.is_null() {
            return false;
        }
        let p = GlobalLock(mem).cast::<u16>();
        if p.is_null() {
            GlobalFree(mem);
            return false;
        }
        copy_nonoverlapping(input.as_ptr(), p, input.len());
        GlobalUnlock(mem);
        let mut ok = false;
        if OpenClipboard(owner) != 0 {
            ok = EmptyClipboard() != 0 && !SetClipboardData(13, mem).is_null();
            CloseClipboard();
        }
        if !ok {
            GlobalFree(mem);
        }
        ok
    }
}
pub(super) struct Meter {
    stamp: Option<(Instant, u64)>,
    cpus: f64,
}
impl Default for Meter {
    fn default() -> Self {
        Self {
            stamp: None,
            cpus: std::thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(1) as f64,
        }
    }
}
impl Meter {
    pub fn sample(&mut self) -> String {
        let (mut start, mut exit, mut kernel, mut user) = (
            FILETIME::default(),
            FILETIME::default(),
            FILETIME::default(),
            FILETIME::default(),
        );
        let mut memory = PROCESS_MEMORY_COUNTERS {
            cb: size_of::<PROCESS_MEMORY_COUNTERS>() as u32,
            ..Default::default()
        };
        let time = |f: FILETIME| ((f.dwHighDateTime as u64) << 32) + f.dwLowDateTime as u64;
        // SAFETY: only our process pseudo-handle is inspected, with writable
        // counters of their documented size.
        unsafe {
            let h = GetCurrentProcess();
            if GetProcessTimes(h, &mut start, &mut exit, &mut kernel, &mut user) == 0
                || K32GetProcessMemoryInfo(
                    h,
                    &mut memory,
                    size_of::<PROCESS_MEMORY_COUNTERS>() as u32,
                ) == 0
            {
                return "性能采样不可用".into();
            }
        }
        let ticks = time(kernel) + time(user);
        let now = Instant::now();
        let cpu = self
            .stamp
            .replace((now, ticks))
            .map(|(prev, last)| {
                let seconds = now.duration_since(prev).as_secs_f64().max(0.001);
                let n = ticks.saturating_sub(last) as f64 * 0.00001 / (self.cpus * seconds);
                format!("{:.1}%", n.min(100.))
            })
            .unwrap_or_else(|| "采样中".to_string());
        format!(
            "Bridge CPU {cpu}  ·  工作集 {:.1} MB",
            memory.WorkingSetSize as f64 / 1048576.
        )
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn startup_string_without_reading_registry() {
        let item = entry(Path::new(r"C:\程序目录\Starly Bridge\StarlyBridge.exe")).unwrap();
        assert_eq!(
            item.bytes,
            wide("\"C:\\程序目录\\Starly Bridge\\StarlyBridge.exe\" --background")
                .into_iter()
                .flat_map(u16::to_le_bytes)
                .collect::<Vec<_>>()
        );
        assert!(entry(Path::new("StarlyBridge.exe")).is_err());
        assert!(entry(Path::new(r"C:\temp\other.exe")).is_err());
    }
}
