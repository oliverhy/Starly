//! A serialized queue worker. Every possibly mutating call has a durable
//! intent. Missing receipts only trigger observation, never a second send.
use crate::{
    journal::Journal,
    json,
    node::{field, now_ms, Bus},
    rpc::Rpc,
    Result, V,
};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::path::Path;
use tokio::sync::{mpsc, oneshot};

#[derive(Serialize, Deserialize, PartialEq, Eq, Clone, Copy, Debug)]
pub(crate) enum Phase {
    Adding,
    Queued,
    Editing,
    Starting,
    Canceling,
    Taking,
    Detached,
    Steering,
    Accepted,
    Running,
    Completed,
    Canceled,
}
use Phase::*;
#[derive(Serialize, Deserialize)]
pub struct Entry {
    pub id: String,
    pub thread: String,
    pub fingerprint: String,
    pub images: Vec<String>,
    text: String,
    edit: Option<String>,
    revision: u64,
    native: String,
    phase: Phase,
    receipt: String,
    created: u64,
    started: u64,
    finished: u64,
    #[serde(skip)]
    position: usize,
    #[serde(skip)]
    target: String,
    #[serde(skip)]
    idle: bool,
}
fn valid_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 256 && id.trim() == id && !id.chars().any(char::is_control)
}
fn fresh(packet: &V) -> Result<()> {
    let ttl = packet["expiresAt"]
        .as_u64()
        .unwrap_or_default()
        .saturating_sub(now_ms());
    if !(1..=60000).contains(&ttl) {
        return Err("操作已过期，请刷新原队列");
    }
    Ok(())
}
fn input(text: &str, images: &[String]) -> Vec<V> {
    let mut parts = Vec::new();
    if !text.is_empty() {
        parts.push(json!({"type":"text","text":text}));
    }
    parts.extend(images.iter().map(|url| json!({"type":"image","url":url})));
    parts
}

fn attachments(packet: &V) -> Result<Vec<String>> {
    if packet.get("imageTransferId").is_some()
        || packet.get("imageRefs").is_some()
        || packet.get("fileRefs").is_some()
    {
        return Err("测试桥仅支持内联图片");
    }
    if packet["type"] != "codex_image_send" {
        return if packet["imageData"].is_null() || packet["imageData"] == "" {
            Ok(vec![])
        } else {
            Err("图片需要独立操作")
        };
    }
    let images: Vec<String> = match &packet["imageData"] {
        V::String(value) => vec![value.clone()],
        V::Array(values) if (1..=9).contains(&values.len()) => values
            .iter()
            .map(|x| x.as_str().unwrap_or_default().to_owned())
            .collect(),
        _ => return Err("图片格式无效"),
    };
    let mut size = 0;
    for image in &images {
        let (mime, data) = image.split_once(";base64,").ok_or("需要内联图片")?;
        let raw = STANDARD.decode(data).map_err(|_| "无效图片")?;
        size += raw.len();
        let valid = match mime {
            "data:image/png" => raw.starts_with(b"\x89PNG\r\n\x1a\n"),
            "data:image/jpeg" => raw.starts_with(b"\xff\xd8\xff"),
            "data:image/gif" => raw.starts_with(b"GIF87a") || raw.starts_with(b"GIF89a"),
            "data:image/webp" => raw.starts_with(b"RIFF") && raw.get(8..12) == Some(b"WEBP"),
            _ => false,
        };
        if !valid || raw.len() > 6 * 1024 * 1024 || size > 12 * 1024 * 1024 {
            return Err("图片类型或大小不符合要求");
        }
    }
    Ok(images)
}

