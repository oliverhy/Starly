//! Markdown extraction with UTF-16 spans. The filesystem mapper always
//! receives a reference from a public conversation row, never from a phone.
use crate::{activity, json, list, phase, s, V};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use regex::Regex;
use std::{
    collections::{HashMap, HashSet},
    path::Path,
    sync::OnceLock,
};
use url::Url;
macro_rules! re {
    ($pattern:literal) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        R.get_or_init(|| Regex::new($pattern).unwrap())
    }};
}
fn usable_url(v: &str) -> bool {
    v.len() < 65536
        && Url::parse(v).is_ok_and(|url| matches!(url.scheme(), "http" | "https") && url.has_host())
}
fn fallback(label: &str, alt: &str) -> String {
    if label.trim().is_empty() {
        alt
    } else {
        label.trim()
    }
    .chars()
    .take(160)
    .collect()
}
fn payload_image(source: &str) -> bool {
    if usable_url(source) {
        return true;
    }
    let Some((header, data)) = source.split_once(',') else {
        return false;
    };
    if data.is_empty()
        || data.len() > 24 * 1024 * 1024
        || !matches!(
            header.to_ascii_lowercase().as_str(),
            "data:image/png;base64"
                | "data:image/jpeg;base64"
                | "data:image/jpg;base64"
                | "data:image/gif;base64"
                | "data:image/webp;base64"
                | "data:image/bmp;base64"
        )
    {
        return false;
    }
    STANDARD.decode(data).is_ok()
}
fn url_decode(source: &str) -> Option<String> {
    if source.len() > 32768 {
        return None;
    }
    let b = source.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            if let Some(n) = std::str::from_utf8(&b[i + 1..i + 3])
                .ok()
                .and_then(|v| u8::from_str_radix(v, 16).ok())
            {
                out.push(n);
                i += 3;
                continue;
            }
        }
        out.push(b[i]);
        i += 1;
    }
    String::from_utf8(out).ok()
}

/// Keep this list in sync with the phone's actual player, not the larger
/// list of files that may be uploaded. A fragment is a playback hint; a
/// percent-escaped # may be part of the actual filename.
fn player_link(source: &str) -> Option<(&str, &'static str)> {
    if source.starts_with("data:") {
        return None;
    }
    let bare = source.split(['?', '#']).next()?;
    let file = bare.rsplit(['/', '\\']).next()?;
    if !file.contains(['.', '%']) {
        return None;
    }
    let name = url_decode(file)?;
    let (_, ext) = name.rsplit_once('.')?;
    let title = match ext.to_ascii_lowercase().as_str() {
        "mp4" | "m4v" | "webm" | "mov" => "视频",
        "mp3" | "m4a" | "aac" | "wav" | "flac" | "ogg" | "opus" => "音频",
        _ => return None,
    };
    Some((bare, title))
}

