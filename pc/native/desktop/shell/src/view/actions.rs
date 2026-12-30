use super::{panels::*, *};

impl View {
    pub(super) fn ask(&self, title: &str, msg: &str) -> bool {
        dialog(
            self.window,
            title,
            msg,
            MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2,
        ) == IDYES
    }
    fn info_box(&self, title: &str, msg: &str) {
        dialog(self.window, title, msg, MB_OK | MB_ICONINFORMATION);
    }
    fn submit(&mut self, packet: V) -> bool {
        if self.admin.command.try_send(packet).is_err() {
            self.status = "服务繁忙或已停止，本次操作未提交".into();
            self.text(STATUS, &self.status);
            return false;
        }
        self.status = "正在核对本机设置…".into();
        self.text(STATUS, &self.status);
        true
    }
    fn hook_dialog(&mut self) {
        if self.snapshot["questionRootAvailable"] == false {
            self.info_box(
                "手机优先提问",
                "无法访问本机数据目录。不会把提问端点写入漫游配置目录，普通提问监听仍可用。",
            );
            return;
        }
        let current = &self.snapshot["questionHook"];
        let state = if current["current"] == true {
            "已配置此版本，仍需在 Codex 内核对信任"
        } else if current["configured"] == true {
            "已配置其他版本，本次不会自动替换"
        } else {
            "尚未配置"
        };
        let value=dialog(self.window,"手机优先提问",&format!(
            "{state}\n\n启用时，已配对的手机在线且能接收普通提问，先等手机 2 分钟，超时回到电脑。离线、敏感题和权限审批仍由电脑处理。\n\n是：备份并更新本机提问扩展\n否：仅移除 Starly 提问扩展\n取消：不更改\n\n不会自动授予 Codex 信任。"),
            MB_YESNOCANCEL|MB_ICONQUESTION|MB_DEFBUTTON3);
        if value == IDYES || value == IDNO {
            self.submit(
                json!({"type":"set_question_hook","enabled":value==IDYES,"confirmed":true}),
            );
        }
    }
    fn save(&mut self) {
        match self.page{
            Page::Gateway=>{
                let url=self.read(URL);
                let pair=self.read(PAIR);
                let token=self.read(TOKEN);
                if url.trim().is_empty()||pair.trim().is_empty(){
                    self.info_box("公网服务器","请填写服务器地址和配对标识。");return;
                }
                let changing=pair.trim()!=field(&self.snapshot,"gatewayPairingId")||
                    !token.trim().is_empty()&&url.trim()!=field(&self.snapshot,"gatewayUrl");
                let warning=if changing{"更换身份会重置公网配对，需要重新配对手机。"}else{
                    "将向该网关发送已有认证凭据。只允许使用你控制的服务器。"};
                if !self.ask("核实公网服务器",&format!("服务器：{}\n\n{}\n确定保存并重新连接吗？",url.trim(),warning)){return;}
                if self.submit(json!({"type":"gateway_configure","url":url.trim(),"pairingId":pair.trim(),"token":token.trim(),"confirmed":true})){
                    self.public=V::Null;self.page(Page::Public);
                }
            }
            Page::Rename=>{
                if self.submit(json!({"type":"rename_phone","deviceId":self.selected,"name":self.read(VALUE).trim()})){self.page(Page::Devices);}
            }
            Page::DeepSeek=>{
                let raw=self.read(VALUE);
                let url=raw.trim();
                if url.is_empty(){return;}
                let packet=if url=="断开"{json!({"type":"dsh_disconnect"})}else{json!({"type":"dsh_authorize","url":url})};
                if self.submit(packet){self.page(Page::Home);}
            }
            _=>()
        }
    }
    fn remove(&mut self) {
        let Some(v) = self.device() else {
            return;
        };
        let public = v["public"] == true;
        if public && self.snapshot["gatewayConnected"] != true {
            self.info_box("公网网关未连接", "请等网关重连后再移除配对，本次未更改。");
            return;
        }
        let msg = if public {
            "这将撤销该手机的公网授权，并断开同一身份的局域网连接。再次使用公网需要重新配对。"
        } else {
            "仅断开当前连接。局域网使用共享密钥，手机仍可能自动重连。"
        };
        if self.ask(
            "手机授权管理",
            &format!(
                "手机：{}\n编号：{}\n\n{}\n\n确定继续吗？",
                field(v, "name"),
                self.selected,
                msg
            ),
        ) {
            self.submit(json!({"type":"remove_phone","deviceId":self.selected,"public":public}));
        }
    }
    pub(super) fn request_exit(&mut self) {
        if self.submit(json!({"type":"request_exit"})) {
            self.status = "正在检查后台任务和待处理请求…".into();
            self.enable(EXIT, false);
            self.text(STATUS, &self.status);
        }
    }
    pub(super) fn action(&mut self, id: usize) {
        match id {
            100..=104 => self.page(PAGES[id - 100]),
            SHOW => self.show(),
            HIDE => self.hide(),
            EXIT => {
                if !cfg!(test)&&!self.ask("退出 Starly","是否退出电脑端？手机将暂时断开。若仍有本机后台任务或提交请求，系统会阻止退出。"){return;}
                self.request_exit();
            }
            LIST => self.select_phone(),
            HOOK => self.hook_dialog(),
            DSH => self.page(Page::DeepSeek),
            GW_EDIT => self.page(Page::Gateway),
            RENAME if self.device().is_some() => self.page(Page::Rename),
            REMOVE => self.remove(),
            QUESTIONS => {
                let enabled = self.send(QUESTIONS, BM_GETCHECK, 0, 0) == BST_CHECKED as isize;
                if !self.submit(json!({"type":"set_questions","enabled":enabled})) {
                    self.update_labels();
                }
            }
            ENABLE_START | DISABLE_START => {
                let enabled = id == ENABLE_START;
                let msg = if enabled {
                    "设置当前 Starly 版本开机自动启动？已有 Starly 启动项将切换到本版。"
                } else {
                    "取消当前 Windows 用户的 Starly 开机启动？"
                };
                if self.ask("开机启动", msg) {
                    self.submit(json!({"type":"set_autostart","enabled":enabled,"confirmed":true}));
                }
            }
            CODE_NEXT => {
                self.submit(json!({"type":"rotate_code"}));
            }
            CODE_QR => {
                self.lan_visible = !self.lan_visible;
                self.page(Page::Lan);
            }
            CODE_COPY if self.lan_visible => {
                self.status = if system::copy(self.window, field(&self.snapshot, "pairingUri")) {
                    "已复制配对信息，请妥善保管长期密钥"
                } else {
                    "无法复制，请检查剪贴板"
                }
                .into();
                self.text(STATUS, &self.status);
            }
            CODE_RESET if self.lan_visible => {
                if self.ask(
                    "更换局域网密钥",
                    "现有局域网连接将失效，需要重新配对；公网配对不受影响。是否继续？",
                ) {
                    self.submit(json!({"type":"rotate_token","confirmed":true}));
                    self.lan_visible = false;
                    self.page(Page::Lan);
                }
            }
            PUBLIC_CREATE => {
                self.submit(json!({"type":"gateway_pairing_create"}));
            }
            DISABLE if self.page == Page::Gateway => {
                if self.ask(
                    "停用公网连接",
                    "此操作会断开公网并重建公网身份，已配对手机将需要重新配对。是否继续？",
                ) {
                    self.submit(json!({"type":"gateway_disable","confirmed":true}));
                    self.public = V::Null;
                    self.page(Page::Public);
                }
            }
            DISABLE if self.page == Page::DeepSeek => {
                self.submit(json!({"type":"dsh_disconnect"}));
                self.page(Page::Home);
            }
            SAVE => self.save(),
            CANCEL | 2 => self.page(match self.page {
                Page::Gateway => Page::Public,
                Page::Rename => Page::Devices,
                _ => Page::Home,
            }),
            LOG_FOLDER => {
                if !system::open_folder(self.window, &self.admin.root) {
                    self.info_box("运行记录", "无法打开日志目录。");
                }
            }
            _ => (),
        }
    }
    fn notice(&mut self, event: V) {
        match field(&event, "type") {
            "exit_ready" => self.quit(),
            "gateway_pairing_created" => {
                if unsafe { IsWindowVisible(self.window) } != 0 {
                    self.public = event;
                    self.status = "公网配对码已生成，请勿向其他人透露".into();
                    if self.page == Page::Public {
                        self.page(Page::Public);
                    }
                }
            }
            "gateway_pairing_request" => {
                let expiry = event["expiresAt"].as_u64().unwrap_or(0);
                if expiry <= now() {
                    return;
                }
                let approved=self.ask("核对 Starly 公网设备指纹",&format!(
                    "手机编号：{}\n\n电脑指纹：{}\n手机指纹：{}\n\n请同时核对两端的两组指纹。两组完全一致且这台设备属于你，才选择「是」。不同或不确定请选择「否」。",
                    field(&event,"deviceId"),field(&event,"bridgeFingerprint"),field(&event,"deviceFingerprint")));
                self.submit(json!({"type":"gateway_pairing_decision","requestId":event["requestId"],
                   "deviceId":event["deviceId"],"publicKey":event["publicKey"],"approved":approved&&now()<expiry}));
            }
            "gateway_pairing_approved" => {
                self.public = V::Null;
                self.status = "已确认设备身份，公网配对完成".into();
            }
            "gateway_disconnected" => self.public = V::Null,
            "local_error" => {
                if event["action"] == "request_exit" {
                    self.enable(EXIT, true);
                }
                self.status = "操作未成功，请检查提示".into();
                self.info_box("Starly 电脑端", field(&event, "message"));
            }
            "local_success" => {
                self.status = field(&event, "message").to_string();
                if event["action"] == "set_question_hook" || event["action"] == "dsh_authorize" {
                    self.info_box("Starly 电脑端", &self.status);
                }
                if event["action"] == "set_autostart" && self.page == Page::Home {
                    self.page(Page::Home);
                }
            }
            _ => (),
        }
    }
    pub(super) fn refresh(&mut self, force: bool) {
        let mut dirty = force;
        for _ in 0..8 {
            match self.admin.answers.try_recv() {
                Ok(v) => {
                    self.notice(v);
                    dirty = true;
                }
                Err(mpsc::error::TryRecvError::Disconnected) => {
                    self.quit();
                    return;
                }
                Err(_) => break,
            }
        }
        if unsafe { IsWindowVisible(self.window) } == 0 {
            return;
        }
        if !dirty && self.next_update > Instant::now() {
            return;
        }
        self.next_update = Instant::now() + Duration::from_secs(2);
        let snapshot = (self.admin.snapshot)();
        if self.page == Page::Lan
            && self.lan_visible
            && self.snapshot["pairingUri"] != snapshot["pairingUri"]
        {
            self.matrix = qr::Matrix::encode(field(&snapshot, "pairingUri"));
            unsafe {
                InvalidateRect(self.window, null(), 1);
            }
        }
        self.snapshot = snapshot;
        let perf = self.meter.sample();
        self.text(PERF, &perf);
        self.update_labels();
    }
}
