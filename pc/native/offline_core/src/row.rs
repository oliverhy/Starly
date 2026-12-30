//! Decode immutable, public timeline rows. Never retain command input, output,
//! attachment bytes or speculative data in the raw index.
use crate::{json, list, phase, s, Result, V};
use chrono::DateTime;
use sha1::Sha1;
use sha2::{Digest, Sha256};
use std::path::Path;

pub type Policy<'a> = dyn FnMut(&[u8], u64) -> Result<V> + 'a;

pub fn exact(row: &V) -> f64 {
    DateTime::parse_from_rfc3339(s(row, "timestamp"))
        .map_or(0., |t| t.timestamp_micros() as f64 / 1e6)
}
fn turn(p: &V) -> &str {
    if s(p, "turn_id").is_empty() {
        s(&p["internal_chat_message_metadata_passthrough"], "turn_id")
    } else {
        s(p, "turn_id")
    }
}

fn stable(p: &V, role: &str, text: &str, time: i64) -> String {
    let id = s(p, "id").trim();
    if !id.is_empty() {
        return id.into();
    }
    // Match the Python id, including default separators and UTF-8.
    let id = format!(
        r#"{{"images": [], "role": "{}", "text": {}, "timestamp": {}}}"#,
        role,
        V::from(text),
        time
    );
    format!("{:x}", Sha1::digest(id.as_bytes()))[..24].to_owned()
}

fn plain(p: &V, agent: bool) -> Option<String> {
    let mut parts = Vec::new();
    if agent {
        parts.push(p.get("message")?.as_str()?);
    } else {
        for block in list(p, "content") {
            match s(block, "type") {
                "input_text" | "output_text" | "text" => {
                    let t = block.get("text")?.as_str()?;
                    if [
                        "<environment_context>",
                        "<recommended_plugins>",
                        "<permissions instructions>",
                        "<app-context>",
                        "<turn_aborted>",
                        "<external_codex_apps_open_page>",
                    ]
                    .iter()
                    .any(|x| t.trim_start().starts_with(x))
                    {
                        continue;
                    }
                    parts.push(t)
                }
                _ => return None,
            }
        }
    }
    let text = parts.join("\n").replace("\r\n", "\n").replace('\r', "\n");
    // Existing rich-text, attachment and hidden-block policies are the only
    // authority for anything that may involve markup or references.
    if text.contains(['[', '<', '\u{e000}', '\u{e200}', ':']) {
        return None;
    }
    Some(text.trim().into())
}

pub fn command(row: &V, done: bool, closed: bool) -> Option<V> {
    let p = &row["payload"];
    let id = s(p, "call_id");
    if id.is_empty() || s(p, "name") != "exec_command" {
        return None;
    }
    let (status, title) = if done {
        ("completed", "已运行命令")
    } else if closed {
        ("incomplete", "命令未完成")
    } else {
        ("running", "正在运行命令")
    };
    let key = format!("{:x}", Sha256::digest(id.as_bytes()));
    Some(
        json!({"id":format!("activity-command-{}",&key[..24]),"role":"activity","text":title,
        "activityKind":"command","activityStatus":status,"images":[],"resources":[],
        "timestamp":exact(row) as i64,"turnId":turn(p)}),
    )
}

fn output_detail(p: &V) -> V {
    let mut detail = json!({"version":1,"kind":"command","status":"completed"});
    let duration = p
        .get("durationMs")
        .or_else(|| p.get("duration_ms"))
        .or_else(|| p.get("duration"));
    if let Some(d) = duration {
        let ms = if d.is_object() {
            let nanos = d
                .get("nanos")
                .map_or(Some(0), V::as_u64)
                .filter(|v| *v < 1_000_000_000);
            d["secs"]
                .as_u64()
                .filter(|v| *v <= 604800)
                .zip(nanos)
                .map(|(a, b)| a * 1000 + b / 1_000_000)
        } else {
            d.as_u64()
        };
        if let Some(v) = ms.filter(|ms| *ms <= 604800000) {
            detail["durationMs"] = v.into()
        }
    }
    if let Some(code) = p
        .get("exitCode")
        .or_else(|| p.get("exit_code"))
        .and_then(V::as_i64)
        .filter(|v| i32::try_from(*v).is_ok())
    {
        detail["exitCode"] = code.into();
    }
    if let Some(out) = p
        .get("aggregatedOutput")
        .or_else(|| p.get("aggregated_output"))
        .or_else(|| p.get("output"))
        .and_then(V::as_str)
    {
        let end = out.char_indices().nth(65536).map_or(out.len(), |x| x.0);
        let part = &out[..end];
        detail["outputLines"] = (memchr::memchr_iter(b'\n', part.as_bytes()).count()
            + usize::from(!part.is_empty() && !part.ends_with('\n')))
        .into();
        detail["outputCountPartial"] = (end < out.len()).into();
    }
    if detail.as_object().unwrap().len() > 3 {
        detail
    } else {
        V::Null
    }
}

