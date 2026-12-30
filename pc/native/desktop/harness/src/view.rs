//! Project only public chat text, cursor metadata and display model routes.
//! Hidden blocks, provider configuration and full working paths never leave here.
use crate::{field, id_valid, json, Result, HISTORY_BYTES, MAX_TEXT, TEXT_ROWS, V, VERSION};
use std::collections::{BTreeMap, HashSet};
pub fn cut(input: &str, limit: usize) -> &str {
    &input[..input
        .char_indices()
        .nth(limit)
        .map(|(at, _)| at)
        .unwrap_or(input.len())]
}
pub const TOP: i64 = 1_i64 << 53;
pub fn seq(v: &V) -> Option<i64> {
    v.as_i64().filter(|n| (1..TOP).contains(n))
}
pub fn history_request(sid: &str, before: i64) -> V {
    let mut v = json!({"address":{"kind":"session","sessionId":sid},"maxMessages":28});
    if before > 0 {
        v["beforeSeq"] = before.into()
    }
    v
}
fn bounded<'a>(parts: impl IntoIterator<Item = &'a str>, lines: bool) -> String {
    let mut output = String::new();
    let mut left = MAX_TEXT + 1;
    for (i, part) in parts.into_iter().enumerate() {
        if lines && i > 0 {
            output.push('\n');
            left -= 1
        }
        let v = cut(part, left);
        output.push_str(v);
        left -= v.chars().count();
        if left == 0 {
            break;
        }
    }
    output
}
pub fn compact(stream: &V) -> String {
    let parts = stream
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["type"] == "text-chunks")
        .flat_map(|row| row["texts"].as_array().into_iter().flatten())
        .filter_map(V::as_str);
    bounded(parts, false)
}
fn blocks(content: &V) -> String {
    if let Some(text) = content.as_str() {
        return cut(text, MAX_TEXT + 1).to_string();
    }
    bounded(
        content
            .as_array()
            .into_iter()
            .flatten()
            .filter(|row| row["type"] == "text")
            .filter_map(|row| row["text"].as_str()),
        true,
    )
}
pub fn transcript(event: &V) -> Option<V> {
    let seq = seq(&event["seq"])?;
    let data = &event["data"];
    let (role, msg) = match field(event, "type") {
        "user/message"
            if data["source"]["kind"].is_null()
                || matches!(field(&data["source"], "kind"), "user" | "user-rpc") =>
        {
            ("user", data)
        }
        "assistant/message" => ("assistant", &data["message"]),
        _ => return None,
    };
    let mut text = blocks(&msg["content"]);
    if text.is_empty() && role == "assistant" {
        text = compact(&data["stream"])
    }
    if text.trim().is_empty() {
        return None;
    }
    let visible = cut(&text, MAX_TEXT);
    let mut row = json!({"seq":seq,"role":role,"text":visible,"time":event["time"].as_i64().unwrap_or_default()});
    if visible.len() != text.len() {
        row["truncated"] = true.into()
    }
    Some(row)
}
pub fn history(frame: &V) -> V {
    let mut rows = BTreeMap::new();
    let mut oldest = 0;
    let mut clipped = false;
    for record in frame["records"].as_array().into_iter().flatten() {
        let event = &record["event"];
        let Some(seq) = seq(&event["seq"]) else {
            continue;
        };
        if oldest == 0 || seq < oldest {
            oldest = seq
        }
        if let Some(row) = transcript(event) {
            rows.insert(seq, row);
            if rows.len() > TEXT_ROWS {
                rows.pop_first();
                clipped = true
            }
        }
    }
    let mut messages = Vec::new();
    let mut remaining = HISTORY_BYTES;
    for (_, row) in rows.into_iter().rev() {
        let length = row.to_string().len() + 1;
        if !messages.is_empty() && length > remaining {
            clipped = true;
            break;
        }
        messages.push(row);
        remaining = remaining.saturating_sub(length);
    }
    messages.reverse();
    let before = messages
        .first()
        .and_then(|v| seq(&v["seq"]))
        .unwrap_or(oldest);
    json!({"messages":messages,"hasMore":clipped||(frame["hasMore"]==true&&before>1),"before":before})
}
fn route(v: &V) -> V {
    for k in ["model", "provider"] {
        let label = field(v, k);
        if label.is_empty()||label.trim()!=label||label.chars().count()>180||label.chars().any(|c|c.is_control()||c!=' '&&c.is_whitespace()||matches!(c,'\u{200b}'..='\u{200f}'|'\u{202a}'..='\u{202e}'|'\u{2060}'..='\u{206f}'|'\u{feff}')){return V::Null}
    }
    json!({"provider":v["provider"],"model":v["model"]})
}
pub fn unavailable(at: i64) -> V {
    json!({"asOfSeq":at,"next":null,"lastUsed":null})
}
pub fn model(v: &V) -> V {
    let Some(seq) = v["asOfSeq"].as_i64().filter(|n| (-1..TOP).contains(n)) else {
        return unavailable(-1);
    };
    let fields = &v["values"]["modelSelection"];
    json!({"asOfSeq":seq,"next":route(&fields["next"]),"lastUsed":route(&fields["lastUsed"])})
}
pub fn sessions(value: &V) -> Result<Vec<V>> {
    let rows = value["items"].as_array().ok_or(VERSION)?;
    let mut sorted = rows.iter().collect::<Vec<_>>();
    let stamp = |item: &V| item["updatedAt"].as_i64().unwrap_or_default();
    sorted.sort_by_key(|item| std::cmp::Reverse(stamp(item)));
    let mut known = HashSet::new();
    let mut result = Vec::new();
    for raw in sorted {
        let sid = field(raw, "sessionId");
        if !id_valid(sid, 180)
            || raw["origin"] == "subagent"
            || raw["formatStatus"] == "migration-required"
            || !known.insert(sid)
        {
            continue;
        }
        let values = &raw["projections"]["values"];
        let label = values
            .get("title")
            .or_else(|| values.get("sessionTitle"))
            .or_else(|| values.get("session/title"))
            .unwrap_or(&raw["title"]);
        let title = if label.is_object() {
            label.get("title").unwrap_or(&label["text"])
        } else {
            label
        };
        let title = match title.as_str().filter(|s| !s.trim().is_empty()) {
            Some(name) => cut(name, 160).to_owned(),
            None if raw["blank"] == true => "未命名会话".to_owned(),
            None => format!("会话 · {}", &sid[sid.len().saturating_sub(8)..]),
        };
        let folder = field(raw, "cwd")
            .trim_end_matches(['/', '\\'])
            .rsplit(['/', '\\'])
            .next()
            .unwrap_or_default();
        result.push(json!({"id":sid,"title":title,"project":cut(folder,100),"running":raw["running"]==true,"updatedAt":stamp(raw)}));
        if result.len() == 160 {
            break;
        }
    }
    Ok(result)
}
