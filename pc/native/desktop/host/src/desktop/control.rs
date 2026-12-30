//! Commands received only from the local Win32 event loop. Phone traffic is
//! never decoded here. Reply text is generated locally, without RPC payloads.
use super::*;
pub(super) struct Admin {
    pub live: Live,
    pub home: PathBuf,
    pub engine: Engine,
    pub reader: Reader,
    pub profile: Profile,
    pub bridge: Network,
}
impl Admin {
    pub(super) async fn run(
        self,
        mut commands: mpsc::Receiver<V>,
        mut done: watch::Receiver<bool>,
    ) {
        let mut flush = tokio::time::interval(Duration::from_secs(5));
        flush.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            let command = tokio::select! {
                _=done.changed()=>break,
                _=flush.tick()=>{
                    let feed=self.live.feed.clone();
                    let _=tokio::task::spawn_blocking(move||feed.flush()).await;
                    continue;
                }
                c=commands.recv()=>match c{Some(v)=>v,None=>break}
            };
            let action = field(&command, "type").to_owned();
            if action == "request_exit" && self.live.quiesce(&self.engine) {
                self.live.feed.reply(json!({"type":"exit_ready"})).await;
                break;
            }
            let answer = match self.control(command).await {
                Ok(message) => json!({"type":"local_success","action":action,"message":message}),
                Err(message) => json!({"type":"local_error","action":action,"message":message}),
            };
            if !self.live.feed.reply(answer).await {
                break;
            }
        }
    }
    async fn control(&self, v: V) -> Result<String, String> {
        let action = field(&v, "type").to_owned();
        let enabled = || v["enabled"].as_bool().ok_or("本机选项无效");
        let confirmed = || {
            if v["confirmed"] == true {
                Ok(())
            } else {
                Err("需要本机用户确认")
            }
        };
        match action.as_str(){
            "request_exit"=>Err("仍有本机后台任务、待确认问题或提交操作。请先处理，稍后再退出。窗口可最小化到托盘，任务不会中断。".into()),
            "set_questions"=>{
                let on=enabled()?;
                self.bridge.control(v).await?;
                self.engine.set_questions(on).await;
                Ok(if on{"已开启桌面提问监听"}else{"已关闭桌面提问监听"}.into())
            }
            "set_question_hook"=>{
                confirmed()?;
                let on=enabled()?;
                let home=self.home.clone();
                let tool=helper()?;
                let label=tool.display().to_string();
                let state=tokio::task::spawn_blocking(move||{
                    starly_engine::configure_question_hook(&home,&tool,on)?;
                    Ok::<_,String>(hook_status(&home))
                }).await.map_err(|_|"提问扩展操作失败")??;
                *self.live.hooks.lock().unwrap_or_else(|p|p.into_inner())=state;
                Ok(if on{format!("已配置：{label}\n\n请在 Codex 内使用 /hooks 核对以上路径并手动确认信任，新会话才会启用。")}
                    else{"已关闭 Starly 手机优先扩展，其他扩展不变。".into()})
            }
            "set_autostart"=>{
                confirmed()?;
                let on=enabled()?;
                let guard=starly_shell::update_autostart(on)?;
                self.bridge.control(v).await?;
                guard.commit();
                Ok(if on{"已设置此版本开机启动"}else{"已取消开机启动"}.into())
            }
            "dsh_authorize"=>{
                self.live.harness.authorize(field(&v,"url")).await.map_err(|_|"接入失败，请确认使用本机 DeepSeek Harness 的有效启动链接")?;
                Ok("已连接本机 DeepSeek Harness。仅本次运行有效，不会保存访问链接。".into())
            }
            "dsh_disconnect"=>{self.live.harness.close().await;Ok("已断开 DeepSeek Harness".into())}
            "rotate_code"|"rotate_token"|"rename_phone"|"remove_phone"|"gateway_configure"|
            "gateway_disable"|"gateway_pairing_decision"|"gateway_pairing_create"=>{
                self.bridge.control(v).await?;
                if matches!(action.as_str(),"gateway_configure"|"gateway_disable"){
                    self.reader.set_capabilities(crate::capabilities(&self.profile.settings(),Mode::Production));
                }
                Ok(match action.as_str(){
                    "gateway_pairing_create"=>"已请求公网配对码",
                    "gateway_pairing_decision"=>"已提交本机核对结果",
                    "remove_phone"=>"已提交设备授权操作",
                    "gateway_configure"=>"已保存配置，正在连接公网",
                    _=>"操作已完成"
                }.into())
            }
            _=>Err("不支持的本机操作".into())
        }
    }
}
