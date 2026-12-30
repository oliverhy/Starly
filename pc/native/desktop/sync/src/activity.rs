//! Produce one public activity row and (separately) optional private counts.
//! Tool inputs/outputs, patches and absolute paths never become fields.
use crate::{json, list, s, V};
use regex::Regex;
use sha1::Sha1;
use sha2::{Digest, Sha256};
use std::sync::OnceLock;

pub(crate) fn digest(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}
pub(crate) fn legacy(data: &[u8]) -> String {
    format!("{:x}", Sha1::digest(data))[..24].into()
}

fn clean(text: &str, limit: usize) -> String {
    static FILTER: OnceLock<Vec<(Regex, &'static str)>> = OnceLock::new();
    let mut text = text.trim().chars().take(32768).collect::<String>();
    for (re,replacement) in FILTER.get_or_init(||vec![
        (Regex::new(r"(?is)-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\z)").unwrap(),"[已隐藏私钥]"),
        (Regex::new(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+").unwrap(),"Bearer [已隐藏]"),
        (Regex::new(r"\bsk-[A-Za-z0-9_-]{12,}\b").unwrap(),"[已隐藏密钥]"),
        (Regex::new(r"(?i)\b(password|passwd|token|secret|api[_-]?key)\s*[:=]\s*[^\s,;]+").unwrap(),"$1=[已隐藏]"),
    ]){
        text=re.replace_all(&text,*replacement).into_owned()
    }
    text.chars().take(limit).collect()
}
fn filename(raw: &str) -> Option<&str> {
    static EXCLUDE: OnceLock<Regex> = OnceLock::new();
    let name = raw.rsplit(['\\', '/']).next()?;
    if name.is_empty()||name=="."||name==".."||name.chars().count()>96||
        !name.chars().all(|c|c.is_ascii_alphanumeric()||" -_.".contains(c)||('\u{3400}'..='\u{9fff}').contains(&c)) ||
        EXCLUDE.get_or_init(||Regex::new(r"(?i)password|passwd|credential|secret|token|certificat|keystore|id_[rd]sa|id_ed25519|^\.env|^\.git|^auth\b|\.(pem|key|pfx|p12|jks|kdbx)$|[a-zA-Z0-9]{33,}").unwrap()).is_match(name)
        {return None}
    Some(name)
}
fn action(item: &V) -> &'static str {
    let parsed = if item["commandActions"].is_array() {
        list(item, "commandActions")
    } else {
        list(item, "parsed_cmd")
    };
    if let [one] = parsed {
        match s(one, "type")
            .to_ascii_lowercase()
            .replace('_', "")
            .as_str()
        {
            "read" => return "读取文件",
            "listfiles" => return "列出文件",
            "search" => return "搜索代码",
            _ => (),
        }
    }
    let raw = if item["command"].is_array() {
        list(item, "command")
            .iter()
            .take(8)
            .filter_map(V::as_str)
            .map(|x| x.chars().take(1024).collect::<String>())
            .collect::<Vec<_>>()
            .join(" ")
    } else {
        s(item, "command").chars().take(1024).collect()
    };
    let lower = raw.trim().to_ascii_lowercase().replace('\\', "/");
    let mut parts: Vec<_> = lower
        .split_whitespace()
        .take(20)
        .map(|x| x.trim_matches(['\'', '"']))
        .collect();
    let program = |name: &str| {
        name.rsplit('/')
            .next()
            .unwrap_or_default()
            .trim_end_matches(".exe")
            .to_owned()
    };
    if parts
        .first()
        .is_some_and(|p| matches!(program(p).as_str(), "powershell" | "pwsh" | "sh" | "bash"))
    {
        if let Some(i) = parts
            .iter()
            .position(|v| matches!(*v, "-command" | "-lc" | "-c"))
        {
            parts.drain(..=i);
        }
    }
    let Some(head) = parts.first() else {
        return "运行命令";
    };
    let p = program(head);
    if p == "hdc" && parts.len() >= 3 && parts[1] == "-t" {
        parts.drain(1..3);
    }
    match (
        p.as_str(),
        parts.get(1).copied().unwrap_or(""),
        parts.get(2).copied().unwrap_or(""),
    ) {
        ("rg", _, _) if parts.iter().skip(1).take(3).any(|x| *x == "--files") => "列出文件",
        ("rg" | "grep", _, _) => "搜索代码",
        ("select-string", _, _) => "搜索文本",
        ("get-content" | "cat", _, _) => "读取文件",
        ("get-childitem" | "ls", _, _) => "列出文件",
        ("get-process", _, _) => "查看进程",
        ("get-filehash", _, _) => "核对文件哈希",
        ("test-path", _, _) => "检查路径",
        ("get-item", _, _) => "查看文件信息",
        ("python" | "python3", "-m", "unittest" | "pytest")
        | ("pytest", _, _)
        | ("npm" | "cargo", "test", _) => "运行测试",
        ("node", path, _) if path.ends_with("-regression.cjs") || path.ends_with(".test.js") => {
            "运行回归测试"
        }
        ("hvigorw" | "hvigorw.bat", _, _) => "运行鸿蒙构建",
        ("cargo", "build", _) => "构建项目",
        ("git", "status", _) => "检查工作区",
        ("git", "diff", _) => "对比代码修改",
        ("git", "log", _) => "查看提交记录",
        ("hdc", "list", _) => "查看已连接设备",
        ("hdc", "install", _) => "安装应用",
        ("hdc", "file", "recv") => "接收设备文件",
        ("hdc", "shell", "snapshot_display") => "截取设备画面",
        ("hdc", "shell", "hidumper") => "查询设备状态",
        ("hdc", "shell", "uitest") => "操作设备界面",
        ("hdc", "shell", "aa") => "调用应用管理器",
        _ => "运行命令",
    }
}

fn change_info(v: &V) -> (usize, Vec<V>) {
    let mut files = Vec::new();
    let mut add = |path: &str, info: &V| {
        if files.len() >= 12 {
            return;
        }
        let Some(name) = filename(path) else { return };
        let raw = info.get("kind").unwrap_or(&info["type"]);
        let kind = match raw
            .as_str()
            .unwrap_or(s(raw, "type"))
            .to_ascii_lowercase()
            .as_str()
        {
            "add" | "create" => "add",
            "update" | "modify" => "update",
            "delete" | "remove" => "delete",
            "rename" | "move" => "rename",
            _ => "",
        };
        files.push(json!({"name":name,"change":kind}));
    };
    let count = match v {
        V::Array(a) => {
            for item in a.iter().take(24) {
                add(s(item, "path"), item)
            }
            a.len()
        }
        V::Object(m) => {
            for (p, item) in m.iter().take(24) {
                add(p, item)
            }
            m.len()
        }
        _ => 0,
    };
    (count, files)
}
fn code(v: &V) -> Option<i64> {
    v.get("exitCode")
        .or_else(|| v.get("exit_code"))
        .and_then(V::as_i64)
        .filter(|n| i32::try_from(*n).is_ok())
}
pub fn detail(kind: &str, status: &str, item: &V) -> V {
    if !matches!(kind, "command" | "file") {
        return V::Null;
    }
    let mut out = json!({"version":1,"kind":kind,"status":status});
    let duration = item
        .get("durationMs")
        .or_else(|| item.get("duration_ms"))
        .unwrap_or(&item["duration"]);
    let ms = if duration.is_object() {
        duration["secs"]
            .as_u64()
            .filter(|v| *v <= 604800)
            .zip(
                duration
                    .get("nanos")
                    .map_or(Some(0), V::as_u64)
                    .filter(|v| *v < 1_000_000_000),
            )
            .map(|(secs, ns)| secs * 1000 + ns / 1_000_000)
    } else {
        duration.as_u64()
    };
    if let Some(ms) = ms.filter(|v| *v <= 604800000) {
        out["durationMs"] = ms.into()
    }
    if kind == "command" {
        if let Some(c) = code(item) {
            out["exitCode"] = c.into()
        }
        if let Some(raw) = item
            .get("aggregatedOutput")
            .or_else(|| item.get("aggregated_output"))
            .or_else(|| item.get("output"))
            .and_then(V::as_str)
        {
            let end = raw.char_indices().nth(65536).map_or(raw.len(), |x| x.0);
            let part = &raw[..end];
            out["outputLines"] = (part.matches('\n').count()
                + usize::from(!part.is_empty() && !part.ends_with('\n')))
            .into();
            out["outputCountPartial"] = (end < raw.len()).into();
        }
    } else if item["changes"].is_array() || item["changes"].is_object() {
        let (count, files) = change_info(&item["changes"]);
        out["changeCount"] = count.into();
        out["files"] = files.into()
    }
    if out.as_object().is_some_and(|m| m.len() > 3) {
        out
    } else {
        V::Null
    }
}

fn change_description(item: &V, limit: usize) -> String {
    let (count, files) = change_info(&item["changes"]);
    let mut text = files
        .iter()
        .take(limit)
        .map(|r| s(r, "name"))
        .collect::<Vec<_>>()
        .join(if limit == 6 { "、" } else { "\n" });
    if limit == 8 && count > 8 {
        text.push_str(&format!("\n另有 {} 项", count - 8))
    }
    text
}

pub(crate) fn structured(item: &V, turn: &str, time: i64, done: bool) -> Option<V> {
    let identity = s(item, "id");
    if identity.is_empty() {
        return None;
    }
    let mut state = match s(item, "status").to_ascii_lowercase().as_str() {
        "failed" | "declined" | "denied" => "failed",
        "interrupted" | "cancelled" | "canceled" => "incomplete",
        _ if done => "completed",
        _ => "running",
    };
    let (kind, label, description) = match s(item, "type")
        .to_ascii_lowercase()
        .replace('_', "")
        .as_str()
    {
        "commandexecution" => {
            let d = if let Some(c) = code(item) {
                if c != 0 {
                    state = "failed"
                }
                format!("退出码：{c}")
            } else {
                String::new()
            };
            ("command", action(item), d)
        }
        "filechange" => ("file", "文件修改", change_description(item, 8)),
        "websearch" => ("web", "网页搜索", String::new()),
        "mcptoolcall" | "dynamictoolcall" | "collabagenttoolcall" => {
            let d = item
                .get("contentItems")
                .or_else(|| item.get("content_items"))
                .unwrap_or(&item["result"]["content"])
                .as_array()
                .map(|a| format!("返回了 {} 项结果（未同步原始输出）", a.len()))
                .unwrap_or_default();
            ("tool", "外部工具", d)
        }
        "plan" => {
            let body = item.get("plan").unwrap_or(&item["text"]);
            let plan = if let Some(plan) = body.as_array() {
                plan.iter()
                    .take(20)
                    .filter_map(|step| {
                        let text = step["step"].as_str()?;
                        let progress = match s(step, "status") {
                            "completed" => "（完成）",
                            "inProgress" => "（进行中）",
                            "pending" => "（待处理）",
                            _ => "",
                        };
                        Some(format!("- {text}{progress}"))
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            } else {
                body.as_str().unwrap_or_default().to_owned()
            };
            ("plan", "执行计划", clean(&plan, 2000))
        }
        "reasoning" => {
            // Only an explicit public summary. Never the private item content.
            let value = item.get("summary").unwrap_or(&item["summary_text"]);
            let desc = if let Some(a) = value.as_array() {
                a.iter()
                    .filter_map(V::as_str)
                    .take(24)
                    .collect::<Vec<_>>()
                    .join("\n")
            } else {
                value.as_str().unwrap_or_default().to_owned()
            };
            let d = clean(&desc, 600);
            if d.is_empty() {
                return None;
            }
            ("reasoning", "公开思考摘要", d)
        }
        _ => return None,
    };
    let title = if kind == "command" {
        match (state, label) {
            ("running", _) => format!("正在{label}"),
            ("failed", _) => format!("{label}失败"),
            ("incomplete", "运行命令") => "命令未完成".into(),
            ("incomplete", _) => format!("{label}未完成"),
            _ => format!("已{label}"),
        }
    } else {
        let prefix = match state {
            "running" => "进行中",
            "failed" => "失败",
            "incomplete" => "未完成",
            _ => "已完成",
        };
        format!("{prefix} · {label}")
    };
    Some(
        json!({"id":format!("activity-item-{}",&digest(identity.as_bytes())[..24]),"role":"activity","text":title,
        "activityDetail":description,"activityKind":kind,"activityStatus":state,"turnId":turn,"timestamp":time,
        "images":[],"resources":[]}),
    )
}

pub(crate) fn fallback(item: &V, raw: &[u8], time: i64) -> Option<V> {
    let mut status = "completed";
    let (kind, title, desc) = match s(item, "type") {
        "patch_apply_end" => {
            let title = if item["success"] == true {
                "文件修改完成"
            } else {
                status = "failed";
                "文件修改失败"
            };
            ("file", title, change_description(item, 6))
        }
        "web_search_end" => ("web", "网页搜索完成", String::new()),
        "mcp_tool_call_end" => ("tool", "外部工具调用完成", String::new()),
        "agent_reasoning" => {
            let text = clean(s(item, "text"), 600);
            if text.is_empty() {
                return None;
            }
            ("reasoning", "思考摘要", text)
        }
        _ => return None,
    };
    Some(
        json!({"id":legacy(raw),"role":"activity","kind":kind,"title":title,"text":title,"status":status,"activityDetail":desc,
        "activityKind":kind,"activityStatus":status,"turnId":s(item,"turn_id"),"timestamp":time,"images":[],"resources":[]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn private_literals_are_not_details() {
        let item = json!({"type":"commandExecution","id":"test","command":["hdc","-t","PRIVATE","shell","uitest","dumpLayout"],
            "aggregatedOutput":"private content\nabcdef","exitCode":7,"duration":{"secs":1,"nanos":500000000}});
        let row = structured(&item, "t", 10, true).unwrap();
        assert_eq!(row["activityStatus"], "failed");
        assert_eq!(row["text"], "操作设备界面失败");
        let d = detail("command", "failed", &item);
        assert_eq!(d["durationMs"], 1500);
        assert_eq!(d["outputLines"], 2);
        assert!(!d.to_string().contains("private"));
        assert!(!row.to_string().contains("PRIVATE"));
        let files = json!({"type":"fileChange","id":"x","changes":[{"path":"C:/a/.env.local"},{"path":"C:/a/token.db"},{"path":"D:/data/src/main.rs","kind":"modify"}]});
        assert_eq!(
            detail("file", "completed", &files)["files"],
            json!([{"name":"main.rs","change":"update"}])
        );
    }
}
