//! Native dialog-style controls and a message-loop-owned tray icon. There is
//! no asynchronous callback carrying a raw HWND or a pointer to UI state.
use super::*;
use base64::Engine as _;
use std::{
    cell::RefCell,
    collections::HashMap,
    ptr::{null, null_mut},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Controls::{BST_CHECKED, BST_UNCHECKED, EM_SCROLLCARET, EM_SETLIMITTEXT, EM_SETSEL},
            HiDpi::GetDpiForWindow,
            Input::KeyboardAndMouse::{EnableWindow, SetFocus},
            Shell::*,
            WindowsAndMessaging::*,
        },
    },
};
mod actions;
mod panels;
#[cfg(test)]
mod smoke;
const CLASS: *const u16 = w!("StarlyBridge.Rust.Window.1");
const TITLE: *const u16 = w!("Starly 电脑端 · 2.1.46-rc.1 Rust 候选版");
const TRAY: u32 = WM_APP + 27;
const X: i32 = 654;
const Y: i32 = 544;
const SHOW: usize = 900;
const EXIT: usize = 901;
const HIDE: usize = 902;
const STATUS: usize = 903;
const PERF: usize = 904;
const TOPLINE: usize = 905;
const TABS: [&str; 5] = [
    "概览",
    "局域网配对",
    "公网安全配对",
    "已配对手机",
    "运行记录",
];
#[derive(Clone, Copy, PartialEq, Eq)]
enum Page {
    Home,
    Lan,
    Public,
    Devices,
    Log,
    Gateway,
    DeepSeek,
    Rename,
}
const PAGES: [Page; 5] = [
    Page::Home,
    Page::Lan,
    Page::Public,
    Page::Devices,
    Page::Log,
];

thread_local! {static UI:RefCell<Option<View>>=const{RefCell::new(None)};}
fn dialog(owner: HWND, title: &str, text: &str, style: MESSAGEBOX_STYLE) -> i32 {
    unsafe {
        MessageBoxW(
            owner,
            wide(text).as_ptr(),
            wide(title).as_ptr(),
            style | MB_SETFOREGROUND,
        )
    }
}
pub(super) fn confirm_migration(report: &V) -> bool {
    let title = "Starly 电脑端 · 2.1.46-rc.1 Rust 候选版 · 首次启动";
    let text = if report["fresh"] == true {
        format!("当前 Windows 用户没有 Starly 配置。要建立新的本机身份并在端口 {} 提供局域网配对吗？\n\n如果这里本应有旧配对，请取消并检查登录账户。不会自动修改开机启动和 Codex 钩子。",report["port"])
    } else {
        format!("已检查旧版配置和队列。是否备份并启动本版？\n\n局域网端口：{}　已核对的公网设备：{}\n待处理：{}　待确认：{}　防重记录：{}\n\n保留现有身份和配对，不切换开机启动，不替换提问扩展，不重发旧指令。",report["port"],report["verifiedPins"],report["pending"],report["unconfirmed"],report["dedup"])
    };
    dialog(
        null_mut(),
        title,
        &text,
        MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2,
    ) == IDYES
}
pub(super) fn report_failure(text: &str) {
    dialog(null_mut(), "Starly 电脑端", text, MB_OK | MB_ICONWARNING);
}
pub(super) fn report_info(text: &str) {
    dialog(
        null_mut(),
        "Starly 电脑端 · 只读检查",
        text,
        MB_OK | MB_ICONINFORMATION,
    );
}
fn tray_icon() -> HICON {
    let Ok(mut data) = base64::engine::general_purpose::STANDARD
        .decode(include_str!("../../../../bridge_lab/src/tray-icon.b64").trim())
    else {
        return null_mut();
    };
    unsafe {
        CreateIconFromResourceEx(
            data.as_mut_ptr(),
            data.len() as u32,
            1,
            0x30000,
            32,
            32,
            LR_DEFAULTCOLOR,
        )
    }
}
struct View {
    window: HWND,
    tray: bool,
    icon: HICON,
    restart: u32,
    dpi: i32,
    normal: HFONT,
    heavy: HFONT,
    title: HFONT,
    number: HFONT,
    all: HashMap<usize, HWND>,
    panel: Vec<usize>,
    page: Page,
    admin: Console,
    snapshot: V,
    matrix: Option<qr::Matrix>,
    lan_visible: bool,
    public: V,
    selected: String,
    phones: Vec<V>,
    revision: u64,
    meter: system::Meter,
    next_update: Instant,
    status: String,
    starting: bool,
}
impl Drop for View {
    fn drop(&mut self) {
        if self.tray {
            self.notify(NIM_DELETE);
        }
        unsafe {
            for f in [self.normal, self.heavy, self.title, self.number] {
                if !f.is_null() {
                    DeleteObject(f);
                }
            }
            if !self.icon.is_null() {
                DestroyIcon(self.icon);
            }
        }
        self.admin.log.flush();
    }
}
fn font(dpi: i32, size: i32, weight: i32, mono: bool) -> HFONT {
    unsafe {
        CreateFontW(
            -(size * dpi / 96),
            0,
            0,
            0,
            weight,
            0,
            0,
            0,
            DEFAULT_CHARSET as _,
            0,
            0,
            CLEARTYPE_QUALITY as _,
            0,
            if mono {
                w!("Consolas")
            } else {
                w!("Microsoft YaHei UI")
            },
        )
    }
}
fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

