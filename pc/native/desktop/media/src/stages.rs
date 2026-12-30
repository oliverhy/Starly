//! Byte-compatible Starly phone_attachments layout. Uploads are never
//! executable and the transmitting device never provides a platform path.
use crate::{
    decode, digest,
    disk::{self, Dir, Source, Stamp},
    hex, integer, json, s, Result, MIB, V,
};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{Read, Seek, SeekFrom, Write},
    os::windows::fs::OpenOptionsExt,
    path::{Path, PathBuf},
    time::SystemTime,
};
use windows_sys::Win32::Storage::FileSystem::{FILE_FLAG_OPEN_REPARSE_POINT, FILE_SHARE_READ};
const LAN: u64 = 1024 * MIB as u64;
const WAN: u64 = 200 * MIB as u64;
const CHUNK: usize = 384 * 1024;
const ERROR: &str = "附件保存失败，请检查磁盘空间或重新上传";
const INVALID: &str = "附件不存在或信息无效，请重试";
const VIDEO: &str = "mp4 mov m4v webm mkv avi 3gp";
const TYPES:&str="pdf doc docx docm xls xlsx xlsm csv tsv ppt pptx odt ods odp rtf pages numbers key zip 7z rar tar gz bz2 xz tgz txt md rst log json json5 jsonl xml yaml yml toml ini sql py js cjs mjs jsx ts tsx ets dart kt java swift rs go rb php cs cpp cxx h hpp c cc css html htm scss vue svelte sh ps1 lua diff patch ipynb tex gradle properties proto mp3 aac wav m4a ogg flac jpg jpeg png gif bmp webp heic heif tif tiff svg";
fn folder(root: &Path, owner: &str, id: &str) -> Result<PathBuf> {
    let tail = id.strip_prefix("file-v1-").ok_or("无效的附件编号")?;
    if owner.is_empty()
        || !(12..=80).contains(&tail.len())
        || !tail
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
    {
        return Err("无效的附件编号");
    }
    Ok(root.join(format!(
        "{}-{}",
        &digest(owner.as_bytes())[..20],
        &digest(id.as_bytes())[..32]
    )))
}
fn limit(public: bool) -> u64 {
    if public {
        WAN
    } else {
        LAN
    }
}
fn video(ext: &str) -> bool {
    VIDEO.split_whitespace().any(|e| e == ext)
}
fn stored(name: &str) -> Result<String> {
    if name.is_empty() || name.chars().count() > 220 || name.contains(['/', ':', '\\']) {
        return Err("附件名称无效");
    }
    let (stem, raw) = name.rsplit_once('.').ok_or("需要文件扩展名")?;
    let ext = raw.to_ascii_lowercase();
    if stem.is_empty() || (!video(&ext) && !TYPES.split_whitespace().any(|s| s == ext)) {
        return Err("不支持此文件类型，请先压缩成 ZIP");
    }
    let clean = stem
        .chars()
        .map(|c| {
            if c.is_alphanumeric() || matches!(c, '.' | ' ' | '-' | '_') {
                c
            } else {
                '_'
            }
        })
        .collect::<String>();
    let kept = clean
        .trim_matches([' ', '.'])
        .chars()
        .take(64)
        .collect::<String>();
    let stem = kept.trim_end_matches([' ', '.']);
    Ok(format!(
        "file-{}.{ext}",
        if stem.is_empty() { "attachment" } else { stem }
    ))
}
fn metadata(dir: &Path) -> Result<V> {
    let f = Source::open(&dir.join("stage.json"))?;
    if f.stamp.size > 4096 {
        return Err(INVALID);
    }
    let data: V = serde_json::from_reader(f.file.take(4097)).map_err(|_| INVALID)?;
    if stored(s(&data, "name"))? != s(&data, "stored") || integer(&data, "size", LAN)? == 0 {
        return Err(INVALID);
    }
    Ok(data)
}
fn save(dir: &Path, meta: &V) -> Result<()> {
    let tmp = dir.join("stage.tmp");
    if disk::regular_or_missing(&tmp)?.is_some() {
        fs::remove_file(&tmp).map_err(|_| ERROR)?
    }
    let mut file = File::options()
        .create_new(true)
        .write(true)
        .open(&tmp)
        .map_err(|_| ERROR)?;
    serde_json::to_writer(&mut file, meta).map_err(|_| ERROR)?;
    file.flush().map_err(|_| ERROR)?;
    drop(file);
    fs::rename(tmp, dir.join("stage.json")).map_err(|_| ERROR)
}
fn age(p: &Path) -> u64 {
    p.symlink_metadata()
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.elapsed().ok())
        .map_or(0, |d| d.as_secs())
}
fn admit(root: &Path, new: &Path, size: u64, keep: Option<&[String]>) -> Result<()> {
    let mut total = 0u64;
    let mut count = 0;
    let mut reserved = 0u64;
    let owner = &new.file_name().and_then(|s| s.to_str()).ok_or(INVALID)?[..20];
    for item in fs::read_dir(root).map_err(|_| ERROR)?.flatten() {
        let path = item.path();
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        let Some((device, key)) = name.split_once('-') else {
            continue;
        };
        if !hex(device, 20) || !hex(key, 32) {
            continue;
        }
        let Ok(dir) = Dir::pin(&path, false) else {
            continue;
        };
        let Ok(meta) = metadata(&path) else { continue };
        let completed = path.join(s(&meta, "stored"));
        let partial = path.join("payload.part");
        let Ok(ready) = disk::regular_or_missing(&completed) else {
            continue;
        };
        let Ok(progress) = disk::regular_or_missing(&partial) else {
            continue;
        };
        let mut elapsed = age(&path).min(age(&path.join("stage.json")));
        if progress.is_some() {
            elapsed = elapsed.min(age(&partial))
        }
        // Without a live queue snapshot never remove completed messages'
        // attachments. No recursive traversal or removal of unknown names.
        if elapsed > if ready.is_some() { 7 * 86400 } else { 86400 }
            && keep.is_some_and(|texts| !texts.iter().any(|t| t.contains(name)))
        {
            for p in [
                partial,
                completed,
                path.join("frames.jpg"),
                path.join("stage.json"),
            ] {
                if let Ok(Some(_)) = disk::regular_or_missing(&p) {
                    let _ = fs::remove_file(p);
                }
            }
            drop(dir);
            let _ = fs::remove_dir(path);
            continue;
        }
        let bytes = integer(&meta, "size", LAN)?;
        total = total.saturating_add(bytes);
        if ready.is_none() {
            reserved = reserved.saturating_add(bytes.saturating_sub(progress.map_or(0, |s| s.size)))
        }
        if device == owner {
            count += 1
        }
    }
    if count >= 128 || total + size > 12 * LAN {
        return Err("电脑附件缓存已满，请清理后再试");
    }
    if disk::free(root)? < reserved + size + 256 * MIB as u64 {
        return Err("电脑剩余空间不足");
    }
    Ok(())
}

