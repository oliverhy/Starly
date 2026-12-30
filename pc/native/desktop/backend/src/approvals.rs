//! Bind every decision to an exact, live server request. A second peer,
//! past epoch or transport retry cannot reuse an already claimed approval.
use super::*;
use regex::Regex;
use session::State;
const TOOL: &str = "item/tool/requestUserInput";
const PERMISSIONS: &str = "item/permissions/requestApproval";
const COMMAND: &str = "item/commandExecution/requestApproval";
const FILE: &str = "item/fileChange/requestApproval";
const EXPIRED: &str = "请求已失效或已处理，请在电脑端核对";
pub(super) struct Pending {
    pub original: V,
    pub data: V,
    pub until: Option<Instant>,
}
fn value<'a>(p: &'a V, keys: &[&str]) -> &'a V {
    for parent in [
        p,
        &p["commandAction"],
        &p["action"],
        &p["request"],
        &p["details"],
        &p["item"],
    ] {
        for key in keys {
            if let Some(v) = parent.get(*key).filter(|x| !x.is_null()) {
                return v;
            }
        }
    }
    &V::Null
}
fn text(p: &V) -> String {
    if let Some(a) = p.as_array() {
        a.iter().filter_map(V::as_str).collect::<Vec<_>>().join(" ")
    } else {
        p.as_str().unwrap_or("").to_owned()
    }
}
fn normalize(method: &str, p: &V) -> R<V> {
    if !p.is_object() {
        return Err(INVALID);
    }
    let mut v = p.clone();
    if method == TOOL {
        v["questions"] = starly_engine::ordinary_questions(&p["questions"]).ok_or(INVALID)?
    }
    let command = text(value(p, &["command", "cmd", "commandLine"]));
    let permissions = value(p, &["permissions", "requestedPermissions"])
        .as_object()
        .cloned()
        .unwrap_or_default();
    let summary = permissions
        .iter()
        .map(|(k, x)| format!("{k}={x}"))
        .collect::<Vec<_>>()
        .join(", ");
    let mut flags = Vec::new();
    static DESTRUCTIVE: OnceLock<Regex> = OnceLock::new();
    static NETWORK: OnceLock<Regex> = OnceLock::new();
    if DESTRUCTIVE.get_or_init(||Regex::new(r"(?i)\b(rm|rmdir|del|erase|format|diskpart|shutdown|reboot|sudo|runas|remove-item|clear-disk|format-volume|stop-computer|restart-computer|set-content|add-content|out-file|move-item|copy-item|rename-item|invoke-expression|iex)\b|\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f)|\b(reg\s+delete|bcdedit|cipher\s+/w)\b").unwrap()).is_match(&command){
        flags.push("命令可能删除数据、修改系统状态或提升权限")
    }
    if method == PERMISSIONS || !permissions.is_empty() {
        flags.push("操作请求扩大当前权限范围")
    }
    if NETWORK
        .get_or_init(|| {
            Regex::new(r"(?i)(?:curl|wget|irm|invoke-webrequest).*(?:\||iex|sh\b|bash\b)").unwrap()
        })
        .is_match(&command)
    {
        flags.push("命令可能下载并直接执行远程内容")
    }
    let risk = if !flags.is_empty() {
        "high"
    } else if matches!(method, COMMAND | FILE) {
        flags.push("操作将执行命令或修改文件，请核对内容");
        "medium"
    } else {
        "low"
    };
    v["approvalMethod"] = method.into();
    v["command"] = command.into();
    v["cwd"] = text(value(p, &["cwd", "workingDirectory", "workdir"])).into();
    v["reason"] = text(value(p, &["reason", "message", "justification"])).into();
    v["permissions"] = V::Object(permissions);
    v["permissionsSummary"] = summary.into();
    v["riskLevel"] = risk.into();
    v["riskReasons"] = flags.into();
    v["highRisk"] = (risk == "high").into();
    Ok(v)
}
fn allowed(subset: &V, requested: &V) -> bool {
    if subset == requested {
        return true;
    }
    match (subset, requested) {
        (V::Object(s), V::Object(r)) => s
            .iter()
            .all(|(k, v)| r.get(k).is_some_and(|max| allowed(v, max))),
        (V::Array(s), V::Array(r)) => s.iter().all(|v| r.contains(v)),
        _ => false,
    }
}
fn fresh(p: &V) -> bool {
    match p.get("expiresAt") {
        None => true,
        Some(v) => v
            .as_u64()
            .is_some_and(|n| n == 0 || (1..=20_000).contains(&n.saturating_sub(ms()))),
    }
}
impl State {
    pub fn prompt(&mut self, method: &str, p: &V, request: V) -> R<Option<BackendEvent>> {
        if !request.as_str().is_some_and(id) && request.as_i64().is_none() {
            return Err(INVALID);
        }
        if !matches!(method, COMMAND | FILE | TOOL | PERMISSIONS)
            || self.epoch.is_empty()
            || self.approvals.len() >= 96
        {
            return Err(INVALID);
        }
        let key = format!("approval-{}-{}", self.epoch, nonce());
        if self.approvals.values().any(|a| a.original == request) || self.retired.contains(&request)
        {
            return Ok(None);
        }
        let t = field(p, "threadId");
        let turn = field(p, "turnId");
        if !uuid(t)
            || !turn.is_empty()
                && (!id(turn)
                    || self.ended(t, turn).is_some()
                    || self.running.get(t).is_some_and(|actual| actual != turn))
        {
            return Err(INVALID);
        }
        let mut data = normalize(method, p)?;
        self.revision += 1;
        data["approvalId"] = key.clone().into();
        data["approvalEpoch"] = self.epoch.clone().into();
        data["approvalRevision"] = self.revision.into();
        let until = p["autoResolutionMs"]
            .as_u64()
            .filter(|n| *n > 0)
            .and_then(|n| Instant::now().checked_add(Duration::from_millis(n)));
        self.approvals.insert(
            key,
            Pending {
                original: request,
                data: data.clone(),
                until,
            },
        );
        Ok(Some(BackendEvent::Broadcast(
            json!({"type":"codex_approval","approval":data}),
        )))
    }
    pub fn forget(&mut self, key: &str) -> BackendEvent {
        if let Some(form) = self.approvals.remove(key) {
            if self.retired.len() >= 512 {
                self.retired.pop_front();
            }
            self.retired.push_back(form.original);
        }
        self.revision += 1;
        BackendEvent::Broadcast(
            json!({"type":"codex_approval_resolved","approvalId":key,"approvalEpoch":self.epoch,"approvalRevision":self.revision}),
        )
    }
    fn decide(&mut self, p: &V) -> R<(V, BackendEvent)> {
        let k = field(p, "approvalId");
        let item = self.approvals.get(k).ok_or(EXPIRED)?;
        if !fresh(p) || item.until.is_some_and(|d| d <= Instant::now()) {
            return Err(EXPIRED);
        }
        for f in ["threadId", "turnId", "approvalEpoch"] {
            // ArkTS CodexWireMessage materializes optional IDs as empty
            // strings. Non-empty hints must still match this exact request.
            if p.get(f).is_some_and(|v| *v != "" && *v != item.data[f]) {
                return Err(EXPIRED);
            }
        }
        let t = field(&item.data, "threadId");
        let turn = field(&item.data, "turnId");
        if !turn.is_empty()
            && (self.ended(t, turn).is_some() || self.running.get(t).is_some_and(|now| now != turn))
        {
            return Err(EXPIRED);
        }
        let form = field(&item.data, "approvalMethod");
        let payload = match (form, field(p, "type")) {
            (TOOL, "codex_user_input") => {
                starly_engine::question_answer_payload(&item.data["questions"], &p["answers"])?
            }
            (COMMAND | FILE | PERMISSIONS, "codex_approval_decision") => {
                let d = field(p, "decision");
                if !p["permissions"].is_null() && !p["permissions"].is_object() {
                    return Err(INVALID);
                }
                if !matches!(d, "accept" | "acceptForSession" | "decline" | "cancel") {
                    return Err(INVALID);
                }
                if form == PERMISSIONS {
                    let requested = &item.data["permissions"];
                    let grant = if d.starts_with("accept") {
                        let selected = if p["permissions"].is_null() {
                            requested
                        } else {
                            &p["permissions"]
                        };
                        if !selected.is_object() || !allowed(selected, requested) {
                            return Err("不能批准超出原请求范围的权限");
                        }
                        selected.clone()
                    } else {
                        json!({})
                    };
                    json!({"permissions":grant})
                } else {
                    json!({"decision":d})
                }
            }
            _ => return Err(EXPIRED),
        };
        let packet = json!({"id":item.original,"result":payload});
        Ok((packet, self.forget(k)))
    }
}
impl Backend {
    pub(super) fn expire_prompt(&self, key: &str, epoch: &str) {
        let expiry = self
            .0
            .state
            .lock()
            .unwrap()
            .approvals
            .get(key)
            .and_then(|v| v.until);
        let Some(until) = expiry else { return };
        let app = Arc::downgrade(&self.0);
        let key = key.to_owned();
        let epoch = epoch.to_owned();
        tokio::spawn(async move {
            tokio::time::sleep_until(until.into()).await;
            let Some(app) = app.upgrade() else { return };
            let me = Self(app);
            let event = {
                let mut state = me.0.state.lock().unwrap();
                if state.epoch != epoch || !state.approvals.contains_key(&key) {
                    return;
                }
                state.forget(&key)
            };
            me.emit(event).await
        });
    }
    pub async fn snapshot(&self) -> V {
        let s = self.0.state.lock().unwrap();
        let mut forms = s
            .approvals
            .values()
            .filter(|p| p.until.is_none_or(|t| t > Instant::now()))
            .map(|p| p.data.clone())
            .collect::<Vec<_>>();
        forms.sort_by_key(|v| v["approvalRevision"].as_u64());
        let available = !s.epoch.is_empty();
        let epoch = if available {
            &s.epoch
        } else {
            &s.offline_epoch
        };
        json!({"approvalsAvailable":available,"approvalEpoch":epoch,"approvalRevision":s.revision,"approvals":forms})
    }
    pub(super) async fn answer(&self, peer: &str, p: &V) -> R<V> {
        if !self.online(peer) || !fresh(p) {
            return Err(STALE);
        }
        let link = self.0.link.lock().await.clone().ok_or(EXPIRED)?;
        let (notice, sent) = link
            .send_prompt(|| {
                let mut state = self.0.state.lock().unwrap();
                if state.epoch != link.epoch || !link.alive() || !self.online(peer) {
                    return Err(EXPIRED);
                }
                state.decide(p)
            })
            .await?;
        self.emit(notice).await;
        if !sent {
            return Err(UNCERTAIN);
        }
        Ok(ack(
            p,
            if p["type"] == "codex_user_input" {
                "回答已提交到 Codex"
            } else {
                "审批决定已提交到 Codex"
            },
        ))
    }
}
