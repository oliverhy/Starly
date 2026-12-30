//! Preview-only conversion. The caller pins the document for the whole operation.
use crate::{
    b64, codec, decode,
    disk::{Source, Stamp},
    json, Result, MIB,
};
use html5gum::{Token, Tokenizer};
use pulldown_cmark::{html, Event, Options, Parser};
use std::fmt::Write;
use std::{
    collections::HashMap,
    io::{Read, Seek},
    path::{Path, PathBuf},
};

const TEXT: usize = 384 * 1024;
pub const COMPLEX: &str = "此页过于复杂，请另存原件查看";
pub const MISSING: &str = "该页不存在，请刷新附件";
const BAD_TEXT: &str = "不是可预览的文本";
pub type Page = (String, usize, String);
pub fn esc(s: &str) -> String {
    let mut buf = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '&' => buf.push_str("&amp;"),
            '<' => buf.push_str("&lt;"),
            '>' => buf.push_str("&gt;"),
            '"' => buf.push_str("&quot;"),
            '\'' => buf.push_str("&#x27;"),
            _ => buf.push(c),
        }
    }
    buf
}
pub fn cut(s: &str, n: usize) -> &str {
    &s[..s.char_indices().nth(n).map_or(s.len(), |(i, _)| i)]
}
pub fn note(s: &str) -> String {
    format!("<p><small>{}</small></p>", esc(s))
}
pub fn tr(out: &mut String, cols: impl IntoIterator<Item = impl AsRef<str>>) -> Result<()> {
    out.push_str("<tr>");
    for col in cols.into_iter().take(48) {
        let _ = write!(out, "<td>{}</td>", esc(cut(col.as_ref(), 1500)));
        if out.len() > 2 * MIB {
            return Err(COMPLEX);
        }
    }
    out.push_str("</tr>");
    Ok(())
}
fn take(src: &mut Source, limit: usize) -> Result<Vec<u8>> {
    let mut bytes = vec![0; src.stamp.size.min(limit as u64) as usize];
    src.file
        .rewind()
        .and_then(|_| src.file.read_exact(&mut bytes))
        .map_err(|_| "读取文件失败")?;
    Ok(bytes)
}
fn text(buf: &[u8], truncated: bool) -> Result<String> {
    let encoding = if buf.starts_with(&[0xff, 0xfe]) {
        encoding_rs::UTF_16LE
    } else if buf.starts_with(&[0xfe, 0xff]) {
        encoding_rs::UTF_16BE
    } else {
        encoding_rs::UTF_8
    };
    let mut decoder = encoding.new_decoder_with_bom_removal();
    let mut decoded = String::with_capacity(
        decoder
            .max_utf8_buffer_length_without_replacement(buf.len())
            .ok_or(BAD_TEXT)?,
    );
    let (result, _) = decoder.decode_to_string_without_replacement(buf, &mut decoded, !truncated);
    if !matches!(result, encoding_rs::DecoderResult::InputEmpty) || decoded.contains('\0') {
        return Err(BAD_TEXT);
    }
    Ok(decoded)
}
fn table(source: &str, path: &Path) -> Result<String> {
    let delimiter = if path
        .extension()
        .is_some_and(|s| s.eq_ignore_ascii_case("tsv"))
    {
        b'\t'
    } else {
        b','
    };
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(false)
        .flexible(true)
        .delimiter(delimiter)
        .from_reader(source.as_bytes());
    let mut html = String::from("<table>");
    let mut limited = false;
    for (i, row) in reader.records().enumerate() {
        if i == 200 {
            limited = true;
            break;
        }
        let row = row.map_err(|_| BAD_TEXT)?;
        limited |= row.len() > 48;
        tr(&mut html, &row)?;
    }
    html.push_str("</table>");
    if limited {
        html.push_str(&note("表格最多显示前 200 行、48 列"))
    }
    Ok(html)
}
pub fn kind(path: &Path) -> Option<&'static str> {
    match path.extension()?.to_str()?.to_ascii_lowercase().as_str() {
        "jpg" | "jpeg" => Some("image/jpeg"),
        "png" => Some("image/png"),
        "gif" => Some("image/gif"),
        "webp" => Some("image/webp"),
        _ => None,
    }
}
fn image(
    reference: &str,
    parent: &Path,
    assets: &HashMap<PathBuf, Stamp>,
    budget: &mut usize,
) -> Option<String> {
    if let Some((header, data)) = reference
        .strip_prefix("data:")
        .and_then(|s| s.split_once(";base64,"))
    {
        if reference.len() >= 500000
            || data.is_empty()
            || !matches!(
                header,
                "image/png" | "image/jpeg" | "image/webp" | "image/gif"
            )
        {
            return None;
        }
        return decode(data).ok().map(|_| reference.to_owned());
    }
    let decoded = percent_encoding::percent_decode_str(reference.split(['?', '#']).next()?)
        .decode_utf8()
        .ok()?;
    if decoded.is_empty()
        || decoded.len() > 2048
        || decoded.starts_with('/')
        || decoded.contains(['\\', ':'])
        || decoded.split('/').any(|s| s == "..")
    {
        return None;
    }
    let path = parent.join(&*decoded);
    let version = assets.get(&path)?; // No filesystem access before registry membership.
    let mime = kind(&path)?;
    if version.size == 0 || version.size > *budget as u64 {
        return None;
    }
    let mut src = Source::open(&path).ok()?;
    if src.stamp != *version {
        return None;
    }
    let raw = take(&mut src, *budget).ok()?;
    src.verify(&path).ok()?;
    *budget -= raw.len();
    Some(format!("data:{mime};base64,{}", b64(&raw)))
}