impl Entry {
    fn terminal(&self) -> bool {
        matches!(self.phase, Completed | Canceled)
    }
    fn editable(&self) -> bool {
        self.phase == Queued && self.position > 0 && self.receipt.is_empty()
    }
    fn public(&self) -> V {
        let state = match self.phase {
            Adding => "native_submitting",
            Running => "running",
            Completed => "completed",
            Canceled => "canceled",
            Detached | Taking | Steering => "waiting_user",
            _ => "native_queued",
        };
        let verifying =
            !self.terminal() && self.phase != Running && self.phase != Detached && !self.editable();
        let message = match self.phase {
            Detached => "原指令已移出，尚未引导，可手动放回",
            Starting | Accepted => "等待原指令执行回执，不会重复提交",
            _ if verifying => "正在核对原指令，不会重复发送",
            _ => "",
        };
        json!({"queueId":self.id,"threadId":self.thread,"text":self.text,"textRevision":self.revision,
            "canEditText":self.editable(),"verifying":verifying,"state":state,
            "position":if self.editable(){self.position}else{0},"deliveryMode":"native_queue",
            "canContinue":self.editable()&&self.position==1&&self.idle,
            "steerTurnId":if self.editable()&&self.images.is_empty(){self.target.as_str()}else{""},
            "canRestoreToQueue":self.phase==Detached,"canRetryNative":false,
            "receiptTurnId":self.receipt,"deliveryConfirmed":!self.receipt.is_empty(),
            "hasImage":!self.images.is_empty(),"imageCount":self.images.len(),
            "enqueuedAt":self.created,"startedAt":self.started,"completedAt":self.finished,"error":message})
    }
    fn matches(&self, v: &V, text: &str) -> bool {
        let Some(parts) = v["input"].as_array() else {
            return false;
        };
        let offset = usize::from(!text.is_empty());
        v["clientUserMessageId"] == self.id
            && valid_id(field(v, "id"))
            && (self.native.is_empty() || v["id"] == self.native)
            && parts.len() == offset + self.images.len()
            && (offset == 0 || (parts[0]["type"] == "text" && parts[0]["text"] == text))
            && self.images.iter().enumerate().all(|(i, url)| {
                parts[i + offset]["type"] == "image" && parts[i + offset]["url"] == *url
            })
    }
    fn find<'a>(&self, rows: &'a [V]) -> Result<Option<(usize, &'a V)>> {
        let mut matches = rows
            .iter()
            .enumerate()
            .filter(|(_, v)| v["clientUserMessageId"] == self.id);
        let first = matches.next();
        if matches.next().is_some() {
            return Err("重复的原生队列编号");
        }
        if let Some((i, v)) = first {
            if rows.iter().filter(|o| o["id"] == v["id"]).count() != 1
                || (!self.native.is_empty() && v["id"] != self.native)
            {
                return Err("原生队列编号已变化");
            }
            return Ok(Some((i + 1, v)));
        }
        Ok(None)
    }
}
struct Store {
    allow_fast_start: bool,
    rows: Vec<Entry>,
    rpc: Rpc,
    log: Journal,
    epoch: String,
    revision: u64,
    tx: Bus,
    disabled: bool,
    receipts: crate::receipts::Receipts,
}
impl Store {
    fn save(&mut self, i: usize, initial: bool) -> Result<()> {
        if self.disabled {
            return Err("队列不可写");
        }
        if let Err(e) = self.log.commit(&mut self.rows[i], initial) {
            self.disabled = true;
            return Err(e);
        }
        self.notify(i);
        Ok(())
    }
    fn notify(&mut self, i: usize) {
        self.revision += 1;
        let item = self.rows[i].public();
        let _=self.tx.send(json!({"type":"codex_queue_event","event":item["state"],"queueEpoch":self.epoch,"queueRevision":self.revision,"item":item}));
    }
    fn snapshot(&self, id: &str) -> V {
        let items: Vec<_> = self
            .rows
            .iter()
            .filter(|x| !x.terminal())
            .map(Entry::public)
            .collect();
        json!({"type":"codex_queue_snapshot","id":id,"receiptLookup":1,"items":items,
            "queueEpoch":self.epoch,"queueRevision":self.revision,"approvalsAvailable":false,"approvals":[],"error":""})
    }

