use crate::{
    b64,
    frames::{self, Frames},
    hex,
    images::{self, Images},
    integer, json, lock,
    resources::{self, Resources},
    s, safe,
    stages::Stages,
    Result, Signer, V,
};
use hmac::{Hmac, Mac};
use sha2::Sha256;
use std::{
    collections::{HashMap, HashSet},
    future::Future,
    path::PathBuf,
    pin::Pin,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex,
    },
    time::Duration,
};
use tokio::{
    sync::{mpsc, Semaphore},
    task::spawn_blocking,
    time::timeout,
};
pub type Protected =
    Arc<dyn Fn() -> Pin<Box<dyn Future<Output = Vec<String>> + Send>> + Send + Sync>;
pub type Restore =
    Arc<dyn Fn(String, String, String) -> Pin<Box<dyn Future<Output = bool> + Send>> + Send + Sync>;
type Output = mpsc::Sender<(String, V)>;
pub fn handles(kind: &str) -> bool {
    matches!(
        kind,
        "codex_file_stage"
            | "codex_image_stage"
            | "codex_image_chunk"
            | "codex_image_release"
            | "codex_resource_request"
            | "codex_resource_read_cancel"
    )
}
#[derive(Clone)]
struct Peer {
    device: String,
    public: bool,
    verified: bool,
    epoch: String,
}
#[derive(Default)]
struct Auth {
    peers: HashMap<String, Peer>,
    requests: HashMap<(String, String), u64>,
}
struct Inner {
    counter: AtomicU64,
    auth: Mutex<Auth>,
    images: Arc<Mutex<Images>>,
    files: Arc<Mutex<Stages>>,
    registry: Arc<Resources>,
    frames: Arc<Mutex<Frames>>,
    sign: Signer,
    protected: Mutex<Option<Protected>>,
    restore: Mutex<Option<Restore>>,
    channel: Output,
    resources: Arc<Semaphore>,
    uploads: Semaphore,
}
#[derive(Clone)]
pub struct Service(Arc<Inner>);
const AUTH: &str = "请先核验当前设备的配对连接";
impl Service {
    pub fn new(home: PathBuf, data: PathBuf, token: String, channel: Output) -> Self {
        let signer = Arc::new(move |identity: &[u8]| {
            if token.is_empty() {
                return String::new();
            }
            let mut h =
                Hmac::<Sha256>::new_from_slice(token.as_bytes()).expect("any HMAC key length");
            h.update(identity);
            format!("{:x}", h.finalize().into_bytes())[..32].into()
        });
        Self::with_signer(home, data, signer, channel)
    }
    pub fn with_signer(home: PathBuf, data: PathBuf, signer: Signer, channel: Output) -> Self {
        let service = Self(Arc::new(Inner {
            counter: AtomicU64::new(1),
            auth: Mutex::default(),
            images: Arc::default(),
            files: Arc::new(Mutex::new(Stages(data.clone()))),
            registry: Arc::new(Resources::new(home, data, signer.clone())),
            frames: Arc::default(),
            sign: signer,
            protected: Mutex::default(),
            restore: Mutex::default(),
            channel,
            resources: Arc::new(Semaphore::new(3)),
            uploads: Semaphore::new(6),
        }));
        let store = Arc::downgrade(&service.0.images);
        if let Ok(rt) = tokio::runtime::Handle::try_current() {
            rt.spawn(async move {
                loop {
                    tokio::time::sleep(Duration::from_secs(30)).await;
                    let Some(cache) = store.upgrade() else { break };
                    let _ = spawn_blocking(move || lock(&cache).expire()).await;
                }
            });
        }
        service
    }
    pub fn resource_mapper(&self) -> Arc<dyn Fn(&str, V) -> Option<V> + Send + Sync> {
        let book = self.0.registry.clone();
        let images = self.0.frames.clone();
        let signer = self.0.sign.clone();
        Arc::new(move |thread, raw| {
            if raw["kind"] == "embeddedPreview" {
                let source = frames::prepare(&images, &signer, thread, s(&raw, "source"))?;
                return Some(json!({"_inlineImage":source}));
            }
            book.register(thread, raw)
        })
    }
    pub fn frame_mapper(&self) -> Arc<dyn Fn(V) -> V + Send + Sync> {
        let frames = self.0.frames.clone();
        let sign = self.0.sign.clone();
        Arc::new(move |data| frames::project(&frames, &sign, data))
    }
    pub fn set_protected_files(&self, cb: Protected) {
        *lock(&self.0.protected) = Some(cb)
    }
    pub fn set_restore(&self, cb: Restore) {
        *lock(&self.0.restore) = Some(cb)
    }
    fn next(&self) -> u64 {
        self.0.counter.fetch_add(1, Ordering::Relaxed)
    }
    pub fn set_peer(&self, key: &str, device: &str, verified: bool, public: bool) {
        if !safe(key, 256) || !safe(device, 256) {
            self.disconnect(key);
            return;
        }
        let mut auth = lock(&self.0.auth);
        if auth
            .peers
            .get(key)
            .is_some_and(|p| p.device == device && p.public == public && p.verified == verified)
        {
            return;
        }
        let old = auth.peers.insert(
            key.to_owned(),
            Peer {
                device: device.into(),
                verified,
                public,
                epoch: self.next().to_string(),
            },
        );
        auth.requests.retain(|(k, _), _| k != key);
        drop(auth);
        if let Some(p) = old {
            self.drop_scratch(p.epoch)
        }
    }
    fn drop_scratch(&self, epoch: String) {
        let images = self.0.images.clone();
        if let Ok(runtime) = tokio::runtime::Handle::try_current() {
            runtime.spawn_blocking(move || lock(&images).clear(&epoch));
        } else {
            lock(&images).clear(&epoch)
        }
    }
    pub fn disconnect(&self, key: &str) {
        let mut auth = lock(&self.0.auth);
        let peer = auth.peers.remove(key);
        auth.requests.retain(|(k, _), _| k != key);
        drop(auth);
        if let Some(p) = peer {
            self.drop_scratch(p.epoch)
        }
    }
    fn same(&self, key: &str, p: &Peer) -> bool {
        lock(&self.0.auth)
            .peers
            .get(key)
            .is_some_and(|entry| entry.epoch == p.epoch)
    }
    async fn send(&self, key: &str, peer: &Peer, out: V, ticket: Option<u64>) -> bool {
        let Ok(Ok(slot)) = timeout(Duration::from_secs(4), self.0.channel.reserve()).await else {
            return false;
        };
        let auth = lock(&self.0.auth);
        if !auth.peers.get(key).is_some_and(|p| p.epoch == peer.epoch) {
            return false;
        }
        if let Some(seq) = ticket {
            if auth.requests.get(&(key.into(), s(&out, "id").into())) != Some(&seq) {
                return false;
            }
        }
        slot.send((key.into(), out));
        true
    }
    pub async fn handle(&self, key: &str, p: V) -> bool {
        let kind = s(&p, "type");
        if !handles(kind) {
            return false;
        }
        let Some(peer) = lock(&self.0.auth).peers.get(key).cloned() else {
            return true;
        };
        if kind == "codex_resource_read_cancel" {
            lock(&self.0.auth)
                .requests
                .remove(&(key.into(), s(&p, "originalRequestId").into()));
            return true;
        }
        if kind == "codex_resource_request" {
            self.read(key, &peer, p).await;
            return true;
        }
        let id = if kind == "codex_image_chunk" {
            s(&p, "originalRequestId")
        } else if kind == "codex_image_stage" {
            s(&p, "transferId")
        } else {
            s(&p, "id")
        };
        let req = id.chars().take(256).collect::<String>();
        let op = if kind == "codex_image_chunk" {
            if p["originalOperation"] == "codex_create" {
                "codex_create"
            } else {
                "codex_image_send"
            }
        } else {
            kind
        };
        let operation = op.to_owned();
        let result = if let Ok(_permit) = self.0.uploads.try_acquire() {
            self.upload(key, &peer, p).await
        } else {
            Err("附件上传繁忙，请重试")
        };
        if let Some(out) = result.unwrap_or_else(|reason| {
            Some(json!({"type":"error","id":req,"operation":operation,"message":reason}))
        }) {
            self.send(key, &peer, out, None).await;
        }
        true
    }
    async fn upload(&self, key: &str, peer: &Peer, p: V) -> Result<Option<V>> {
        if p["type"] == "codex_file_stage" {
            if !safe(s(&p, "id"), 160) {
                return Ok(None);
            }
            let mut ack = json!({"type":"codex_file_ack","id":p["id"],"ok":false,"action":s(&p,"action").chars().take(8).collect::<String>(),"transferId":s(&p,"transferId").chars().take(96).collect::<String>()});
            if !peer.verified {
                ack["error"] = AUTH.into();
                return Ok(Some(ack));
            }
            let protected = lock(&self.0.protected).clone();
            let keep = if let Some(list) = protected.filter(|_| p["action"] == "begin") {
                timeout(Duration::from_secs(2), list()).await.ok()
            } else {
                None
            };
            if !self.same(key, peer) {
                return Ok(None);
            }
            let (device, public, files) = (peer.device.clone(), peer.public, self.0.files.clone());
            match spawn_blocking(move || lock(&files).handle(&device, public, &p, keep.as_deref()))
                .await
                .map_err(|_| "电脑保存文件失败")?
            {
                Ok(offset) => {
                    ack["ok"] = true.into();
                    ack["offset"] = offset.into()
                }
                Err(reason) => ack["error"] = reason.into(),
            }
            return Ok(Some(ack));
        }
        if !peer.verified {
            return Err(AUTH);
        }
        let epoch = peer.epoch.clone();
        let cache = self.0.images.clone();
        spawn_blocking(move||{
            let mut images=lock(&cache);
            if p["type"]=="codex_image_release"{images.release(&epoch,s(&p,"transferId"));return Ok(None)}
            let staged=p["type"]=="codex_image_stage";
            let done=images.add(&epoch,&p,staged)?;
            if staged{
                Ok(Some(json!({"type":if done{"codex_image_ready"}else{"codex_image_progress"},
                    "operation":"codex_image_stage","id":p["transferId"],"chunkIndex":p["chunkIndex"],"chunkCount":p["chunkCount"]})))
            }else if done{
                Ok(Some(json!({"type":"codex_image_ready","id":p["originalRequestId"],"operation":p.get("originalOperation").and_then(V::as_str).unwrap_or("codex_image_send"),"imageBatchCount":p.get("imageBatchCount").and_then(V::as_u64).unwrap_or(1)})))
            }else{Ok(None)}
        }).await.map_err(|_|"图片传输失败")?
    }
}