fn css(value: &str) -> bool {
    if value.contains(['\\', '@', '<', '>']) || value.contains("/*") {
        return false;
    }
    let lower = value.to_ascii_lowercase();
    ![
        "url",
        "image(",
        "image-set",
        "expression",
        "binding",
        "behavior",
        "element(",
        "paint(",
        "src(",
    ]
    .iter()
    .any(|s| lower.contains(s))
}
fn normal_tag(name: &str) -> bool {
    "p br hr h1 h2 h3 h4 h5 h6 blockquote pre code b strong i em del ul ol li table thead tbody th tr td div span details summary figure figcaption section article header footer main dl dt dd sup sub".split_ascii_whitespace().any(|tag|tag==name)
}
fn web_url(value: &str) -> bool {
    let prefix = value.get(..8).unwrap_or_default().to_ascii_lowercase();
    (prefix.starts_with("http://") || prefix == "https://")
        && value.len() <= 8192
        && !value.contains(['\\', ' '])
        && !value.chars().any(char::is_control)
        && url::Url::parse(value)
            .is_ok_and(|u| u.has_host() && u.username().is_empty() && u.password().is_none())
}
fn static_html(source: &str, parent: &Path, assets: &HashMap<PathBuf, Stamp>) -> Result<String> {
    let mut out = String::new();
    let mut skip = Vec::<String>::new();
    let mut style = String::new();
    let mut styles = 64000;
    let mut budget = 320000;
    for token in Tokenizer::new(source).flatten() {
        match token {
            Token::StartTag(tag) => {
                let name = std::str::from_utf8(&tag.name).unwrap_or_default();
                if matches!(
                    name,
                    "script"
                        | "iframe"
                        | "object"
                        | "template"
                        | "style"
                        | "svg"
                        | "math"
                        | "head"
                        | "noscript"
                ) {
                    if skip.len() > 200 {
                        return Err(COMPLEX);
                    }
                    if !tag.self_closing {
                        skip.push(name.to_owned());
                    }
                    continue;
                }
                if !skip.is_empty() {
                    continue;
                }
                let attr = |key: &str| {
                    tag.attributes
                        .iter()
                        .find(|(k, _)| k.0 == key.as_bytes())
                        .and_then(|(_, v)| std::str::from_utf8(v).ok())
                        .unwrap_or_default()
                };
                if normal_tag(name) {
                    let _ = write!(out, "<{name}");
                    for k in ["id", "class", "style", "colspan", "rowspan"] {
                        let v = attr(k);
                        if v.is_empty() {
                            continue;
                        }
                        let v = match k {
                            "style" if v.len() <= 1500 && css(v) => v,
                            "class" | "id" => cut(v, 256),
                            _ if matches!(k, "colspan" | "rowspan")
                                && matches!(name, "td" | "th")
                                && v.len() <= 2
                                && v.parse::<u8>().is_ok_and(|n| n > 0) =>
                            {
                                v
                            }
                            _ => continue,
                        };
                        let _ = write!(out, " {k}=\"{}\"", esc(v));
                    }
                    out.push('>');
                } else if name == "a" && web_url(attr("href")) {
                    let _ = write!(out, "<a href=\"{}\">", esc(attr("href")));
                } else if name == "img" {
                    if let Some(data) = image(attr("src"), parent, assets, &mut budget) {
                        let _ = write!(out, "<img src=\"{data}\">");
                    } else {
                        let alt = attr("alt");
                        out.push_str(&esc(if alt.is_empty() {
                            "〔外部图片未加载〕"
                        } else {
                            alt
                        }));
                    }
                }
            }
            Token::EndTag(tag) => {
                let name = std::str::from_utf8(&tag.name).unwrap_or_default();
                if let Some(last) = skip.last() {
                    if last == name {
                        skip.pop();
                        if name == "style" {
                            if (skip.is_empty() || skip == ["head"])
                                && style.len() <= styles
                                && css(&style)
                            {
                                let _ = write!(out, "<style>{style}</style>");
                                styles -= style.len();
                            }
                            style.clear();
                        }
                    }
                } else if (normal_tag(name) && !matches!(name, "br" | "hr")) || name == "a" {
                    let _ = write!(out, "</{name}>");
                }
            }
            Token::String(bytes) => {
                let data = String::from_utf8_lossy(&bytes);
                if skip.last().is_some_and(|last| last == "style") {
                    style.push_str(&data)
                } else if skip.is_empty() {
                    out.push_str(&esc(&data));
                }
            }
            _ => {}
        }
        if out.len() > 2 * MIB {
            return Err(COMPLEX);
        }
    }
    Ok(out)
}

