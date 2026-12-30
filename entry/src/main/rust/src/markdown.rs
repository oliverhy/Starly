// Shared by the app and the offline reference harness.
//! Incremental text-only Markdown. Keys, indices and offsets use UTF-16,
//! whereas internal slices use byte offsets. No ArkUI objects or highlighting.
use crate::{text::js_space, units};
use regex::Regex;
use serde::Serialize;
use std::{borrow::Cow, sync::LazyLock};

macro_rules! pattern {
    ($name:ident, $regex:expr) => {
        static $name: LazyLock<Regex> = LazyLock::new(|| {
            let pattern = $regex.replace(r"\s", r"[\s\u{feff}--\u{0085}]");
            Regex::new(&pattern).unwrap()
        });
    };
}
pattern!(OPEN, r"^\s{0,3}(`{3,}|~{3,})(.*)$");
pattern!(CLOSE, r"^\s{0,3}(`{3,}|~{3,})\s*$");
pattern!(LIST, r"^(\s*)([-+*]|[0-9]+[.)])\s+(.+)$");
pattern!(HEAD, r"^\s{0,3}(#{1,6})\s+(.+)$");
pattern!(UNDER, r"^ {0,3}(?:=+|-+)\s*$");
pattern!(QUOTE, r"^\s{0,3}>\s?(.*)$");
pattern!(DIVIDER, r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$");
pattern!(TASK, r"^\[([ xX])\]\s+(.+)$");
pattern!(CELL, r"^:?-{3,}:?$");
pattern!(
    STYLE,
    r"(`[^`\n]+`|\*\*[^*\n]+\*\*|~~[^~\n]+~~|\*[^*\n]+\*|_[^_\n]+_)"
);
pattern!(
    META,
    r#"`+|:codex-annotation\{[ \t]*index="[1-9][0-9]*"(?:[ \t]+id="[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")?[ \t]*\}"#
);
pattern!(TICKS, r"`+");
pattern!(INLINE_VIS, r"::codex-inline-vis\{[^}]+\}");

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct Span {
    text: String,
    kind: &'static str,
    resource_index: i32,
}
#[derive(Debug, Serialize)]
struct Row {
    cells: Vec<String>,
    spans: Vec<Vec<Span>>,
    header: bool,
    key: String,
}
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Block {
    kind: &'static str,
    text: String,
    marker: String,
    language: String,
    level: usize,
    pub key: String,
    offset: i64,
    resource_index: i32,
    image_index: i32,
    table_rows: Vec<Row>,
    table_width: usize,
}

fn hash(s: &str, init: u32) -> u32 {
    s.encode_utf16()
        .fold(init, |h, c| (h ^ c as u32).wrapping_mul(16777619))
}
fn make(
    i: usize,
    kind: &'static str,
    text: &str,
    offset: i64,
    level: usize,
    marker: &str,
    lang: &str,
) -> Block {
    let h = hash(
        text,
        hash(&format!("{kind}\n{level}\n{marker}\n{lang}\n"), 2166136261),
    );
    Block {
        kind,
        text: text.into(),
        marker: marker.into(),
        language: lang.into(),
        level,
        key: format!("{i}-{h}"),
        offset,
        resource_index: -1,
        image_index: -1,
        table_rows: vec![],
        table_width: 0,
    }
}

fn cells(line: &str) -> Vec<&str> {
    let s = line.trim_matches(js_space);
    let s = s.strip_prefix('|').unwrap_or(s);
    let s = if s.ends_with("\\|") {
        s
    } else {
        s.strip_suffix('|').unwrap_or(s)
    };
    let (mut idx, mut start, mut ticks) = (0, 0, 0);
    let mut out = vec![];
    let b = s.as_bytes();
    while idx < b.len() {
        match b[idx] {
            b'\\' if b.get(idx + 1) == Some(&b'|') => idx += 2,
            b'`' => {
                let mark = idx;
                while b.get(idx) == Some(&b'`') {
                    idx += 1;
                }
                if ticks == idx - mark {
                    ticks = 0
                } else if ticks == 0 && s[idx..].contains(&s[mark..idx]) {
                    ticks = idx - mark;
                }
            }
            b'|' if ticks == 0 => {
                out.push(s[start..idx].trim_matches(js_space));
                idx += 1;
                start = idx;
            }
            _ => idx += 1,
        }
    }
    out.push(s[start..].trim_matches(js_space));
    out
}

fn styles(s: &str) -> Vec<Span> {
    let visible = INLINE_VIS.replace_all(s, "可视化内容请在电脑端查看");
    let s = visible.as_ref();
    let mut out = vec![];
    let mut start = 0;
    let span = |s: &str, kind| Span {
        text: s.replace("\\|", "|"),
        kind,
        resource_index: -1,
    };
    for cap in STYLE.find_iter(s) {
        let v = cap.as_str();
        let (kind, n) = match v.as_bytes()[0] {
            b'`' => ("code", 1),
            b'~' => ("strike", 2),
            b'*' if v.starts_with("**") => ("bold", 2),
            _ => ("italic", 1),
        };
        if v.starts_with('_') {
            let id = |b: u8| b.is_ascii_alphanumeric() || b == b'_';
            if s[..cap.start()]
                .bytes()
                .next_back()
                .is_some_and(|b| id(b) || b == b'\\')
                || s[cap.end()..].bytes().next().is_some_and(id)
                || v[1..v.len() - 1].trim_matches(js_space).len() != v.len() - 2
            {
                continue;
            }
        }
        if cap.start() > start {
            out.push(span(&s[start..cap.start()], "plain"))
        }
        out.push(span(&v[n..v.len() - n], kind));
        start = cap.end();
    }
    if start < s.len() || out.is_empty() {
        out.push(span(&s[start..], "plain"))
    }
    out
}

fn closing(line: &str, fence: &str) -> bool {
    line.trim_start_matches(js_space).starts_with(fence) && CLOSE.is_match(line)
}

fn annotation(line: &str) -> Cow<'_, str> {
    if !line.contains(":codex-annotation{") || line.starts_with("    ") || line.starts_with('\t') {
        return Cow::Borrowed(line);
    }
    let (mut kept, mut skip) = (0, 0);
    let mut result = String::new();
    for m in META.find_iter(line) {
        if m.start() < skip {
            continue;
        }
        let prev = line[..m.start()].bytes().next_back();
        if m.as_str().starts_with('`') {
            if prev != Some(b'\\') {
                if let Some(close) = TICKS
                    .find_iter(&line[m.end()..])
                    .find(|v| v.len() == m.len())
                {
                    skip = m.end() + close.end();
                }
            }
        } else if !prev.is_some_and(|c| c.is_ascii_alphanumeric() || b"_:/\\-".contains(&c)) {
            let left = &line[kept..m.start()];
            result.push_str(if line[m.end()..].trim_matches(js_space).is_empty() {
                left.trim_end_matches([' ', '\t'])
            } else {
                left
            });
            kept = m.end();
        }
    }
    result.push_str(&line[kept..]);
    Cow::Owned(result)
}
fn display(s: &str) -> Cow<'_, str> {
    if !s.contains(":codex-annotation{") {
        return Cow::Borrowed(s);
    }
    let mut fence = "";
    Cow::Owned(
        s.split('\n')
            .map(|line| {
                if !fence.is_empty() {
                    if closing(line, fence) {
                        fence = "";
                    }
                } else if let Some(c) = OPEN.captures(line) {
                    fence = c.get(1).unwrap().as_str();
                } else {
                    return annotation(line);
                }
                Cow::Borrowed(line)
            })
            .collect::<Vec<_>>()
            .join("\n"),
    )
}

