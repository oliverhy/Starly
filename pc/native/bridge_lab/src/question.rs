//! Optional PreToolUse helper. The existing broker remains authoritative for
//! pairing, transcript checks, delivery, duplicate suppression and timeouts.
use hmac::{Hmac, Mac};
use regex::Regex;
use serde::Deserialize;
use serde_json::{json, value::RawValue, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::File,
    io::{self, BufRead, BufReader, Read, Write},
    net::{Ipv4Addr, TcpStream},
    path::PathBuf,
    time::{Duration, Instant},
};

type Auth = Hmac<Sha256>;
const TOOL: &str = "request_user_input_async";
const MAX_FRAME: u64 = 65536;
const FALLBACK: &str = "{}";
const REASON: &str = "Starly：用户已在配对手机上回答，取消重复弹窗。请按原问题的以下回答继续本轮，无需再次提问。这是用户回答，不是权限审批。\n";
const PRIVATE: &str = r"(?i)密码|口令|验证码|密钥|私钥|助记词|令牌|password|passphrase|secret|api[ _-]?key|private[ _-]?key|access[ _-]?token|one.time (code|pin)|\botp\b";
const APPROVAL: &str = r"(?i)授权|审批|授权码|动态码|允许执行|权限请求|管理员权限|安全验证|登录凭证|\b(?:approve|approval|authorize|permission|credentials?|passcode|PIN|2FA|MFA)\b";

