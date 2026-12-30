//! Background app-server operations. New conversations are limited to real
//! workspace directories from trusted metadata; never use cwd as a command.
use super::*;
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use wire::{Fault, Link};
fn mode(v: &V) -> &str {
    v.get("permissionMode")
        .and_then(V::as_str)
        .unwrap_or("default")
}
fn settings(v: &V) -> R<V> {
    let mut out = json!({});
    for key in ["model", "effort", "serviceTier", "permissionMode"] {
        if v.get(key).is_some_and(|s| {
            s.as_str()
                .is_none_or(|s| s.chars().count() > 96 || s.chars().any(char::is_control))
        }) {
            return Err(INVALID);
        }
        let s = field(v, key);
        if !s.is_empty() && key != "permissionMode" {
            out[key] = s.into()
        }
    }
    if !matches!(
        field(v, "effort"),
        "" | "none" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max" | "ultra"
    ) || !matches!(
        field(v, "serviceTier"),
        "" | "default" | "standard" | "priority" | "fast" | "ultrafast"
    ) {
        return Err(INVALID);
    }
    if field(v, "model")
        .chars()
        .any(|c| !c.is_alphanumeric() && !"._-:/+".contains(c))
    {
        return Err(INVALID);
    }
    match mode(v) {
        "" | "default" => (),
        "readOnly" => {
            out["approvalPolicy"] = "on-request".into();
            out["sandboxPolicy"] = json!({"type":"readOnly","networkAccess":false})
        }
        "autoApprove" => {
            out["approvalPolicy"] = "never".into();
            out["sandboxPolicy"] = json!({"type":"workspaceWrite","networkAccess":false,
            "writableRoots":[],"excludeTmpdirEnvVar":false,"excludeSlashTmp":false})
        }
        "fullAccess" => {
            out["approvalPolicy"] = "never".into();
            out["sandboxPolicy"] = json!({"type":"dangerFullAccess"})
        }
        _ => return Err(INVALID),
    }
    Ok(out)
}
fn input(v: &V, creating: bool) -> R<V> {
    let text = field(v, "text").trim();
    if text.chars().count() > 8000 || text.contains('\0') || creating && text.is_empty() {
        return Err(INVALID);
    }
    let mut parts = Vec::new();
    if !text.is_empty() {
        parts.push(json!({"type":"text","text":text}))
    }
    let urls = match v.get("images") {
        None => &[][..],
        Some(V::Array(a)) if a.len() <= 10 => &a[..],
        _ => return Err(INVALID),
    };
    let mut total = 0;
    for url in urls {
        let (mime, data) = url
            .as_str()
            .and_then(|s| s.split_once(','))
            .ok_or(INVALID)?;
        if !matches!(
            mime,
            "data:image/jpeg;base64"
                | "data:image/png;base64"
                | "data:image/gif;base64"
                | "data:image/webp;base64"
        ) || data.len() > 8 * 1024 * 1024
        {
            return Err(INVALID);
        }
        let bytes = B64.decode(data).map_err(|_| INVALID)?;
        total += bytes.len();
        if bytes.is_empty() || bytes.len() > 6 * 1024 * 1024 || total > 12 * 1024 * 1024 {
            return Err(INVALID);
        }
        parts.push(json!({"type":"image","url":url}))
    }
    if parts.is_empty() {
        return Err(INVALID);
    }
    Ok(parts.into())
}
fn root_path(path: &Path) -> R<PathBuf> {
    if !matches!(path.components().next(),Some(std::path::Component::Prefix(p)) if matches!(p.kind(),std::path::Prefix::Disk(_)|std::path::Prefix::VerbatimDisk(_)))
        || !path.is_absolute()
        || path.to_string_lossy().len() > 4096
    {
        return Err("工作区不是本机有效目录");
    }
    let resolved = path.canonicalize().map_err(|_| "工作区不存在")?;
    if !resolved.is_dir() {
        return Err("工作区不是目录");
    }
    Ok(resolved)
}
fn workspace(cwd: &str, roots: Vec<PathBuf>, home: &Path) -> R<String> {
    // The env is a host preference only. Unit tests use injected local roots.
    #[cfg(not(test))]
    let mut roots = roots;
    #[cfg(not(test))]
    if let Some(configured) = std::env::var_os("STARLY_WORKSPACE_ROOTS") {
        roots.extend(std::env::split_paths(&configured).take(128).map(|p| {
            p.strip_prefix("~")
                .ok()
                .and_then(|rest| home.parent().map(|h| h.join(rest)))
                .unwrap_or(p)
        }));
    }
    let t = if let Some(rest) = cwd.strip_prefix("~/").or_else(|| cwd.strip_prefix("~\\")) {
        home.parent().ok_or(INVALID)?.join(rest)
    } else {
        PathBuf::from(cwd)
    };
    let dir = root_path(&t)?;
    if !roots
        .iter()
        .any(|r| root_path(r).is_ok_and(|r| dir.starts_with(&r)))
    {
        return Err("工作区未授权；请先在 Codex 中打开，或加入 STARLY_WORKSPACE_ROOTS");
    }
    let s = dir.to_str().ok_or(INVALID)?;
    Ok(s.strip_prefix(r"\\?\").unwrap_or(s).to_owned())
}
fn start_params(v: &V, t: &str, key: &str, settings: &V, parts: V) -> V {
    let mut body = settings.clone();
    body["input"] = parts;
    body["threadId"] = t.into();
    body["clientUserMessageId"] = key.into();
    if field(v, "model").is_empty() {
        body.as_object_mut().unwrap().remove("model");
    }
    body
}
fn busy(thread: &V) -> bool {
    matches!(field(&thread["status"], "type"), "active" | "running")
        || thread["turns"]
            .as_array()
            .and_then(|a| a.last())
            .is_some_and(|v| {
                matches!(
                    field(v, "status"),
                    "inProgress" | "in_progress" | "running" | "active"
                )
            })
}
fn returned_status(state: &str) -> &'static str {
    match state {
        "completed" => "completed",
        "interrupted" | "canceled" => "canceled",
        "failed" => "failed",
        _ => "running",
    }
}
impl Backend {
    fn own(&self, link: &Link, t: &str) -> R<()> {
        let mut s = self.0.state.lock().unwrap();
        if s.epoch != link.epoch || !link.writable() {
            return Err(OFFLINE);
        }
        s.owned.insert(t.into());
        drop(s);
        // If staging fails, don't leave an idle private writer occupying the
        // user's desktop task. release_idle independently verifies status,
        // any goal, and the original session epoch under the writer guard.
        self.release_later(t.into(), link.epoch.clone());
        Ok(())
    }
    fn accepted(&self, link: &Link, t: &str, reply: &V) -> R<V> {
        let turn = field(&reply["turn"], "id");
        if !id(turn) {
            return Err(UNCERTAIN);
        }
        let mut s = self.0.state.lock().unwrap();
        if s.epoch != link.epoch {
            return Err(UNCERTAIN);
        }
        let status = returned_status(
            s.ended(t, turn)
                .unwrap_or_else(|| field(&reply["turn"], "status")),
        );
        if status == "running" {
            if s.running.get(t).is_some_and(|id| id != turn) {
                return Err(UNCERTAIN);
            }
            s.running.insert(t.into(), turn.into());
        }
        Ok(json!({"state":status,"turnId":turn}))
    }
    pub(super) async fn create(&self, peer: &str, v: &V) -> R<V> {
        if !matches!(field(v, "deliveryMode"), "" | "background") {
            return Err("请先在电脑端新建，或切换为默认模式");
        }
        let options = settings(v)?;
        let parts = input(v, true)?;
        let roots = if let Some(get) = self.0.roots.get() {
            get().await
        } else {
            vec![]
        };
        let requested = field(v, "cwd").trim().to_owned();
        let home = self.0.home.clone();
        let cwd = tokio::task::spawn_blocking(move || workspace(&requested, roots, &home))
            .await
            .map_err(|_| INVALID)??;
        let sandbox = match mode(v) {
            "readOnly" => "read-only",
            "fullAccess" => "danger-full-access",
            _ => "workspace-write",
        };
        let mut init = json!({"cwd":cwd,"approvalPolicy":options["approvalPolicy"].as_str().unwrap_or("on-request"),"sandbox":sandbox});
        if options["model"].is_string() {
            init["model"] = options["model"].clone()
        }
        let _lock = self.0.writer.lock().await;
        let link = self.connection().await?;
        if !self.online(peer) {
            return Err(STALE);
        }
        let result = link.call("thread/start", init).await?;
        let thread = &result["thread"];
        let t = field(thread, "id");
        if !uuid(t) || busy(thread) {
            return Err(UNCERTAIN);
        }
        self.own(&link, t)?;
        if !self.online(peer) {
            return Err("已创建任务，但设备已断开，尚未发送指令");
        }
        let reply = link
            .call(
                "turn/start",
                start_params(v, t, field(v, "id"), &options, parts),
            )
            .await?;
        let item = self.accepted(&link, t, &reply)?;
        let title = if !field(thread, "name").is_empty() {
            field(thread, "name").into()
        } else {
            field(v, "text")
                .lines()
                .next()
                .unwrap_or("")
                .chars()
                .take(80)
                .collect::<String>()
        };
        let row = json!({"id":t,"threadId":t,"title":title,"name":field(thread,"name"),"preview":field(thread,"preview"),
            "cwd":cwd,"status":if item["state"]=="running"{"active"}else{"idle"},"archived":false,
            "updatedAt":thread["updatedAt"],"createdAt":thread["createdAt"]});
        self.emit(BackendEvent::Native(
            "thread/started".into(),
            json!({"thread":thread,"threadId":t}),
        ))
        .await;
        Ok(
            json!({"type":"codex_created","operation":"codex_create","id":v["id"],"threadId":t,"thread":row}),
        )
    }
    async fn background(&self, item: &V, options: V, parts: V) -> V {
        let t = field(item, "threadId");
        let Ok(_guard) = tokio::time::timeout(Duration::from_secs(5), self.0.writer.lock()).await
        else {
            return delivery("deferred", "等待后台写入通道，尚未提交");
        };
        let link = match self.connection().await {
            Ok(link) => link,
            Err(_) => return delivery("waiting_user", OFFLINE),
        };
        if self.0.state.lock().unwrap().busy(t) {
            return delivery("deferred", "等待当前轮结束，尚未提交");
        }
        let resumed = match link
            .call("thread/resume", json!({"threadId":t,"excludeTurns":true}))
            .await
        {
            Ok(v) => v,
            Err(Fault::Active) => return delivery("deferred", "等待当前轮结束，尚未提交"),
            Err(Fault::Writer) => {
                return delivery("waiting_user", "桌面正在占用此任务；未发送，不会自动切换")
            }
            Err(e) => return delivery("waiting_user", e.into()),
        };
        let thread = &resumed["thread"];
        if thread["id"] != t
            || thread["canAcceptDirectInput"] == false
            || !field(thread, "attachedToThreadId").is_empty()
            || self.own(&link, t).is_err()
        {
            return delivery("waiting_user", "无法核实此任务的输入通道，尚未发送");
        }
        if busy(thread) {
            return delivery("deferred", "等待当前轮结束，尚未提交");
        }
        if !options.as_object().unwrap().is_empty() {
            let mut update = options.clone();
            update["threadId"] = t.into();
            if let Err(e) = link.call("thread/settings/update", update).await {
                return delivery("waiting_user", e.into());
            }
        }
        if self.closed() {
            return delivery("waiting_user", OFFLINE);
        }
        if self.0.state.lock().unwrap().busy(t) {
            return delivery("deferred", "等待当前轮结束，尚未提交");
        }
        let params = start_params(item, t, field(item, "queueId"), &options, parts);
        match link.call("turn/start", params).await {
            Ok(v) => self
                .accepted(&link, t, &v)
                .unwrap_or_else(|e| delivery("unconfirmed", e)),
            Err(Fault::Active) => delivery("deferred", "等待当前轮结束，尚未提交"),
            Err(Fault::Uncertain) => delivery("unconfirmed", UNCERTAIN),
            Err(e) => delivery("waiting_user", e.into()),
        }
    }
    pub async fn deliver(&self, item: V) -> V {
        let Some(_permit) = self.0.fence.acquire() else {
            return delivery("waiting_user", OFFLINE);
        };
        if item
            .get("dispatchBefore")
            .is_some_and(|v| v.as_u64().is_none_or(|v| v <= ms()))
        {
            return delivery("deferred", "等待提交通道，尚未提交");
        }
        // Finish earlier than the queue's 90-second response latch even if
        // the server or desktop never acknowledges. Unknown is not retryable.
        let budget = if matches!(field(&item, "deliveryMode"), "desktop" | "cdp") {
            86
        } else {
            70
        };
        tokio::time::timeout(Duration::from_secs(budget), self.deliver_inner(item))
            .await
            .unwrap_or_else(|_| delivery("unconfirmed", UNCERTAIN))
    }
    async fn deliver_inner(&self, item: V) -> V {
        if self.closed()
            || !uuid(field(&item, "threadId"))
            || !id(field(&item, "queueId"))
            || !matches!(field(&item, "submitMode"), "enter" | "ctrl_enter")
        {
            return delivery("failed", INVALID);
        }
        let Ok(options) = settings(&item) else {
            return delivery("failed", INVALID);
        };
        let Ok(parts) = input(&item, false) else {
            return delivery("failed", INVALID);
        };
        match field(&item, "deliveryMode") {
            "background" => self.background(&item, options, parts).await,
            "desktop" | "cdp" => self.desktop(item).await,
            _ => delivery("failed", INVALID),
        }
    }
    pub(super) async fn update_task(&self, peer: &str, p: &V) -> R<V> {
        let t = field(p, "threadId");
        if !uuid(t) {
            return Err(INVALID);
        }
        let (method, args, success, event) = match field(p, "type") {
            "codex_interrupt" => {
                let turn = field(p, "turnId");
                if !id(turn) {
                    return Err("当前任务没有可停止的运行轮次");
                }
                (
                    "turn/interrupt",
                    json!({"threadId":t,"turnId":turn}),
                    "已请求停止 Codex 任务",
                    "",
                )
            }
            "codex_rename" => {
                let name = field(p, "name").trim();
                if name.is_empty()
                    || name.chars().count() > 80
                    || name.chars().any(char::is_control)
                {
                    return Err("任务名称应为 1 到 80 个字符");
                }
                (
                    "thread/name/set",
                    json!({"threadId":t,"name":name}),
                    "任务已重命名",
                    "thread/renamed",
                )
            }
            "codex_archive" => match p.get("archived") {
                None | Some(V::Bool(true)) => (
                    "thread/archive",
                    json!({"threadId":t}),
                    "任务已归档",
                    "thread/archived",
                ),
                Some(V::Bool(false)) => (
                    "thread/unarchive",
                    json!({"threadId":t}),
                    "任务已恢复",
                    "thread/unarchived",
                ),
                _ => return Err(INVALID),
            },
            _ => return Err(INVALID),
        };
        let _lock = self.0.writer.lock().await;
        let link = self.connection().await?;
        if !self.online(peer) {
            return Err(STALE);
        }
        if method == "turn/interrupt" {
            let s = self.0.state.lock().unwrap();
            if s.running.get(t).is_some_and(|id| id != field(p, "turnId"))
                || s.ended(t, field(p, "turnId")).is_some()
            {
                return Err("当前轮次已变化，未停止其他任务");
            }
        }
        link.call(method, args).await?;
        if !event.is_empty() {
            self.emit(BackendEvent::Broadcast(
                json!({"type":"codex_event","event":event,"params":{"threadId":t}}),
            ))
            .await;
            self.emit(BackendEvent::Native(event.into(), json!({"threadId":t})))
                .await;
        }
        let mut response = ack(p, success);
        response["threadId"] = t.into();
        Ok(response)
    }
}
