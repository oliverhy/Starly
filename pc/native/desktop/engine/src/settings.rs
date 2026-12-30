//! A one-use editor ticket is bound to one authenticated watcher, exact
//! queue identities, and the settings observed before the user edited them.
//! An unloaded session never gets resumed without explicit one-shot consent.
use super::*;
use std::io::{Read, Seek, SeekFrom};
const EFFORTS: [&str; 8] = [
    "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra",
];
const TIERS: [&str; 4] = ["default", "priority", "fast", "ultrafast"];
const EXPIRED: &str = "设置面板已失效，请刷新核对；不会重复修改";
const MISMATCH: &str = "电脑设置或队列已变化，请刷新核对后再修改";
const UNAVAILABLE: &str = "共享服务未加载或无法核实此任务设置，请在电脑核对";

#[derive(Default)]
pub(super) struct Editor {
    tickets: SyncMutex<HashMap<String, Ticket>>,
    busy: SyncMutex<HashMap<String, String>>,
}
impl Editor {
    pub fn detach(&self, peer: &str) {
        self.tickets.lock().unwrap().remove(peer);
        self.busy.lock().unwrap().remove(peer);
    }
}
struct Lease<'a> {
    editor: &'a Editor,
    peer: &'a str,
    key: String,
}
impl Lease<'_> {
    fn valid(&self) -> bool {
        self.editor.busy.lock().unwrap().get(self.peer) == Some(&self.key)
    }
}
impl Drop for Lease<'_> {
    fn drop(&mut self) {
        let mut busy = self.editor.busy.lock().unwrap();
        if busy.get(self.peer) == Some(&self.key) {
            busy.remove(self.peer);
        }
    }
}
struct Ticket {
    key: String,
    expiry: Instant,
    view: View,
}
#[derive(Clone, Default, PartialEq, Eq)]
struct View {
    thread: String,
    model: String,
    effort: String,
    tier: String,
    native: Vec<String>,
    local: Vec<String>,
    temporary: String,
    read_only: String,
    queue_id: String,
    revision: u64,
}
impl View {
    fn queued(&self) -> bool {
        !self.native.is_empty() || !self.local.is_empty()
    }
    fn selection(&self) -> V {
        json!({"model":self.model,"effort":self.effort,"serviceTier":self.tier})
    }
    fn local_item(row: &Row) -> Self {
        let b = &row.body;
        let [model, effort, tier] = b
            .queued_settings
            .clone()
            .unwrap_or_else(|| [b.model.clone(), b.effort.clone(), b.service_tier.clone()]);
        Self {
            thread: row.thread_id.clone(),
            model,
            effort,
            tier,
            queue_id: row.queue_id.clone(),
            revision: row.settings_revision,
            ..Self::default()
        }
    }
    fn changes(&self, p: &V, catalog: &[V]) -> R<V> {
        let model = field(p, "model");
        let effort = field(p, "effort");
        let tier = p["serviceTier"].as_str().ok_or(MISMATCH)?;
        let option = catalog
            .iter()
            .find(|o| o["model"] == model)
            .ok_or("电脑不支持所选模型")?;
        if !option["efforts"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e == effort)
            || !(option["tiers"]
                .as_array()
                .unwrap()
                .iter()
                .any(|e| e == tier)
                || (tier.is_empty() && self.tier.is_empty() && self.model == model))
        {
            return Err("模型、思考等级或速度已不可用，请刷新后重选");
        }
        let mut changes = json!({});
        if self.model != model {
            changes["model"] = model.into()
        }
        if self.model != model || self.effort != effort {
            changes["effort"] = effort.into()
        }
        if !tier.is_empty() && (self.model != model || self.tier != tier) {
            changes["serviceTier"] = tier.into()
        }
        if changes.as_object().unwrap().is_empty() {
            return Err("设置没有变化，请刷新查看电脑状态");
        }
        Ok(changes)
    }
}
fn label(s: &str) -> &str {
    if id(s) && s.chars().count() <= 96 {
        s
    } else {
        ""
    }
}
async fn catalog(rpc: &Rpc) -> R<Vec<V>> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let mut params = json!({"limit":100,"includeHidden":false});
    for _ in 0..4 {
        let page = rpc.call("model/list", params.clone()).await?;
        for r in page["data"].as_array().ok_or(UNAVAILABLE)? {
            if r["hidden"] == true {
                continue;
            }
            let model = label(field(r, "model"));
            let display = label(field(r, "displayName"));
            if model.is_empty() || seen.contains(model) {
                continue;
            }
            let Some(options) = r["supportedReasoningEfforts"].as_array() else {
                continue;
            };
            let efforts = EFFORTS
                .iter()
                .copied()
                .filter(|v| options.iter().any(|o| o["reasoningEffort"] == *v))
                .collect::<Vec<_>>();
            if efforts.is_empty() {
                continue;
            }
            let mut tiers = vec!["default"];
            for speed in &TIERS[1..] {
                let advertised = if let Some(values) = r.get("serviceTiers") {
                    values
                        .as_array()
                        .is_some_and(|a| a.iter().any(|o| o["id"] == *speed))
                } else {
                    r["additionalSpeedTiers"]
                        .as_array()
                        .is_some_and(|a| a.iter().any(|o| o == *speed))
                };
                if advertised && !(*speed == "fast" && tiers.contains(&"priority")) {
                    tiers.push(*speed)
                }
            }
            let prefer = field(r, "defaultReasoningEffort");
            out.push(json!({"model":model,"displayName":if display.is_empty(){model}else{display},"efforts":efforts,
                "defaultEffort":if efforts.contains(&prefer){prefer}else{efforts[0]},"tiers":tiers}));
            seen.insert(model.to_owned());
            if out.len() >= 100 {
                break;
            }
        }
        let after = field(&page, "nextCursor");
        if after.is_empty() || after.len() > 2048 || out.len() >= 100 {
            break;
        }
        params["cursor"] = after.into();
    }
    if out.is_empty() {
        return Err("没有可用的原生模型，请在电脑检查登录状态");
    }
    Ok(out)
}
fn applied(path: PathBuf, t: &str, model: &str, effort: &str) -> Option<String> {
    let (mut f, stamp) = safe::open(&path).ok()??;
    let base = stamp.1.saturating_sub(4 * 1024 * 1024);
    f.seek(SeekFrom::Start(base)).ok()?;
    let mut buf = Vec::new();
    f.take(stamp.1 - base).read_to_end(&mut buf).ok()?;
    for line in buf.rsplit(|b| *b == b'\n') {
        if line.len() > 384 * 1024 || !line.windows(23).any(|s| s == b"thread_settings_applied") {
            continue;
        }
        let Ok(v) = serde_json::from_slice::<V>(line) else {
            continue;
        };
        let p = &v["payload"];
        if v["type"] != "event_msg" || p["type"] != "thread_settings_applied" || p["thread_id"] != t
        {
            continue;
        }
        let fields = &p["thread_settings"];
        return (fields["model"] == model && fields["reasoning_effort"] == effort)
            .then(|| field(fields, "service_tier").to_owned());
    }
    None
}
impl Engine {
    async fn selection(&self, rpc: &Rpc, t: &str) -> R<(View, String)> {
        let v = rpc
            .call("thread/read", json!({"threadId":t,"includeTurns":false}))
            .await?;
        let thread = &v["thread"];
        let s = &thread["status"];
        let state = s.as_str().unwrap_or_else(|| field(s, "type"));
        let model = label(field(thread, "model"));
        let effort = label(field(thread, "reasoningEffort"));
        if model.is_empty()
            || effort.is_empty()
            || thread["id"] != t
            || thread["canAcceptDirectInput"] == false
            || !field(thread, "attachedToThreadId").is_empty()
            || !matches!(state, "idle" | "active" | "notLoaded")
        {
            return Err(UNAVAILABLE);
        }
        let mut tier = field(thread, "serviceTier").to_owned();
        if thread.get("serviceTier").is_none() {
            if state != "notLoaded" {
                if let Some(obs) = rpc
                    .observed(t)
                    .await
                    .filter(|o| o["model"] == model && o["effort"] == effort)
                {
                    tier = field(&obs, "serviceTier").to_owned()
                }
            }
            if tier.is_empty() {
                if let Some(path) = self.resolve(t).await {
                    let a = t.to_owned();
                    let b = model.to_owned();
                    let c = effort.to_owned();
                    tier = tokio::task::spawn_blocking(move || applied(path, &a, &b, &c))
                        .await
                        .ok()
                        .flatten()
                        .unwrap_or_default();
                }
            }
        }
        if !TIERS.contains(&tier.as_str()) {
            tier.clear()
        }
        Ok((
            View {
                thread: t.to_owned(),
                model: model.into(),
                effort: effort.into(),
                tier,
                ..Default::default()
            },
            state.to_owned(),
        ))
    }
    async fn local_pending(&self, t: &str) -> R<Vec<String>> {
        let t = t.to_owned();
        self.store(move |db| Ok(db.in_flight(&t))).await
    }
    async fn view(&self, rpc: &Rpc, t: &str, queue: &str) -> R<View> {
        if !queue.is_empty() {
            let row = self.row(queue).await?;
            if row.thread_id != t || !row.editable_settings() {
                return Err("这条后台消息已开始、已移除或不可修改");
            }
            return Ok(View::local_item(&row));
        }
        let ids = rpc
            .list(t, true)
            .await?
            .iter()
            .map(|x| field(x, "id").to_owned())
            .collect();
        let (mut view, state) = self.selection(rpc, t).await?;
        view.native = ids;
        view.local = self.local_pending(t).await?;
        if state == "notLoaded" {
            match self.writer(t).await {
                None => view.read_only = "无法确认任务是否被占用，暂时只读。".into(),
                Some(true) => {
                    view.read_only =
                        "桌面或其他程序正在使用此任务。可预选下一轮，不会抢占会话。".into()
                }
                Some(false) if view.queued() => {
                    view.read_only = "任务尚未加载且有待处理消息。为避免触发执行，暂时只读。".into()
                }
                Some(false) => {
                    let (turn, status) = rpc.latest(t).await?;
                    if status != "completed" {
                        view.read_only = "尚未确认上一轮正常完成，暂时只读。".into()
                    } else if !rpc.no_goal(t).await? {
                        view.read_only = "任务还有未结束的目标，暂时只读。".into()
                    } else {
                        view.temporary = turn
                    }
                }
            }
        }
        Ok(view)
    }
    async fn connect_once(
        &self,
        shared: &Rpc,
        temp: &Rpc,
        view: &View,
        check: &impl Fn() -> R<()>,
    ) -> R<()> {
        let t = &view.thread;
        let prior = (view.temporary.clone(), "completed".to_owned());
        if view.queued()
            || temp.status(t).await? != "notLoaded"
            || shared.status(t).await? != "notLoaded"
            || shared.latest(t).await? != prior
            || !shared.no_goal(t).await?
            || !shared.list(t, true).await?.is_empty()
            || self.writer(t).await != Some(false)
            || !self.local_pending(t).await?.is_empty()
        {
            return Err(MISMATCH);
        }
        check()?;
        temp.resume(t)
            .await
            .map_err(|_| "电脑正在使用此任务或拒绝临时连接，未修改设置")?;
        check()?;
        let (actual, status) = self.selection(temp, t).await?;
        if status != "idle"
            || actual.selection() != view.selection()
            || temp.latest(t).await? != prior
            || !temp.no_goal(t).await?
            || !temp.list(t, true).await?.is_empty()
            || temp.status(t).await? != "idle"
            || !self.local_pending(t).await?.is_empty()
        {
            return Err(MISMATCH);
        }
        Ok(())
    }
}