fn images(p: &V, raw: &[u8], path: &Path, offset: u64, time: i64) -> Option<V> {
    let blocks = if let Some(a) = p["output"].as_array() {
        a.as_slice()
    } else {
        std::slice::from_ref(&p["output"])
    };
    let mut selected = blocks
        .iter()
        .enumerate()
        .filter(|(_, b)| {
            matches!(
                s(b, "type"),
                "image" | "input_image" | "localImage" | "inputImage"
            )
        })
        .peekable();
    if selected.peek().is_none() {
        return Some(V::Null);
    }
    let hash = format!("{:x}", Sha256::digest(raw));
    let mut resources = Vec::new();
    let mut count = 0;
    for (index, b) in selected {
        count += 1;
        if count > 16 {
            continue;
        }
        let url = b.get("image_url").or_else(|| b.get("imageUrl"))?.as_str()?;
        let (head, data) = url.split_once(',')?;
        let head = head.to_ascii_lowercase();
        let mime = head.strip_prefix("data:image/")?.strip_suffix(";base64")?;
        if !matches!(mime, "png" | "jpeg" | "gif" | "webp") || !data.is_ascii() {
            return None;
        }
        let size =
            (data.len() * 3 / 4).saturating_sub(data.len() - data.trim_end_matches('=').len());
        let ext = if mime == "jpeg" { "jpg" } else { mime };
        resources.push(json!({"kind":"image","title":format!("图片 {count}"),
            "name":format!("image-{count}.{ext}"),"mimeType":format!("image/{mime}"),"size":size,
            "rolloutPath":path,"rolloutOffset":offset,"rolloutHash":hash,"imageIndex":index}));
    }
    Some(
        json!({"id":format!("activity-image-{}",&hash[..24]),"role":"activity",
        "text":format!("已查看 {count} 张图像"),"activityKind":"image","activityStatus":"completed",
        "imageCount":count,"images":[],"resources":resources,"timestamp":time,
        "turnId":s(&p["internal_chat_message_metadata_passthrough"],"turn_id")}),
    )
}

pub fn decode(raw: &[u8], path: &Path, offset: u64, policy: &mut Policy) -> Result<Option<V>> {
    let Ok(data) = serde_json::from_slice::<V>(raw) else {
        return Ok(None);
    };
    let p = &data["payload"];
    if !p.is_object() {
        return Ok(None);
    }
    let kind = s(p, "type");
    let mut row =
        json!({"timestamp":data["timestamp"],"payload":{"type":kind,"turn_id":s(p,"turn_id")}});
    let time = exact(&row) as i64;
    match kind {
        "message" | "agent_message" => {
            let agent = kind == "agent_message";
            if !agent && s(&data, "type") != "response_item" {
                return Ok(Some(row));
            }
            let role = if agent { "assistant" } else { s(p, "role") };
            if !matches!(role, "user" | "assistant") {
                return Ok(Some(row));
            }
            row["payload"]["role"] = role.into();
            let Some(text) = plain(p, agent) else {
                return policy(raw, offset).map(Some);
            };
            if !text.is_empty() {
                let mut m = json!({"id":stable(p,role,&text,time),"role":role,"text":text,"images":[],"resources":[],
                    "timestamp":time,"turnId":turn(p)});
                if role == "assistant" {
                    m["phase"] = phase(p).into()
                }
                row["visible"] = m;
            }
        }
        "custom_tool_call" | "function_call" => {
            row["payload"]["call_id"] = s(p, "call_id").into();
            row["payload"]["turn_id"] = turn(p).into();
            let name = s(p, "name").to_ascii_lowercase();
            if matches!(
                name.as_str(),
                "exec_command" | "shell_command" | "run_command" | "shell"
            ) || (name == "exec"
                && p.get("input")
                    .or_else(|| p.get("arguments"))
                    .is_some_and(|val| {
                        val.as_str().map_or_else(
                            || val.to_string().contains("exec_command"),
                            |v| v.contains("exec_command"),
                        )
                    }))
            {
                row["payload"]["name"] = "exec_command".into();
            }
        }
        "custom_tool_call_output" | "function_call_output" => {
            row["payload"]["call_id"] = s(p, "call_id").into();
            row["result"] = output_detail(p);
            let Some(img) = images(p, raw, path, offset, time) else {
                return policy(raw, offset).map(Some);
            };
            row["visible"] = img;
        }
        "item_started" | "item_completed" => {
            let item = &p["item"];
            let name = s(item, "type").to_ascii_lowercase().replace('_', "");
            if item.get("id").is_some()
                && matches!(
                    name.as_str(),
                    "commandexecution"
                        | "filechange"
                        | "websearch"
                        | "mcptoolcall"
                        | "dynamictoolcall"
                        | "collabagenttoolcall"
                        | "plan"
                        | "reasoning"
                )
            {
                return policy(raw, offset).map(Some);
            }
        }
        "patch_apply_end"
        | "web_search_end"
        | "mcp_tool_call_end"
        | "agent_reasoning"
        | "image_generation_end" => return policy(raw, offset).map(Some),
        _ => (),
    }
    Ok(Some(row))
}
