use super::*;
pub(super) const HOME_STATUS: usize = 200;
pub(super) const QUESTIONS: usize = 201;
pub(super) const QUESTION_STATE: usize = 202;
pub(super) const HOOK: usize = 203;
pub(super) const DSH: usize = 204;
pub(super) const ENABLE_START: usize = 205;
pub(super) const DISABLE_START: usize = 206;
pub(super) const START_STATE: usize = 207;
pub(super) const OVERVIEW: usize = 208;
pub(super) const CODE: usize = 221;
pub(super) const HOST: usize = 222;
pub(super) const CODE_NEXT: usize = 223;
pub(super) const CODE_QR: usize = 224;
pub(super) const CODE_COPY: usize = 225;
pub(super) const CODE_RESET: usize = 226;
pub(super) const LAN_HELP: usize = 227;
pub(super) const PUBLIC: usize = 240;
pub(super) const GW_ADDRESS: usize = 241;
pub(super) const PUBLIC_EXPIRY: usize = 242;
pub(super) const PUBLIC_CREATE: usize = 243;
pub(super) const GW_EDIT: usize = 244;
pub(super) const LIST: usize = 260;
pub(super) const COUNT: usize = 261;
pub(super) const RENAME: usize = 262;
pub(super) const REMOVE: usize = 263;
pub(super) const DEVICE_INFO: usize = 264;
pub(super) const LOG: usize = 280;
pub(super) const LOG_FOLDER: usize = 281;
pub(super) const URL: usize = 301;
pub(super) const PAIR: usize = 302;
pub(super) const TOKEN: usize = 303;
pub(super) const SAVE: usize = 304;
pub(super) const CANCEL: usize = 305;
pub(super) const DISABLE: usize = 306;
pub(super) const VALUE: usize = 307;