impl Engine {
    pub(super) async fn edit_settings(&self, peer: &str, p: &V) -> Option<V> {
        let t = field(p, "threadId");
        if !self.live()
            || !self.authorized(peer, p)
            || !id(field(p, "id"))
            || field(p, "id").chars().count() > 160
        {
            return Some(error(p, "任务或连接已变化，请重新打开原生设置"));
        }
        let editor = &self.0.settings;
        let lease = {
            let mut busy = editor.busy.lock().unwrap();
            if busy.len() >= 4 || busy.contains_key(peer) {
                return Some(error(p, "原生设置请求处理中，请稍后重试"));
            }
            let key = nonce();
            busy.insert(peer.to_owned(), key.clone());
            Lease { editor, peer, key }
        };
        let attempted = AtomicBool::new(false);
        let result = tokio::time::timeout(
            Duration::from_secs(8),
            self.settings_transaction(&lease, p, &attempted),
        )
        .await;
        if !lease.valid() || !self.watching(peer, t) {
            return Some(error(p, EXPIRED));
        }
        let mut out = match result {
            Ok(Ok(v)) => v,
            _ if attempted.load(Ordering::Acquire) => {
                json!({"error":"修改结果待同步，请刷新核对，不会自动重试","uncertain":true})
            }
            Ok(Err(msg)) => json!({"error":msg}),
            Err(_) => json!({"error":"暂时无法读取原生设置，请检查电脑共享服务后刷新"}),
        };
        out["type"] = "codex_native_settings".into();
        for (key, source) in [
            ("id", "id"),
            ("operation", "type"),
            ("threadId", "threadId"),
            ("syncSession", "syncSession"),
        ] {
            out[key] = p[source].clone()
        }
        Some(out)
    }