fn media_src(attrs: &str) -> Option<&str> {
    if attrs.chars().take(2049).count() > 2048 {
        return None;
    }
    quoted_src(attrs)
}
fn quoted_src(attrs: &str) -> Option<&str> {
    // Consume complete quoted values. "data-src" and src-like text in a
    // title are not permission to register another local attachment.
    let fields = re!(r#"(?i)(?:^|\s)([^\s="']+)\s*=\s*(?:"([^"]*)"|'([^']*)'|[^\s"']+)"#);
    for item in fields.captures_iter(attrs) {
        if item[1].eq_ignore_ascii_case("src") {
            return item
                .get(2)
                .or_else(|| item.get(3))
                .map(|m| m.as_str().trim())
                .filter(|s| !s.is_empty());
        }
    }
    None
}

pub(crate) fn resource(source: &str, label: &str, hint: &str) -> Option<V> {
    let source = source.trim();
    if hint != "visualization" && usable_url(source) {
        return Some(json!({"kind":"web","title":fallback(label,source),"url":source}));
    }
    let source = if hint != "visualization" {
        player_link(source).map_or(source, |v| v.0)
    } else {
        source
    };
    let source = source.strip_prefix("file://").unwrap_or(source);
    let decoded = url_decode(source)?;
    let reference = decoded.strip_prefix('/').unwrap_or(&decoded);
    let parts = re!(r"(?i)^(.*?)(?::([1-9]\d{0,8})(?::[1-9]\d{0,8})?|#L([1-9]\d{0,8}))$")
        .captures(reference);
    let line = parts
        .as_ref()
        .and_then(|c| c.get(2).or_else(|| c.get(3)))
        .and_then(|m| m.as_str().parse::<i64>().ok())
        .unwrap_or_default();
    let path = parts
        .as_ref()
        .map_or(reference, |c| c.get(1).unwrap().as_str());
    if !re!(r"^[A-Za-z]:[\\/]").is_match(path)
        || path[2..].contains(':')
        || path.chars().any(char::is_control)
        || path
            .split(['\\', '/'])
            .any(|x| x == ".." || x.ends_with(['.', ' ']))
    {
        return None;
    }
    let p = Path::new(path);
    let name = p.file_name()?.to_str()?;
    let ext = p
        .extension()
        .and_then(|v| v.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    let kind = if hint == "visualization" {
        "visualization"
    } else if matches!(
        ext.as_str(),
        "mp3"
            | "mp4"
            | "avi"
            | "wav"
            | "m4v"
            | "mov"
            | "ogg"
            | "opus"
            | "flac"
            | "aac"
            | "webm"
            | "m4a"
            | "mkv"
    ) {
        "file"
    } else if line == 0
        && matches!(
            ext.as_str(),
            "png" | "jpg" | "jpeg" | "webp" | "bmp" | "gif" | "avif" | "heic"
        )
    {
        "image"
    } else {
        hint
    };
    let mut v = json!({"kind":kind,"title":fallback(label,name),"name":name,"localPath":p});
    if line > 0 {
        v["line"] = line.into();
    }
    Some(v)
}

fn ref_key(k: &str) -> String {
    k.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

/// Only web definitions can expand into links. Keep standalone definitions
/// in the message, and never collect references inside literal code.
fn definition(line: &str) -> Option<(String, &str)> {
    let pattern = re!(
        r#"^[ ]{0,3}\[([^\[\]\r\n]+)\]:[ \t]*(?:<(https?://[^<>\s]+)>|(https?://[^<>\s]+))(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^)]*\)))?[ \t]*$"#
    );
    let item = pattern.captures(line.trim_end())?;
    let key = ref_key(&item[1]);
    let url = item.get(2).or_else(|| item.get(3))?.as_str();
    if key.is_empty()
        || item[1].chars().count() > 120
        || url.len() > 4096
        || url.contains(['\\', '@'])
        || !usable_url(url)
    {
        return None;
    }
    Some((key, url))
}

fn referenced_labels(text: &str, used: &mut HashSet<String>) {
    if !text.contains("][") || text.starts_with("    ") || text.starts_with('\t') {
        return;
    }
    let tokens = re!(r"(?:\x60+[^\x60\r\n]*\x60+)|!?\[([^\[\]\r\n]+)\]\[([^\[\]\r\n]*)\]");
    for item in tokens.captures_iter(text) {
        let Some(label) = item.get(1) else { continue };
        if used.len() >= 128 {
            break;
        }
        if !text[..item.get(0).unwrap().start()].ends_with(['\\', '!'])
            && label.as_str().chars().count() <= 512
        {
            used.insert(ref_key(if item[2].is_empty() {
                label.as_str()
            } else {
                &item[2]
            }));
        }
    }
}

#[derive(Default)]
struct Parts {
    text: String,
    units: usize,
    images: Vec<String>,
    resources: Vec<V>,
    refs: HashMap<String, String>,
}
impl Parts {
    fn append(&mut self, v: &str) {
        self.text.push_str(v);
        self.units += v.encode_utf16().count();
    }
    fn add_image(&mut self, source: &str) -> Option<usize> {
        if let Some(index) = self.images.iter().position(|u| u == source) {
            return Some(index);
        }
        if self.images.len() >= 16 || !payload_image(source) {
            return None;
        }
        let idx = self.images.len();
        self.images.push(source.into());
        Some(idx)
    }
    fn register(&mut self, mut data: V, label: &str, image: Option<usize>) {
        if !label.is_empty() {
            let mut span =
                json!({"kind":"link","start":self.units,"length":label.encode_utf16().count()});
            if let Some(i) = image {
                span["kind"] = "image".into();
                span["imageIndex"] = i.into()
            }
            data["inlineRanges"] = json!([span]);
            self.append(label);
        }
        let index = self.resources.iter().position(|x| {
            ["kind", "url", "localPath", "line", "title"]
                .iter()
                .all(|key| x[*key] == data[*key])
        });
        if let Some(index) = index {
            let current = &mut self.resources[index];
            if let Some(ranges) = data.get("inlineRanges") {
                if let Some(old) = current["inlineRanges"].as_array_mut() {
                    if old.len() < 128 {
                        old.extend(list(&data, "inlineRanges").iter().cloned());
                    }
                } else {
                    current["inlineRanges"] = ranges.clone();
                }
            }
        } else if self.resources.len() < 128 {
            self.resources.push(data)
        }
    }
    fn link(&mut self, raw: &str, target: &str, label: &str, image: bool) {
        let target = target.trim().trim_start_matches('<').trim_end_matches('>');
        if let Some((_, default)) = player_link(target) {
            let title = fallback(label, default);
            let value = resource(target, &title, "file").unwrap_or_else(|| {
                json!({
                    "kind":"file","title":title,"unavailableReason":"missing"
                })
            });
            // Even ![clip](...) is a media link, not a remote image.
            self.register(value, &title, None);
            return;
        }
        let alt = fallback(label, if image { "图片" } else { "文件" });
        if image && target.starts_with("data:") {
            if let Some(index) = self.add_image(target) {
                self.register(json!({"kind":"inlineImage","title":alt}), &alt, Some(index))
            } else {
                self.register(
                    json!({"kind":"image","title":alt,"unavailableReason":"unsupported"}),
                    &alt,
                    None,
                )
            }
            return;
        }
        if let Some(value) = resource(target, &alt, if image { "image" } else { "file" }) {
            let index = if image && value["kind"] == "web" {
                self.add_image(target)
            } else {
                None
            };
            self.register(value, &alt, index);
        } else if image
            || target.starts_with('/')
            || target.starts_with("file:")
            || target.contains(":\\")
            || target.starts_with("\\\\")
        {
            self.register(json!({"kind":if image{"image"}else{"file"},"title":alt,"unavailableReason":"missing"}),&alt,None)
        } else {
            self.append(raw)
        }
    }
}

impl Parts {
    fn prose(&mut self, raw: &str) {
        let tokens = re!(r#"(?ix)
              (?:\x60+[^\x60\r\n]*\x60+)
            | \x{e200}visualize\x{e202}(?P<vis>[^\x{e201}\r\n]*)(?:\x{e201}|$)
            | (?P<img>!)?\[(?P<name>[^\]\r\n]{0,4096})\]\(\s*(?P<target><[^>\r\n]+>|(?:[^\(\)\r\n]|\([^()\r\n]*\))+)\s*\)
            | (?P<refimg>!)?\[(?P<ref>[^\[\]\r\n]+)\]\[(?P<key>[^\[\]\r\n]*)\]
            | <(?P<player>video|audio)\b(?P<attrs>[^<>]*)>(?:\s*<source\b(?P<nested>[^<>]*)>)?(?:\s*</(?P<end>video|audio)\s*>)?
            | <(?P<tag>img|source)\b(?P<single>[^<>]*)>
            | (?P<url>https?://[^\s<>()\[\]\x60]+)
        "#);
        let mut next = 0;
        for cap in tokens.captures_iter(raw) {
            let Some(token) = cap.get(0) else { continue };
            self.append(&raw[next..token.start()]);
            next = token.end();
            let full = token.as_str();
            if let Some(vis) = cap.name("vis") {
                if let Some(card) = serde_json::from_str::<V>(vis.as_str()).ok().and_then(|v| {
                    resource(
                        s(&v, "path"),
                        &fallback(s(&v, "title"), "交互预览"),
                        "visualization",
                    )
                }) {
                    self.register(card, "交互预览", None)
                } else {
                    self.append("可视化暂不可用，请在电脑端查看")
                }
            } else if let Some(target) = cap.name("target") {
                self.link(
                    full,
                    target.as_str(),
                    &cap["name"],
                    cap.name("img").is_some(),
                )
            } else if let Some(player) = cap.name("player") {
                let target = media_src(&cap["attrs"])
                    .or_else(|| cap.name("nested").and_then(|m| media_src(m.as_str())));
                if let Some(url) = target.filter(|u| player_link(u).is_some()) {
                    self.link(full, url, "", false);
                } else {
                    self.append("不支持的媒体附件");
                }
                if let Some(end) = cap
                    .name("end")
                    .filter(|end| !end.as_str().eq_ignore_ascii_case(player.as_str()))
                {
                    self.append(&raw[end.start() - 2..token.end()]);
                }
            } else if let Some(tag) = cap.name("tag") {
                let image = tag.as_str().eq_ignore_ascii_case("img");
                // Embedded pictures can exceed a video's 2048-character
                // attribute limit. Keep their existing payload_image checks.
                let target = if image {
                    quoted_src(&cap["single"])
                } else {
                    media_src(&cap["single"]).filter(|s| player_link(s).is_some())
                };
                if let Some(target) = target {
                    self.link(full, target, if image { "图片" } else { "" }, image)
                } else {
                    self.append(if image {
                        "图片"
                    } else {
                        "不支持的媒体附件"
                    })
                }
            } else if cap.name("ref").is_some() {
                let k = if cap["key"].is_empty() {
                    &cap["ref"]
                } else {
                    &cap["key"]
                };
                if let Some(target) = self.refs.get(&ref_key(k)).cloned().filter(|_| {
                    !raw[..token.start()].ends_with(['\\', '!'])
                        && cap["ref"].chars().count() <= 512
                }) {
                    self.link(full, &target, &cap["ref"], cap.name("refimg").is_some())
                } else {
                    self.append(full)
                }
            } else if cap.name("url").is_some() {
                let url =
                    full.trim_end_matches(['.', ',', ';', '!', '?', '，', '。', '！', '？', '；']);
                if usable_url(url) {
                    self.register(json!({"kind":"web","title":url,"url":url}), url, None);
                    self.append(&full[url.len()..])
                } else {
                    self.append(full)
                }
            } else {
                self.append(full)
            }
        }
        self.append(&raw[next..]);
    }
    fn parse(&mut self, text: &str) {
        let text = text.replace("\r\n", "\n").replace('\r', "\n");
        let text = text.trim();
        let mut fence = None;
        let references = text.contains("]:") && text.contains("][");
        let mut used = HashSet::new();
        let mut prose = String::new();
        let mut segments = Vec::new();
        for line in text.split_inclusive('\n') {
            let stripped = line.trim_start_matches(' ');
            let mut literal = fence.is_some();
            if line.len() - stripped.len() <= 3 {
                if let Some(c) = stripped
                    .chars()
                    .next()
                    .filter(|c| matches!(c, '\x60' | '~'))
                {
                    let run = stripped.chars().take_while(|x| *x == c).count();
                    if let Some((marker, width)) = fence {
                        if marker == c && run >= width && stripped[run..].trim().is_empty() {
                            fence = None;
                        }
                    } else if run >= 3 {
                        fence = Some((c, run));
                        literal = true;
                    }
                }
            }
            if literal {
                if !prose.is_empty() {
                    segments.push((false, std::mem::take(&mut prose)))
                }
                if let Some((true, chunk)) = segments.last_mut() {
                    chunk.push_str(line)
                } else {
                    segments.push((true, line.to_owned()))
                }
            } else {
                if references {
                    referenced_labels(line, &mut used);
                    if self.refs.len() < 128 && line.contains("]:") {
                        if let Some((key, url)) = definition(line) {
                            self.refs.entry(key).or_insert_with(|| url.to_owned());
                        }
                    }
                }
                prose.push_str(line)
            }
        }
        if !prose.is_empty() {
            segments.push((false, prose))
        }
        self.refs.retain(|k, _| used.contains(k));
        for (literal, chunk) in segments {
            if literal {
                self.append(&chunk)
            } else if !self.refs.is_empty() && chunk.contains("]:") {
                let mut visible = String::with_capacity(chunk.len());
                for line in chunk.split_inclusive('\n') {
                    if line.contains("]:")
                        && definition(line).is_some_and(|(k, _)| self.refs.contains_key(&k))
                    {
                        if line.ends_with('\n') {
                            visible.push('\n')
                        }
                    } else {
                        visible.push_str(line)
                    }
                }
                self.prose(&visible)
            } else {
                self.prose(&chunk)
            }
        }
        self.text.truncate(self.text.trim_end().len());
    }
}

pub(crate) fn public_text(raw: &str) -> String {
    let text = raw.trim();
    // Exclude model-private citations from both final and partial frames.
    let text = text.split_once("<oai-mem-citation>").map_or(text, |x| x.0);
    text.trim().to_owned()
}
fn direct(parts: &mut Parts, source: &str, label: &str, image: bool) {
    let image = image && player_link(source).is_none();
    if image && parts.add_image(source).is_some() {
        return;
    }
    if let Some(mut card) = resource(source, label, if image { "image" } else { "file" }) {
        if image {
            card["showInline"] = true.into()
        }
        parts.register(card, "", None)
    }
}
fn image_url(v: &V) -> &str {
    ["image_url", "url", "path", "imageUrl", "uri"]
        .iter()
        .map(|k| s(v, k))
        .find(|v| !v.is_empty())
        .unwrap_or_default()
}
pub(crate) fn content(item: &V, role: &str, turn: &str, time: i64) -> Option<V> {
    let mut parts = Parts::default();
    let mut chunks = Vec::new();
    match s(item, "type") {
        "agent_message" => chunks.push(s(item, "message")),
        "image_generation_end" | "imageGeneration" => {
            let source = if s(item, "saved_path").is_empty() {
                s(item, "savedPath")
            } else {
                s(item, "saved_path")
            };
            direct(&mut parts, source, "下载生成图片", true);
            if parts.resources.is_empty()
                && parts.images.is_empty()
                && !s(item, "result").is_empty()
            {
                let encoded = s(item, "result");
                if encoded.starts_with("data:image/") {
                    parts.add_image(encoded);
                } else if encoded.len() <= 24 * 1024 * 1024 {
                    parts.add_image(&format!("data:image/png;base64,{encoded}"));
                }
            }
            if parts.resources.is_empty() && parts.images.is_empty() {
                return None;
            }
            chunks.push("生成的图片");
        }
        _ => {
            if !s(item, "text").trim().is_empty() {
                chunks.push(s(item, "text"))
            }
            for block in list(item, "content") {
                match s(block, "type") {
                    "input_text" | "output_text" | "inputText" | "text" => {
                        let body = s(block, "text");
                        if ![
                            "<environment_context>",
                            "<recommended_plugins>",
                            "<permissions instructions>",
                            "<app-context>",
                            "<turn_aborted>",
                            "<external_codex_apps_open_page>",
                        ]
                        .iter()
                        .any(|header| body.trim_start().starts_with(header))
                            && (chunks.is_empty() || chunks[0] != body)
                        {
                            chunks.push(body)
                        }
                    }
                    "image" | "input_image" | "local_image" | "inputImage" | "localImage" => {
                        direct(&mut parts, image_url(block), "图片", true)
                    }
                    "file" | "resource_link" | "resourceLink" => direct(
                        &mut parts,
                        image_url(block),
                        &fallback(s(block, "title"), s(block, "name")),
                        false,
                    ),
                    _ => (),
                }
            }
        }
    }
    let raw = chunks.join("\n");
    if role == "assistant" {
        parts.parse(&public_text(&raw))
    } else {
        parts.parse(&raw)
    }
    if parts.text.is_empty() && parts.images.is_empty() && parts.resources.is_empty() {
        return None;
    }
    let id = if !s(item, "id").trim().is_empty() {
        s(item, "id").trim().to_owned()
    } else {
        let image_list = parts
            .images
            .iter()
            .map(|x| V::from(x.as_str()).to_string())
            .collect::<Vec<_>>()
            .join(", ");
        let stable = format!(
            r#"{{"images": [{}], "role": "{}", "text": {}, "timestamp": {}}}"#,
            image_list,
            role,
            V::from(parts.text.as_str()),
            time
        );
        activity::legacy(stable.as_bytes())
    };
    let mut result = json!({"id":id,"role":role,"text":parts.text,"images":parts.images,"resources":parts.resources,"timestamp":time,"turnId":turn});
    if role == "assistant" {
        result["phase"] =
            if matches!(s(item, "type"), "image_generation_end" | "imageGeneration") {
                "commentary"
            } else {
                phase(item)
            }
            .into();
    }
    Some(result)
}

fn tool_image_result(item: &V, raw: &[u8], path: &Path, offset: u64, time: i64) -> Option<V> {
    let output = item.get("output")?;
    let blocks = output
        .as_array()
        .map_or_else(|| std::slice::from_ref(output), Vec::as_slice);
    let mut cards = Vec::new();
    let mut count = 0;
    let hash = activity::digest(raw);
    for (idx, block) in blocks.iter().enumerate() {
        if !matches!(
            s(block, "type"),
            "image" | "input_image" | "localImage" | "inputImage"
        ) {
            continue;
        }
        count += 1;
        if count > 16 {
            continue;
        }
        let source = image_url(block);
        let title = format!("图片 {count}");
        if let Some((header, bytes)) = source
            .split_once(',')
            .filter(|_| source.starts_with("data:image/"))
        {
            let mime = header
                .trim_start_matches("data:")
                .trim_end_matches(";base64");
            if !matches!(
                mime,
                "image/png" | "image/jpeg" | "image/webp" | "image/gif"
            ) {
                continue;
            }
            let ext = if mime == "image/jpeg" {
                "jpg"
            } else {
                &mime[6..]
            };
            let size = (bytes.len() * 3 / 4)
                .saturating_sub(bytes.len() - bytes.trim_end_matches('=').len());
            cards.push(json!({"kind":"image","title":title,"name":format!("image-{count}.{ext}"),"mimeType":mime,
                "size":size,"rolloutPath":path,"rolloutOffset":offset,"rolloutHash":hash,"imageIndex":idx}));
        } else if let Some(card) = resource(source, &title, "image") {
            cards.push(card)
        }
    }
    if count == 0 {
        return None;
    }
    Some(
        json!({"id":format!("activity-image-{}",&hash[..24]),"role":"activity","text":format!("已查看 {count} 张图像"),
        "activityKind":"image","activityStatus":"completed","imageCount":count,"images":[],"resources":cards,"timestamp":time,
        "turnId":s(&item["internal_chat_message_metadata_passthrough"],"turn_id")}),
    )
}
pub(crate) fn policy(path: &Path, raw: &[u8], offset: u64) -> crate::Result<V> {
    let record: V = serde_json::from_slice(raw).map_err(|_| "记录无法解析")?;
    let item = &record["payload"];
    let kind = s(item, "type");
    let time = crate::row::exact(&record) as i64;
    let mut turn = s(item, "turn_id");
    if turn.is_empty() {
        turn = s(
            &item["internal_chat_message_metadata_passthrough"],
            "turn_id",
        )
    }
    let mut out = json!({"timestamp":record["timestamp"],"payload":{"type":kind,"turn_id":turn}});
    let message = match kind {
        "message" | "agent_message" | "image_generation_end" => {
            let role = if kind == "message" {
                s(item, "role")
            } else {
                "assistant"
            };
            if !matches!(role, "assistant" | "user")
                || (kind == "message" && record["type"] != "response_item")
            {
                return Ok(out);
            }
            out["payload"]["role"] = role.into();
            content(item, role, turn, time)
        }
        "item_completed" | "item_started" => {
            let detail = &item["item"];
            out["payload"]["item_id"] = s(detail, "id").into();
            out["payload"]["started_at_ms"] = item["started_at_ms"].clone();
            let visible = activity::structured(detail, turn, time, kind == "item_completed");
            if let Some(row) = &visible {
                out["detail"] =
                    activity::detail(s(row, "activityKind"), s(row, "activityStatus"), detail)
            }
            visible
        }
        "function_call_output" | "custom_tool_call_output" => {
            out["payload"]["call_id"] = s(item, "call_id").into();
            out["result"] = activity::detail("command", "completed", item);
            tool_image_result(item, raw, path, offset, time)
        }
        _ => {
            let visible = activity::fallback(item, raw, time);
            if let Some(row) = &visible {
                out["detail"] =
                    activity::detail(s(row, "activityKind"), s(row, "activityStatus"), item)
            }
            visible
        }
    };
    if let Some(visible) = message {
        out["visible"] = visible
    }
    Ok(out)
}

pub fn project(thread: &str, row: &mut V, mapper: Option<&crate::ResourceMapper>) {
    if !row.is_object() {
        return;
    }
    if row["role"] == "assistant" && s(row, "text").contains("<oai-mem-citation>") {
        row["text"] = public_text(s(row, "text")).into()
    }
    // A rejected large image must not shift a later inline reference onto
    // another picture. Retain a mapping, even when no renderer was configured.
    let source = row
        .get_mut("images")
        .and_then(V::as_array_mut)
        .map(std::mem::take)
        .unwrap_or_default();
    let mut images = Vec::<V>::new();
    let mut remap = Vec::with_capacity(source.len());
    for mut item in source {
        let Some(raw) = item.as_str() else {
            remap.push(None);
            continue;
        };
        if raw.starts_with("data:image/") {
            if let Some(preview) =
                mapper.and_then(|f| f(thread, json!({"kind":"embeddedPreview","source":raw})))
            {
                if let Some(jpeg) = preview["_inlineImage"]
                    .as_str()
                    .filter(|s| s.len() <= 2 * 1024 * 1024 && payload_image(s))
                {
                    item = jpeg.into();
                }
            }
        }
        if item
            .as_str()
            .is_some_and(|url| url.len() <= 2 * 1024 * 1024)
        {
            remap.push(Some(images.len()));
            images.push(item);
        } else {
            remap.push(None);
        }
    }
    let mut cards = Vec::new();
    let text_len = s(row, "text").encode_utf16().count() as u64;
    for raw in list(row, "resources").iter().take(128) {
        let mut card = json!({});
        let mut ranges = list(raw, "inlineRanges").to_vec();
        ranges.retain_mut(|entry| {
            if entry["kind"] != "image" {
                return true;
            }
            let Some(index) = entry["imageIndex"]
                .as_u64()
                .and_then(|i| remap.get(i as usize))
                .copied()
                .flatten()
            else {
                return false;
            };
            entry["imageIndex"] = index.into();
            true
        });
        let kind = s(raw, "kind");
        if kind == "web" {
            if !usable_url(s(raw, "url")) {
                continue;
            }
            crate::copy_fields(raw, &mut card, &["kind", "title", "url"])
        } else if kind == "inlineImage" || raw.get("unavailableReason").is_some() {
            crate::copy_fields(raw, &mut card, &["kind", "title", "unavailableReason"]);
            card["downloadable"] = false.into();
        } else if let Some(data) = mapper.and_then(|f| f(thread, raw.clone())) {
            crate::copy_fields(
                &data,
                &mut card,
                &[
                    "kind",
                    "title",
                    "resourceId",
                    "name",
                    "mimeType",
                    "size",
                    "downloadable",
                    "previewProtocol",
                    "previewKind",
                    "version",
                    "hasThumbnail",
                    "line",
                    "unavailableReason",
                    "previewUnavailableReason",
                ],
            );
            if let Some(source) = data["_inlineImage"]
                .as_str()
                .filter(|u| u.len() < 2 * 1024 * 1024 && payload_image(u))
            {
                let index = images.iter().position(|x| x == source).unwrap_or_else(|| {
                    images.push(source.into());
                    images.len() - 1
                });
                for range in &mut ranges {
                    range["kind"] = "image".into();
                    range["imageIndex"] = index.into();
                }
            }
        } else {
            card = json!({"kind":kind,"title":s(raw,"title"),"downloadable":false,"unavailableReason":if kind=="visualization"{"outsideScope"}else{"missing"}})
        }
        ranges.retain(|item| {
            let valid = item["start"]
                .as_u64()
                .zip(item["length"].as_u64())
                .is_some_and(|(a, b)| b > 0 && a <= text_len && b <= text_len - a);
            valid
                && (item["kind"] == "link"
                    || (item["kind"] == "image"
                        && item["imageIndex"]
                            .as_u64()
                            .is_some_and(|i| i < images.len() as u64)))
        });
        if card["kind"] == "inlineImage" && ranges.is_empty() {
            continue;
        }
        if !ranges.is_empty() {
            card["inlineRanges"] = ranges.into()
        }
        cards.push(card);
    }
    row["resources"] = cards.into();
    row["images"] = images.into();
    if let Some(obj) = row.as_object_mut() {
        obj.remove("renderKey");
    }
    row["renderKey"] = crate::signature::render(row).into();
}

#[cfg(test)]
mod tests {
    use super::*;
    fn formatted(text: &str) -> V {
        content(
            &json!({"type":"agentMessage","text":text}),
            "assistant",
            "turn",
            1,
        )
        .unwrap()
    }
    #[test]
    fn media_uris_like_legacy_media_link() {
        let row=formatted("😀 ![播放](<file:///C:/演示%20片%231.mp4?cache=7#t=3>) 和 [录音](/D:/s.OPUS#t=1)\n<ViDeO controls>\n <source src='C:/演示%20片.mp4#t=3' type='video/mp4'>\n</VIDEO> <audio controls src=\"D:/file.m4a?x=1\"></audio>");
        assert_eq!(row["text"], "😀 播放 和 录音\n视频 音频");
        assert_eq!(row["resources"][0]["inlineRanges"][0]["start"], 3);
        for (card, expected) in list(&row, "resources").iter().zip([
            "C:/演示 片#1.mp4",
            "D:/s.OPUS",
            "C:/演示 片.mp4",
            "D:/file.m4a",
        ]) {
            assert_eq!(card["localPath"], expected);
            assert_eq!(card["kind"], "file");
            assert_eq!(card["inlineRanges"][0]["kind"], "link");
        }
        assert_eq!(list(&row, "resources").len(), 4);
        assert_eq!(row["images"], json!([]));
    }
    #[test]
    fn media_keeps_signed_web_links_and_never_opens_implicit_files() {
        let row=formatted("![播放](https://video.invalid/clip.MOV?sig=abc#t=2)\n<audio src='https://audio.invalid/clip.mp3?sig=abc'></audio>");
        assert_eq!(
            row["resources"][0]["url"],
            "https://video.invalid/clip.MOV?sig=abc#t=2"
        );
        assert_eq!(
            row["resources"][1]["url"],
            "https://audio.invalid/clip.mp3?sig=abc"
        );
        assert_eq!(row["images"], json!([]));
        for target in [
            "file://remote.invalid/share/x.mp4#t=1",
            "//remote.invalid/share/x.mp4",
            "C:/a/%2e%2e/video.mp4#t=3",
            "../video.mp4",
            "C:/video:alt.mp4",
            "C:/bad%00.wav",
            r"\\?\C:\test.mov",
            "local.webm",
        ] {
            let row = formatted(&format!("![媒体](<{target}>)"));
            assert_eq!(
                row["resources"][0]["unavailableReason"], "missing",
                "{target}"
            );
            assert!(!row.to_string().contains("localPath"));
            assert_eq!(row["text"], "媒体");
        }
        for raw in [
            r#"<video data-src="C:/fake.mp4"></video>"#,
            r#"<audio title=" src='C:/fake.mp3'"></audio>"#,
            "<video src='C:/fake.txt'></video>",
        ] {
            assert!(list(&formatted(raw), "resources").is_empty());
        }
        assert_eq!(
            resource("C:/file.rs#L8", "code", "file").unwrap()["line"],
            8
        );
    }
    #[test]
    fn references_match_only_explicit_web_definitions() {
        let data = format!("data:image/jpeg;base64,{}", "AAAA".repeat(2048));
        let inline = formatted(&format!("<img alt='照片' src='{data}'>"));
        assert_eq!(inline["images"][0], data);
        assert_eq!(inline["resources"][0]["inlineRanges"][0]["kind"], "image");
        let row=formatted("![照片][A   B] ![片段][clip]\n[A b]: <https://web.invalid/photo.png> \"说明\"\n[clip]: https://web.invalid/movie.mp4?x=1\n[未用]: https://web.invalid/unused");
        assert_eq!(row["images"], json!(["https://web.invalid/photo.png"]));
        assert_eq!(row["resources"][0]["inlineRanges"][0]["kind"], "image");
        assert_eq!(row["resources"][1]["inlineRanges"][0]["kind"], "link");
        assert!(s(&row, "text").starts_with("照片 片段"));
        assert!(s(&row, "text").contains("[未用]:"));
        assert!(!s(&row, "text").contains("[clip]:"));
        assert_eq!(
            formatted("[id]: https://web.invalid/path")["text"],
            "[id]: https://web.invalid/path"
        );
        for target in [
            "file:///C:/secret.mp4",
            "https://user@host.invalid/x",
            r"https://local.invalid\other",
        ] {
            let row = formatted(&format!("![图片][r]\n[r]: {target}"));
            assert!(s(&row, "text").starts_with("![图片][r]"));
            assert!(list(&row, "images").is_empty());
            assert!(!row.to_string().contains("localPath"));
        }
    }
    #[test]
    fn inline_references_track_large_and_discarded_previews() {
        let large = format!("data:image/png;base64,{}", "A".repeat(2 * 1024 * 1024));
        let raw = json!({"id":"i","role":"assistant","text":"甲乙","images":[large,"data:image/png;base64,AA=="],"resources":[
            {"kind":"inlineImage","inlineRanges":[{"kind":"image","start":0,"length":1,"imageIndex":0},{"kind":"image","start":1,"length":1,"imageIndex":1}]}
        ]});
        let mut fallback = raw.clone();
        project("thread", &mut fallback, None);
        assert_eq!(
            fallback["resources"][0]["inlineRanges"],
            json!([{"kind":"image","start":1,"length":1,"imageIndex":0}])
        );
        let mut rendered = raw;
        let mapper: crate::ResourceMapper = std::sync::Arc::new(|_, data| {
            (data["kind"] == "embeddedPreview" && s(&data, "source").len() > 2 * 1024 * 1024)
                .then(|| json!({"_inlineImage":"data:image/jpeg;base64,AA=="}))
        });
        project("thread", &mut rendered, Some(&mapper));
        assert_eq!(
            rendered["images"],
            json!(["data:image/jpeg;base64,AA==", "data:image/png;base64,AA=="])
        );
        assert_eq!(rendered["resources"][0]["inlineRanges"][1]["imageIndex"], 1);
    }
    #[test]
    fn offsets_and_hidden_blocks() {
        let text="😀 [位置](C:/work/code.rs:245) \x60[不要](C:/private.txt)\x60\n\n<oai-mem-citation>private</oai-mem-citation>";
        let mut row = content(
            &json!({"type":"agentMessage","text":text}),
            "assistant",
            "t",
            123,
        )
        .unwrap();
        assert_eq!(row["resources"][0]["line"], 245);
        assert_eq!(row["resources"][0]["inlineRanges"][0]["start"], 3);
        assert_eq!(list(&row, "resources").len(), 1);
        assert!(!s(&row, "text").contains("citation"));
        project("t", &mut row, None);
        assert!(!row.to_string().contains("code.rs"));
        assert_eq!(row["resources"][0]["downloadable"], false);
    }
    #[test]
    fn markdown_and_web() {
        let text="围栏\n~~~\n[代码](https://bad.local/)\n~~~\n[链接][k] \n[k]: https://example.invalid\n![电影](<C:/视频 01.mp4>)";
        let row = content(
            &json!({"type":"agentMessage","text":text}),
            "assistant",
            "t",
            123,
        )
        .unwrap();
        assert_eq!(list(&row, "resources").len(), 2);
        assert_eq!(row["resources"][0]["url"], "https://example.invalid");
        assert_eq!(row["resources"][1]["kind"], "file");
        assert!(!s(&row, "text").contains("mp4"));
    }
}
