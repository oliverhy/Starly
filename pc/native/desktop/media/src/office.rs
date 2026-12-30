//! Bounded OOXML and ZIP previews. No relationship is resolved on disk.
use crate::{
    b64,
    disk::Source,
    document::{cut, esc, kind, note, tr, Page, COMPLEX, MISSING},
    Result, MIB,
};
use roxmltree::{Document, Node, ParsingOptions};
use std::{
    collections::HashMap,
    fmt::Write,
    fs::File,
    io::{Read, Seek, SeekFrom},
    path::Path,
};
use zip::ZipArchive;

const ZIP: &str = "压缩目录过大、分卷或格式无效";
const XML: &str = "不支持此 XML 文档";
const DOC: &str = "文档部分不可用";
const LIMIT: usize = 8 * MIB;
type Archive<'a> = ZipArchive<&'a mut File>;

pub fn xml(source: &str) -> Result<Document<'_>> {
    if source.contains('\0') || source.len() > LIMIT {
        return Err(XML);
    }
    Document::parse_with_options(
        source.trim_start_matches('\u{feff}'),
        ParsingOptions {
            nodes_limit: 180000,
            allow_dtd: false,
            entity_resolver: None,
        },
    )
    .map_err(|_| XML)
}
fn u16_at(s: &[u8], offset: usize) -> usize {
    u16::from_le_bytes(s[offset..offset + 2].try_into().unwrap()) as usize
}
fn u32_at(s: &[u8], offset: usize) -> usize {
    u32::from_le_bytes(s[offset..offset + 4].try_into().unwrap()) as usize
}
fn guarded(src: &mut Source) -> Result<Archive<'_>> {
    // Bound allocation BEFORE opening the archive. Reject split, ZIP64 and
    // prepended archives: even a forged entry count cannot bypass this scan.
    let size = src.stamp.size;
    if !(22..=u32::MAX as u64).contains(&size) {
        return Err(ZIP);
    }
    let len = size.min(65535 + 22 + 20) as usize;
    let f = &mut src.file;
    f.seek(SeekFrom::End(-(len as i64))).map_err(|_| ZIP)?;
    let mut tail = vec![0; len];
    f.read_exact(&mut tail).map_err(|_| ZIP)?;
    let at = tail
        .windows(4)
        .rposition(|w| w == b"PK\x05\x06")
        .ok_or(ZIP)?;
    let e = &tail[at..];
    if e.len() < 22
        || u16_at(e, 20) + 22 != e.len()
        || e[4..8] != [0; 4]
        || at >= 20 && &tail[at - 20..at - 16] == b"PK\x06\x07"
    {
        return Err(ZIP);
    }
    let count = u16_at(e, 10);
    let start = u32_at(e, 16);
    let length = u32_at(e, 12);
    if count > 12000
        || count != u16_at(e, 8)
        || length > 4 * MIB
        || start + length != size as usize - e.len()
    {
        return Err(ZIP);
    }
    let mut data = vec![0; length];
    f.seek(SeekFrom::Start(start as u64))
        .and_then(|_| f.read_exact(&mut data))
        .map_err(|_| ZIP)?;
    let mut items = &data[..];
    for _ in 0..count {
        if items.len() < 46
            || &items[..4] != b"PK\x01\x02"
            || u16_at(items, 34) != 0
            || u32_at(items, 42) >= start
        {
            return Err(ZIP);
        }
        let name = u16_at(items, 28);
        if name == 0 || name > 4096 {
            return Err(ZIP);
        }
        items = items
            .get(46 + name + u16_at(items, 30) + u16_at(items, 32)..)
            .ok_or(ZIP)?;
    }
    if !items.is_empty() {
        return Err(ZIP);
    }
    f.rewind().map_err(|_| ZIP)?;
    let z = ZipArchive::new(f).map_err(|_| ZIP)?;
    if z.len() != count {
        return Err(ZIP);
    }
    Ok(z)
}
fn part(z: &mut Archive<'_>, name: &str, cap: usize) -> Result<Vec<u8>> {
    let entry = z.by_name(name).map_err(|_| DOC)?;
    let size = entry.size();
    if entry.encrypted()
        || entry.is_symlink()
        || !entry.is_file()
        || size > cap as u64
        || entry.compressed_size() > (LIMIT + MIB) as u64
    {
        return Err(COMPLEX);
    }
    let mut raw = Vec::new();
    entry
        .take(size + 1)
        .read_to_end(&mut raw)
        .map_err(|_| DOC)?;
    if raw.len() as u64 != size {
        return Err(DOC);
    }
    Ok(raw)
}
fn read_xml(z: &mut Archive<'_>, name: &str) -> Result<String> {
    String::from_utf8(part(z, name, LIMIT)?).map_err(|_| XML)
}