fn checkpoint(s: &str) -> usize {
    let mut fence = "";
    let (mut end, mut offset, mut list) = (0, 0, false);
    for part in s.split_inclusive('\n') {
        let Some(line) = part.strip_suffix('\n') else {
            break;
        };
        offset += part.len();
        if !fence.is_empty() {
            if closing(line, fence) {
                fence = "";
            }
        } else if let Some(c) = OPEN.captures(line) {
            fence = c.get(1).unwrap().as_str();
            list = false;
        } else {
            let line = annotation(line);
            if line.trim_matches(js_space).is_empty() {
                if !list {
                    end = offset;
                }
            } else if LIST.is_match(&line) {
                list = true
            } else if !line.starts_with(js_space) {
                list = false
            }
        }
    }
    end
}
fn language(s: &str) -> String {
    let name = s
        .trim_start_matches(js_space)
        .split(js_space)
        .next()
        .unwrap_or("");
    let mut left = 30;
    name.chars()
        .take_while(|c| {
            left -= c.len_utf16() as i32;
            left >= 0
        })
        .collect()
}

fn parse(source: &str, offset: i64, out: &mut Vec<Block>) {
    let lines: Vec<_> = source.split('\n').collect();
    let mut next = offset;
    let offsets: Vec<_> = lines
        .iter()
        .map(|s| {
            let pos = next;
            next += units(s) as i64 + 1;
            pos
        })
        .collect();
    let mut parents: Vec<usize> = vec![];
    let mut paragraph: Option<usize> = None;
    let flush = |p: &mut Option<usize>, end: usize, out: &mut Vec<Block>| {
        if let Some(j) = p.take() {
            out.push(make(
                out.len(),
                "paragraph",
                &lines[j..end].join("\n"),
                offsets[j],
                0,
                "",
                "",
            ));
        }
    };
    let mut i = 0;
    while i < lines.len() {
        let line = lines[i];
        let at = |tail: &str| offsets[i] + units(&line[..line.len() - tail.len()]) as i64;
        if let Some(open) = OPEN.captures(line) {
            flush(&mut paragraph, i, out);
            parents.clear();
            let lang = language(&open[2]);
            let mut end = i + 1;
            while end < lines.len() && !closing(lines[end], &open[1]) {
                end += 1;
            }
            out.push(make(
                out.len(),
                "code",
                &lines[i + 1..end].join("\n"),
                -1,
                0,
                "",
                &lang,
            ));
            i = end + 1;
            continue;
        }
        if line.trim_matches(js_space).is_empty() {
            flush(&mut paragraph, i, out);
            i += 1;
            continue;
        }
        if line.contains('|') && i + 1 < lines.len() {
            let sep = cells(lines[i + 1]);
            if sep.len() > 1 && sep.iter().all(|s| CELL.is_match(s)) {
                flush(&mut paragraph, i, out);
                parents.clear();
                let mut end = i + 2;
                while end < lines.len() && lines[end].contains('|') {
                    end += 1;
                }
                let table: Vec<_> = lines[i..end].iter().map(|s| cells(s)).collect();
                let width = table.iter().map(Vec::len).max().unwrap();
                let mut block = make(
                    out.len(),
                    if width <= 20 { "table" } else { "paragraph" },
                    &lines[i..end].join("\n"),
                    offsets[i],
                    0,
                    "",
                    "",
                );

                if width <= 20 {
                    block.table_width = width * 128;
                    for (j, columns) in table.iter().enumerate() {
                        if j == 1 {
                            continue;
                        }
                        block.table_rows.push(Row {
                            key: format!("row-{j}"),
                            header: j == 0,
                            spans: columns.iter().map(|s| styles(s)).collect(),
                            cells: columns.iter().map(|s| s.replace("\\|", "|")).collect(),
                        });
                    }
                }
                out.push(block);
                i = end;
                continue;
            }
        }
        if let Some(c) = HEAD.captures(line) {
            flush(&mut paragraph, i, out);
            parents.clear();
            out.push(make(
                out.len(),
                "heading",
                &c[2],
                at(&c[2]),
                c[1].len(),
                "",
                "",
            ));
        } else if paragraph.is_some_and(|j| i == j + 1) && UNDER.is_match(line) {
            let j = paragraph.take().unwrap();
            out.push(make(
                out.len(),
                "heading",
                lines[j],
                offsets[j],
                if line.trim_matches(js_space).starts_with('=') {
                    1
                } else {
                    2
                },
                "",
                "",
            ));
        } else if let Some(c) = LIST.captures(line) {
            flush(&mut paragraph, i, out);
            let indent = units(&c[1]);
            while parents.last().is_some_and(|&n| n >= indent) {
                parents.pop();
            }
            parents.push(indent);
            let task = TASK.captures(&c[3]);
            let (body, marker) = if let Some(t) = &task {
                (&t[2], if &t[1] == " " { "☐" } else { "☑" })
            } else {
                (
                    &c[3],
                    if c[2].as_bytes()[0].is_ascii_digit() {
                        &c[2]
                    } else {
                        "•"
                    },
                )
            };
            out.push(make(
                out.len(),
                "list",
                body,
                at(body),
                (indent / 2).min(3),
                marker,
                "",
            ));
        } else if let Some(c) = QUOTE.captures(line) {
            flush(&mut paragraph, i, out);
            parents.clear();
            out.push(make(out.len(), "quote", &c[1], at(&c[1]), 0, "", ""));
        } else if DIVIDER.is_match(line) {
            flush(&mut paragraph, i, out);
            parents.clear();
            out.push(make(out.len(), "divider", "", -1, 0, "", ""));
        } else {
            let body = line.trim_start_matches([' ', '\t']);
            let indent = line.len() - body.len();
            if indent > 0 && !body.starts_with(js_space) {
                while parents.last().is_some_and(|&n| indent < n + 2) {
                    parents.pop();
                }
                if let Some(&n) = parents.last() {
                    flush(&mut paragraph, i, out);
                    out.push(make(
                        out.len(),
                        "listContinuation",
                        body,
                        at(body),
                        (n / 2).min(3),
                        "",
                        "",
                    ));
                    i += 1;
                    continue;
                }
            }
            parents.clear();
            paragraph.get_or_insert(i);
        }
        i += 1;
    }
    flush(&mut paragraph, lines.len(), out);
}

