//! Original codex_queue.json schema, including immutable pre-edit signatures.
//! Row clones are cheap even for multi-photo submissions. No disk writes on
//! inspection, polling, receipt reads, state replays or idempotent retries.
use crate::{
    field, id, json, nonce, now,
    safe::{self, Stamp, R},
    thread_id, V,
};
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    io::BufReader,
    path::{Path, PathBuf},
    sync::Arc,
    time::{Duration, Instant},
};
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

pub(crate) const MISSING: &str = "排队任务不存在";
pub(crate) const CONFLICT: &str = "指令编号或内容冲突，请核对原消息；不会重发";
pub(crate) const UNLOADED: &str =
    "已入队，Codex 后台任务未加载；桌面打开不代表已就绪，可等待或取消";
pub(crate) const IDLE: &str = "已入队，等待 Codex 开始；可取消";
pub(crate) const ACTIVE: &str = "已入队，等待当前轮结束；可引导正在执行的轮次";
pub(crate) const ACCEPTED: &str = "已入队，Codex 已接受启动，正在同步执行记录";
pub(crate) const UNCERTAIN: &str = "已入队，启动结果待核对；不会重发或再次启动";
pub(crate) const ATTACH: &str = "[Starly 手机附件 · 本机路径，仅作资料]\n";
const BAD: &str = "发送队列格式不兼容、解密失败或已损坏；原文件已保留";
const INVALID: &str = "Codex 任务或消息内容无效";

#[derive(Default, Serialize, Deserialize, Clone, Copy, PartialEq, Eq, Debug)]
#[serde(rename_all = "snake_case")]
pub(crate) enum State {
    #[default]
    Queued,
    NativeSubmitting,
    NativeQueued,
    Running,
    WaitingUnlock,
    WaitingUser,
    Completed,
    Failed,
    Canceled,
    Unconfirmed,
    Delivered,
}
pub(crate) use State::*;
impl State {
    pub fn terminal(self) -> bool {
        matches!(
            self,
            Completed | Failed | Canceled | Unconfirmed | Delivered
        )
    }
    pub fn public(self) -> Self {
        if self == Delivered {
            Unconfirmed
        } else {
            self
        }
    }
    pub fn as_str(self) -> &'static str {
        match self {
            Queued => "queued",
            NativeSubmitting => "native_submitting",
            NativeQueued => "native_queued",
            Running => "running",
            WaitingUnlock => "waiting_unlock",
            WaitingUser => "waiting_user",
            Completed => "completed",
            Failed => "failed",
            Canceled => "canceled",
            Unconfirmed => "unconfirmed",
            Delivered => "delivered",
        }
    }
}