fn texts(node: Node<'_, '_>) -> String {
    let mut out = String::new();
    let mut left = 12000;
    for item in node.descendants().filter(|n| n.has_tag_name("t")) {
        let text = cut(item.text().unwrap_or_default(), left);
        left -= text.chars().count();
        out.push_str(text);
        if left == 0 {
            break;
        }
    }
    out
}
fn links(z: &mut Archive<'_>, root: &str, images: bool) -> Result<HashMap<String, String>> {
    let (dir, file) = root.rsplit_once('/').ok_or(DOC)?;
    let rel = format!("{dir}/_rels/{file}.rels");
    let mut targets = HashMap::new();
    if images && !z.file_names().any(|name| name == rel) {
        return Ok(targets);
    }
    let raw = read_xml(z, &rel)?;
    let doc = xml(&raw)?;
    for link in doc
        .root_element()
        .children()
        .filter(|n| n.has_tag_name("Relationship"))
    {
        if link.attribute("TargetMode").unwrap_or("Internal") != "Internal"
            || images
                && !link
                    .attribute("Type")
                    .is_some_and(|t| t.ends_with("/image"))
        {
            continue;
        }
        let Some(id) = link.attribute("Id") else {
            continue;
        };
        let Some(target) = link.attribute("Target") else {
            continue;
        };
        if target.contains([':', '\\', '?', '#'])
            || target.len() > 2048
            || id.is_empty()
            || id.len() > 200
            || targets.len() > 12000
        {
            continue;
        }
        let mut path: Vec<_> = if target.starts_with('/') {
            Vec::new()
        } else {
            dir.split('/').collect()
        };
        for component in target.split('/') {
            match component {
                "." | "" => (),
                ".." => {
                    path.pop().ok_or(DOC)?;
                }
                name => path.push(name),
            }
        }
        if targets.insert(id.to_owned(), path.join("/")).is_some() {
            return Err(DOC);
        }
    }
    Ok(targets)
}
fn section(z: &mut Archive<'_>, index: usize, slides: bool) -> Result<(String, String, usize)> {
    let (root, tag, prefix) = if slides {
        ("ppt/presentation.xml", "sldId", "ppt/slides/")
    } else {
        ("xl/workbook.xml", "sheet", "xl/worksheets/")
    };
    let raw = read_xml(z, root)?;
    let doc = xml(&raw)?;
    let items: Vec<_> = doc.descendants().filter(|n| n.has_tag_name(tag)).collect();
    let node = items.get(index).ok_or(MISSING)?;
    // Slides carry both integer id and namespaced r:id. Never confuse them.
    let id = node
        .attributes()
        .find(|a| a.name() == "id" && a.namespace().is_some())
        .ok_or(DOC)?
        .value();
    let target = links(z, root, false)?.remove(id).ok_or(DOC)?;
    if !target.starts_with(prefix) || !target.ends_with(".xml") {
        return Err(DOC);
    }
    let title = node
        .attribute("name")
        .filter(|s| !s.is_empty())
        .unwrap_or("工作表");
    Ok((target, cut(title, 500).to_owned(), items.len()))
}
struct Pictures {
    targets: HashMap<String, String>,
    budget: usize,
    left: u32,
}
impl Pictures {
    fn new(z: &mut Archive<'_>, part: &str) -> Result<Self> {
        Ok(Self {
            targets: links(z, part, true)?,
            budget: 480000,
            left: 64,
        })
    }
    fn append(&mut self, z: &mut Archive<'_>, out: &mut String, node: Node<'_, '_>) -> Result<()> {
        for img in node.descendants().filter(|n| n.has_tag_name("blip")) {
            let Some(id) = img
                .attributes()
                .find(|a| a.name() == "embed" && a.namespace().is_some())
            else {
                continue;
            };
            let Some(name) = self.targets.get(id.value()) else {
                continue;
            };
            if !(name.starts_with("word/media/") || name.starts_with("ppt/media/")) {
                continue;
            }
            if self.left == 0 {
                break;
            }
            self.left -= 1;
            let mime = kind(Path::new(name));
            let data = mime.and_then(|_| part(z, name, self.budget.min(360000)).ok());
            if let (Some(mime), Some(bytes)) = (mime, data.filter(|b| !b.is_empty())) {
                self.budget -= bytes.len();
                let _ = write!(
                    out,
                    "<img alt=\"文档插图\" src=\"data:{mime};base64,{}\">",
                    b64(&bytes)
                );
            } else {
                out.push_str(&note("较大或不支持的嵌入图未显示"));
            }
            if out.len() > 2 * MIB {
                return Err(COMPLEX);
            }
        }
        Ok(())
    }
}
fn word(z: &mut Archive<'_>, index: usize) -> Result<Page> {
    let mut out = String::new();
    let part = "word/document.xml";
    let raw = read_xml(z, part)?;
    let doc = xml(&raw)?;
    let body = doc
        .root_element()
        .children()
        .find(|n| n.has_tag_name("body"))
        .ok_or(DOC)?;
    let blocks: Vec<_> = body
        .children()
        .filter(|n| n.has_tag_name("p") || n.has_tag_name("tbl"))
        .collect();
    let count = blocks.len().div_ceil(30).max(1);
    if index >= count {
        return Err(MISSING);
    }
    let mut pictures = Pictures::new(z, part)?;
    for block in blocks.into_iter().skip(index * 30).take(30) {
        if block.has_tag_name("tbl") {
            out.push_str("<table>");
            let mut capped = false;
            for (i, row) in block
                .children()
                .filter(|n| n.has_tag_name("tr"))
                .enumerate()
            {
                if i == 30 {
                    capped = true;
                    break;
                }
                tr(
                    &mut out,
                    row.children()
                        .filter(|n| n.has_tag_name("tc"))
                        .take(20)
                        .map(|n| cut(&texts(n), 250).to_owned()),
                )?;
            }
            out.push_str("</table>");
            if capped {
                out.push_str(&note("大型表格仅显示前 30 行"))
            }
        } else {
            let _ = write!(out, "<p>{}</p>", esc(&texts(block)));
        }
        if out.len() > 2 * MIB {
            return Err(COMPLEX);
        }
        pictures.append(z, &mut out, block)?;
    }
    Ok((out, count, "Word · 按正文分段".to_owned()))
}
fn slides(z: &mut Archive<'_>, index: usize) -> Result<Page> {
    let (target, _, count) = section(z, index, true)?;
    let raw = read_xml(z, &target)?;
    let doc = xml(&raw)?;
    let mut body = String::new();
    for p in doc.descendants().filter(|n| n.has_tag_name("p")).take(220) {
        let _ = write!(body, "<p>{}</p>", esc(&texts(p)));
        if body.len() > 2 * MIB {
            return Err(COMPLEX);
        }
    }
    Pictures::new(z, &target)?.append(z, &mut body, doc.root_element())?;
    Ok((body, count, "幻灯片 · 图文阅读".to_owned()))
}

