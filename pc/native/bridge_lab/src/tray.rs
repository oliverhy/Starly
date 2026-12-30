//! A native, isolated tray. UI state belongs to its message-loop thread.
use crate::{node::field, pairing::Access, Result};
use std::{
    cell::RefCell,
    ptr::{null, null_mut},
    thread,
};
use tokio::sync::mpsc;
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{Shell::*, WindowsAndMessaging::*},
    },
};
const EVENT: u32 = WM_APP + 7;
const TITLE: *const u16 = w!("Starly · Rust 隔离测试");
const CLASS: *const u16 = w!("Starly.Rust.Test.Tray");
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
#[derive(Clone)]
struct Control {
    access: Access,
    exit: mpsc::UnboundedSender<()>,
    icon: HICON,
    restart: u32,
}
thread_local! {static UI:RefCell<Option<Control>>=const{RefCell::new(None)};}
impl Control {
    fn notify(&self, window: HWND, op: u32) -> bool {
        let mut data = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: window,
            uID: 1,
            uFlags: NIF_MESSAGE | NIF_TIP | NIF_ICON,
            uCallbackMessage: EVENT,
            hIcon: self.icon,
            ..Default::default()
        };
        let label = wide("Starly · Rust 隔离测试 · 仅本机");
        data.szTip[..label.len()].copy_from_slice(&label);
        unsafe { Shell_NotifyIconW(op, &data) != 0 }
    }

    fn show(&self, window: HWND, content: &str) {
        unsafe {
            MessageBoxW(
                window,
                wide(content).as_ptr(),
                TITLE,
                MB_OK | MB_ICONINFORMATION,
            );
        }
    }
    fn status(&self, window: HWND) {
        let a = &self.access;
        let list = a
            .profile
            .devices()
            .into_iter()
            .map(|d| field(&d, "name").to_owned())
            .collect::<Vec<_>>();
        let name = if list.is_empty() {
            "暂无配对".to_owned()
        } else {
            list.join("、")
        };
        self.show(
            window,
            &format!(
            "仅限本机测试 · 正式 Bridge 未切换\n\n任务端口  {}　配对端口  {}\n设备  {}\n中继  {}",
            a.ws, a.udp, name, a.remote_status()
        ),
        );
    }
    fn menu(&self, w: HWND) {
        let items = self.access.profile.devices();
        let cmd = unsafe {
            let menu = CreatePopupMenu();
            if menu.is_null() {
                return;
            }
            let append = |id: usize, text: &str| {
                AppendMenuW(menu, MF_STRING, id, wide(text).as_ptr());
            };
            append(1, "查看测试状态");
            append(2, "查看六位配对码");
            append(3, "更换测试配对码");
            for (i, item) in items.iter().enumerate() {
                append(
                    10 + i,
                    &format!("移除测试设备 · {}", field(item, "name").replace('&', "&&")),
                );
            }
            AppendMenuW(menu, MF_SEPARATOR, 0, null());
            append(4, "退出 Rust 测试版");
            let mut p = POINT::default();
            GetCursorPos(&mut p);
            SetForegroundWindow(w);
            let result = TrackPopupMenu(
                menu,
                TPM_RETURNCMD | TPM_RIGHTBUTTON,
                p.x,
                p.y,
                0,
                w,
                null(),
            );
            PostMessageW(w, WM_NULL, 0, 0);
            DestroyMenu(menu);
            result
        };
        match cmd {
            1 => self.status(w),
            2 | 3 => {
                if let Ok(code) = self.access.code(cmd == 3) {
                    self.show(w,&format!("本机测试配对码：{code}\n\n最长有效 2 分钟，配对成功后自动更换。\n不可用于正式 Bridge。"));
                }
            }
            4 => unsafe {
                DestroyWindow(w);
            },
            10.. => {
                if let Some(d) = items.get(cmd as usize - 10) {
                    let text = wide(&format!(
                        "移除测试设备“{}”？\n局域网和中继连接将同时断开。",
                        field(d, "name")
                    ));
                    if unsafe {
                        MessageBoxW(
                            w,
                            text.as_ptr(),
                            TITLE,
                            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
                        )
                    } == IDYES
                        && self.access.remove(field(d, "id")).is_err()
                    {
                        self.show(w, "无法保存，请稍后重试。");
                    }
                }
            }
            _ => {}
        }
    }
}

