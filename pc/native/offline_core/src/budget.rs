//! Match ArkTS UTF-16 offsets, not byte offsets or Rust scalar indexes.
use crate::{list, n, s, V};
const MAX_ROWS: usize = 192;
const MAX_BYTES: usize = 2 * 1024 * 1024;
pub const CONTEXT: usize = 64;
const CONTEXT_BYTES: usize = 384 * 1024;

pub fn body(m: &V) -> bool {
    let role = s(m, "role");
    let text = s(m, "text");
    if !matches!(role, "user" | "assistant")
        || s(m, "phase") == "commentary"
        || s(m, "id").starts_with("local-")
        || text.trim().is_empty()
        || (role == "assistant" && text.trim() == "生成的图片")
    {
        return false;
    }
    let mut ranges = Vec::new();
    for r in list(m, "resources") {
        for span in list(r, "inlineRanges") {
            if s(span, "kind") == "image"
                || matches!(
                    s(r, "kind"),
                    "image" | "inlineImage" | "file" | "visualization"
                )
            {
                let start = n(span, "start").max(0) as usize;
                ranges.push((
                    start,
                    start.saturating_add(n(span, "length").max(0) as usize),
                ));
            }
        }
    }
    if ranges.is_empty() {
        return true;
    }
    let encoded: Vec<_> = text.encode_utf16().collect();
    let mut cursor = 0;
    ranges.sort_unstable();
    for (start, end) in ranges {
        let begin = start.min(encoded.len());
        if cursor < begin
            && !String::from_utf16_lossy(&encoded[cursor..begin])
                .trim()
                .is_empty()
        {
            return true;
        }
        cursor = cursor.max(end.min(encoded.len()));
    }
    !String::from_utf16_lossy(&encoded[cursor..])
        .trim()
        .is_empty()
}
#[derive(Default)]
pub struct Budget {
    pub limit: usize,
    pub recent: bool,
    pub text: usize,
    rows: usize,
    bytes: usize,
    pub context: usize,
    context_bytes: usize,
    last_size: usize,
    pub omitted: bool,
}

pub enum Accept {
    Keep,
    Skip,
    End,
}
impl Budget {
    pub fn new(limit: usize, recent: bool) -> Self {
        Self {
            limit,
            recent,
            ..Self::default()
        }
    }
    fn overflow(&self, sz: usize) -> bool {
        self.context >= CONTEXT.min(MAX_ROWS - self.limit)
            || self.context_bytes + sz > CONTEXT_BYTES
    }
    pub fn accept(&mut self, message: &V) -> Accept {
        if self.text >= self.limit || self.rows >= MAX_ROWS {
            return Accept::End;
        }
        let is_body = body(message);
        let size = serde_json::to_vec(message).unwrap().len() + 1;
        if self.recent
            && self.rows > 0
            && !is_body
            && (self.overflow(size) || self.bytes + size > MAX_BYTES)
        {
            self.omitted = true;
            return Accept::Skip;
        }
        if self.rows > 0 && self.bytes + size > MAX_BYTES {
            return Accept::End;
        }
        self.omitted = false;
        self.rows += 1;
        self.bytes += size;
        self.last_size = size;
        if is_body {
            self.text += 1
        } else if self.recent {
            self.context += 1;
            self.context_bytes += size;
        }
        Accept::Keep
    }
    pub fn reclassify(&mut self) -> bool {
        self.text -= 1;
        if !self.recent {
            return true;
        }
        if self.rows > 1 && self.overflow(self.last_size) {
            self.omitted = true;
            self.rows -= 1;
            self.bytes -= self.last_size;
            return false;
        }
        self.context += 1;
        self.context_bytes += self.last_size;
        true
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn emoji_span_and_commentary() {
        let mut m = json!({"role":"assistant","text":"📷 图","resources":[{"kind":"file","inlineRanges":[{"start":0,"length":4}]}]});
        assert!(!body(&m));
        m["text"] = "📷 图文字".into();
        assert!(body(&m));
        m["phase"] = "commentary".into();
        assert!(!body(&m));
    }
}
