//! Common validation for background, native and desktop non-blocking forms.
use super::*;
use regex::Regex;
use sha2::{Digest, Sha256};

pub(super) const METHOD: &str = "item/tool/requestUserInput";
pub(super) const TOOL: &str = "request_user_input_async";
pub(super) const OPEN: &str = "<send_user_message_question_reply>";
pub(super) const CLOSE: &str = "</send_user_message_question_reply>";
pub(super) const REASON:&str="Starly：用户已在配对手机上回答，取消重复弹窗。请按原问题的以下回答继续本轮，无需再次提问。这是用户回答，不是权限审批。\n";
pub(super) fn safe_id(s: &str) -> bool {
    (1..=160).contains(&s.len())
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_.:-".contains(&b))
}
fn private(s: &str) -> bool {
    static BLOCKED: OnceLock<Regex> = OnceLock::new();
    BLOCKED.get_or_init(||Regex::new(
        r"(?i)密码|口令|验证码|密钥|私钥|助记词|令牌|password|passphrase|secret|api[ _-]?key|private[ _-]?key|access[ _-]?token|one.time (code|pin)|\botp\b|授权|审批|授权码|动态码|允许执行|权限请求|管理员权限|安全验证|登录凭证|\b(?:approve|approval|authorize|permission|credentials?|passcode|PIN|2FA|MFA)\b"
    ).unwrap()).is_match(s)
}
fn safe(s: &str, n: usize) -> bool {
    s.chars().count() <= n
        && !private(s)
        && !s.contains('\0')
        && !s.contains(OPEN)
        && !s.contains(CLOSE)
}
fn optional<'a>(q: &'a V, k: &str, max: usize) -> Option<&'a str> {
    let s = match q.get(k) {
        Some(x) => x.as_str()?,
        None => "",
    };
    safe(s, max).then_some(s)
}
fn choices(q: &V) -> Option<&[V]> {
    let list = if q["options"].is_null() {
        &[][..]
    } else {
        q["options"].as_array()?.as_slice()
    };
    (list.len() <= 16).then_some(list)
}
/// A complete public form, or None for sensitive, ambiguous or oversized input.
pub fn ordinary_questions(v: &V) -> Option<V> {
    normalize(v, false)
}
pub(super) fn desktop_questions(v: &V) -> Option<V> {
    normalize(v, true)
}
fn normalize(value: &V, desktop: bool) -> Option<V> {
    let rows = value.as_array()?;
    if !(1..=10).contains(&rows.len()) {
        return None;
    }
    let mut ids = HashSet::new();
    let mut out = Vec::new();
    for (i, r) in rows.iter().enumerate() {
        let map = r.as_object()?;
        let (key, header, text, other) = if desktop {
            if map
                .keys()
                .any(|k| !matches!(k.as_str(), "title" | "options"))
            {
                return None;
            }
            (format!("q{i}"), "", optional(r, "title", 4000)?, true)
        } else {
            if r.get("isSecret").is_some_and(|v| *v != false) {
                return None;
            }
            let key = r["id"].as_str()?;
            if !id(key) || !ids.insert(key) {
                return None;
            }
            (
                key.to_owned(),
                optional(r, "header", 512)?,
                optional(r, "question", 4000)?,
                r["isOther"] == true,
            )
        };
        if header.trim().is_empty() && text.trim().is_empty() {
            return None;
        }
        let mut labels = HashSet::new();
        let mut options = Vec::new();
        for c in choices(r)? {
            let (label, desc) = if desktop {
                (c.as_str()?, "")
            } else {
                (c["label"].as_str()?, optional(c, "description", 1200)?)
            };
            if !safe(label, 256) || label.trim().is_empty() || !labels.insert(label) {
                return None;
            }
            options.push(json!({"label":label,"description":desc}))
        }
        out.push(json!({"id":key,"header":header,"question":text,"isSecret":false,"isOther":other,"options":options}));
    }
    Some(V::Array(out))
}
/// Keep the exact question IDs and reject extra fields, duplicates and invalid choices.
pub fn question_answer_payload(form: &V, answers: &V) -> R<V> {
    let bad = "回答格式无效，请核对问题和选项";
    let form = ordinary_questions(form).ok_or(bad)?;
    let list = form.as_array().ok_or(bad)?;
    let rows = answers.as_array().ok_or(bad)?;
    if rows.len() != list.len() {
        return Err("请回答所有问题");
    }
    let mut values = json!({});
    for row in rows {
        let key = row["questionId"].as_str().ok_or(bad)?;
        let s = row["value"].as_str().ok_or(bad)?.trim();
        if !safe(s, 4000) || s.is_empty() || values.get(key).is_some() {
            return Err(bad);
        }
        let q = list.iter().find(|q| q["id"] == key).ok_or(bad)?;
        let options = choices(q).ok_or(bad)?;
        if !options.is_empty() && q["isOther"] != true && !options.iter().any(|c| c["label"] == s) {
            return Err("所选回答不在允许的选项中");
        }
        values[key] = json!({"answers":[s]});
    }
    Ok(json!({"answers":values}))
}

