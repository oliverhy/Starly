//! Foreground keyboard path. The HWND/PID is sampled again for each batch;
//! we don't remember a remote target or operate on the secure desktop.
use super::*;
use std::thread::sleep;
use windows_sys::Win32::{
    Foundation::{CloseHandle, HWND},
    System::{
        StationsAndDesktops::{
            CloseDesktop, GetUserObjectInformationW, OpenInputDesktop, DESKTOP_READOBJECTS,
            UOI_NAME,
        },
        Threading::{
            GetCurrentProcessId, OpenProcess, QueryFullProcessImageNameW,
            PROCESS_QUERY_LIMITED_INFORMATION,
        },
    },
    UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};
mod clipboard;
mod composer;
mod labels;
const FOCUS: &str = "电脑前台窗口或输入焦点已改变，请在电脑核对";
const BLOCK: &str = "电脑已锁屏，等待解锁";
const DENIED: &str = "Windows 未完成输入，请核对电脑输入框，未自动重试";

pub(super) fn locked() -> bool {
    // Queue preflight is observational. Never call SwitchDesktop, even on a
    // handle which pointed at the input desktop before a lock-screen race.
    unsafe {
        let desktop = OpenInputDesktop(0, 0, DESKTOP_READOBJECTS);
        if desktop.is_null() {
            return true;
        }
        let mut name = [0_u16; 128];
        let mut bytes = 0;
        let read = GetUserObjectInformationW(
            desktop,
            UOI_NAME,
            name.as_mut_ptr().cast(),
            size_of_val(&name) as u32,
            &mut bytes,
        );
        CloseDesktop(desktop);
        read == 0 || !interactive_desktop(&name, bytes as usize)
    }
}
fn interactive_desktop(name: &[u16], bytes: usize) -> bool {
    bytes == 16
        && name.len() >= 8
        && name[7] == 0
        && String::from_utf16_lossy(&name[..7]).eq_ignore_ascii_case("default")
}
#[test]
fn only_a_complete_default_desktop_name_is_interactive() {
    let name = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<_>>();
    assert!(interactive_desktop(&name("Default"), 16));
    assert!(!interactive_desktop(&name("Default"), 14));
    assert!(!interactive_desktop(&name("Default1"), 16));
    assert!(!interactive_desktop(&name("Winlogon"), 18));
    assert!(!interactive_desktop(&name("Default")[..4], 16));
}
#[derive(Clone, Copy, PartialEq, Eq)]
struct Target {
    hwnd: HWND,
    pid: u32,
}
impl Target {
    fn current() -> R<Self> {
        if locked() {
            return Err(BLOCK);
        }
        unsafe {
            let hwnd = GetForegroundWindow();
            let mut pid = 0;
            if hwnd.is_null()
                || GetWindowThreadProcessId(hwnd, &mut pid) == 0
                || pid == 0
                || pid == GetCurrentProcessId()
            {
                return Err(FOCUS);
            }
            Ok(Self { hwnd, pid })
        }
    }
    fn title(self) -> String {
        let mut buf = [0u16; 512];
        let n = unsafe { GetWindowTextW(self.hwnd, buf.as_mut_ptr(), buf.len() as i32) }.max(0)
            as usize;
        String::from_utf16_lossy(&buf[..n])
            .chars()
            .filter(|c| !c.is_control())
            .take(160)
            .collect()
    }
    fn codex(self) -> bool {
        let mut name = [0; 4096];
        let mut n = name.len() as u32;
        unsafe {
            let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, self.pid);
            if h.is_null() {
                return false;
            }
            let valid = QueryFullProcessImageNameW(h, 0, name.as_mut_ptr(), &mut n) != 0;
            CloseHandle(h);
            valid
                && Path::new(&String::from_utf16_lossy(&name[..n as usize]))
                    .file_name()
                    .is_some_and(|n| n.eq_ignore_ascii_case("Codex.exe"))
        }
    }
    fn check(self) -> R<()> {
        if Self::current()? != self {
            return Err(FOCUS);
        }
        for key in [VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN] {
            if unsafe { GetAsyncKeyState(key as i32) } < 0 {
                return Err("请先松开电脑上的修饰键");
            }
        }
        Ok(())
    }
    fn send(self, seq: &[INPUT]) -> R<()> {
        self.check()?;
        if !seq.is_empty()
            && unsafe {
                SendInput(
                    seq.len() as u32,
                    seq.as_ptr(),
                    std::mem::size_of::<INPUT>() as i32,
                )
            } != seq.len() as u32
        {
            return Err(DENIED);
        }
        Ok(())
    }
    fn shortcut(self, key: u16, scan: u16, ctrl: bool) -> R<()> {
        self.send(&shortcut(key, scan, ctrl))
    }
    fn submit(self, mode: &str) -> R<()> {
        match mode {
            "none" => Ok(()),
            "enter" | "ctrl_enter" => self.shortcut(VK_RETURN, 0x1c, mode == "ctrl_enter"),
            _ => Err(INVALID),
        }
    }
    fn type_text(self, text: &str) -> R<()> {
        let seq = unicode(text);
        self.send(&seq)?;
        if !seq.is_empty() {
            sleep(Duration::from_millis(1200.min(300 + seq.len() as u64 * 3)))
        }
        Ok(())
    }
}
fn key(vk: u16, scan: u16, flags: u32) -> INPUT {
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: vk,
                wScan: scan,
                dwFlags: flags,
                time: 0,
                dwExtraInfo: 0,
            },
        },
    }
}
fn shortcut(vk: u16, scan: u16, ctrl: bool) -> Vec<INPUT> {
    let mut out = Vec::with_capacity(4);
    if ctrl {
        out.push(key(VK_CONTROL, 0x1d, 0));
    }
    out.push(key(vk, scan, 0));
    out.push(key(vk, scan, KEYEVENTF_KEYUP));
    if ctrl {
        out.push(key(VK_CONTROL, 0x1d, KEYEVENTF_KEYUP));
    }
    out
}
fn unicode(s: &str) -> Vec<INPUT> {
    let mut out = Vec::with_capacity(s.len() * 2);
    for u in s.encode_utf16() {
        out.push(key(0, u, KEYEVENTF_UNICODE));
        out.push(key(0, u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP));
    }
    out
}
fn voice(p: &V) -> R<(&str, &str)> {
    if field(p, "type") == "enter" {
        return Ok(("", "enter"));
    }
    let mode = match p.get("submitMode") {
        None | Some(V::Null) => {
            if p["submit"] == true {
                "enter"
            } else {
                "none"
            }
        }
        Some(V::String(s)) if matches!(s.as_str(), "enter" | "ctrl_enter" | "none") => s,
        _ => return Err(INVALID),
    };
    let text = field(p, "text");
    if text.trim().is_empty() || text.chars().count() > 8000 || text.contains('\0') {
        return Err(INVALID);
    }
    Ok((text, mode))
}
impl Backend {
    pub(super) async fn input(&self, peer: &str, p: &V) -> R<V> {
        let (text, mode) = voice(p)?;
        // Never allow a delayed voice command to land in whichever editor
        // happens to be focused after a long attachment transfer finishes.
        let lock = self
            .0
            .ui
            .clone()
            .try_lock_owned()
            .map_err(|_| "电脑输入通道正忙，请稍后重试")?;
        let key = peer.to_owned();
        let app = self.clone();
        let permit = self.0.fence.acquire().ok_or(STALE)?;
        let (text, mode) = (text.to_owned(), mode.to_owned());
        let begin = Instant::now();
        let action = tokio::task::spawn_blocking(move || -> R<String> {
            let (_permit, _guard) = (permit, lock);
            if !app.online(&key) || begin.elapsed() > Duration::from_millis(600) {
                return Err(STALE);
            }
            let target = Target::current()?;
            let title = target.title();
            if !app.online(&key) {
                return Err(STALE);
            }
            target.type_text(&text)?;
            if !app.online(&key) {
                return Err(STALE);
            }
            target.submit(&mode)?;
            let action = match (text.is_empty(), mode.as_str()) {
                (true, _) => "按回车",
                (_, "ctrl_enter") => "输入并按 Ctrl+回车",
                (_, "enter") => "输入并按回车",
                _ => "输入文字",
            };
            Ok(format!("已向「{title}」{action}"))
        })
        .await
        .map_err(|_| DENIED)??;
        Ok(ack(p, &action))
    }
}
pub(super) fn send(
    item: &V,
    title: &str,
    app: &Backend,
) -> std::result::Result<(), (bool, &'static str)> {
    composer::send(item, title, app)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unicode_is_never_a_physical_enter() {
        let seq = unicode("的🎈\n");
        assert_eq!(seq.len(), 8);
        unsafe {
            for (i, v) in seq.iter().enumerate() {
                assert_eq!(v.Anonymous.ki.wVk, 0);
                assert_ne!(v.Anonymous.ki.dwFlags & KEYEVENTF_UNICODE, 0);
                assert_eq!(v.Anonymous.ki.dwFlags & KEYEVENTF_KEYUP != 0, i % 2 != 0);
            }
            let seq = shortcut(VK_RETURN, 0x1c, true);
            assert_eq!(seq.len(), 4);
            assert_eq!(seq[0].Anonymous.ki.wVk, VK_CONTROL);
            assert_eq!(seq[3].Anonymous.ki.dwFlags, KEYEVENTF_KEYUP);
        }
        assert!(voice(&json!({"text":"hello","submitMode":"escape"})).is_err());
        assert_eq!(
            voice(&json!({"text":"hello","submit":true})).unwrap(),
            ("hello", "enter")
        );
    }
}
