//! Incremental, bounded, read-only rollout cursor for desktop async questions.
use super::*;
use std::io::{Read, Seek, SeekFrom};
const TAIL: u64 = 4 * 1024 * 1024;
const MAX_LINE: usize = 384 * 1024;
const BAD: &str = "无法核对原提问记录";
fn decode(v: &V) -> Option<V> {
    if let Some(s) = v.as_str() {
        serde_json::from_str(s).ok()
    } else {
        Some(v.clone())
    }
}
#[derive(Default)]
pub(super) struct Tail {
    thread: String,
    pub path: PathBuf,
    turn: String,
    stamp: Option<safe::Stamp>,
    offset: u64,
    skip: bool,
    pub proposed: HashMap<String, Form>,
    pub pending: HashMap<String, Form>,
    retired: HashSet<String>,
    receipts: HashMap<String, String>,
    pub expected: Option<(String, String)>,
    pub received: bool,
}
impl Tail {
    pub fn new(thread: &str, path: PathBuf) -> Self {
        Self {
            thread: thread.into(),
            path,
            ..Self::default()
        }
    }
    fn clear(&mut self, turn: &str) {
        self.turn = turn.into();
        self.pending.clear();
        self.proposed.clear()
    }
    fn retire(&mut self, call: &str) {
        self.pending.remove(call);
        self.proposed.remove(call);
        if self.retired.len() >= 256 {
            self.retired.clear()
        }
        self.retired.insert(call.into());
    }
    fn user_reply(&mut self, text: &str, turn: &str) -> Option<()> {
        let body = text.trim().strip_prefix(OPEN)?.strip_suffix(CLOSE)?;
        let rows: Vec<V> = serde_json::from_str(body).ok()?;
        if !(1..=10).contains(&rows.len()) {
            return None;
        }
        let mut calls = HashMap::<String, V>::new();
        for row in &rows {
            let parts = decode(&row["questionItemId"])?;
            if parts.as_array()?.len() != 3 || parts[0] != TOOL {
                return None;
            }
            let call = parts[1].as_str()?;
            let index = usize::try_from(parts[2].as_u64()?).ok()?;
            let form = self.pending.get(call).or_else(|| self.proposed.get(call))?;
            let field = form.rows.get(index)?;
            if (!turn.is_empty() && turn != form.turn) || field["question"] != row["question"] {
                return None;
            }
            let group = calls.entry(call.into()).or_insert_with(|| json!({}));
            let key = field["id"].as_str()?;
            if group.get(key).is_some() {
                return None;
            }
            group[key] = json!({"answers":[row["answer"].as_str()?]});
        }
        for (call, answer) in calls {
            let f = self
                .pending
                .get(&call)
                .or_else(|| self.proposed.get(&call))?;
            // Even partial answers retire this prompt. Only a complete,
            // byte-for-byte matching answer counts as delivery confirmation.
            if answer.as_object()?.len() == f.rows.as_array()?.len() {
                if self.receipts.len() >= 32 {
                    self.receipts.clear()
                }
                self.receipts
                    .insert(f.key.clone(), key_for(&f.reply(&answer)));
            }
            self.retire(&call);
        }
        Some(())
    }
    pub fn confirmed(&self, f: &Form, answer: &str) -> bool {
        self.receipts.get(&f.key) == Some(&key_for(answer))
    }
    fn event(&mut self, v: &V) {
        let e = field(v, "type");
        let p = &v["payload"];
        let name = field(p, "type");
        let mut turn = field(p, "turn_id");
        if turn.is_empty() {
            turn = field(&p["internal_chat_message_metadata_passthrough"], "turn_id")
        }
        if e == "turn_context" || e == "event_msg" && name == "task_started" {
            if safe_id(turn) && turn != self.turn {
                self.clear(turn)
            }
        }
        if e == "event_msg" && matches!(name, "task_complete" | "turn_aborted" | "turn_complete") {
            if turn.is_empty() || turn == self.turn {
                self.clear("")
            }
            return;
        }
        if e != "response_item" {
            return;
        }
        if name == "message" && p["role"] == "user" {
            if let Some([part]) = p["content"].as_array().map(Vec::as_slice) {
                if part["type"] == "input_text" {
                    let _ = self.user_reply(field(part, "text"), turn);
                }
            }
            return;
        }
        let call = field(p, "call_id");
        if !safe_id(call) || self.retired.contains(call) {
            return;
        }
        if name == "function_call_output" {
            if let Some(form) = self.proposed.remove(call) {
                if let Some((key, reason)) = &self.expected {
                    if key == &form.key && field(p, "output").contains(reason) {
                        self.received = true
                    }
                }
                if decode(&p["output"]) == Some(json!({"accepted":true})) {
                    self.pending.insert(call.into(), form);
                }
            }
            return;
        }
        if name != "function_call"
            || p["name"] != TOOL
            || (!p["status"].is_null() && p["status"] != "completed")
        {
            return;
        }
        if !turn.is_empty() && turn != self.turn {
            if !safe_id(turn) {
                return;
            }
            self.clear(turn)
        }
        if self.turn.is_empty()
            || self.pending.contains_key(call)
            || self.pending.len() + self.proposed.len() >= 32
        {
            return;
        }
        let Ok(time) = chrono::DateTime::parse_from_rfc3339(field(v, "timestamp")) else {
            return;
        };
        let Some(args) = decode(&p["arguments"]) else {
            return;
        };
        if args.as_object().is_none_or(|a| a.len() != 1) {
            return;
        }
        let Some(rows) = desktop_questions(&args["questions"]) else {
            return;
        };
        self.proposed.insert(
            call.into(),
            Form::desktop(&self.thread, &self.turn, call, rows, time.timestamp()),
        );
    }
    pub fn refresh(&mut self) -> R<()> {
        let (mut file, stamp) = safe::open(&self.path)?.ok_or(BAD)?;
        if self.stamp != Some(stamp) {
            let reset = self.stamp.is_none_or(|s| s.0 != stamp.0 || s.1 >= stamp.1)
                || stamp.1.saturating_sub(self.offset) > TAIL;
            if reset {
                self.clear("");
                self.receipts.clear();
                self.retired.clear();
                self.offset = stamp.1.saturating_sub(TAIL);
                self.skip = self.offset > 0;
                if self.skip {
                    self.offset -= 1;
                }
            }
            file.seek(SeekFrom::Start(self.offset)).map_err(|_| BAD)?;
            let mut data = Vec::with_capacity((stamp.1 - self.offset) as usize);
            file.take(stamp.1 - self.offset)
                .read_to_end(&mut data)
                .map_err(|_| BAD)?;
            if data.len() as u64 != stamp.1 - self.offset {
                return Err(BAD);
            }
            for row in data.split_inclusive(|c| *c == b'\n') {
                let complete = row.ends_with(b"\n");
                if !complete && !self.skip && row.len() < MAX_LINE {
                    break;
                }
                self.offset += row.len() as u64;
                if self.skip || !complete || row.len() > MAX_LINE {
                    self.skip = !complete;
                    continue;
                }
                let Ok(line) = std::str::from_utf8(row) else {
                    continue;
                };
                if ![
                    "\"task_started\"",
                    "\"turn_context\"",
                    "\"task_complete\"",
                    "\"turn_complete\"",
                    "\"turn_aborted\"",
                    TOOL,
                    OPEN,
                ]
                .iter()
                .any(|k| line.contains(k))
                    && (self.proposed.is_empty() || !line.contains("\"function_call_output\""))
                {
                    continue;
                }
                if let Ok(v) = serde_json::from_str(line) {
                    self.event(&v)
                }
            }
            self.stamp = Some(stamp);
        }
        let now = now() as i64;
        let old = self
            .pending
            .iter()
            .filter(|(_, f)| !(-60..=86400).contains(&now.saturating_sub(f.stamp)))
            .map(|(call, _)| call.clone())
            .collect::<Vec<_>>();
        for key in old {
            self.retire(&key)
        }
        Ok(())
    }
}
pub(super) fn verified(
    path: &Path,
    call: &str,
    expected: &V,
    previous: &mut Option<safe::Stamp>,
) -> bool {
    let Ok(Some((mut file, stamp))) = safe::open(path) else {
        return false;
    };
    if *previous == Some(stamp) {
        return false;
    }
    let start = stamp.1.saturating_sub(2 * 1024 * 1024);
    let mut data = Vec::new();
    if file.seek(SeekFrom::Start(start)).is_err()
        || file.take(stamp.1 - start).read_to_end(&mut data).is_err()
    {
        return false;
    }
    *previous = Some(stamp);
    let slice = if start == 0 {
        &data[..]
    } else {
        let Some(i) = data.iter().position(|c| *c == b'\n') else {
            return false;
        };
        &data[i + 1..]
    };
    for row in slice.rsplit(|c| *c == b'\n') {
        let Ok(line) = std::str::from_utf8(row) else {
            continue;
        };
        if !line.contains("\"function_call_output\"") || !line.contains(call) {
            continue;
        }
        let Ok(v) = serde_json::from_str::<V>(line) else {
            continue;
        };
        let p = &v["payload"];
        if v["type"] == "response_item"
            && p["type"] == "function_call_output"
            && p["call_id"] == call
        {
            let text = if let Some(a) = p["output"].as_array() {
                a.iter().map(|p| field(p, "text")).collect::<String>()
            } else {
                field(p, "output").to_owned()
            };
            return serde_json::from_str::<V>(&text).as_ref().ok() == Some(expected);
        }
    }
    false
}