fn column(reference: &str) -> Option<usize> {
    let n = reference.bytes().take_while(u8::is_ascii_uppercase).count();
    if !(1..=3).contains(&n)
        || reference.len() == n
        || !reference[n..].bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    Some(
        reference[..n]
            .bytes()
            .fold(0usize, |val, b| val * 26 + (b - b'A' + 1) as usize),
    )
}
fn sheets(z: &mut Archive<'_>, index: usize) -> Result<Page> {
    let (target, title, count) = section(z, index, false)?;
    let shared_path = "xl/sharedStrings.xml";
    let mut shared = Vec::new();
    if z.file_names().any(|path| path == shared_path) {
        let raw = read_xml(z, shared_path)?;
        let doc = xml(&raw)?;
        for child in doc
            .root_element()
            .children()
            .filter(|n| n.has_tag_name("si"))
        {
            shared.push(cut(&texts(child), 350).to_owned());
        }
    }
    let raw = read_xml(z, &target)?;
    let doc = xml(&raw)?;
    let mut out = String::from("<table>");
    let mut limited = false;
    for (i, row) in doc
        .descendants()
        .filter(|n| n.has_tag_name("row"))
        .enumerate()
    {
        if i == 120 {
            limited = true;
            break;
        }
        let mut values = vec![String::new(); 25];
        values[0] = cut(row.attribute("r").unwrap_or_default(), 40).to_owned();
        for cell in row.children().filter(|n| n.has_tag_name("c")) {
            let Some(col) = column(cell.attribute("r").unwrap_or_default()) else {
                continue;
            };
            if col > 24 {
                limited = true;
                continue;
            }
            let raw = cell
                .children()
                .find(|n| n.has_tag_name("v"))
                .and_then(|n| n.text())
                .unwrap_or_default();
            let mut value = match cell.attribute("t") {
                Some("s") if raw.len() < 9 => raw
                    .parse::<usize>()
                    .ok()
                    .and_then(|i| shared.get(i))
                    .cloned()
                    .unwrap_or_else(|| raw.to_owned()),
                Some("inlineStr") => cut(&texts(cell), 350).to_owned(),
                _ => cut(raw, 350).to_owned(),
            };
            if value.is_empty() {
                if let Some(f) = cell.children().find(|n| n.has_tag_name("f")) {
                    value = format!("={}", cut(f.text().unwrap_or_default(), 349))
                }
            }
            values[col] = value;
        }
        while values.len() > 1 && values.last().is_some_and(String::is_empty) {
            values.pop();
        }
        tr(&mut out, values)?;
    }
    out.push_str("</table>");
    if limited {
        out.push_str(&note("预览上限：120 行 × 24 列"))
    }
    Ok((out, count, title))
}
fn directory(z: &mut Archive<'_>, index: usize) -> Result<Page> {
    let count = z.len().div_ceil(100).max(1);
    if index >= count {
        return Err(MISSING);
    }
    let mut body = String::from("<table>");
    tr(&mut body, ["路径", "原始大小"])?;
    for i in (index * 100..z.len()).take(100) {
        let file = z.by_index_raw(i).map_err(|_| ZIP)?;
        let size = if file.is_dir() {
            "目录".to_owned()
        } else {
            format!("{} B", file.size())
        };
        tr(&mut body, [file.name(), size.as_str()])?;
    }
    body.push_str("</table>");
    Ok((body, count, "压缩包目录 · 不解压".to_owned()))
}
pub fn page(src: &mut Source, kind: &str, index: usize) -> Result<Page> {
    let mut z = guarded(src)?;
    match kind {
        "archive" => directory(&mut z, index),
        "word" => word(&mut z, index),
        "slides" => slides(&mut z, index),
        "sheets" => sheets(&mut z, index),
        _ => Err(DOC),
    }
}