fn vector(text: &str) -> Result<String> {
    fn clean(buf: &mut String, node: roxmltree::Node<'_, '_>, depth: u32) {
        if node.is_text() {
            buf.push_str(&esc(node.text().unwrap_or_default()));
            return;
        }
        let tag = node.tag_name().name();
        if depth>45||!"svg g rect circle ellipse path line polyline polygon text tspan defs linearGradient radialGradient stop clipPath title desc".split_ascii_whitespace().any(|t|t==tag){return}
        let _ = write!(buf, "<{tag}");
        if tag == "svg" {
            buf.push_str(" xmlns=\"http://www.w3.org/2000/svg\"")
        }
        for a in node.attributes() {
            let (k, v) = (a.name(), a.value());
            if a.namespace().is_some()||!"id viewBox width height x y x1 y1 x2 y2 cx cy r rx ry d points fill stroke stroke-width transform opacity offset stop-color text-anchor font-size".split_ascii_whitespace().any(|s|s==k){continue}
            let local = v
                .strip_prefix("url(#")
                .and_then(|s| s.strip_suffix(')'))
                .is_some_and(|id| {
                    !id.is_empty()
                        && id
                            .chars()
                            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-'))
                });
            if local || css(v) {
                let _ = write!(buf, " {k}=\"{}\"", esc(v));
            }
        }
        buf.push('>');
        for child in node.children() {
            clean(buf, child, depth + 1)
        }
        let _ = write!(buf, "</{tag}>");
    }
    let doc = crate::office::xml(text)?;
    let root = doc.root_element();
    if root.tag_name().name() != "svg" {
        return Err("不是有效的矢量图");
    }
    let mut buf = String::new();
    clean(&mut buf, root, 0);
    Ok(format!(
        "<img alt=\"SVG\" src=\"data:image/svg+xml;base64,{}\">",
        b64(buf.as_bytes())
    ))
}