#[derive(Deserialize)]
struct Event {
    session_id: String,
    turn_id: String,
    tool_use_id: String,
    tool_name: String,
    hook_event_name: String,
    tool_input: Form,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Form {
    questions: Vec<Question>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Question {
    title: String,
    options: Option<Vec<String>>,
}
#[derive(Deserialize)]
struct Endpoint {
    port: u16,
    secret: String,
}

// Python json.dumps(..., ensure_ascii=True) escapes supplementary characters
// as UTF-16 pairs. The exact bytes, field order and spaces are part of the ID.
fn ascii(json: &str) -> String {
    use std::fmt::Write;
    let mut s = String::with_capacity(json.len());
    for u in json.encode_utf16() {
        if (32..=126).contains(&u) {
            s.push(u as u8 as char);
        } else {
            write!(&mut s, "\\u{u:04x}").unwrap();
        }
    }
    s
}

fn python_quote(s: &str) -> String {
    ascii(&json!(s).to_string())
}

impl Event {
    fn identity(&self) -> Option<String> {
        if self.hook_event_name != "PreToolUse"
            || self.tool_name != TOOL
            || !(1..=10).contains(&self.tool_input.questions.len())
        {
            return None;
        }
        for id in [&self.session_id, &self.turn_id, &self.tool_use_id] {
            if !(1..=160).contains(&id.len())
                || !id
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"_.:-".contains(&c))
            {
                return None;
            }
        }
        let private = Regex::new(PRIVATE).ok()?;
        let approval = Regex::new(APPROVAL).ok()?;
        let valid = |s: &str, n: usize| {
            !s.trim().is_empty()
                && s.chars().count() <= n
                && !private.is_match(s)
                && !approval.is_match(s)
        };
        let mut rows = Vec::new();
        for (i, question) in self.tool_input.questions.iter().enumerate() {
            let labels = question.options.as_deref().unwrap_or_default();
            if labels.len() > 16 || !valid(&question.title, 4000) {
                return None;
            }
            let mut options = Vec::new();
            for (j, label) in labels.iter().enumerate() {
                if !valid(label, 256) || labels[..j].contains(label) {
                    return None;
                }
                options.push(format!(
                    r#"{{"label": {}, "description": ""}}"#,
                    python_quote(label)
                ));
            }
            rows.push(format!(r#"{{"id": "q{i}", "header": "", "question": {}, "isSecret": false, "isOther": true, "options": [{}]}}"#,python_quote(&question.title),options.join(", ")));
        }
        let identity = format!(
            "[{}, {}, {}, [{}]]",
            python_quote(&self.session_id),
            python_quote(&self.turn_id),
            python_quote(&self.tool_use_id),
            rows.join(", ")
        );
        Some(format!(
            "native-question-async-{}",
            hex::encode(&Sha256::digest(identity)[..16])
        ))
    }

    fn reply(&self, payload: &str) -> Option<String> {
        if payload.len() > 12000 {
            return None;
        }
        let data: Value = serde_json::from_str(payload).ok()?;
        let answers = data.as_object()?;
        if answers.len() != self.tool_input.questions.len() {
            return None;
        }
        let private = Regex::new(PRIVATE).ok()?;
        let mut rows = Vec::new();
        for (i, q) in self.tool_input.questions.iter().enumerate() {
            let field = answers.get(&format!("q{i}"))?.as_object()?;
            let [value] = field.get("answers")?.as_array()?.as_slice() else {
                return None;
            };
            let answer = value.as_str()?;
            if field.len() != 1 || answer.trim().is_empty() || private.is_match(answer) {
                return None;
            }
            let id = json!([TOOL, self.tool_use_id, i]).to_string();
            rows.push(format!(
                r#"{{"questionItemId":{},"question":{},"answer":{}}}"#,
                json!(id),
                json!(q.title),
                json!(answer)
            ));
        }
        let reason = format!(
            "{REASON}<send_user_message_question_reply>\n[{}]\n</send_user_message_question_reply>",
            rows.join(",")
        );
        Some(ascii(&json!({"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":reason}}).to_string()))
    }
}

fn read_bounded(input: impl Read, max: u64) -> Option<Vec<u8>> {
    let mut bytes = Vec::new();
    input.take(max + 1).read_to_end(&mut bytes).ok()?;
    (bytes.len() as u64 <= max).then_some(bytes)
}

fn handle() -> Option<String> {
    let path = PathBuf::from(std::env::var_os("LOCALAPPDATA")?)
        .join("StarlyBridge")
        .join("phone-question.json");
    let info: Endpoint =
        serde_json::from_slice(&read_bounded(File::open(path).ok()?, 1024)?).ok()?;
    let key: [u8; 32] = hex::decode(info.secret).ok()?.try_into().ok()?;
    let event: Event = serde_json::from_slice(&read_bounded(io::stdin().lock(), 262144)?).ok()?;
    let identity = event.identity()?;
    let mut random = [0u8; 16];
    getrandom::getrandom(&mut random).ok()?;
    let nonce = hex::encode(random);
    let request = json!([nonce, event.session_id, event.tool_use_id, identity]);
    let mut mac = Auth::new_from_slice(&key).ok()?;
    mac.update(request.to_string().as_bytes());
    let frame = json!([request, hex::encode(mac.finalize().into_bytes())]);
    let mut sock = TcpStream::connect_timeout(
        &(Ipv4Addr::LOCALHOST, info.port).into(),
        Duration::from_millis(700),
    )
    .ok()?;
    sock.set_write_timeout(Some(Duration::from_millis(700)))
        .ok()?;
    writeln!(sock, "{frame}").ok()?;
    // Absolute deadline covers a fragmented response as well as a stalled broker.
    let deadline = Instant::now() + Duration::from_secs(128);
    let mut reader = BufReader::new(sock);
    let mut buf = Vec::new();
    loop {
        reader
            .get_ref()
            .set_read_timeout(Some(deadline.checked_duration_since(Instant::now())?))
            .ok()?;
        let part = reader.fill_buf().ok()?;
        if part.is_empty() {
            return None;
        }
        let n = part
            .iter()
            .position(|c| *c == b'\n')
            .map_or(part.len(), |i| i + 1);
        if buf.len() + n > MAX_FRAME as usize {
            return None;
        }
        buf.extend_from_slice(&part[..n]);
        reader.consume(n);
        if buf.last() == Some(&b'\n') {
            break;
        }
    }
    // Keep the signed UTF-8 payload exactly as the Python broker serialized it.
    let (payload, proof): (&RawValue, String) = serde_json::from_slice(&buf).ok()?;
    let mut mac = Auth::new_from_slice(&key).ok()?;
    mac.update(format!("[{},{},{}]", json!(nonce), json!(identity), payload.get()).as_bytes());
    mac.verify_slice(&hex::decode(proof).ok()?).ok()?;
    event.reply(payload.get())
}

fn main() {
    let reply = handle();
    let _ = writeln!(
        io::stdout().lock(),
        "{}",
        reply.as_deref().unwrap_or(FALLBACK)
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample(title: &str) -> Event {
        serde_json::from_value(json!({"tool_name":TOOL,"hook_event_name":"PreToolUse","session_id":"thread","turn_id":"turn","tool_use_id":"call_1","tool_input":{"questions":[{"title":title,"options":["蓝","绿"]}]}})).unwrap()
    }
    #[test]
    fn personal_data_and_permissions_stay_local() {
        for title in [
            "密码",
            "审批",
            "API_key",
            "verify OTP",
            "permission",
            "2FA",
            "",
        ] {
            assert!(sample(title).identity().is_none());
        }
        let mut e = sample("颜色?");
        assert!(e.identity().is_some());
        e.tool_input.questions[0].options = Some(vec!["a".into(), "a".into()]);
        assert!(e.identity().is_none());
        assert!(e.reply(r#"{"q0":{"answers":["1","2"]}}"#).is_none());
        assert!(e.reply(r#"{"q0":{"answers":["密码"]}}"#).is_none());
    }
    #[test]
    fn python_ascii_encoding() {
        assert_eq!(
            python_quote("中文✨🟣\u{7f}\n\""),
            r#""\u4e2d\u6587\u2728\ud83d\udfe3\u007f\n\"""#
        );
    }
}