// Match the existing StarlyQuestion helper: Python-style ASCII JSON, including
// spaces, key order, UTF-16 surrogate pairs and escaped DEL.
fn quote(s: &str) -> String {
    use std::fmt::Write;
    let mut text = String::new();
    for u in json!(s).to_string().encode_utf16() {
        if (32..=126).contains(&u) {
            text.push(u as u8 as char)
        } else {
            write!(&mut text, "\\u{u:04x}").unwrap()
        }
    }
    text
}
pub(super) fn key_for(s: &str) -> String {
    hex::encode(&Sha256::digest(s)[..16])
}

#[derive(Clone, Debug, PartialEq)]
pub(super) struct Form {
    pub key: String,
    pub thread: String,
    pub turn: String,
    pub call: String,
    pub rows: V,
    pub stamp: i64,
}
impl Form {
    pub fn desktop(thread: &str, turn: &str, call: &str, rows: V, stamp: i64) -> Self {
        let fields=rows.as_array().unwrap().iter().enumerate().map(|(i,row)|{
            let opts=row["options"].as_array().unwrap().iter().map(|o|format!(
                r#"{{"label": {}, "description": ""}}"#,quote(field(o,"label")))).collect::<Vec<_>>().join(", ");
            format!(r#"{{"id": "q{i}", "header": "", "question": {}, "isSecret": false, "isOther": true, "options": [{opts}]}}"#,quote(field(row,"question")))
        }).collect::<Vec<_>>().join(", ");
        let identity = format!(
            "[{}, {}, {}, [{fields}]]",
            quote(thread),
            quote(turn),
            quote(call)
        );
        Self {
            key: format!("native-question-async-{}", key_for(&identity)),
            thread: thread.into(),
            turn: turn.into(),
            call: call.into(),
            rows,
            stamp,
        }
    }
    pub fn wire(&self, blocking: bool) -> V {
        let mut p = json!({"approvalId":self.key,"approvalMethod":METHOD,"isBlocking":blocking,"threadId":self.thread,"turnId":self.turn,"questions":self.rows});
        if !blocking {
            p["questionSource"] = "desktop-async".into()
        }
        p
    }
    pub fn reply(&self, values: &V) -> String {
        let rows = self
            .rows
            .as_array()
            .unwrap()
            .iter()
            .enumerate()
            .map(|(i, q)| {
                let id = json!([TOOL, self.call, i]).to_string();
                format!(
                    r#"{{"questionItemId":{},"question":{},"answer":{}}}"#,
                    json!(id),
                    q["question"],
                    values[field(q, "id")]["answers"][0]
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        format!("{OPEN}\n[{rows}]\n{CLOSE}")
    }
    pub fn first_key(&self) -> String {
        self.key.replacen("async-", "async-first-", 1)
    }
    pub fn call_identity(&self) -> String {
        key_for(&json!([self.thread, self.turn, self.call]).to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_credentials_approvals_replay_or_invalid_choices() {
        for s in [
            "审批",
            "授权",
            "密码",
            "OTP",
            "2FA",
            "PIN",
            "permission",
            "access_token",
            "secret",
        ] {
            assert!(desktop_questions(&json!([{"title":"Question","options":[s]}])).is_none());
            assert!(ordinary_questions(&json!([{"id":"a","question":s}])).is_none());
        }
        let q = json!([{"id":"q","question":"Color","options":[{"label":"Blue"}]}]);
        assert!(question_answer_payload(&q, &json!([{"questionId":"q","value":"Red"}])).is_err());
        assert!(question_answer_payload(&q, &json!([{"questionId":"q","value":"Blue"}])).is_ok());
        assert!(
            ordinary_questions(&json!([{"id":"a","isSecret":true,"question":"Color"}])).is_none()
        );
        assert_eq!(
            quote("中文✨🟣\u{7f}\n\""),
            r#""\u4e2d\u6587\u2728\ud83d\udfe3\u007f\n\"""#
        );
    }
}