#[derive(Default, Serialize, Deserialize, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Phase {
    #[default]
    #[serde(rename = "")]
    None,
    Taking,
    Detached,
    Sending,
    Accepted,
}
#[derive(Serialize, Deserialize, Clone, PartialEq, Eq)]
#[serde(untagged)]
pub(crate) enum Images {
    One(String),
    Many(Vec<String>),
}
impl Default for Images {
    fn default() -> Self {
        Self::One(String::new())
    }
}
impl Images {
    pub fn urls(&self) -> &[String] {
        match self {
            Self::One(x) if x.is_empty() => &[],
            Self::One(x) => std::slice::from_ref(x),
            Self::Many(v) => v,
        }
    }
    fn parse(p: &V) -> R<Self> {
        let mut list = match p.get("images") {
            Some(V::Array(v)) if v.len() <= 9 => v
                .iter()
                .map(|x| x.as_str().ok_or(INVALID))
                .collect::<R<Vec<_>>>()?,
            Some(_) => return Err(INVALID),
            None => match p.get("imageData") {
                Some(V::String(s)) if s.is_empty() => vec![],
                Some(V::String(s)) => vec![s.as_str()],
                None => vec![],
                _ => return Err(INVALID),
            },
        };
        // ArkTS CodexWireMessage always carries imageTransferId:"" even on
        // plain text. A nonempty or malformed reference is still a hard stop.
        if list.is_empty()
            && (p.get("imageStageIds").is_some()
                || p.get("imageTransferId").is_some_and(|v| *v != "")
                || p.get("imageBatchCount").is_some())
        {
            return Err("预上传附件尚未解析");
        }
        let mut total = 0;
        for url in &list {
            let (prefix, data) = url.split_once(',').ok_or(INVALID)?;
            if !matches!(
                prefix,
                "data:image/jpeg;base64"
                    | "data:image/png;base64"
                    | "data:image/webp;base64"
                    | "data:image/gif;base64"
            ) || data.len() > 8 * 1024 * 1024
            {
                return Err("图片格式无效或大小超限");
            }
            let decoded = B64.decode(data).map_err(|_| INVALID)?;
            if decoded.is_empty() || decoded.len() > 6 * 1024 * 1024 {
                return Err(INVALID);
            }
            total += decoded.len();
            if total > 12 * 1024 * 1024 {
                return Err("单批图片总大小不得超过 12 MB");
            }
        }
        Ok(if list.len() <= 1 {
            Self::One(list.pop().unwrap_or_default().to_owned())
        } else {
            Self::Many(list.into_iter().map(str::to_owned).collect())
        })
    }
}
fn enter() -> String {
    "enter".into()
}
fn default_permission() -> String {
    "default".into()
}
fn background() -> String {
    "background".into()
}
fn one() -> u32 {
    1
}
#[derive(Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct Body {
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub image_data: Arc<Images>,
    #[serde(default = "enter")]
    pub submit_mode: String,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub effort: String,
    #[serde(default = "default_permission")]
    pub permission_mode: String,
    #[serde(default)]
    pub service_tier: String,
    #[serde(default = "background")]
    pub delivery_mode: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub queued_settings: Option<[String; 3]>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub original_text: Option<String>,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub text_revision: u64,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub pending_text: String,
}
fn is_zero(v: &u64) -> bool {
    *v == 0
}
impl Body {
    pub fn urls(&self) -> &[String] {
        self.image_data.urls()
    }
    pub fn native_input(&self, text: &str) -> V {
        let mut input = Vec::with_capacity(1 + self.urls().len());
        if !text.is_empty() {
            input.push(json!({"type":"text","text":text}))
        }
        input.extend(
            self.urls()
                .iter()
                .map(|url| json!({"type":"image","url":url})),
        );
        V::Array(input)
    }
    pub fn matches(&self, input: &V, text: &str) -> bool {
        let Some(parts) = input.as_array() else {
            return false;
        };
        let offset = usize::from(!text.is_empty());
        if parts.is_empty() || parts.len() != self.urls().len() + offset {
            return false;
        }
        if offset > 0 && (parts[0]["type"] != "text" || parts[0]["text"] != text) {
            return false;
        }
        parts[offset..]
            .iter()
            .zip(self.urls())
            .all(|(x, url)| x["type"] == "image" && x["url"] == url.as_str())
    }
    fn signature(&self, thread: &str) -> R<String> {
        // Explicit field order, even when another crate enables preserve_order:
        // Python json.dumps(sort_keys=True, ensure_ascii=False, separators=(',',':')).
        #[derive(Serialize)]
        #[serde(rename_all = "camelCase")]
        struct Original<'a> {
            delivery_mode: &'a str,
            effort: &'a str,
            image_data: &'a Images,
            model: &'a str,
            permission_mode: &'a str,
            service_tier: &'a str,
            submit_mode: &'a str,
            text: &'a str,
        }
        #[derive(Serialize)]
        struct Key<'a> {
            payload: Original<'a>,
            #[serde(rename = "threadId")]
            thread_id: &'a str,
        }
        let key = Key {
            thread_id: thread,
            payload: Original {
                delivery_mode: &self.delivery_mode,
                effort: &self.effort,
                image_data: &self.image_data,
                model: &self.model,
                permission_mode: &self.permission_mode,
                service_tier: &self.service_tier,
                submit_mode: &self.submit_mode,
                text: self.original_text.as_ref().unwrap_or(&self.text),
            },
        };
        let raw = Zeroizing::new(serde_json::to_vec(&key).map_err(|_| BAD)?);
        Ok(hex::encode(Sha256::digest(&raw[..])))
    }
}