unsafe extern "system" fn window_proc(w: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let ui = UI.with(|cell| cell.borrow().clone());
    if let Some(c) = ui {
        match msg {
            EVENT => {
                match lp as u32 {
                    WM_RBUTTONUP => c.menu(w),
                    WM_LBUTTONDBLCLK => c.status(w),
                    _ => {}
                }
                return 0;
            }
            WM_DESTROY => {
                c.notify(w, NIM_DELETE);
                let _ = c.exit.send(());
                PostQuitMessage(0);
                return 0;
            }
            n if c.restart != 0 && n == c.restart => {
                c.notify(w, NIM_ADD);
                return 0;
            }
            _ => {}
        }
    }
    DefWindowProcW(w, msg, wp, lp)
}

pub struct Tray {
    pub exit: mpsc::UnboundedReceiver<()>,
    hwnd: usize,
    thread: Option<thread::JoinHandle<()>>,
}
impl Drop for Tray {
    fn drop(&mut self) {
        unsafe {
            // A menu exit already destroyed this HWND. Do not post a close
            // message to a recycled handle owned by another process.
            let hwnd = self.hwnd as HWND;
            let mut pid = 0;
            if GetWindowThreadProcessId(hwnd, &mut pid) != 0 && pid == std::process::id() {
                PostMessageW(hwnd, WM_CLOSE, 0, 0);
            }
        }
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}
impl Tray {
    pub fn start(access: Access) -> Result<Self> {
        use base64::{engine::general_purpose::STANDARD, Engine as _};
        let png = STANDARD
            .decode(include_str!("tray-icon.b64").trim())
            .map_err(|_| "icon resource")?;
        let (tx, exit) = mpsc::unbounded_channel();
        let (out, rx) = std::sync::mpsc::channel();
        // SAFETY: HWND, class, menu and icon are created, used and disposed on
        // this thread only. The parent only posts WM_CLOSE and joins.
        let t = thread::Builder::new()
            .name("starly-lab-tray".into())
            .spawn(move || unsafe {
                let module = GetModuleHandleW(null());
                let class = WNDCLASSW {
                    lpfnWndProc: Some(window_proc),
                    hInstance: module,
                    lpszClassName: CLASS,
                    ..Default::default()
                };
                if RegisterClassW(&class) == 0 {
                    return;
                }
                let w = CreateWindowExW(
                    0,
                    CLASS,
                    TITLE,
                    0,
                    0,
                    0,
                    0,
                    0,
                    null_mut(),
                    null_mut(),
                    module,
                    null(),
                );
                if w.is_null() {
                    UnregisterClassW(CLASS, module);
                    return;
                }
                let icon = CreateIconFromResourceEx(
                    png.as_ptr(),
                    png.len() as u32,
                    1,
                    0x30000,
                    0,
                    0,
                    LR_DEFAULTSIZE,
                );
                if icon.is_null() {
                    DestroyWindow(w);
                    UnregisterClassW(CLASS, module);
                    return;
                }
                let ui = Control {
                    access,
                    exit: tx,
                    icon,
                    restart: RegisterWindowMessageW(w!("TaskbarCreated")),
                };
                UI.with(|v| *v.borrow_mut() = Some(ui.clone()));
                if ui.notify(w, NIM_ADD) && ui.notify(w, NIM_MODIFY) && out.send(w as usize).is_ok()
                {
                    let mut msg = MSG::default();
                    while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                }
                if IsWindow(w) != 0 {
                    DestroyWindow(w);
                }
                UI.with(|v| *v.borrow_mut() = None);
                DestroyIcon(icon);
                UnregisterClassW(CLASS, module);
            })
            .map_err(|_| "tray worker")?;
        let hwnd = rx
            .recv()
            .map_err(|_| "could not create Windows tray icon")?;
        Ok(Self {
            exit,
            hwnd,
            thread: Some(t),
        })
    }
}