    fn ack(&self, i: usize, msg: &V, duplicate: bool) -> V {
        let r = &self.rows[i];
        json!({"type":"ack","operation":msg["type"],"id":msg["id"],"threadId":r.thread,
            "queueId":r.id,"duplicate":duplicate,"queueItem":r.public(),"message":"已记录原指令状态"})
    }
    async fn enqueue(&mut self, msg: &V) -> Result<V> {
        let deadline = now_ms() + 5000;
        let text = field(msg, "text").trim();
        let t = field(msg, "threadId");
        let id = field(msg, "id");
        let images = attachments(msg)?;
        if msg["deliveryMode"] != "native_queue"
            || msg
                .get("submitMode")
                .is_some_and(|m| m != "enter" && m != "ctrl_enter")
            || ["model", "effort", "serviceTier"]
                .iter()
                .any(|k| msg.get(k).is_some_and(|s| s != ""))
            || msg
                .get("permissionMode")
                .is_some_and(|p| p != "default" && p != "")
            || !valid_id(id)
            || (text.is_empty() && images.is_empty())
            || text.chars().count() > 8000
            || text.contains("[Starly 手机附件 · 本机路径，仅作资料]")
        {
            return Err("无效的原生队列指令");
        }
        let fingerprint = hex::encode(Sha256::digest(
            serde_json::to_vec(&(
                t,
                text,
                &images,
                &msg["submitMode"],
                &msg["model"],
                &msg["effort"],
                &msg["permissionMode"],
                &msg["serviceTier"],
            ))
            .map_err(|_| "invalid send")?,
        ));
        if let Some(i) = self.rows.iter().position(|x| x.id == id) {
            return if self.rows[i].fingerprint == fingerprint {
                Ok(self.ack(i, msg, true))
            } else {
                Err("消息编号已用于其他内容")
            };
        }
        if self.rows.len() >= 1024 || self.rows.iter().filter(|r| !r.terminal()).count() >= 64 {
            return Err("队列已满");
        }
        let mut row = Entry {
            id: id.into(),
            thread: t.into(),
            fingerprint,
            images,
            text: text.into(),
            edit: None,
            revision: 0,
            native: String::new(),
            phase: Adding,
            receipt: String::new(),
            created: now_ms() / 1000,
            started: 0,
            finished: 0,
            position: 0,
            target: String::new(),
            idle: false,
        };
        let entries = self.rpc.list(t).await?;
        if self.receipts.lookup(t, id, 0, "")?.is_some() {
            return Err("已存在原始回执，不重复发送");
        }
        if let Some((pos, v)) = row.find(&entries)? {
            if !row.matches(v, text) {
                return Err("队列内容冲突");
            }
            row.native = field(v, "id").into();
            row.phase = Queued;
            row.position = pos;
        }
        let duplicate = row.phase == Queued;
        if !duplicate && msg.get("expiresAt").is_some() {
            fresh(msg)?;
        }
        let i = self.rows.len();
        self.rows.push(row);
        self.save(i, true)?;
        if !duplicate {
            self.add(i).await?;
        }
        let confirmed = self.rows[i].phase == Queued;
        let _ = self.reconcile(t).await;
        // Only a newly acknowledged queue/add is eligible for one start.
        // Never synthesize eligibility after a reconnect, a lost RPC or reload.
        if self.allow_fast_start
            && !self.disabled
            && !duplicate
            && confirmed
            && self.rows[i].editable()
            && self.rows[i].idle
            && self.rows[i].position == 1
        {
            let expires = msg["expiresAt"].as_u64().unwrap_or(deadline).min(deadline);
            let _ = self
                .control(
                    i,
                    &json!({"type":"codex_queue_continue","expiresAt":expires}),
                )
                .await;
        }
        if self.disabled {
            return Err("队列持久化失败");
        }
        Ok(self.ack(i, msg, duplicate))
    }

    async fn add(&mut self, i: usize) -> Result<()> {
        let r = &self.rows[i];
        let args = json!({"threadId":r.thread,"clientUserMessageId":r.id,"input":input(&r.text,&r.images)});
        if let Ok(reply) = self.rpc.call("thread/queue/add", args).await {
            let v = &reply["queuedSubmission"];
            if r.matches(v, &r.text) {
                self.rows[i].native = field(v, "id").into();
                self.rows[i].phase = Queued;
                self.save(i, false)?;
            }
        }
        Ok(())
    }