#[derive(Default, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct Row {
    pub queue_id: String,
    pub thread_id: String,
    #[serde(default)]
    pub state: State,
    #[serde(default, rename = "nativeReceiptTurnId")]
    pub receipt: String,
    #[serde(default)]
    pub enqueued_at: u64,
    #[serde(default)]
    pub started_at: u64,
    #[serde(default)]
    pub completed_at: u64,
    #[serde(default)]
    pub error: String,
    #[serde(default, rename = "nativeDispatchPending")]
    pub pending: bool,
    #[serde(default, rename = "nativeUnsent")]
    pub unsent: bool,
    #[serde(default, rename = "nativeSteerPhase")]
    pub phase: Phase,
    #[serde(default, rename = "nativeSteerTurnId")]
    pub phase_turn: String,
    #[serde(rename = "payloadProtected")]
    sealed: Arc<str>,
    #[serde(skip)]
    pub body: Arc<Body>,
    #[serde(skip)]
    pub wake: bool,
    #[serde(skip)]
    pub waking: bool,
    #[serde(skip)]
    pub retry_after: Option<Instant>,
    #[serde(skip)]
    pub fast_until: Option<Instant>,
    #[serde(skip)]
    pub position: usize,
    #[serde(skip)]
    pub steer_turn: String,
    #[serde(skip)]
    pub settings_revision: u64,
    #[serde(skip)]
    pub dispatching: bool,
    #[serde(skip)]
    pub sample: Option<Instant>,
    #[serde(skip)]
    pub elapsed: Duration,
    // Optional non-native ACK, kept only while running. Older v1 readers
    // ignore this metadata; it never changes the protected request digest.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub background_turn: String,
    #[serde(skip)]
    pub probe_at: Option<Instant>,
    #[serde(skip)]
    pub steering_check: Option<Instant>,
}
impl Row {
    pub fn create(packet: &V) -> R<Self> {
        let get = |k: &str, d: &str| -> R<String> {
            match packet.get(k) {
                None => Ok(d.to_owned()),
                Some(V::String(s)) if s.chars().count() <= 256 => Ok(s.clone()),
                _ => Err(INVALID),
            }
        };
        let key = field(packet, "id");
        let thread = field(packet, "threadId");
        let text = field(packet, "text").trim();
        if !id(key) || !thread_id(thread) || text.chars().count() > 8000 {
            return Err(INVALID);
        }
        let images = Images::parse(packet)?;
        if images.urls().is_empty() && text.is_empty() {
            return Err(INVALID);
        }
        let body = Body {
            text: text.to_owned(),
            image_data: Arc::new(images),
            delivery_mode: get("deliveryMode", "background")?,
            submit_mode: get("submitMode", "enter")?,
            permission_mode: get("permissionMode", "default")?,
            model: get("model", "")?,
            effort: get("effort", "")?,
            service_tier: get("serviceTier", "")?,
            ..Body::default()
        };
        if !matches!(
            body.delivery_mode.as_str(),
            "native_queue" | "background" | "desktop" | "cdp"
        ) || !matches!(body.submit_mode.as_str(), "enter" | "ctrl_enter")
        {
            return Err(INVALID);
        }
        Ok(Self {
            queue_id: key.to_owned(),
            thread_id: thread.to_owned(),
            wake: body.delivery_mode == "native_queue",
            body: Arc::new(body),
            enqueued_at: now(),
            ..Self::default()
        })
    }
    fn load(&mut self) -> R<()> {
        let b: Body = serde_json::from_slice(&safe::decrypt(&self.sealed)?).map_err(|_| BAD)?;
        if self.state == Unconfirmed && !self.receipt.is_empty() {
            self.state = Delivered
        }
        if !id(&self.queue_id)
            || !id(&self.thread_id)
            || !matches!(
                b.delivery_mode.as_str(),
                "native_queue" | "background" | "desktop" | "cdp"
            )
            || matches!(&*b.image_data,Images::Many(v) if v.is_empty()||v.iter().any(String::is_empty))
            || (self.phase != Phase::None
                && (!matches!(self.state, WaitingUser | Running) || !id(&self.phase_turn)))
            || (self.state == Delivered && self.receipt.is_empty())
            || (!self.background_turn.is_empty()
                && (self.state != Running
                    || b.delivery_mode == "native_queue"
                    || !id(&self.background_turn)))
            || (!self.receipt.is_empty()
                && (!id(&self.receipt)
                    || b.delivery_mode != "native_queue"
                    || self.phase != Phase::None
                    || (!self.state.terminal() && self.state != Running)))
            || b.queued_settings.as_ref().is_some_and(|values| {
                b.delivery_mode != "background" || values.iter().any(|x| x.chars().count() > 96)
            })
            || (b.text_revision > 0) != b.original_text.is_some()
            || (!b.pending_text.is_empty() && b.delivery_mode != "native_queue")
        {
            return Err(BAD);
        }
        if self.enqueued_at == 0 {
            self.enqueued_at = now()
        }
        if self.phase == Phase::None {
            self.phase_turn.clear()
        }
        self.unsent &= self.state == WaitingUser;
        self.pending |= matches!(self.error.as_str(), ACCEPTED | UNCERTAIN);
        self.body = Arc::new(b);
        Ok(())
    }
    fn seal(&mut self) -> R<()> {
        if self.sealed.is_empty() {
            let raw = Zeroizing::new(serde_json::to_vec(&self.body).map_err(|_| BAD)?);
            self.sealed = safe::protect(&raw)?.into();
        }
        Ok(())
    }
    pub fn body_mut(&mut self) -> &mut Body {
        self.sealed = Arc::default();
        Arc::make_mut(&mut self.body)
    }
    pub fn native(&self) -> bool {
        self.body.delivery_mode == "native_queue"
    }
    pub fn referenced(&self) -> bool {
        !self.state.terminal()
            || self.state == Unconfirmed
            || self.phase != Phase::None
            || self.pending
            || !self.body.pending_text.is_empty()
    }
    pub fn can_retry(&self) -> bool {
        self.unsent
            && self.native()
            && self.state == WaitingUser
            && self.started_at == 0
            && self.receipt.is_empty()
            && self.phase == Phase::None
            && self.steer_turn.is_empty()
            && !self.pending
    }
    pub fn editable_settings(&self) -> bool {
        self.body.delivery_mode == "background"
            && self.state == Queued
            && self.started_at == 0
            && !self.dispatching
    }
    pub fn editable(&self) -> bool {
        !self.dispatching
            && !self.pending
            && self.phase == Phase::None
            && self.receipt.is_empty()
            && self.body.pending_text.is_empty()
            && self.sample.is_none()
            && (((self.state == Queued || self.state == WaitingUnlock && !self.native())
                && self.started_at == 0)
                || (self.native() && self.state == NativeQueued && self.position > 0))
    }
    pub fn can_continue(&self) -> bool {
        self.body.pending_text.is_empty()
            && self.native()
            && self.state == NativeQueued
            && self.position == 1
            && !self.pending
            && self.phase == Phase::None
            && matches!(self.error.as_str(), UNLOADED | IDLE)
    }
    pub fn steer_target(&self) -> &str {
        if self.native()
            && self.state == NativeQueued
            && !self.pending
            && self.phase == Phase::None
            && self.position > 0
            && self.body.urls().is_empty()
            && self.body.pending_text.is_empty()
        {
            &self.steer_turn
        } else {
            ""
        }
    }
    pub fn can_restore(&self) -> bool {
        self.native() && self.state == WaitingUser && self.phase == Phase::Detached
    }
    pub fn public(&self, local: usize) -> V {
        let b = &self.body;
        let images = b.urls().len();
        let mut v = json!({"queueId":self.queue_id,"threadId":self.thread_id,"text":b.text,"textRevision":b.text_revision,
            "hasImage":images>0,"imageCount":images,"deliveryMode":b.delivery_mode,"state":self.state.public(),
            "deliveryConfirmed":!self.receipt.is_empty(),"position":match self.state{Queued=>local,NativeQueued=>self.position,_=>0},
            "canContinue":self.can_continue(),"steerTurnId":self.steer_target(),"canRestoreToQueue":self.can_restore(),
            "canRetryNative":self.can_retry(),"enqueuedAt":self.enqueued_at,"startedAt":self.started_at,"completedAt":self.completed_at,
            "error":if images>0&&self.error==ACTIVE{"图片已入队，等待当前轮结束；可取消"}else{&self.error}});
        if self.editable() {
            v["canEditText"] = true.into()
        }
        if self.editable_settings() {
            v["canEditSettings"] = true.into()
        }
        if !self.receipt.is_empty() {
            v["receiptTurnId"] = self.receipt.clone().into()
        }
        if (self.sample.is_some() || !b.pending_text.is_empty())
            && matches!(self.state, NativeQueued | NativeSubmitting)
        {
            v["verifying"] = true.into()
        }
        v
    }
    pub fn backend(&self) -> V {
        let b = &self.body;
        let [model, effort, tier] = b
            .queued_settings
            .clone()
            .unwrap_or_else(|| [b.model.clone(), b.effort.clone(), b.service_tier.clone()]);
        json!({"queueId":self.queue_id,"threadId":self.thread_id,"text":b.text,"images":b.urls(),
            "submitMode":b.submit_mode,"model":model,"effort":effort,"serviceTier":tier,
            "permissionMode":b.permission_mode,"deliveryMode":b.delivery_mode})
    }
    pub fn transition(&mut self, to: State, error: &str) -> R<()> {
        let from = self.state;
        if (from.terminal() && from != to)
            || (to == Delivered && self.receipt.is_empty())
            || (!self.receipt.is_empty()
                && (!self.native()
                    || !matches!(to, Running | Completed | Delivered | Failed | Canceled)))
        {
            return Err(BAD);
        }
        self.unsent = false;
        self.retry_after = None;
        if to != Running {
            self.background_turn.clear();
        }
        if to == Queued || to.terminal() || !self.receipt.is_empty() {
            self.pending = false;
            self.phase = Phase::None;
            self.phase_turn.clear();
            self.steer_turn.clear();
            self.position = 0;
            self.sample = None;
            self.elapsed = Duration::ZERO;
            self.fast_until = None;
        }
        if to == Queued {
            self.started_at = 0;
            self.completed_at = 0
        } else if matches!(to, Running | NativeSubmitting) {
            if self.started_at == 0 {
                self.started_at = now()
            }
            self.completed_at = 0
        } else if to.terminal() && (from != to || self.completed_at == 0) {
            self.completed_at = now()
        }
        self.state = to;
        self.error = error.to_owned();
        if to.terminal() {
            self.wake = false;
            self.waking = false;
            self.body_pending_clear()
        }
        Ok(())
    }
    fn body_pending_clear(&mut self) {
        if !self.body.pending_text.is_empty() {
            self.body_mut().pending_text.clear()
        }
    }
    pub fn commit_text(&mut self, text: &str) -> R<()> {
        if !self.body.pending_text.is_empty()
            && text != self.body.pending_text
            && text != self.body.text
        {
            return Err(CONFLICT);
        }
        let b = self.body_mut();
        b.pending_text.clear();
        if text != b.text {
            if b.original_text.is_none() {
                b.original_text = Some(b.text.clone())
            }
            b.text = text.to_owned();
            b.text_revision = b.text_revision.checked_add(1).ok_or(BAD)?;
        }
        Ok(())
    }
    pub fn missing(&mut self, now: Instant) -> bool {
        if let Some(prev) = self.sample {
            let d = now.saturating_duration_since(prev);
            if d <= Duration::from_secs(5) {
                self.elapsed += d
            }
        }
        self.sample = Some(now);
        self.elapsed >= Duration::from_secs(20)
    }
}

