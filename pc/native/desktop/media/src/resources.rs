//! Registered resources only. Request-side path, offset into a rollout,
//! MIME, and image index are never accepted as capabilities.
use crate::{
    b64, codec, decode, digest,
    disk::{Source, Stamp},
    hex, integer, json, lock, s, safe, Result, Signer, MAX, MIB, V,
};
use std::{
    collections::{HashMap, VecDeque},
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    sync::Mutex,
};
const GONE: &str = "附件已失效或已更新，请刷新任务后重新打开";
const VIS: &str = "可视化内容无效、已变化或不属于当前任务";
const MAX_RANGE: u64 = 256 * 1024;
#[derive(Clone)]
struct Output {
    offset: u64,
    block: usize,
    hash: String,
}
#[derive(Clone)]
struct Entry {
    path: PathBuf,
    thread: String,
    stamp: Stamp,
    name: String,
    mime: String,
    version: String,
    kind: &'static str,
    thumbnail: bool,
    output: Option<Output>,
    visual: bool,
}
#[derive(Default)]
struct Registry {
    inline: VecDeque<(String, String)>,
    entries: VecDeque<(String, Entry)>,
    previews: VecDeque<(String, Vec<u8>)>,
}
impl Registry {
    fn register(&mut self, id: String, item: Entry) {
        self.entries.retain(|r| r.0 != id);
        self.entries.push_back((id, item));
        if self.entries.len() > 1024 {
            self.entries.pop_front();
        }
    }
    fn read(&mut self, key: &str) -> Result<Entry> {
        let at = self.entries.iter().position(|r| r.0 == key).ok_or(GONE)?;
        let item = self.entries.remove(at).unwrap();
        let value = item.1.clone();
        self.entries.push_back(item);
        Ok(value)
    }
    fn assets(&self, thread: &str) -> HashMap<PathBuf, Stamp> {
        self.entries
            .iter()
            .filter(|(_, e)| e.thread == thread && e.kind == "image" && e.output.is_none())
            .map(|(_, e)| (e.path.clone(), e.stamp))
            .collect()
    }
}
pub struct Resources {
    home: PathBuf,
    stages: PathBuf,
    sign: Signer,
    book: Mutex<Registry>,
}
fn mime_type(ext: &str) -> &'static str {
    match ext {
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "bmp" => "image/bmp",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "svg" => "image/svg+xml",
        "mp4" | "m4v" => "video/mp4",
        "webm" => "video/webm",
        "mov" => "video/quicktime",
        "mp3" => "audio/mpeg",
        "m4a" => "audio/mp4",
        "wav" => "audio/wav",
        "ogg" | "opus" => "audio/ogg",
        "aac" => "audio/aac",
        "flac" => "audio/flac",
        "html" | "htm" => "text/html",
        "md" | "markdown" => "text/markdown",
        "tsv" => "text/tab-separated-values",
        "csv" => "text/csv",
        "pdf" => "application/pdf",
        "zip" => "application/zip",
        "7z" => "application/x-7z-compressed",
        "docx" => "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx" => "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pptx" => "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "txt" | "log" => "text/plain",
        "xml" => "application/xml",
        "json" => "application/json",
        "js" => "text/javascript",
        _ => "application/octet-stream",
    }
}
fn family(name: &str, ext: &str) -> &'static str {
    match ext{
        "md"|"markdown"|"mdx"=>"markdown","csv"|"tsv"=>"table","htm"|"html"=>"html","pdf"=>"pdf","docx"=>"word","pptx"=>"slides","xlsx"=>"sheets","zip"=>"archive","7z"=>"sevenzip","svg"=>"vector",
        _ if mime_type(ext).starts_with("audio/")=>"audio",
        _ if mime_type(ext).starts_with("video/")=>"video",
        _ if mime_type(ext).starts_with("image/")=>"image",
        _ if "txt log json json5 jsonl ndjson ini conf cfg env properties toml yaml yml xml css scss less ets ts tsx js jsx mjs cjs py rs go java kt kts c cpp cc h hpp cs sh bash zsh ps1 psd1 psm1 bat cmd sql diff patch rb swift dart vue svelte gradle cmake lock".split_whitespace().any(|k|k==ext)||
            matches!(name.to_ascii_lowercase().as_str(),"dockerfile"|"makefile"|"readme"|"license"|".gitignore"|".env")=>"source",
        _=>"info"
    }
}
fn read_full(src: &mut Source, max: usize) -> Result<Vec<u8>> {
    let len = src.stamp.size;
    if len == 0 || len > max as u64 {
        return Err("附件为空或超过读取上限");
    }
    src.file.seek(SeekFrom::Start(0)).map_err(|_| GONE)?;
    let mut raw = vec![0; len as usize];
    src.file.read_exact(&mut raw).map_err(|_| GONE)?;
    Ok(raw)
}
fn scoped(home: &Path, path: &Path, id: &str) -> bool {
    path.extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("html"))
        && path
            .strip_prefix(home.join("visualizations"))
            .is_ok_and(|relative| {
                relative.parent().is_some_and(|folder| {
                    folder
                        .components()
                        .any(|c| c.as_os_str().eq_ignore_ascii_case(id))
                })
            })
}
fn visualization(src: &mut Source) -> Result<(Vec<u8>, String)> {
    use blake2::{digest::consts::U16, Blake2s, Digest};
    let raw = read_full(src, 1_000_000)?;
    if raw.contains(&0) || std::str::from_utf8(&raw).is_err() {
        return Err(VIS);
    }
    let mut h = Blake2s::<U16>::new();
    h.update(src.stamp.version().as_bytes());
    h.update(&raw);
    Ok((raw, format!("{:x}", h.finalize())))
}
fn title(row: &V, default: &str) -> String {
    let value = s(row, "title").trim();
    (if value.is_empty() { default } else { value })
        .chars()
        .take(240)
        .collect()
}
fn register_card(kind: &str, name: &str, mime: &str, bytes: u64, id: &str, title: String) -> V {
    json!({"kind":kind,"title":title,"resourceId":id,"name":name,"mimeType":mime,"size":bytes,"downloadable":bytes>0&&bytes<=MAX as u64,
        "unavailableReason":if bytes==0{"empty"}else if bytes>MAX as u64{"tooLarge"}else{""}})
}
impl Resources {
    pub fn new(home: PathBuf, stages: PathBuf, sign: Signer) -> Self {
        Self {
            home,
            stages,
            sign,
            book: Mutex::default(),
        }
    }
    fn permitted(&self, src: &Source, thread: &str, visual: bool, embedded: bool) -> Result<()> {
        use crate::disk::opened_dir;
        let actual = src.opened_path()?;
        let profile = opened_dir(self.stages.parent().ok_or(GONE)?)?;
        if let Ok(rel) = actual.strip_prefix(&profile) {
            let pieces: Vec<_> = rel.iter().map(|c| c.to_str().unwrap_or_default()).collect();
            match pieces.as_slice() {
                [dir, folder, name]
                    if !visual
                        && !embedded
                        && self.stages.file_name().is_some_and(|n| n == *dir)
                        && crate::stages::published(&self.stages, folder, name, src.stamp) =>
                {
                    return Ok(())
                }
                _ => return Err(GONE),
            }
        }
        let home = opened_dir(&self.home)?;
        if visual {
            return scoped(&home, &actual, thread).then_some(()).ok_or(VIS);
        }
        if embedded {
            let known = ["sessions", "archived_sessions"]
                .iter()
                .any(|root| actual.starts_with(home.join(root)));
            let valid = actual
                .file_name()
                .and_then(|x| x.to_str())
                .is_some_and(|name| {
                    name == format!("{thread}.jsonl") || name.ends_with(&format!("-{thread}.jsonl"))
                });
            return (known && valid).then_some(()).ok_or(GONE);
        }
        if actual.starts_with(&home) {
            return (actual.starts_with(home.join("generated_images"))
                && crate::document::kind(&actual).is_some())
            .then_some(())
            .ok_or(GONE);
        }
        let sensitive = actual.iter().any(|name| {
            [".codex", "StarlyBridge", ".ssh", ".aws", ".gnupg"]
                .iter()
                .any(|p| name.eq_ignore_ascii_case(p))
        });
        if sensitive {
            return Err(GONE);
        }
        Ok(())
    }
    pub fn register(&self, thread: &str, raw: V) -> Option<V> {
        if !safe(thread, 160) || thread.contains(['\\', '/', ':']) || matches!(thread, "." | "..") {
            return None;
        }
        if !s(&raw, "rolloutPath").is_empty() {
            return self.embedded(thread, &raw);
        }
        let path = PathBuf::from(s(&raw, "localPath"));
        let is_visual = raw["kind"] == "visualization";
        // Markdown can point at visible user files, never the client data
        // store, authentication files, queue or underlying task JSONL.
        let mut src = Source::open(&path).ok()?;
        self.permitted(&src, thread, is_visual, false).ok()?;
        let stamp = src.stamp;
        let name = path.file_name()?.to_str()?.to_owned();
        let ext = path
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        let kind = family(&name, &ext);
        let mime = mime_type(&ext);
        let version = if is_visual {
            let (_, key) = visualization(&mut src).ok()?;
            src.verify(&path).ok()?;
            key
        } else {
            stamp.version()
        };
        let line = raw["line"].as_u64().unwrap_or(0).min(999_999_999);
        let identity = if is_visual {
            format!("visualization\0{thread}\0{}\0{version}", path.display())
        } else {
            format!("file\0{thread}\0{}\0{line}", path.display())
        };
        let rid = (self.sign)(identity.as_bytes());
        if !hex(&rid, 32) {
            return None;
        }
        let media = matches!(kind, "audio" | "video");
        let display = if is_visual {
            "visualization"
        } else if !media && raw["kind"] == "image" {
            "image"
        } else {
            "file"
        };
        let mut card = register_card(display, &name, mime, stamp.size, &rid, title(&raw, &name));
        card["version"] = version.clone().into();
        if !is_visual {
            card["previewProtocol"] = 1.into();
            card["previewKind"] = kind.into()
        }
        if !media && line > 0 {
            card["line"] = line.into()
        }
        if !media && raw["previewUnavailableReason"] == "unsupported" {
            card["previewUnavailableReason"] = "unsupported".into()
        }
        let thumbnail = kind == "image" && card["downloadable"] == true;
        if thumbnail {
            card["hasThumbnail"] = true.into()
        }
        // Direct localImage blocks and saved generation results include a
        // compact preview. Do not eagerly decode ordinary attachment lists.
        if thumbnail && raw["showInline"] == true {
            let key = format!("{rid}:{version}");
            let cached = lock(&self.book)
                .inline
                .iter()
                .find(|(k, _)| *k == key)
                .map(|(_, v)| v.clone());
            let preview = cached.or_else(|| {
                let data = read_full(&mut src, MAX).ok()?;
                src.verify(&path).ok()?;
                let view = codec::raster(&data, 720, 256 * 1024).ok()?;
                let url = format!("data:image/jpeg;base64,{}", b64(&view.bytes));
                let mut registry = lock(&self.book);
                registry.inline.push_back((key, url.clone()));
                while registry.inline.len() > 96
                    || registry
                        .inline
                        .iter()
                        .map(|item| item.1.len())
                        .sum::<usize>()
                        > 8 * MIB
                {
                    registry.inline.pop_front();
                }
                Some(url)
            });
            if let Some(data) = preview {
                card["_inlineImage"] = data.into();
            }
        }
        lock(&self.book).register(
            rid,
            Entry {
                path,
                thread: thread.into(),
                stamp,
                name,
                mime: mime.into(),
                version,
                kind,
                thumbnail,
                output: None,
                visual: is_visual,
            },
        );
        Some(card)
    }
    fn embedded(&self, thread: &str, raw: &V) -> Option<V> {
        let path = PathBuf::from(s(raw, "rolloutPath"));
        let src = Source::open(&path).ok()?;
        self.permitted(&src, thread, false, true).ok()?;
        let stamp = src.stamp;
        let offset = raw["rolloutOffset"].as_u64().filter(|x| *x < stamp.size)?;
        let block = usize::try_from(raw["imageIndex"].as_u64()?).ok()?;
        let hash = s(raw, "rolloutHash");
        let mime = s(raw, "mimeType");
        if !hex(hash, 64)
            || !matches!(
                mime,
                "image/png" | "image/jpeg" | "image/gif" | "image/webp"
            )
        {
            return None;
        }
        let identity = format!(
            "rollout-image\0{thread}\0{}\0{offset}\0{block}\0{hash}",
            path.display()
        );
        let rid = (self.sign)(identity.as_bytes());
        if !hex(&rid, 32) {
            return None;
        }
        let size = raw["size"].as_u64()?;
        let name = s(raw, "name")
            .chars()
            .filter(|c| !c.is_control() && !"\\/:".contains(*c))
            .take(100)
            .collect::<String>();
        let mut card = register_card("image", &name, mime, size, &rid, title(raw, "图片"));
        let thumbnail = card["downloadable"] == true;
        if thumbnail {
            card["hasThumbnail"] = true.into();
            card["version"] = rid.clone().into()
        }
        lock(&self.book).register(
            rid.clone(),
            Entry {
                path,
                thread: thread.into(),
                stamp,
                name,
                mime: mime.into(),
                version: rid,
                kind: "image",
                thumbnail,
                output: Some(Output {
                    offset,
                    block,
                    hash: hash.into(),
                }),
                visual: false,
            },
        );
        Some(card)
    }
}