impl Service {
    pub async fn resolve_send(&self, key: &str, packet: V) -> std::result::Result<V, String> {
        let auth = lock(&self.0.auth).peers.get(key).cloned().ok_or(AUTH)?;
        if !auth.verified {
            return Err(AUTH.into());
        }
        let _permit = self
            .0
            .uploads
            .try_acquire()
            .map_err(|_| "附件处理繁忙，请重试")?;
        let inner = self.0.clone();
        let data = auth.clone();
        let result = spawn_blocking(move || resolve(&inner, &data, packet))
            .await
            .map_err(|_| "附件解析失败")??;
        if !self.same(key, &auth) {
            return Err("连接已切换".into());
        }
        Ok(result)
    }
    async fn read(&self, key: &str, peer: &Peer, p: V) {
        let id = s(&p, "id");
        let resource = s(&p, "resourceId");
        let request = (key.to_owned(), id.to_owned());
        let ticket = self.next();
        let registered = {
            let mut state = lock(&self.0.auth);
            if state.requests.len() >= 24 || !safe(id, 160) {
                false
            } else {
                state.requests.insert(request.clone(), ticket);
                true
            }
        };
        let op = "codex_resource_request";
        let answer = if !peer.verified {
            Err(AUTH)
        } else if !registered {
            Err("附件读取队列繁忙，请稍后重试")
        } else if !hex(resource, 32) {
            Err("附件编号无效")
        } else {
            self.read_content(key, peer, p.clone()).await
        };
        let packets = match answer {
            Ok(payload) => payload,
            Err(error) => vec![json!({"type":"error","message":error})],
        };
        for mut out in packets {
            out["id"] = id.chars().take(160).collect::<String>().into();
            out["operation"] = op.into();
            out["resourceId"] = resource.chars().take(32).collect::<String>().into();
            if !self
                .send(key, peer, out, registered.then_some(ticket))
                .await
            {
                break;
            }
            tokio::task::yield_now().await;
        }
        let mut state = lock(&self.0.auth);
        if state.requests.get(&request) == Some(&ticket) {
            state.requests.remove(&request);
        }
    }
    async fn read_content(&self, key: &str, peer: &Peer, p: V) -> Result<Vec<V>> {
        let permit = timeout(
            Duration::from_secs(4),
            self.0.resources.clone().acquire_owned(),
        )
        .await
        .map_err(|_| "等待预览超时")?
        .map_err(|_| "预览服务已停止")?;
        if !self.same(key, peer) {
            return Err(AUTH);
        }
        if p["previewMode"] == "inlineFrame" {
            let mut result = lock(&self.0.frames).read(&p);
            if result.is_err()
                && p["resourceId"] == p["version"]
                && safe(s(&p, "frameMessageId"), 256)
                && safe(s(&p, "threadId"), 160)
            {
                let callback = lock(&self.0.restore).clone();
                if let Some(restore) = callback {
                    let task = restore(
                        key.to_owned(),
                        s(&p, "threadId").into(),
                        s(&p, "frameMessageId").into(),
                    );
                    if timeout(Duration::from_secs(3), task).await.unwrap_or(false) {
                        result = lock(&self.0.frames).read(&p)
                    }
                }
            }
            let mut data = result?;
            data["type"] = "codex_resource".into();
            return Ok(vec![data]);
        }
        let book = self.0.registry.clone();
        let task = spawn_blocking(move || {
            let _permit = permit;
            match book.read(&p)? {
                resources::Reply::Preview(mut value) => {
                    value["type"] = "codex_resource".into();
                    Ok(vec![value])
                }
                resources::Reply::File { bytes, mime, name } => {
                    const CHUNK: usize = 192 * 1024;
                    let mut base = json!({"type":"codex_resource","mimeType":mime,"name":name,"size":bytes.len()});
                    if p["acceptResourceChunks"] != true
                        || !mime.starts_with("image/")
                        || bytes.len() <= CHUNK
                    {
                        base["data"] = b64(&bytes).into();
                        return Ok(vec![base]);
                    }
                    base["type"] = "codex_resource_chunk".into();
                    base["sha256"] = crate::digest(&bytes).into();
                    base["count"] = bytes.len().div_ceil(CHUNK).into();
                    Ok(bytes
                        .chunks(CHUNK)
                        .enumerate()
                        .map(|(i, data)| {
                            let mut one = base.clone();
                            one["data"] = b64(data).into();
                            one["index"] = i.into();
                            one
                        })
                        .collect::<Vec<_>>())
                }
            }
        });
        timeout(Duration::from_secs(12), task)
            .await
            .map_err(|_| "电脑附件预览超时")?
            .map_err(|_| "附件处理失败")?
    }
}
fn resolve(inner: &Inner, owner: &Peer, mut p: V) -> Result<V> {
    if !matches!(
        s(&p, "type"),
        "codex_send" | "codex_create" | "codex_image_send"
    ) || !safe(s(&p, "id"), 256)
    {
        return Err("无效的指令");
    }
    if p.get("images").is_some()
        || p.get("imageData").is_some_and(|v| !v.is_string())
        || p.get("imageTransferId").is_some_and(|v| !v.is_string())
    {
        return Err("图片数据格式无效");
    }
    let inline = s(&p, "imageData").trim();
    let transfer = s(&p, "imageTransferId");
    let creating = p["type"] == "codex_create";
    let mut text = s(&p, "text").trim().to_owned();
    let mut attached = false;
    let photos = if let Some(staged) = p.get("imageStageIds") {
        let ids = staged.as_array().ok_or("预上传附件清单无效")?;
        let count = integer(&p, "imageBatchCount", images::COUNT as u64)? as usize;
        if !inline.is_empty() || !transfer.is_empty() || ids.is_empty() || count != ids.len() {
            return Err("预上传附件清单不完整");
        }
        let mut names = HashSet::new();
        let mut files = Vec::new();
        let mut pictures = Vec::new();
        for item in ids {
            let id = item
                .as_str()
                .filter(|name| safe(name, 256) && names.insert(*name))
                .ok_or("附件清单有重复或无效编号")?;
            if id.starts_with("file-v1-") {
                files.push(id.to_owned())
            } else {
                pictures.push(id.to_owned())
            }
        }
        if !files.is_empty() {
            let manifest = lock(&inner.files).resolve(&owner.device, owner.public, &files)?;
            if !text.is_empty() {
                text.push_str("\n\n")
            }
            text.push_str(&manifest);
            attached = true;
        }
        if text.chars().count() > 8000 {
            return Err("加上附件路径后指令过长，请缩短正文");
        }
        lock(&inner.images).resolve(&owner.epoch, &pictures, creating)?
    } else if !transfer.is_empty() {
        if !inline.is_empty() {
            return Err("图片数据格式无效");
        }
        lock(&inner.images).chunked(&owner.epoch, &p)?
    } else {
        if p.get("imageBatchCount").is_some() {
            return Err("图片组尚未完成传输");
        }
        if inline.is_empty() {
            vec![]
        } else {
            images::inline(inline)?;
            vec![inline.to_owned()]
        }
    };
    if photos.is_empty() && !attached && p["type"] == "codex_image_send" {
        return Err("未收到图片或文件");
    }
    if text.chars().count() > 8000 {
        return Err("指令过长，请缩短正文");
    }
    let obj = p.as_object_mut().ok_or("无效的发送请求")?;
    for field in [
        "imageStageIds",
        "imageTransferId",
        "imageData",
        "imageBatchCount",
        "imageBatchIndex",
        "imageMimeType",
        "imageBytes",
    ] {
        obj.remove(field);
    }
    obj.insert("images".into(), photos.into());
    obj.insert("text".into(), text.into());
    Ok(p)
}