fn sevenzip(src: &mut Source, index: usize) -> Result<Page> {
    use std::{
        os::windows::{ffi::OsStringExt, process::CommandExt},
        process::{Command, Stdio},
        time::{Duration, Instant},
    };
    const BAD: &str = "目录已加密或当前系统无法读取";
    const MAX: usize = 128 * 1024;
    if src.stamp.size > (64 * MIB) as u64 || take(src, 6)? != b"7z\xbc\xaf\x27\x1c" {
        return Err("仅支持读取 64 MiB 以内的 7z 文件信息");
    }
    let mut wide = [0u16; 1024];
    // Use only the OS-provided absolute executable, no PATH search or shell.
    let len = unsafe {
        windows_sys::Win32::System::SystemInformation::GetSystemDirectoryW(
            wide.as_mut_ptr(),
            wide.len() as u32,
        )
    } as usize;
    if len == 0 || len >= wide.len() {
        return Err(BAD);
    }
    let dir = PathBuf::from(std::ffi::OsString::from_wide(&wide[..len]));
    src.file.rewind().map_err(|_| BAD)?;
    let mut child = Command::new(dir.join("tar.exe"))
        .args(["-tf", "-"])
        .current_dir(&dir)
        .creation_flags(0x08000000)
        .stdin(src.file.try_clone().map_err(|_| BAD)?)
        .stderr(Stdio::null())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|_| BAD)?;
    let mut stdout = child.stdout.take().unwrap().take((MAX + 1) as u64);
    let reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        stdout.read_to_end(&mut buf).map(|_| buf)
    });
    let now = Instant::now();
    let good = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status.success(),
            Ok(None) if now.elapsed() < Duration::from_secs(3) => {
                std::thread::sleep(Duration::from_millis(12))
            }
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                break false;
            }
        }
    };
    let bytes = reader.join().map_err(|_| BAD)?.map_err(|_| BAD)?;
    if bytes.len() > MAX {
        return Err("目录过大");
    }
    if !good {
        return Err(BAD);
    }
    let text = String::from_utf8_lossy(&bytes);
    let count = text.lines().count().div_ceil(100).max(1);
    if index >= count {
        return Err(MISSING);
    }
    let mut body = "<table>".to_owned();
    for name in text.lines().skip(index * 100).take(100) {
        tr(&mut body, [name])?
    }
    body.push_str("</table>");
    Ok((body, count, "7z 目录 · 不解压".to_owned()))
}
pub fn render(
    src: &mut Source,
    path: &Path,
    kind: &str,
    index: usize,
    assets: HashMap<PathBuf, Stamp>,
) -> Result<Vec<u8>> {
    let parent = path.parent().ok_or("预览文件不可用")?;
    let (body, count, title) = match kind {
        "word" | "slides" | "sheets" | "archive" => crate::office::page(src, kind, index)?,
        "sevenzip" => sevenzip(src, index)?,
        "pdf" | "image" => {
            if src.stamp.size > 96 * MIB as u64 {
                return Err(COMPLEX);
            }
            let bytes = take(src, 96 * MIB)?;
            let (count, jpeg, title) = if kind == "pdf" {
                let (count, data) = codec::pdf(&bytes, index as u32)?;
                (count as usize, data, "PDF")
            } else {
                if index > 0 {
                    return Err(MISSING);
                }
                (
                    1,
                    codec::raster(&bytes, 1500, 1400 * 1024)?.bytes,
                    "图片预览 · 另存可取得原图",
                )
            };
            (
                format!(
                    "<img alt=\"图片预览\" src=\"data:image/jpeg;base64,{}\">",
                    b64(&jpeg)
                ),
                count,
                title.to_owned(),
            )
        }
        "markdown" | "table" | "html" | "source" | "vector" => {
            if index != 0 {
                return Err(MISSING);
            }
            let truncated = src.stamp.size > TEXT as u64;
            let content = text(&take(src, TEXT)?, truncated)?;
            let mut title = "只读预览";
            let mut body = match kind {
                "markdown" => {
                    let parser =
                        Parser::new_ext(&content, Options::ENABLE_TABLES).map(
                            |event| match event {
                                Event::Html(text) | Event::InlineHtml(text) => Event::Text(text),
                                other => other,
                            },
                        );
                    let mut rendered = String::new();
                    html::push_html(&mut rendered, parser);
                    static_html(&rendered, parent, &assets)?
                }
                "html" => {
                    title = "网页报告 · 安全静态视图";
                    static_html(&content, parent, &assets)?
                }
                "table" => table(&content, path)?,
                "vector" => {
                    if truncated {
                        return Err("不支持此矢量图");
                    }
                    vector(&content)?
                }
                _ => format!("<pre>{}</pre>", esc(&content)),
            };
            if truncated {
                body.push_str(&note("仅预览开头 384 KiB；另存可取得完整原件。"))
            }
            (body, 1, title.to_owned())
        }
        _ => return Err("此格式仅支持查看文件信息"),
    };
    let packet =
        serde_json::to_vec(&json!({"title":title,"index":index,"count":count,"html":body}))
            .map_err(|_| COMPLEX)?;
    if packet.len() > 2 * MIB {
        return Err(COMPLEX);
    }
    Ok(packet)
}