fn extract(src: &mut Source, e: &Entry, out: &Output) -> Result<Vec<u8>> {
    if src.stamp.inode != e.stamp.inode || src.stamp.volume != e.stamp.volume {
        return Err(GONE);
    }
    if out.offset > 0 {
        src.file
            .seek(SeekFrom::Start(out.offset - 1))
            .map_err(|_| GONE)?;
        let mut prior = [0];
        src.file.read_exact(&mut prior).map_err(|_| GONE)?;
        if prior[0] != b'\n' {
            return Err(GONE);
        }
    }
    let mut line = Vec::new();
    BufReader::new((&mut src.file).take((64 * MIB + 1) as u64))
        .read_until(b'\n', &mut line)
        .map_err(|_| GONE)?;
    if line.len() > 64 * MIB {
        return Err(GONE);
    }
    while matches!(line.last(), Some(b'\r' | b'\n')) {
        line.pop();
    }
    if digest(&line) != out.hash {
        return Err(GONE);
    }
    let row: V = serde_json::from_slice(&line).map_err(|_| GONE)?;
    let output = &row["payload"]["output"];
    let block = if let Some(values) = output.as_array() {
        values.get(out.block).ok_or(GONE)?
    } else if out.block == 0 {
        output
    } else {
        return Err(GONE);
    };
    let image = block
        .get("image_url")
        .or_else(|| block.get("imageUrl"))
        .and_then(V::as_str)
        .ok_or(GONE)?;
    let (head, data) = image.split_once(',').ok_or(GONE)?;
    if !head.eq_ignore_ascii_case(&format!("data:{};base64", e.mime))
        || data.len() > MAX.div_ceil(3) * 4
    {
        return Err(GONE);
    }
    let bytes = decode(data)?;
    if bytes.is_empty() || bytes.len() > MAX {
        return Err(GONE);
    }
    Ok(bytes)
}
pub enum Reply {
    Preview(V),
    File {
        bytes: Vec<u8>,
        name: String,
        mime: String,
    },
}
pub fn preview(data: &[u8], mime: &str, version: &str, size: u64, at: u64, mode: &str) -> V {
    json!({"previewMode":mode,"version":version,"offset":at,"total":size,"size":data.len(),"mimeType":mime,"data":b64(data)})
}
impl Resources {
    fn thumbnail(&self, key: &str, bytes: &[u8]) -> Result<Vec<u8>> {
        if let Some(v) = lock(&self.book).previews.iter().find(|(k, _)| k == key) {
            return Ok(v.1.clone());
        }
        let data = codec::small(bytes)?;
        let mut book = lock(&self.book);
        book.previews.push_back((key.to_owned(), data.clone()));
        if book.previews.len() > 256 {
            book.previews.pop_front();
        }
        Ok(data)
    }
    pub fn read(&self, req: &V) -> Result<Reply> {
        let id = s(req, "resourceId");
        let entry = lock(&self.book).read(id)?;
        let mode = s(req, "previewMode");
        if !mode.is_empty() && (req["threadId"] != entry.thread || req["version"] != entry.version)
        {
            return Err(GONE);
        }
        if !s(req, "threadId").is_empty() && req["threadId"] != entry.thread {
            return Err(GONE);
        }
        if !s(req, "version").is_empty() && req["version"] != entry.version {
            return Err(GONE);
        }
        let mut source = Source::open(&entry.path)?;
        self.permitted(&source, &entry.thread, entry.visual, entry.output.is_some())?;
        let (size, content) = if let Some(out) = &entry.output {
            if !mode.is_empty() && !(mode == "thumbnail" && entry.thumbnail) {
                return Err(GONE);
            }
            let raw = extract(&mut source, &entry, out)?;
            (raw.len() as u64, Some(raw))
        } else {
            if source.stamp != entry.stamp {
                return Err(GONE);
            }
            if entry.visual {
                if !mode.is_empty() {
                    return Err(VIS);
                }
                let (raw, version) = visualization(&mut source)?;
                if version != entry.version {
                    return Err(VIS);
                }
                (raw.len() as u64, Some(raw))
            } else {
                (source.stamp.size, None)
            }
        };
        let mut packet = match mode {
            "" => {
                let bytes = match content {
                    Some(raw) => raw,
                    None => read_full(&mut source, MAX)?,
                };
                if entry.output.is_none() {
                    source.verify(&entry.path)?
                }
                return Ok(Reply::File {
                    bytes,
                    name: entry.name,
                    mime: entry.mime,
                });
            }
            "thumbnail" if entry.thumbnail => {
                let bytes = match content {
                    Some(raw) => raw,
                    None => read_full(&mut source, MAX)?,
                };
                let small = self.thumbnail(&format!("{}:{}", id, entry.version), &bytes)?;
                preview(&small, "image/jpeg", &entry.version, size, 0, mode)
            }
            "range" => {
                let offset = integer(req, "offset", size.saturating_sub(1))?;
                let length = integer(req, "length", MAX_RANGE)?;
                if length == 0 || offset >= size {
                    return Err("附件分段范围无效");
                }
                source
                    .file
                    .seek(SeekFrom::Start(offset))
                    .map_err(|_| GONE)?;
                let mut data = vec![0u8; length.min(size - offset) as usize];
                source.file.read_exact(&mut data).map_err(|_| GONE)?;
                preview(&data, &entry.mime, &entry.version, size, offset, mode)
            }
            "poster" if entry.kind == "video" => {
                let (data, placeholder) = codec::phone_poster(&entry.path)?;
                let mut packet = preview(&data, "image/jpeg", &entry.version, size, 0, mode);
                if placeholder {
                    packet["placeholder"] = true.into();
                    packet["posterUnavailableReason"] = "missingCodec".into();
                }
                packet
            }
            "document" => {
                let index = if req.get("page").is_none() {
                    0
                } else {
                    integer(req, "page", 1_000_000)? as usize
                };
                let assets = if matches!(entry.kind, "html" | "markdown") {
                    lock(&self.book).assets(&entry.thread)
                } else {
                    HashMap::new()
                };
                let data =
                    crate::document::render(&mut source, &entry.path, entry.kind, index, assets)?;
                preview(&data, "application/json", &entry.version, size, 0, mode)
            }
            _ => return Err("不支持的预览方式"),
        };
        if entry.output.is_none() {
            source.verify(&entry.path)?
        }
        packet["name"] = entry.name.into();
        Ok(Reply::Preview(packet))
    }
}