#[derive(Serialize, Deserialize, Clone)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Tombstone {
    queue_id: String,
    thread_id: String,
    state: State,
    #[serde(default)]
    delivery_mode: String,
    #[serde(default)]
    enqueued_at: u64,
    #[serde(default)]
    native_receipt_turn_id: String,
    completed_at: u64,
    signature_protected: Arc<str>,
}
impl Tombstone {
    fn restore(&self) -> Row {
        let mut out = Row {
            queue_id: self.queue_id.clone(),
            thread_id: self.thread_id.clone(),
            receipt: self.native_receipt_turn_id.clone(),
            enqueued_at: self.enqueued_at,
            completed_at: self.completed_at,
            state: self.state,
            ..Row::default()
        };
        out.body_mut().delivery_mode = if self.delivery_mode.is_empty() && !out.receipt.is_empty() {
            "native_queue".to_owned()
        } else {
            self.delivery_mode.clone()
        };
        if !out.receipt.is_empty() && out.state == Unconfirmed {
            out.state = Delivered
        }
        out
    }
}
#[derive(Serialize, Deserialize, Clone, Default)]
#[serde(deny_unknown_fields)]
struct Disk {
    #[serde(default = "one")]
    version: u32,
    items: Vec<Row>,
    #[serde(default)]
    tombstones: Vec<Tombstone>,
}
pub(crate) struct Store {
    path: PathBuf,
    stamp: Option<Stamp>,
    disk: Disk,
    pub epoch: String,
    pub revision: u64,
}
impl Store {
    pub fn read(root: &Path) -> R<Self> {
        let path = root.join("codex_queue.json");
        let (mut disk, stamp) = if let Some((file, stamp)) = safe::open(&path)? {
            if stamp.1 > 4u64 * 1024 * 1024 * 1024 {
                return Err(BAD);
            }
            let mut reader = BufReader::with_capacity(256 * 1024, file);
            let raw: Disk = serde_json::from_reader(&mut reader).map_err(|_| BAD)?;
            (raw, Some(stamp))
        } else {
            (
                Disk {
                    version: 1,
                    ..Default::default()
                },
                None,
            )
        };
        if disk.version != 1 {
            return Err(BAD);
        }
        let mut keys = HashSet::new();
        for row in &mut disk.items {
            row.load()?;
            if !keys.insert(row.queue_id.clone()) {
                return Err(BAD);
            }
        }
        for t in &disk.tombstones {
            if !id(&t.queue_id)
                || !id(&t.thread_id)
                || !keys.insert(t.queue_id.clone())
                || !t.state.terminal()
                || t.completed_at == 0
                || (!t.native_receipt_turn_id.is_empty() && !id(&t.native_receipt_turn_id))
            {
                return Err(BAD);
            }
            let old = safe::decrypt(&t.signature_protected)?;
            if old.len() != 64
                || !old
                    .iter()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(b))
            {
                return Err(BAD);
            }
        }
        safe::unchanged(&path, stamp)?;
        Ok(Self {
            path,
            stamp,
            disk,
            epoch: nonce(),
            revision: 0,
        })
    }
    pub fn rows(&self) -> &[Row] {
        &self.disk.items
    }
    pub fn get(&self, key: &str) -> R<&Row> {
        self.rows()
            .iter()
            .find(|r| r.queue_id == key)
            .ok_or(MISSING)
    }
    pub fn in_flight(&self, thread: &str) -> Vec<String> {
        self.rows()
            .iter()
            .filter(|r| r.thread_id == thread && !r.state.terminal() && r.state != Running)
            .map(|r| r.queue_id.clone())
            .collect()
    }
    pub fn next(&self, thread: &str) -> Option<Row> {
        let iter = self
            .rows()
            .iter()
            .filter(|r| r.thread_id == thread && !r.state.terminal());
        if let Some(r) = iter
            .clone()
            .find(|r| !r.native() && matches!(r.state, Running | WaitingUnlock | WaitingUser))
        {
            return Some(r.clone());
        }
        let mut pending = false;
        for r in iter {
            if r.native() {
                if matches!(r.state, Queued | WaitingUser) {
                    return Some(r.clone());
                }
                if r.state == NativeSubmitting {
                    return None;
                }
                pending = true;
            } else {
                return (!pending).then(|| r.clone());
            }
        }
        None
    }
    fn save(&mut self, mut copy: Disk, finished: &str) -> R<()> {
        let cutoff = now().saturating_sub(7 * 24 * 60 * 60);
        copy.tombstones.retain(|t| t.completed_at >= cutoff);
        let mut terminal = copy
            .items
            .iter()
            .filter(|r| r.state.terminal())
            .collect::<Vec<_>>();
        let excess = terminal.len().saturating_sub(100);
        if excess > 0 {
            terminal.sort_by_key(|r| {
                (
                    r.queue_id == finished,
                    if r.completed_at > 0 {
                        r.completed_at
                    } else {
                        r.enqueued_at
                    },
                )
            });
            let mut remove = HashSet::new();
            for r in terminal.into_iter().take(excess) {
                remove.insert(r.queue_id.clone());
                let end = if r.completed_at > 0 {
                    r.completed_at
                } else {
                    r.enqueued_at
                };
                if end >= cutoff {
                    copy.tombstones.push(Tombstone {
                        queue_id: r.queue_id.clone(),
                        thread_id: r.thread_id.clone(),
                        state: r.state.public(),
                        delivery_mode: r.body.delivery_mode.clone(),
                        enqueued_at: r.enqueued_at,
                        completed_at: end,
                        native_receipt_turn_id: r.receipt.clone(),
                        signature_protected: safe::protect(
                            r.body.signature(&r.thread_id)?.as_bytes(),
                        )?
                        .into(),
                    })
                }
            }
            copy.items.retain(|r| !remove.contains(&r.queue_id));
        }
        for r in &mut copy.items {
            r.seal()?
        }
        let mut wire = copy.clone();
        for r in &mut wire.items {
            r.state = r.state.public()
        }
        self.stamp = Some(safe::save(&self.path, self.stamp, &wire)?);
        self.disk = copy;
        Ok(())
    }
    pub fn enqueue(&mut self, row: Row) -> R<(Row, bool)> {
        if let Ok(old) = self.get(&row.queue_id) {
            if old.thread_id != row.thread_id
                || old.body.signature(&old.thread_id)? != row.body.signature(&row.thread_id)?
            {
                return Err(CONFLICT);
            }
            return Ok((old.clone(), false));
        }
        if let Some(t) = self
            .disk
            .tombstones
            .iter()
            .find(|t| t.queue_id == row.queue_id)
        {
            let sig = safe::decrypt(&t.signature_protected)?;
            if t.thread_id != row.thread_id
                || !bool::from(sig[..].ct_eq(row.body.signature(&row.thread_id)?.as_bytes()))
            {
                return Err(CONFLICT);
            }
            let mut restored = t.restore();
            restored.body = row.body;
            return Ok((restored, false));
        }
        let mut next = self.disk.clone();
        next.items.push(row.clone());
        self.save(next, "")?;
        Ok((self.get(&row.queue_id)?.clone(), true))
    }
    pub fn update(&mut self, key: &str, change: impl FnOnce(&mut Row) -> R<()>) -> R<Row> {
        let index = self
            .disk
            .items
            .iter()
            .position(|r| r.queue_id == key)
            .ok_or(MISSING)?;
        let old = &self.disk.items[index];
        let mut row = old.clone();
        change(&mut row)?;
        if row.queue_id != old.queue_id
            || row.thread_id != old.thread_id
            || (!old.receipt.is_empty() && old.receipt != row.receipt)
        {
            return Err(BAD);
        }
        let same = old.state == row.state
            && old.receipt == row.receipt
            && old.background_turn == row.background_turn
            && old.started_at == row.started_at
            && old.completed_at == row.completed_at
            && old.error == row.error
            && old.pending == row.pending
            && old.unsent == row.unsent
            && old.phase == row.phase
            && old.phase_turn == row.phase_turn
            && Arc::ptr_eq(&old.body, &row.body);
        if same {
            self.disk.items[index] = row.clone();
            return Ok(row);
        }
        let mut next = self.disk.clone();
        next.items[index] = row;
        self.save(next, key)?;
        Ok(self.get(key)?.clone())
    }
    pub fn snapshot(&self) -> Vec<V> {
        let mut counts = HashMap::<&str, usize>::new();
        self.rows()
            .iter()
            .map(|r| {
                let p = counts.entry(r.thread_id.as_str()).or_default();
                if r.state == Queued {
                    *p += 1
                }
                r.public(*p)
            })
            .collect()
    }
    pub fn item(&self, row: &Row) -> V {
        let pos = if row.state == Queued {
            1 + self
                .rows()
                .iter()
                .take_while(|r| r.queue_id != row.queue_id)
                .filter(|r| r.thread_id == row.thread_id && r.state == Queued)
                .count()
        } else {
            0
        };
        row.public(pos)
    }
    pub fn events(&mut self, row: &Row, reason: &str) -> Vec<V> {
        let mut events = Vec::new();
        let mut pos = 0;
        for r in &self.disk.items {
            let primary = r.queue_id == row.queue_id;
            if r.thread_id != row.thread_id || (!primary && r.state.terminal()) {
                continue;
            }
            if r.state == Queued {
                pos += 1
            }
            self.revision += 1;
            events.push(json!({"type":"codex_queue_event","event":if primary{reason}else{"position_changed"},
                "queueEpoch":self.epoch,"queueRevision":self.revision,"item":r.public(pos)}))
        }
        events
    }
    pub fn receipt(&self, thread: &str, key: &str) -> V {
        if let Ok(r) = self.get(key) {
            return if r.thread_id == thread {
                self.item(r)
            } else {
                V::Null
            };
        }
        self.disk
            .tombstones
            .iter()
            .find(|t| t.queue_id == key && t.thread_id == thread)
            .map(|t| t.restore().public(0))
            .unwrap_or(V::Null)
    }
    pub fn pause_legacy(
        &mut self,
        initial: &HashSet<String>,
        verified: &HashMap<String, State>,
    ) -> R<Vec<String>> {
        let mut copy = self.disk.clone();
        let mut changed = Vec::new();
        for r in &mut copy.items {
            if !initial.contains(&r.queue_id) {
                continue;
            }
            if !r.native() && r.state == Running {
                match verified.get(&r.queue_id) {
                    Some(Completed) => r.transition(Completed, "")?,
                    Some(Canceled) => r.transition(Canceled, "")?,
                    _ => r.transition(Unconfirmed, "Bridge 已重启，先核对原指令，不会重发")?,
                }
                changed.push(r.queue_id.clone());
            } else if matches!(r.body.delivery_mode.as_str(), "desktop" | "cdp")
                && (r.state == Queued
                    || (r.state == WaitingUnlock && r.error != "电脑已锁屏，等待解锁"))
            {
                r.transition(
                    WaitingUser,
                    "Bridge 已重新启动，未确认此前发送；请先检查电脑，确认未发送后再重试",
                )?;
                changed.push(r.queue_id.clone());
            }
        }
        if !changed.is_empty() {
            self.save(copy, "")?
        }
        Ok(changed)
    }
}
pub fn inspect_queue(root: &Path) -> Result<V, String> {
    let store = Store::read(root)?;
    let mut counts = BTreeMap::<&str, usize>::new();
    let mut pending = 0;
    for row in store.rows() {
        *counts.entry(row.state.as_str()).or_default() += 1;
        if row.referenced() {
            pending += 1
        }
    }
    Ok(
        json!({"queue":counts,"pending":pending,"unconfirmed":counts.get("unconfirmed").copied().unwrap_or(0),"dedup":store.disk.tombstones.len()}),
    )
}