    async fn settings_transaction(&self, lease: &Lease<'_>, p: &V, attempted: &AtomicBool) -> R<V> {
        let t = field(p, "threadId");
        let op = field(p, "type");
        let peer = lease.peer;
        let q = if op.starts_with("codex_queued_") {
            let q = field(p, "queueId");
            if !id(q) {
                return Err(EXPIRED);
            }
            q
        } else {
            ""
        };
        let edit = op.ends_with("_apply");
        let previous = lease.editor.tickets.lock().unwrap().remove(peer);
        let check = || {
            if !lease.valid()
                || !self.authorized(peer, p)
                || edit
                    && previous.as_ref().is_none_or(|ticket| {
                        ticket.expiry <= Instant::now()
                            || ticket.key != field(p, "ticket")
                            || ticket.view.thread != t
                            || ticket.view.queue_id != q
                    })
            {
                Err(EXPIRED)
            } else {
                Ok(())
            }
        };
        check()?;
        let shared = &self.0.rpc;
        if !edit {
            let view = self.view(shared, t, q).await?;
            check()?;
            let mut out = view.selection();
            if !view.read_only.is_empty() {
                out["readOnly"] = view.read_only.into();
                if let Ok(Ok(options)) =
                    tokio::time::timeout(Duration::from_secs(3), catalog(shared)).await
                {
                    out["models"] = options.into()
                }
                check()?;
                return Ok(out);
            }
            out["models"] = catalog(shared).await?.into();
            out["queued"] = view.queued().into();
            out["temporary"] = (!view.temporary.is_empty()).into();
            if !q.is_empty() {
                out["queueId"] = q.into()
            }
            let key = nonce();
            out["ticket"] = key.clone().into();
            let mut tickets = lease.editor.tickets.lock().unwrap();
            check()?;
            tickets.retain(|_, tk| tk.expiry > Instant::now());
            if tickets.len() >= 32 {
                return Err("设置面板过多，请稍后再打开");
            }
            tickets.insert(
                peer.into(),
                Ticket {
                    key,
                    view,
                    expiry: Instant::now() + Duration::from_secs(120),
                },
            );
            return Ok(out);
        }
        let view = &previous.as_ref().ok_or(EXPIRED)?.view;
        let temporary = !view.temporary.is_empty();
        if p.get("confirmTemporary").unwrap_or(&V::Bool(false)) != temporary
            || temporary && view.queued()
        {
            return Err("请核对任务状态并手动确认临时连接");
        }
        if view.queued() && p["confirmQueued"] != true {
            return Err("有排队中的消息，请确认修改会影响后续排队消息");
        }
        let mut changes = view.changes(p, &catalog(shared).await?)?;
        let [model, effort, tier] =
            ["model", "effort", "serviceTier"].map(|key| field(p, key).to_owned());
        {
            let lane = self.lane(t);
            let _lock = lane.lock().await;
            check()?;
            if *view != self.view(shared, t, q).await? {
                return Err(MISMATCH);
            }
            check()?;
            if !q.is_empty() {
                let old = view.clone();
                let me = self.clone();
                let p = p.clone();
                let peer = peer.to_owned();
                let lease_id = lease.key.clone();
                let expiry = previous.as_ref().unwrap().expiry;
                attempted.store(true, Ordering::Release);
                let row = self
                    .change(q, "settings_changed", move |r| {
                        if !r.editable_settings()
                            || View::local_item(r) != old
                            || !me.authorized(&peer, &p)
                            || Instant::now() >= expiry
                            || me.0.settings.busy.lock().unwrap().get(&peer) != Some(&lease_id)
                        {
                            return Err(MISMATCH);
                        }
                        r.body_mut().queued_settings = Some([model, effort, tier]);
                        r.settings_revision += 1;
                        Ok(())
                    })
                    .await?;
                let mut out = View::local_item(&row).selection();
                out["applied"] = true.into();
                out["queueId"] = q.into();
                out["temporary"] = false.into();
                return Ok(out);
            }
            let temp = Rpc::temporary(self.0.endpoint.clone());
            let writer = if temporary {
                self.connect_once(shared, &temp, view, &check).await?;
                &temp
            } else {
                shared
            };
            changes["threadId"] = t.into();
            check()?;
            attempted.store(true, Ordering::Release);
            let result = writer.call("thread/settings/update", changes).await;
            if temporary {
                temp.close().await
            }
            if matches!(result, Err(rpc::Failure::Rejected)) {
                attempted.store(false, Ordering::Release);
                return Err("Codex 拒绝了设置请求，请刷新并检查支持的档位");
            }
            result?;
        }
        for delay in [0, 120, 350, 650] {
            if delay > 0 {
                tokio::time::sleep(Duration::from_millis(delay)).await
            }
            check()?;
            let (actual, _) = self.selection(shared, t).await?;
            if model == actual.model
                && effort == actual.effort
                && (tier.is_empty() || tier == actual.tier)
                && (!temporary || self.writer(t).await == Some(false))
            {
                let mut out = actual.selection();
                out["applied"] = true.into();
                out["temporary"] = temporary.into();
                return Ok(out);
            }
        }
        Err(MISMATCH)
    }
}