impl View {
    fn new(window: HWND, icon: HICON, admin: Console, dpi: i32) -> Self {
        let snapshot = (admin.snapshot)();
        Self {
            window,
            icon,
            tray: false,
            admin,
            snapshot,
            dpi,
            restart: unsafe { RegisterWindowMessageW(w!("TaskbarCreated")) },
            normal: font(dpi, 15, 400, false),
            heavy: font(dpi, 16, 600, false),
            title: font(dpi, 24, 700, false),
            number: font(dpi, 38, 600, true),
            all: HashMap::new(),
            panel: Vec::new(),
            page: Page::Home,
            matrix: None,
            lan_visible: false,
            public: V::Null,
            phones: Vec::new(),
            selected: String::new(),
            revision: 0,
            meter: system::Meter::default(),
            next_update: Instant::now(),
            status: "已准备好接收手机请求".into(),
            starting: true,
        }
    }
    fn px(&self, value: i32) -> i32 {
        value * self.dpi / 96
    }
    fn notify(&self, action: u32) -> bool {
        let mut data = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: self.window,
            uID: 1,
            uFlags: NIF_ICON | NIF_MESSAGE | NIF_TIP,
            hIcon: self.icon,
            uCallbackMessage: TRAY,
            ..Default::default()
        };
        let tip = wide("Starly 电脑端");
        data.szTip[..tip.len()].copy_from_slice(&tip);
        unsafe { Shell_NotifyIconW(action, &data) != 0 }
    }
    fn show(&mut self) {
        unsafe {
            ShowWindow(self.window, SW_RESTORE);
            SetForegroundWindow(self.window);
        }
        self.refresh(true);
    }
    fn hide(&mut self) {
        if !self.tray {
            if self.ask("退出 Starly", "托盘暂不可用。要退出电脑端吗？") {
                self.request_exit();
            }
            return;
        }
        // Never leave a transient credential edit or a QR on screen on restore.
        if !matches!(self.page, Page::Home | Page::Devices | Page::Log) {
            self.page(Page::Home);
        }
        self.public = V::Null;
        unsafe {
            ShowWindow(self.window, SW_HIDE);
        }
    }
    fn quit(&mut self) {
        if self.tray {
            self.notify(NIM_DELETE);
            self.tray = false;
        }
        unsafe {
            KillTimer(self.window, 1);
            DestroyWindow(self.window);
        }
    }
    fn menu(&mut self) {
        let id = unsafe {
            let menu = CreatePopupMenu();
            if menu.is_null() {
                return;
            }
            for (id, text) in [
                (SHOW, "显示 Starly"),
                (102, "公网安全配对"),
                (103, "已配对手机"),
                (104, "运行记录"),
            ] {
                AppendMenuW(menu, MF_STRING, id, wide(text).as_ptr());
            }
            SetMenuDefaultItem(menu, SHOW as u32, 0);
            AppendMenuW(menu, MF_SEPARATOR, 0, null());
            AppendMenuW(menu, MF_STRING, EXIT, w!("退出"));
            let mut point = POINT::default();
            GetCursorPos(&mut point);
            SetForegroundWindow(self.window);
            let id = TrackPopupMenu(
                menu,
                TPM_RETURNCMD | TPM_RIGHTBUTTON,
                point.x,
                point.y,
                0,
                self.window,
                null(),
            );
            PostMessageW(self.window, WM_NULL, 0, 0);
            DestroyMenu(menu);
            id as usize
        };
        if id > 0 {
            if id != EXIT {
                self.show();
            }
            self.action(id);
        }
    }
    fn paint(&self) {
        unsafe {
            let mut paint = PAINTSTRUCT::default();
            let dc = BeginPaint(self.window, &mut paint);
            if let Some(qr) = &self.matrix {
                let width = self.px(248);
                let unit = width / (qr.n as i32);
                let offset = (width - unit * (qr.n as i32)) / 2;
                let left = self.px(380) + offset;
                let top = self.px(171) + offset;
                let area = RECT {
                    left: self.px(380),
                    top: self.px(171),
                    right: self.px(380) + width,
                    bottom: self.px(171) + width,
                };
                FillRect(dc, &area, GetStockObject(WHITE_BRUSH));
                let black = GetStockObject(BLACK_BRUSH);
                // Paint whole horizontal runs instead of one GDI call per cell.
                for (i, row) in qr.rows().enumerate() {
                    let y = top + i as i32 * unit;
                    let mut start = None;
                    for (j, &dark) in row.iter().enumerate() {
                        if dark != 0 {
                            start.get_or_insert(j as i32);
                        } else if let Some(x) = start.take() {
                            FillRect(
                                dc,
                                &RECT {
                                    left: left + x * unit,
                                    top: y,
                                    right: left + j as i32 * unit,
                                    bottom: y + unit,
                                },
                                black,
                            );
                        }
                    }
                }
            }
            EndPaint(self.window, &paint);
        }
    }
    fn message(&mut self, msg: u32, w: WPARAM, l: LPARAM) -> Option<LRESULT> {
        if self.restart != 0 && msg == self.restart {
            self.tray = self.notify(NIM_ADD);
            if !self.tray {
                self.show();
            }
            return Some(0);
        }
        match msg {
            WM_CLOSE => self.hide(),
            WM_SIZE if w == SIZE_MINIMIZED as usize && self.tray => self.hide(),
            WM_TIMER if w == 1 => self.refresh(false),
            TRAY => match l as u32 {
                WM_LBUTTONUP | WM_LBUTTONDBLCLK => self.show(),
                WM_RBUTTONUP | WM_CONTEXTMENU => self.menu(),
                _ => (),
            },
            WM_COMMAND => {
                let id = w & 0xffff;
                let what = w >> 16;
                if what == BN_CLICKED as usize
                    || id == panels::LIST && what == LBN_SELCHANGE as usize
                {
                    self.action(id);
                }
            }
            WM_CTLCOLORSTATIC => {
                let dc = w as HDC;
                let child = l as HWND;
                let special = [
                    TOPLINE,
                    panels::CODE,
                    panels::PUBLIC,
                    panels::HOST,
                    panels::GW_ADDRESS,
                ]
                .into_iter()
                .any(|id| self.all.get(&id).is_some_and(|v| *v == child));
                unsafe {
                    SetTextColor(
                        dc,
                        if special {
                            0xbe591b
                        } else {
                            GetSysColor(COLOR_WINDOWTEXT)
                        },
                    );
                    SetBkColor(dc, GetSysColor(COLOR_WINDOW));
                    return Some(GetSysColorBrush(COLOR_WINDOW) as isize);
                }
            }
            WM_PAINT => self.paint(),
            _ => return None,
        }
        Some(0)
    }
}
// SAFETY: this procedure is registered only for the main message-loop thread.
// Never borrow View across a reentrant callback from a native modal dialog.
unsafe extern "system" fn procedure(window: HWND, msg: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    if msg == WM_DESTROY {
        PostQuitMessage(0);
        return 0;
    }
    let response = UI.with(|owner| owner.try_borrow_mut().ok()?.as_mut()?.message(msg, w, l));
    response.unwrap_or_else(|| DefWindowProcW(window, msg, w, l))
}
pub(super) fn run(
    console: Console,
    background: bool,
    ready: impl FnOnce() -> Result<(), String>,
) -> Result<(), String> {
    // SAFETY: all handles are created, used and destroyed on the same thread.
    // Text passed to synchronous Win32 calls is valid NUL-terminated UTF16.
    unsafe {
        SetProcessDPIAware();
        let h = GetModuleHandleW(null());
        let icon = tray_icon();
        let class = WNDCLASSW {
            lpfnWndProc: Some(procedure),
            hInstance: h,
            hIcon: icon,
            hCursor: LoadCursorW(null_mut(), IDC_ARROW),
            hbrBackground: GetSysColorBrush(COLOR_WINDOW),
            lpszClassName: CLASS,
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err("窗口注册失败".into());
        }
        let style = WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN;
        let window = CreateWindowExW(
            WS_EX_CONTROLPARENT,
            CLASS,
            TITLE,
            style,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            640,
            540,
            null_mut(),
            null_mut(),
            h,
            null(),
        );
        if window.is_null() {
            return Err("窗口创建失败".into());
        }
        let mut area = RECT::default();
        if SystemParametersInfoW(SPI_GETWORKAREA, 0, (&mut area as *mut RECT).cast(), 0) == 0 {
            area.right = GetSystemMetrics(SM_CXSCREEN);
            area.bottom = GetSystemMetrics(SM_CYSCREEN);
        }
        let (width, height) = (area.right - area.left, area.bottom - area.top);
        let dpi = (GetDpiForWindow(window) as i32)
            .min((height - 64) * 96 / Y)
            .min((width - 32) * 96 / X)
            .max(72);
        let mut rect = RECT {
            left: 0,
            top: 0,
            right: X * dpi / 96,
            bottom: Y * dpi / 96,
        };
        AdjustWindowRectEx(&mut rect, style, 0, WS_EX_CONTROLPARENT);
        let (sx, sy) = (rect.right - rect.left, rect.bottom - rect.top);
        SetWindowPos(
            window,
            null_mut(),
            area.left + (width - sx) / 2,
            area.top + (height - sy) / 2,
            sx,
            sy,
            SWP_NOZORDER | SWP_NOACTIVATE,
        );
        let mut view = View::new(window, icon, console, dpi);
        view.build();
        view.tray = !icon.is_null() && view.notify(NIM_ADD);
        let show = !background || !view.tray;
        UI.with(|owner| *owner.borrow_mut() = Some(view));
        let activation = if SetTimer(window, 1, 350, None) == 0 {
            Err("无法启动用户界面定时器".to_string())
        } else {
            ready()
        };
        if let Err(reason) = activation {
            DestroyWindow(window);
            UI.with(|owner| owner.borrow_mut().take());
            UnregisterClassW(CLASS, h);
            return Err(reason);
        }
        if show {
            ShowWindow(window, SW_SHOW);
            UpdateWindow(window);
        }
        let mut message = MSG::default();
        loop {
            let state = GetMessageW(&mut message, null_mut(), 0, 0);
            if state <= 0 {
                break;
            }
            if IsDialogMessageW(window, &message) == 0 {
                TranslateMessage(&message);
                DispatchMessageW(&message);
            }
        }
        UI.with(|owner| owner.borrow_mut().take());
        UnregisterClassW(CLASS, h);
        Ok(())
    }
}