    fn observe(&mut self, i: usize) -> Result<bool> {
        let row = &self.rows[i];
        if row.terminal() {
            return Ok(true);
        }
        let Some((turn, phase)) =
            self.receipts
                .lookup(&row.thread, &row.id, row.created, &row.receipt)?
        else {
            return Ok(false);
        };
        if phase != row.phase || row.receipt != turn {
            let row = &mut self.rows[i];
            row.receipt = turn;
            row.phase = phase;
            row.edit = None;
            if row.started == 0 {
                row.started = now_ms() / 1000;
            }
            if row.terminal() {
                row.finished = now_ms() / 1000;
            }
            self.save(i, false)?;
        }
        Ok(true)
    }
    async fn reconcile(&mut self, t: &str) -> Result<()> {
        let mut indices = Vec::new();
        for i in 0..self.rows.len() {
            if self.rows[i].thread == t && !self.observe(i)? && self.rows[i].phase != Running {
                indices.push(i);
            }
        }
        if indices.is_empty() {
            return Ok(());
        }
        let rows = self.rpc.list(t).await?;
        let status = self.rpc.status(t).await.unwrap_or_default();
        let active = if status == "active" {
            self.rpc.latest(t, "inProgress").await.unwrap_or_default()
        } else {
            String::new()
        };
        for i in indices {
            if self.observe(i)? {
                continue;
            }
            let r = &mut self.rows[i];
            let old = r.public();
            let prior = r.phase;
            r.position = 0;
            r.target.clear();
            r.idle = false;
            if let Ok(Some((position, v))) = r.find(&rows) {
                if r.phase == Editing && r.edit.as_deref().is_some_and(|e| r.matches(v, e)) {
                    r.text = r.edit.take().unwrap();
                    r.revision += 1;
                    r.phase = Queued;
                }
                if r.matches(v, &r.text) && matches!(r.phase, Adding | Queued) {
                    r.native = field(v, "id").into();
                    r.phase = Queued;
                    r.position = position;
                    r.idle = status == "idle";
                    r.target = active.clone();
                }
            }
            if r.phase != prior {
                self.save(i, false)?;
            } else if old != r.public() {
                self.notify(i);
            }
        }
        Ok(())
    }
    fn stage(&mut self, i: usize, phase: Phase) -> Result<()> {
        let r = &mut self.rows[i];
        r.phase = phase;
        r.position = 0;
        r.target.clear();
        r.idle = false;
        if r.terminal() {
            r.finished = now_ms() / 1000;
        }
        self.save(i, false)
    }
    async fn control(&mut self, i: usize, msg: &V) -> Result<()> {
        let op = field(msg, "type");
        let thread = self.rows[i].thread.clone();
        let t = &thread;
        fresh(msg)?;
        if self.observe(i)? {
            return Err("已有执行回执");
        }
        let entries = self.rpc.list(t).await?;
        let r = &self.rows[i];
        let found = r.find(&entries)?;
        if op == "codex_queue_continue" && msg["restoreQueuedItem"] == true {
            if r.phase != Detached || found.is_some() || self.observe(i)? {
                return Err("无法放回原队列");
            }
            fresh(msg)?;
            self.rows[i].native.clear();
            self.stage(i, Adding)?;
            return self.add(i).await;
        }
        let (pos, entry) = found.ok_or("原排队指令已变化")?;
        if !r.editable() || !r.matches(entry, &r.text) {
            return Err("正在核对或内容不符");
        }
        let native = r.native.clone();
        let client = r.id.clone();
        let args = json!({"threadId":t,"queuedSubmissionId":native});
        match op {
            "codex_queue_edit" => {
                let text = field(msg, "text").trim();
                if msg["textRevision"] != r.revision
                    || text.is_empty()
                    || text.chars().count() > 8000
                    || text.contains("[Starly 手机附件 · 本机路径，仅作资料]")
                    || text == r.text
                {
                    return Err("文字或版本无效");
                }
                let mut args = args;
                args["input"] = V::Array(input(text, &r.images));
                if self.observe(i)? {
                    return Err("已开始");
                }
                fresh(msg)?;
                self.rows[i].edit = Some(text.into());
                self.stage(i, Editing)?;
                let reply = self.rpc.call("thread/queue/update", args).await?;
                if !self.rows[i].matches(&reply["queuedSubmission"], text) {
                    return Err("修改待核对");
                }
                let row = &mut self.rows[i];
                row.text = text.into();
                row.revision += 1;
                row.edit = None;
                self.stage(i, Queued)
            }
            "codex_queue_cancel" => {
                if self.observe(i)? {
                    return Err("已开始");
                }
                fresh(msg)?;
                self.stage(i, Canceling)?;
                if self.rpc.call("thread/queue/delete", args).await?["deleted"] != true {
                    return Err("取消待核对");
                }
                self.stage(i, Canceled)
            }
            "codex_queue_continue" | "codex_queue_steer" => {
                let steer = op == "codex_queue_steer";
                let turn = field(msg, "turnId");
                let text = r.text.clone();
                if steer {
                    if !r.images.is_empty()
                        || !valid_id(turn)
                        || turn != r.target
                        || self.rpc.status(t).await? != "active"
                        || self.rpc.latest(t, "inProgress").await? != turn
                    {
                        return Err("引导目标已变化");
                    }
                } else {
                    if pos != 1 || !r.idle {
                        return Err("并非空闲队首");
                    }
                    self.rpc.can_start(t).await?;
                }
                let latest = self.rpc.list(t).await?;
                let (position, entry) = r.find(&latest)?.ok_or("原指令已变化")?;
                if (!steer && position != 1) || !r.matches(entry, &text) || self.observe(i)? {
                    return Err("原指令已变化");
                }
                fresh(msg)?;

                if steer {
                    self.stage(i, Taking)?;
                    if self.rpc.call("thread/queue/delete", args).await?["deleted"] != true {
                        return Err("移出待核对");
                    }
                    self.stage(i, Detached)?;
                    if self.rpc.status(t).await? != "active"
                        || self.rpc.latest(t, "inProgress").await? != turn
                        || self.observe(i)?
                    {
                        return Err("原轮次已变化");
                    }
                    fresh(msg)?;
                    self.stage(i, Steering)?;
                    let reply = self
                        .rpc
                        .call(
                            "turn/steer",
                            json!({"threadId":t,"expectedTurnId":turn,
                        "clientUserMessageId":client,"input":input(&text,&[])}),
                        )
                        .await?;
                    if reply["turnId"] != turn {
                        return Err("引导待核对");
                    }
                } else {
                    self.stage(i, Starting)?;
                    let result = self.rpc.call("thread/queue/start", args).await?;
                    if !valid_id(field(&result["turn"], "id"))
                        || result["turn"]["status"] != "inProgress"
                    {
                        return Err("启动待核对");
                    }
                }
                self.stage(i, Accepted)
            }
            _ => Err("不支持此操作"),
        }
    }
    async fn handle(&mut self, msg: V) -> Result<V> {
        let op = field(&msg, "type");
        let id = field(&msg, "id");
        let t = field(&msg, "threadId");
        let key = field(&msg, "queueId");
        if self.disabled {
            return Err("持久化失败，已停止处理");
        }
        if op == "codex_queue_snapshot_request" {
            return Ok(self.snapshot(id));
        }
        if op == "codex_queue_receipt_request" {
            if !valid_id(id) || !valid_id(key) || id == key {
                return Err("无效的回执请求");
            }
            let item = self.rows.iter().find(|r| r.thread == t && r.id == key);
            return Ok(
                json!({"type":"codex_queue_receipt","threadId":t,"queueId":key,"id":id,
                "status":if item.is_some(){"found"}else{"unknown"},"item":item.map(Entry::public),
                "queueEpoch":self.epoch,"queueRevision":self.revision}),
            );
        }
        if !valid_id(id) {
            return Err("缺少消息编号");
        }
        if matches!(op, "codex_send" | "codex_image_send") {
            return self.enqueue(&msg).await;
        }
        let i = self
            .rows
            .iter()
            .position(|r| r.id == key && r.thread == t)
            .ok_or("未知原指令")?;
        let result = self.control(i, &msg).await;
        let _ = self.reconcile(t).await;
        result?;
        if self.disabled {
            return Err("持久化失败");
        }
        Ok(self.ack(i, &msg, false))
    }
}