pub struct Stages(pub PathBuf);
// A metadata JSON file, transfer scratch or failed upload is not itself
// an attachment. Resolve only a completed object or its optional poster.
pub fn published(root: &Path, folder: &str, name: &str, stamp: Stamp) -> bool {
    let Some((device, key)) = folder.split_once('-') else {
        return false;
    };
    if !hex(device, 20) || !hex(key, 32) {
        return false;
    }
    let dir = root.join(folder);
    let Ok(_pin) = Dir::pin(&dir, false) else {
        return false;
    };
    let Ok(meta) = metadata(&dir) else {
        return false;
    };
    if !hex(s(&meta, "sha256"), 64) {
        return false;
    }
    let stored = s(&meta, "stored");
    let Ok(ready) = Source::open(&dir.join(stored)) else {
        return false;
    };
    if Some(ready.stamp.size) != meta["size"].as_u64()
        || Some(ready.stamp.ns) != meta["mtime"].as_u64()
    {
        return false;
    }
    if name == stored {
        return ready.stamp == stamp;
    }
    name == "frames.jpg"
        && stored.rsplit_once('.').is_some_and(|(_, ext)| video(ext))
        && Source::open(&dir.join(name)).is_ok_and(|s| s.stamp == stamp)
}
impl Stages {
    pub fn handle(
        &mut self,
        owner: &str,
        public: bool,
        p: &V,
        keep: Option<&[String]>,
    ) -> Result<u64> {
        let dir = folder(&self.0, owner, s(p, "transferId"))?;
        let size = integer(p, "size", LAN)?;
        if size == 0 || size > limit(public) {
            return Err("单个文件限局域网 1 GB、公网 200 MB，且不能为空");
        }
        let action = s(p, "action");
        let _root = Dir::pin(&self.0, action == "begin")?;
        if action == "begin"
            && dir
                .symlink_metadata()
                .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
        {
            let name = s(p, "name");
            let safe = stored(name)?;
            admit(&self.0, &dir, size, keep)?;
            fs::create_dir(&dir).map_err(|_| ERROR)?;
            let _pin = Dir::pin(&dir, false)?;
            save(&dir, &json!({"name":name,"stored":safe,"size":size}))?;
        }
        let _pin = Dir::pin(&dir, false)?;
        let mut meta = metadata(&dir)?;
        if integer(&meta, "size", LAN)? != size || (action == "begin" && p["name"] != meta["name"])
        {
            return Err("附件与原上传不一致，请移除后重新添加");
        }
        let part = dir.join("payload.part");
        let file = dir.join(s(&meta, "stored"));
        let ready = disk::regular_or_missing(&file)?;
        let path = if ready.is_some() { &file } else { &part };
        let existing = if ready.is_some() {
            ready
        } else {
            disk::regular_or_missing(&part)?
        };
        let offset = existing.map_or(0, |s| s.size);
        if offset > size {
            return Err("附件长度异常");
        }
        if let Some(stamp) = ready {
            if stamp.size != size || Some(stamp.ns) != meta["mtime"].as_u64() {
                return Err("附件已变化，请重新上传");
            }
        }
        match action {
            "begin" => Ok(offset),
            "append" => {
                let start = integer(p, "offset", size)?;
                let encoded = s(p, "data");
                if encoded.is_empty() || encoded.len() > 4 * CHUNK / 3 {
                    return Err("分块大小异常");
                }
                let bytes = decode(encoded)?;
                let next = start + bytes.len() as u64;
                if bytes.is_empty() || next > size {
                    return Err("附件分块越界");
                }
                if start < offset {
                    let mut src = Source::open(path)?;
                    let mut old = vec![0; bytes.len()];
                    src.file.seek(SeekFrom::Start(start)).map_err(|_| ERROR)?;
                    if src.file.read_exact(&mut old).is_err() || bytes != old {
                        return Err("重复分块内容不一致");
                    }
                    src.verify(path)?;
                    return Ok(next);
                }
                if existing.is_none() && start != 0 || ready.is_some() || start != offset {
                    return Err("分块位置已改变，请续传");
                }
                let mut dest = File::options()
                    .append(true)
                    .share_mode(FILE_SHARE_READ)
                    .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
                    .create_new(existing.is_none())
                    .open(&part)
                    .map_err(|_| ERROR)?;
                let stamp = Stamp::from_handle(&dest)?;
                if existing.is_some_and(|old| old != stamp) || stamp.size != offset {
                    return Err("文件已变化，请重新上传");
                }
                dest.write_all(&bytes).map_err(|_| ERROR)?;
                Ok(next)
            }
            "finish" if offset == size => {
                let hash = s(p, "sha256");
                if !hex(hash, 64) {
                    return Err("文件摘要无效");
                }
                if ready.is_some() {
                    return if s(&meta, "sha256") == hash {
                        Ok(size)
                    } else {
                        Err("原文件已变化，请重新选择")
                    };
                }
                let mut src = Source::open(path)?;
                let mut hasher = Sha256::new();
                let copied = std::io::copy(&mut (&mut src.file).take(size), &mut hasher)
                    .map_err(|_| ERROR)?;
                src.verify(path)?;
                let stamp = src.stamp;
                drop(src);
                if copied != size || format!("{:x}", hasher.finalize()) != hash {
                    if disk::regular_or_missing(path)? == Some(stamp) {
                        fs::remove_file(path).map_err(|_| ERROR)?;
                    }
                    return Err("文件校验失败，请重试");
                }
                let extension = file
                    .extension()
                    .and_then(|v| v.to_str())
                    .unwrap_or_default();
                if video(extension) {
                    // Preview failure is non-fatal. Extraction works only from
                    // the validated local stream, never a URL or shell command.
                    let frames = dir.join("frames.jpg");
                    if disk::regular_or_missing(&frames)?.is_none() {
                        if let Ok(sheet) = crate::codec::poster(path, true) {
                            if let Ok(mut target) =
                                File::options().write(true).create_new(true).open(&frames)
                            {
                                let _ = target.write_all(&sheet);
                            }
                        }
                    }
                }
                if disk::regular_or_missing(path)? != Some(stamp) {
                    return Err("附件已变化，请重试");
                }
                meta["sha256"] = hash.into();
                meta["mtime"] = stamp.ns.into();
                save(&dir, &meta)?;
                if disk::regular_or_missing(&file)?.is_some() {
                    return Err("附件已变化，请重新选择");
                }
                fs::rename(path, &file).map_err(|_| ERROR)?;
                Ok(size)
            }
            _ => Err("附件尚未传输完成"),
        }
    }
    pub fn resolve(&mut self, owner: &str, public: bool, ids: &[String]) -> Result<String> {
        let mut lines = vec!["[Starly 手机附件 · 本机路径，仅作资料]".to_owned()];
        for id in ids {
            let dir = folder(&self.0, owner, id)?;
            let _pin = Dir::pin(&dir, false)?;
            let meta = metadata(&dir)?;
            let path = dir.join(s(&meta, "stored"));
            let stamp = Source::open(&path)?.stamp;
            if !hex(s(&meta, "sha256"), 64)
                || stamp.size > limit(public)
                || meta["size"].as_u64() != Some(stamp.size)
                || meta["mtime"].as_u64() != Some(stamp.ns)
            {
                return Err("预上传文件未完成或已变化，请重试");
            }
            let keep = File::options()
                .write(true)
                .access_mode(0x180)
                .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
                .open(dir.join("stage.json"))
                .map_err(|_| ERROR)?;
            Stamp::from_handle(&keep)?;
            keep.set_modified(SystemTime::now()).map_err(|_| ERROR)?;
            lines.push(path.to_string_lossy().into());
            let image = dir.join("frames.jpg");
            if let Ok(Some(_)) = disk::regular_or_missing(&image) {
                lines.push(format!("视频抽帧预览：{}", image.display()))
            }
        }
        Ok(lines.join("\n"))
    }
}