struct OpenCode {
    fence: String,
    hash: u32,
    last_line: usize,
}

#[derive(Default)]
pub struct Renderer {
    pub disable_code_cache: bool,
    previous: String,
    start: usize,
    offset: i64,
    stable: usize,
    blocks: Vec<Block>,
    code: Option<OpenCode>,
    paragraph: Option<u32>,
}

impl Renderer {
    fn extend_delta(&mut self, delta: &str) -> bool {
        if let Some(h) = &mut self.paragraph {
            // A newline can create a table or setext header; a colon can
            // introduce metadata. Let the normal parser handle both.
            if delta.contains(['\n', ':']) {
                return false;
            }
            self.previous.push_str(delta);
            let block = &mut self.blocks[self.stable];
            block.text.push_str(delta);
            *h = hash(delta, *h);
            block.key = format!("{}-{}", self.stable, h);
            return true;
        }
        // The last code line can still become a closing delimiter.
        let Some(cache) = &mut self.code else {
            return false;
        };
        let last_len = self.previous.len();
        self.previous.push_str(delta);
        let tail = &self.previous[cache.last_line..];
        if tail.split('\n').any(|line| closing(line, &cache.fence)) {
            self.previous.truncate(last_len);
            return false;
        }
        if let Some(pos) = tail.rfind('\n') {
            cache.last_line += pos + 1;
        }
        let block = &mut self.blocks[self.stable];
        block.text.push_str(delta);
        cache.hash = hash(delta, cache.hash);
        block.key = format!("{}-{}", self.stable, cache.hash);
        true
    }