type Job = (V, oneshot::Sender<Result<V>>);
pub struct Queue {
    tx: mpsc::Sender<Job>,
}
impl Queue {
    pub fn start(
        folder: &Path,
        key: &[u8; 32],
        rpc: Rpc,
        allow_fast_start: bool,
        tx: Bus,
        paths: std::collections::HashMap<String, std::path::PathBuf>,
    ) -> Result<Self> {
        let (log, rows) = Journal::open(folder, key)?;
        if rows.iter().any(|r| !paths.contains_key(&r.thread)) {
            return Err("missing queue fixture");
        }
        let mut state = Store {
            allow_fast_start,
            rows,
            rpc,
            log,
            epoch: crate::node::random()?,
            revision: 1,
            tx,
            disabled: false,
            receipts: crate::receipts::Receipts::new(paths),
        };
        let (tx, mut jobs) = mpsc::channel::<Job>(8);
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "queue runtime")?;
        std::thread::Builder::new().name("native-queue".into()).spawn(move||rt.block_on(async move{
            let mut timer=tokio::time::interval(std::time::Duration::from_millis(1500));
            timer.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            let mut cursor=0;
            loop{
                tokio::select!{
                    job=jobs.recv()=>match job{
                        None=>break,
                        Some((msg,out))=>{let _=out.send(state.handle(msg).await);}
                    },
                    _=timer.tick()=>{
                        if state.disabled{continue;}
                        let threads:std::collections::BTreeSet<_>=state.rows.iter().filter(|r|!r.terminal()).map(|r|r.thread.clone()).collect();
                        if !threads.is_empty(){
                            let t=threads.iter().nth(cursor%threads.len()).unwrap();
                            let _=state.reconcile(t).await;
                            cursor+=1;
                        }
                    }
                }
            }
        })).map_err(|_|"queue worker")?;
        Ok(Self { tx })
    }
    pub async fn call(&self, msg: V) -> Result<V> {
        let (tx, rx) = oneshot::channel();
        self.tx.try_send((msg, tx)).map_err(|_| "队列繁忙")?;
        rx.await.map_err(|_| "队列已关闭")?
    }
}
