//! A preupload is connection-bound, ordered and immutable. No data ever
//! reaches a queue before all fragments and the batch manifest verify.
use crate::{decode, digest, hex, integer, s, safe, Result, MAX, MIB, V};
use std::{collections::HashMap, time::Instant};
const CHUNK: usize = 256 * 1024;
pub const COUNT: usize = 9;
pub const BATCH: usize = 12 * MIB;
const SUPPORTED: &[&str] = &["image/jpeg", "image/png", "image/gif", "image/webp"];

pub fn inline(url: &str) -> Result<usize> {
    if url.len() > MAX.div_ceil(3) * 4 + 40 {
        return Err("图片数据超出大小限制");
    }
    let (mime, encoded) = url
        .strip_prefix("data:")
        .and_then(|v| v.split_once(";base64,"))
        .ok_or("图片数据格式无法识别")?;
    if !SUPPORTED.contains(&mime) {
        return Err("不支持此图片类型");
    }
    let raw = decode(encoded)?;
    if raw.is_empty() || raw.len() > MAX {
        return Err("图片大小须在 6 MB 以内");
    }
    Ok(raw.len())
}
struct Image {
    mime: String,
    digest: String,
    size: usize,
    encoded: String,
    next: usize,
    done: bool,
}
impl Image {
    fn url(&self) -> String {
        format!("data:{};base64,{}", self.mime, self.encoded)
    }
}
struct Batch {
    operation: String,
    total: usize,
    updated: Instant,
    images: Vec<Image>,
    claimed: bool,
    queued: bool,
}
struct Staged {
    image: Image,
    ready: Instant,
}
type Key = (String, String);
#[derive(Default)]
pub struct Images {
    active: HashMap<(bool, Key), Batch>,
    ready: HashMap<Key, Staged>,
}
impl Images {
    pub fn expire(&mut self) {
        self.active
            .retain(|_, b| b.updated.elapsed().as_secs() < 60);
        self.ready.retain(|_, r| r.ready.elapsed().as_secs() < 600)
    }
    pub fn clear(&mut self, owner: &str) {
        self.ready.retain(|k, _| k.0 != owner);
        self.active.retain(|k, _| k.1 .0 != owner)
    }
    pub fn release(&mut self, owner: &str, id: &str) {
        let key = (owner.into(), id.into());
        self.ready.remove(&key);
        self.active.remove(&(true, key));
    }
    pub fn add(&mut self, owner: &str, p: &V, staged: bool) -> Result<bool> {
        self.expire();
        let key = s(p, "transferId");
        if !safe(key, 256) || key != s(p, "originalRequestId") {
            return Err("图片传输编号不匹配");
        }
        let operation = p
            .get("originalOperation")
            .map(|v| v.as_str().unwrap_or(""))
            .unwrap_or(if staged {
                "codex_image_stage"
            } else {
                "codex_image_send"
            });
        let allowed = if staged {
            operation == "codex_image_stage"
                && p.get("imageBatchCount").is_none()
                && p.get("imageBatchIndex").is_none()
        } else {
            matches!(operation, "codex_image_send" | "codex_create")
        };
        let mime = s(p, "imageMimeType").to_ascii_lowercase();
        let hash = s(p, "sha256").to_ascii_lowercase();
        let size = integer(p, "imageBytes", MAX as u64)? as usize;
        let at = integer(p, "chunkIndex", 32)? as usize;
        let count = integer(p, "chunkCount", 32)? as usize;
        let chars = size.div_ceil(3) * 4;
        let total = p
            .get("imageBatchCount")
            .map_or(Ok(1), |_| integer(p, "imageBatchCount", COUNT as u64))?
            as usize;
        let position = p
            .get("imageBatchIndex")
            .map_or(Ok(0), |_| integer(p, "imageBatchIndex", COUNT as u64))?
            as usize;
        let k = (owner.to_owned(), key.to_owned());
        let bk = (staged, k.clone());
        if !allowed
            || !SUPPORTED.contains(&mime.as_str())
            || !hex(&hash, 64)
            || size == 0
            || total == 0
            || position >= total
            || (!staged && total == 1 && count < 2)
            || count != chars.div_ceil(CHUNK)
            || at >= count
        {
            self.active.remove(&bk);
            return Err("图片分块信息无效");
        }
        let data = s(p, "data");
        let expected = CHUNK.min(chars - at * CHUNK);
        if data.len() != expected
            || !data.is_ascii()
            || data
                .bytes()
                .any(|b| !(b.is_ascii_alphanumeric() || matches!(b, b'+' | b'/' | b'=')))
            || (at + 1 < count && data.contains('='))
        {
            self.active.remove(&bk);
            return Err("图片分块长度或编码无效");
        }
        let identical = |img: &Image| img.size == size && img.digest == hash && img.mime == mime;
        let offset = at * CHUNK;
        let prior = |img: &Image| img.encoded.get(offset..offset + expected) == Some(data);
        if let Some(completed) = self.ready.get(&k).filter(|_| staged) {
            if !identical(&completed.image) || !prior(&completed.image) {
                return Err("已完成的预上传图片不一致");
            }
            return Ok(true);
        }
        if !self.active.contains_key(&bk) {
            if position != 0 || at != 0 {
                return Err("图片分块缺失，请重试");
            }
            let full = self.active.len() >= 4;
            self.active
                .retain(|(_, key), b| !(b.queued && (full || key.0 == owner)));
            if self.active.len() >= 4
                || self.active.keys().filter(|key| key.1 .0 == owner).count() >= 2
            {
                return Err("图片分块队列已满");
            }
            self.active.insert(
                bk.clone(),
                Batch {
                    operation: operation.into(),
                    total,
                    images: Vec::new(),
                    updated: Instant::now(),
                    claimed: false,
                    queued: false,
                },
            );
        }
        let b = self.active.get_mut(&bk).unwrap();
        if b.claimed {
            return Err("新任务已提交或状态待确认，请先检查任务列表");
        }
        if b.total != total || b.operation != operation {
            return Err("图片组信息不一致");
        }
        if position >= b.images.len() {
            if position > b.images.len() || at > 0 || b.images.last().is_some_and(|i| !i.done) {
                return Err("图片分块缺失，请重试");
            }
            if b.images.iter().map(|i| i.size).sum::<usize>() + size > BATCH {
                self.active.remove(&bk);
                return Err("图片合计不能超过 12 MB");
            }
            b.images.push(Image {
                mime: mime.clone(),
                digest: hash.clone(),
                size,
                encoded: String::new(),
                next: 0,
                done: false,
            });
        }
        b.updated = Instant::now();
        let img = &mut b.images[position];
        let last = position + 1 == total && at + 1 == count;
        if !identical(img) || at > img.next || (at < img.next && !prior(img)) {
            self.active.remove(&bk);
            return Err("图片分块信息或内容不一致");
        }
        if at < img.next {
            return Ok(last && img.done);
        }
        img.encoded.push_str(data);
        img.next += 1;
        if img.next == count {
            if !decode(&img.encoded)
                .is_ok_and(|bytes| bytes.len() == size && digest(&bytes) == hash)
            {
                self.active.remove(&bk);
                return Err("图片完整性校验失败");
            }
            img.done = true;
        }
        if staged && last {
            let mut completed = self.active.remove(&bk).unwrap();
            let own = self.ready.iter().filter(|(key, _)| key.0 == owner);
            if self.ready.len() >= 8 * COUNT
                || own.clone().count() >= 3 * COUNT
                || own.map(|(_, v)| v.image.size).sum::<usize>() + size > 2 * BATCH
                || self.ready.values().map(|v| v.image.size).sum::<usize>() + size > 5 * BATCH
            {
                return Err("电脑暂存空间不足，请移除未使用的图片再重试");
            }
            self.ready.insert(
                k,
                Staged {
                    image: completed.images.remove(0),
                    ready: Instant::now(),
                },
            );
        }
        Ok(last)
    }
    pub fn resolve(&mut self, owner: &str, ids: &[String], consume: bool) -> Result<Vec<String>> {
        self.expire();
        let mut total = 0;
        let mut out = Vec::new();
        for id in ids {
            let ready = self
                .ready
                .get(&(owner.into(), id.clone()))
                .ok_or("预上传图片已过期，请重新上传")?;
            total += ready.image.size;
            if total > BATCH {
                return Err("图片合计不能超过 12 MB");
            }
            out.push(ready.image.url());
        }
        if consume {
            for id in ids {
                self.release(owner, id)
            }
        }
        Ok(out)
    }
    pub fn chunked(&mut self, owner: &str, p: &V) -> Result<Vec<String>> {
        self.expire();
        let operation = s(p, "type");
        let transfer = s(p, "imageTransferId");
        if transfer.is_empty() || s(p, "id") != transfer {
            return Err("图片传输编号不匹配");
        }
        let b = self
            .active
            .get_mut(&(false, (owner.into(), transfer.into())))
            .ok_or("图片传输尚未完成，请重新选择并发送")?;
        if b.images.len() != b.total || !b.images.iter().all(|img| img.done) {
            return Err("图片传输尚未完成，请重新选择并发送");
        }
        if b.claimed || b.operation != operation {
            return Err("图片传输用途不匹配或新任务已提交");
        }
        if p.get("imageBatchCount")
            .map_or(Ok(1), |_| integer(p, "imageBatchCount", COUNT as u64))?
            != b.total as u64
        {
            return Err("图片数量不匹配");
        }
        b.updated = Instant::now();
        b.claimed = operation == "codex_create";
        b.queued = !b.claimed;
        Ok(b.images.iter().map(Image::url).collect())
    }
}