    fn remember_tail(&mut self) {
        self.code = None;
        self.paragraph = None;
        if self.blocks.len() != self.stable + 1 {
            return;
        }
        let suffix = &self.previous[self.start..];
        let block = &self.blocks[self.stable];
        if block.kind != "code" {
            // A single alphabetic-led line cannot become a list, quote,
            // divider, fence or ATX heading just by extending its end.
            if block.kind == "paragraph"
                && suffix
                    .trim_start_matches(js_space)
                    .starts_with(char::is_alphabetic)
                && !suffix.contains(['\n', ':'])
                && block.text == suffix
            {
                self.paragraph = block.key.split_once('-').and_then(|(_, n)| n.parse().ok());
            }
            return;
        }
        let Some((header, body)) = suffix.split_once('\n') else {
            return;
        };
        let Some(open) = OPEN.captures(header) else {
            return;
        };
        if body != block.text {
            return;
        }
        let h = block.key.split_once('-').unwrap().1.parse().unwrap();
        self.code = Some(OpenCode {
            fence: open[1].to_owned(),
            hash: h,
            last_line: self.previous.rfind('\n').unwrap() + 1,
        });
    }

    // Caller supplies LF-normalized text. Pass immutable blocks by index,
    // and for a hot open fence only return the new key; the caller has
    // the appended string already. Never use the key alone to infer equality.
    pub fn patch(&mut self, delta: &str, append: bool) -> serde_json::Result<String> {
        if append && self.extend_delta(delta) {
            if self.paragraph.is_some() {
                return serde_json::to_string(
                    &serde_json::json!({"keep":self.stable,"paragraphKey":self.blocks[self.stable].key}),
                );
            }
            return serde_json::to_string(
                &serde_json::json!({"keep":self.stable,"codeKey":self.blocks[self.stable].key}),
            );
        }
        let keep = if append { self.stable } else { 0 };
        if append {
            let mut full = self.previous.clone();
            full.push_str(delta);
            self.render(&full);
        } else {
            *self = Self::default();
            self.render(delta);
        }
        #[derive(Serialize)]
        struct Patch<'a> {
            keep: usize,
            blocks: &'a [Block],
        }
        serde_json::to_string(&Patch {
            keep,
            blocks: &self.blocks[keep..],
        })
    }

    pub fn render(&mut self, source: &str) -> &[Block] {
        let normalized;
        let s = if source.contains('\r') {
            normalized = source.replace("\r\n", "\n").replace('\r', "\n");
            normalized.as_str()
        } else {
            source
        };
        if !s.starts_with(&self.previous) {
            self.start = 0;
            self.offset = 0;
            self.stable = 0;
            self.code = None;
            self.paragraph = None;
        } else if s.len() == self.previous.len() || self.extend_delta(&s[self.previous.len()..]) {
            return &self.blocks;
        }
        self.previous.clear();
        self.previous.push_str(s);
        self.blocks.truncate(self.stable);
        let suffix = &s[self.start..];
        let split = checkpoint(suffix);
        if split > 0 {
            let stable = display(&suffix[..split]);
            parse(&stable, self.offset, &mut self.blocks);
            self.stable = self.blocks.len();
            self.start += split;
            self.offset += units(&stable) as i64;
        }
        parse(&display(&suffix[split..]), self.offset, &mut self.blocks);
        if !self.disable_code_cache {
            self.remember_tail();
        }
        &self.blocks
    }
}