impl View {
    pub(super) fn get(&self, id: usize) -> HWND {
        self.all.get(&id).copied().unwrap_or(null_mut())
    }
    pub(super) fn text(&self, id: usize, value: &str) {
        let field = self.get(id);
        if !field.is_null() && self.read(id) != value {
            unsafe {
                SetWindowTextW(field, wide(value).as_ptr());
            }
        }
    }
    pub(super) fn read(&self, id: usize) -> String {
        let field = self.get(id);
        if field.is_null() {
            return String::new();
        }
        unsafe {
            let n = GetWindowTextLengthW(field).clamp(0, 65536);
            let mut text = vec![0; n as usize + 1];
            let received = GetWindowTextW(field, text.as_mut_ptr(), n + 1).max(0) as usize;
            String::from_utf16_lossy(&text[..received.min(n as usize)])
        }
    }
    pub(super) fn enable(&self, id: usize, on: bool) {
        let field = self.get(id);
        if !field.is_null() {
            unsafe {
                EnableWindow(field, on as i32);
            }
        }
    }
    pub(super) fn send(&self, id: usize, msg: u32, w: usize, l: isize) -> isize {
        let field = self.get(id);
        if field.is_null() {
            return -1;
        }
        unsafe { SendMessageW(field, msg, w, l) }
    }
    fn control(
        &mut self,
        id: usize,
        class: *const u16,
        style: u32,
        text: &str,
        pos: [i32; 4],
        font: HFONT,
    ) {
        let [x, y, w, h] = pos.map(|v| self.px(v));
        let field = unsafe {
            CreateWindowExW(
                0,
                class,
                wide(text).as_ptr(),
                WS_CHILD | WS_VISIBLE | style,
                x,
                y,
                w,
                h,
                self.window,
                id as HMENU,
                GetModuleHandleW(null()),
                null(),
            )
        };
        if !field.is_null() {
            unsafe {
                SendMessageW(field, WM_SETFONT, font as usize, 1);
            }
            self.all.insert(id, field);
            if !self.starting {
                self.panel.push(id);
            }
        }
    }
    fn label(&mut self, id: usize, text: &str, pos: [i32; 4], font: HFONT) {
        self.control(id, w!("STATIC"), 128, text, pos, font);
    }
    fn button(&mut self, id: usize, text: &str, pos: [i32; 4]) {
        self.control(id, w!("BUTTON"), WS_TABSTOP, text, pos, self.normal)
    }
    fn edit(&mut self, id: usize, value: &str, y: i32, secret: bool, limit: usize) {
        let flags = WS_TABSTOP
            | WS_BORDER
            | ES_AUTOHSCROLL as u32
            | if secret { ES_PASSWORD as u32 } else { 0 };
        self.control(id, w!("EDIT"), flags, value, [22, y, 610, 32], self.normal);
        self.send(id, EM_SETLIMITTEXT, limit, 0);
    }
    pub(super) fn build(&mut self) {
        self.label(906, "Starly 电脑端", [22, 14, 245, 39], self.title);
        self.label(TOPLINE, "", [272, 23, 360, 24], self.heavy);
        for (i, tab) in TABS.iter().enumerate() {
            self.button(100 + i, tab, [22 + i as i32 * 123, 64, 118, 35]);
        }
        self.label(STATUS, "", [22, 467, 608, 25], self.normal);
        self.label(PERF, "", [22, 505, 350, 23], self.normal);
        self.button(HIDE, "最小化到托盘", [392, 497, 133, 34]);
        self.button(EXIT, "退出", [537, 497, 95, 34]);
        self.starting = false;
        self.page(Page::Home);
    }
    pub(super) fn page(&mut self, page: Page) {
        let visible = unsafe { IsWindowVisible(self.window) != 0 };
        if visible {
            unsafe {
                SendMessageW(self.window, WM_SETREDRAW, 0, 0);
            }
        }
        for id in self.panel.drain(..) {
            if let Some(h) = self.all.remove(&id) {
                unsafe {
                    if id == TOKEN || id == VALUE {
                        SetWindowTextW(h, w!(""));
                    }
                    DestroyWindow(h);
                }
            }
        }
        self.page = page;
        self.matrix = None;
        self.phones.clear();
        self.revision = 0;
        if page != Page::Lan {
            self.lan_visible = false;
        }
        self.snapshot = (self.admin.snapshot)();
        for (i, tab) in PAGES.into_iter().enumerate() {
            self.enable(100 + i, page != tab);
        }
        match page {
            Page::Home => {
                self.label(HOME_STATUS, "", [22, 122, 610, 30], self.heavy);
                self.label(OVERVIEW, "", [22, 156, 610, 54], self.normal);
                self.control(
                    QUESTIONS,
                    w!("BUTTON"),
                    WS_TABSTOP | BS_AUTOCHECKBOX as u32,
                    "Codex 桌面提问监听",
                    [22, 216, 282, 33],
                    self.normal,
                );
                self.button(HOOK, "手机优先…", [326, 214, 138, 36]);
                self.button(DSH, "DeepSeek 接入…", [475, 214, 157, 36]);
                self.label(QUESTION_STATE, "", [22, 264, 610, 56], self.normal);
                self.label(290, "系统启动", [22, 334, 118, 29], self.heavy);
                self.label(START_STATE, "", [145, 336, 480, 32], self.normal);
                self.button(ENABLE_START, "设置开机启动", [22, 379, 163, 38]);
                self.button(DISABLE_START, "取消开机启动", [196, 379, 163, 38]);
                self.text(
                    START_STATE,
                    if !cfg!(test) && system::is_current() {
                        "此版本已设置开机启动"
                    } else {
                        "未指定此版本，其他已有设置保持原样"
                    },
                );
            }
            Page::Lan => {
                self.label(290, "局域网自动配对", [22, 121, 410, 30], self.heavy);
                self.label(
                    291,
                    "手机会自动发现本机，请输入下方 6 位码。",
                    [22, 162, 349, 47],
                    self.normal,
                );
                self.label(CODE, "", [22, 215, 339, 55], self.number);
                self.label(HOST, "", [22, 273, 342, 68], self.normal);
                self.button(CODE_NEXT, "换一个配对码", [22, 350, 156, 36]);
                self.button(
                    CODE_QR,
                    if self.lan_visible {
                        "收起二维码"
                    } else {
                        "二维码与密钥"
                    },
                    [188, 350, 167, 36],
                );
                if self.lan_visible {
                    self.button(CODE_COPY, "复制配对信息", [22, 402, 156, 36]);
                    self.button(CODE_RESET, "更换长期密钥", [188, 402, 167, 36]);
                    self.matrix = qr::Matrix::encode(field(&self.snapshot, "pairingUri"));
                } else {
                    self.label(LAN_HELP,"已配对的手机会自动重连。\r\n\r\n需要扫码时再展开二维码。二维码包含长期密钥，不要发给其他人。",[409,212,208,190],self.normal);
                }
            }
            Page::Public => {
                self.label(290, "公网安全配对", [22, 121, 300, 30], self.heavy);
                self.label(GW_ADDRESS, "", [22, 157, 344, 56], self.normal);
                self.label(PUBLIC, "", [22, 216, 347, 52], self.number);
                self.label(PUBLIC_EXPIRY, "", [22, 274, 344, 61], self.normal);
                self.button(PUBLIC_CREATE, "生成公网配对码", [22, 351, 166, 36]);
                self.button(GW_EDIT, "配置服务器", [199, 351, 145, 36]);
                self.label(
                    291,
                    "核对电脑和手机两组指纹一致后再确认。",
                    [22, 411, 348, 48],
                    self.normal,
                );
                self.matrix = qr::Matrix::encode(field(&self.public, "pairingUri"));
            }
            Page::Devices => {
                self.label(COUNT, "", [22, 121, 610, 30], self.heavy);
                self.control(
                    LIST,
                    w!("LISTBOX"),
                    WS_BORDER
                        | WS_VSCROLL
                        | WS_TABSTOP
                        | LBS_NOTIFY as u32
                        | LBS_NOINTEGRALHEIGHT as u32,
                    "",
                    [22, 156, 610, 198],
                    self.normal,
                );
                self.label(DEVICE_INFO, "", [22, 363, 610, 42], self.normal);
                self.button(RENAME, "重命名", [22, 411, 147, 35]);
                self.button(REMOVE, "移除配对", [180, 411, 147, 35]);
            }
            Page::Log => {
                self.label(
                    290,
                    "运行记录  ·  仅本机保存",
                    [22, 122, 370, 28],
                    self.heavy,
                );
                self.button(LOG_FOLDER, "打开日志位置", [481, 113, 151, 35]);
                self.control(
                    LOG,
                    w!("EDIT"),
                    WS_BORDER
                        | WS_VSCROLL
                        | WS_TABSTOP
                        | (ES_READONLY | ES_MULTILINE | ES_AUTOVSCROLL) as u32,
                    "",
                    [22, 158, 610, 286],
                    self.normal,
                );
                self.send(LOG, EM_SETLIMITTEXT, 65536, 0);
            }
            Page::Gateway => {
                self.label(290, "配置公网服务器", [22, 115, 502, 29], self.heavy);
                self.label(
                    291,
                    "服务器地址（必须使用 WSS）",
                    [22, 153, 610, 23],
                    self.normal,
                );
                self.edit(
                    URL,
                    &field(&self.snapshot, "gatewayUrl").to_owned(),
                    178,
                    false,
                    512,
                );
                self.label(292, "配对标识 Pairing ID", [22, 223, 610, 23], self.normal);
                self.edit(
                    PAIR,
                    &field(&self.snapshot, "gatewayPairingId").to_owned(),
                    249,
                    false,
                    128,
                );
                self.label(
                    293,
                    "首次接入 Token（使用当前凭据时留空）",
                    [22, 293, 610, 24],
                    self.normal,
                );
                self.edit(TOKEN, "", 319, true, 512);
                self.label(
                    294,
                    "新服务器请使用独立凭据。迁移既有服务器前，先确认新机由你控制。",
                    [22, 362, 610, 42],
                    self.normal,
                );
                self.button(DISABLE, "停用公网连接", [22, 411, 164, 36]);
                self.button(CANCEL, "取消", [375, 411, 123, 36]);
                self.button(SAVE, "确认设置", [508, 411, 124, 36]);
                unsafe {
                    SetFocus(self.get(URL));
                }
            }
            Page::DeepSeek | Page::Rename => {
                let rename = page == Page::Rename;
                self.label(
                    290,
                    if rename {
                        "重命名已配对手机"
                    } else {
                        "接入 DeepSeek Harness"
                    },
                    [22, 123, 610, 28],
                    self.heavy,
                );
                self.label(291,if rename{"请输入手机备注，局域网和公网使用同一个名字。\r\n留空即可恢复手机自动上报的名称。"}else{
                    "粘贴当前 dsh web 启动终端打印的完整本机链接。\r\n授权后，已配对设备可查看和继续现有 DeepSeek 会话。\r\n\r\n链接仅用于本次本机鉴权，不会保存、写入日志或发给手机。"
                },[22,171,610,116],self.normal);
                let current = self
                    .device()
                    .map(|v| field(v, "alias").to_owned())
                    .unwrap_or_default();
                self.edit(
                    VALUE,
                    if rename { &current } else { "" },
                    295,
                    !rename,
                    if rename { 96 } else { 8192 },
                );
                if !rename {
                    self.button(DISABLE, "断开本次接入", [22, 383, 161, 36]);
                }
                self.button(CANCEL, "取消", [375, 383, 123, 36]);
                self.button(
                    SAVE,
                    if rename {
                        "保存名称"
                    } else {
                        "确认接入"
                    },
                    [508, 383, 124, 36],
                );
                unsafe {
                    SetFocus(self.get(VALUE));
                }
            }
        }
        self.update_labels();
        unsafe {
            if visible {
                SendMessageW(self.window, WM_SETREDRAW, 1, 0);
            }
            RedrawWindow(
                self.window,
                null(),
                null_mut(),
                RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN,
            );
        }
    }
    pub(super) fn device(&self) -> Option<&V> {
        self.snapshot["devices"]
            .as_array()?
            .iter()
            .find(|x| field(x, "deviceId") == self.selected)
    }
    pub(super) fn select_phone(&mut self) {
        let index = self.send(LIST, LB_GETCURSEL, 0, 0) as usize;
        self.selected = self
            .phones
            .get(index)
            .map(|v| field(v, "deviceId").to_owned())
            .unwrap_or_default();
        self.info();
    }
    fn info(&self) {
        let device = self.device();
        self.enable(
            RENAME,
            device.is_some() && self.selected.starts_with("phone-"),
        );
        self.enable(REMOVE, device.is_some());
        self.text(
            REMOVE,
            if device.is_some_and(|d| d["public"] == true) {
                "移除配对"
            } else {
                "断开局域网"
            },
        );
        self.text(
            DEVICE_INFO,
            &device
                .map(|v| {
                    format!(
                        "设备编号：{}　上报名称：{}",
                        self.selected,
                        field(v, "reportedName")
                    )
                })
                .unwrap_or_else(|| "选择手机可修改名称或管理授权。".to_string()),
        );
    }
    fn devices(&mut self) {
        let current = self.snapshot["devices"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let online = current.iter().filter(|v| v["online"] == true).count();
        self.text(
            COUNT,
            &format!("已配对手机  {} 部   ·   在线 {} 部", current.len(), online),
        );
        if current != self.phones {
            self.send(LIST, LB_RESETCONTENT, 0, 0);
            self.phones = current;
            for (i, phone) in self.phones.iter().enumerate() {
                let who = field(phone, "name");
                let lan = phone["lan"] == true;
                let route = match (lan, phone["public"] == true) {
                    (true, true) => "局域网直连 · 公网已配对",
                    (true, false) => "局域网直连",
                    _ => "公网已配对",
                };
                let pin = if phone["public"] != true {
                    ""
                } else if phone["verified"] == true {
                    " · 身份已核验"
                } else {
                    " · 身份待核验"
                };
                let status = if phone["online"] == true {
                    "在线"
                } else {
                    "离线"
                };
                let text = wide(&format!(
                    "{status}    {}    {route}{pin}",
                    who.chars().take(25).collect::<String>()
                ));
                self.send(LIST, LB_ADDSTRING, 0, text.as_ptr() as isize);
                if field(phone, "deviceId") == self.selected {
                    self.send(LIST, LB_SETCURSEL, i, 0);
                }
            }
        }
        self.info();
    }
    pub(super) fn update_labels(&mut self) {
        let gw = self.snapshot["gatewayConnected"] == true;
        let count = self.snapshot["devices"]
            .as_array()
            .map(|a| a.iter().filter(|p| p["online"] == true).count())
            .unwrap_or(0);
        let state = if gw {
            "公网在线"
        } else if field(&self.snapshot, "gatewayUrl").is_empty() {
            "未启用公网"
        } else {
            "公网重连中"
        };
        self.text(
            TOPLINE,
            &format!("局域网就绪  ·  {state}  ·  {count} 部在线"),
        );
        self.text(STATUS, &self.status);
        match self.page {
            Page::Home => {
                self.text(
                    HOME_STATUS,
                    if self.snapshot["dshReady"] == true {
                        "DeepSeek Harness 已接入 · 仅本次运行有效"
                    } else {
                        "手机说话，文字出现在电脑当前输入框"
                    },
                );
                self.text(
                    OVERVIEW,
                    &format!(
                        "{} · {}:{}   自动发现：{}\r\n公网：{}",
                        field(&self.snapshot, "computer"),
                        field(&self.snapshot, "host"),
                        self.snapshot["port"],
                        self.snapshot["pairingPort"],
                        if field(&self.snapshot, "gatewayUrl").is_empty() {
                            "未配置"
                        } else {
                            field(&self.snapshot, "gatewayUrl")
                        }
                    ),
                );
                self.send(
                    QUESTIONS,
                    BM_SETCHECK,
                    if self.snapshot["nativeQuestionsEnabled"] == true {
                        BST_CHECKED
                    } else {
                        BST_UNCHECKED
                    } as usize,
                    0,
                );
                self.text(QUESTION_STATE, field(&self.snapshot, "questionStatus"));
            }
            Page::Lan => {
                let code = field(&self.snapshot, "pairingCode");
                if code.len() == 6 && code.is_ascii() {
                    self.text(CODE, &format!("{} {}", &code[..3], &code[3..]));
                }
                self.text(
                    HOST,
                    &format!(
                        "{} · {}:{}\r\n自动发现端口：{}",
                        field(&self.snapshot, "computer"),
                        field(&self.snapshot, "host"),
                        self.snapshot["port"],
                        self.snapshot["pairingPort"]
                    ),
                );
            }
            Page::Public => {
                self.text(
                    GW_ADDRESS,
                    if field(&self.snapshot, "gatewayUrl").is_empty() {
                        "未配置，请先设置公网服务器"
                    } else {
                        field(&self.snapshot, "gatewayUrl")
                    },
                );
                self.enable(PUBLIC_CREATE, gw);
                let ttl = self.public["expiresAt"]
                    .as_u64()
                    .unwrap_or_default()
                    .saturating_sub(now());
                if ttl == 0 || !gw {
                    self.text(PUBLIC, "— — — —");
                    self.text(PUBLIC_EXPIRY, "一次性配对码有效期 2 分钟。");
                    if self.matrix.take().is_some() {
                        unsafe {
                            InvalidateRect(self.window, null(), 1);
                        }
                    }
                    self.public = V::Null;
                } else {
                    self.text(PUBLIC, field(&self.public, "code"));
                    self.text(
                        PUBLIC_EXPIRY,
                        &format!("剩余 {} 秒，请在手机扫码或输入短码。", ttl),
                    );
                }
            }
            Page::Devices => self.devices(),
            Page::Log => {
                if let Some(text) = self.admin.log.read(&mut self.revision) {
                    self.text(LOG, &text);
                    self.send(LOG, EM_SETSEL, usize::MAX, -1);
                    self.send(LOG, EM_SCROLLCARET, 0, 0);
                }
            }
            _ => (),
        }
    }
}
