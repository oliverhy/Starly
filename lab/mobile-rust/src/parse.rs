//! Typed decoder for the current Bridge wire format (not a JS coercion layer).
use crate::units;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
#[serde(default, rename_all = "camelCase")]
pub struct Inline {
    start: i64,
    length: i64,
    kind: String,
    image_index: i64,
}
impl Default for Inline {
    fn default() -> Self {
        Self {
            start: 0,
            length: 0,
            kind: String::new(),
            image_index: -1,
        }
    }
}

#[derive(Default, Clone, Debug, Deserialize, Serialize, PartialEq)]
#[serde(default, rename_all = "camelCase")]
pub struct Resource {
    kind: Option<String>,
    title: Option<String>,
    url: String,
    resource_id: String,
    name: Option<String>,
    mime_type: Option<String>,
    size: u64,
    downloadable: bool,
    unavailable_reason: String,
    preview_unavailable_reason: String,
    preview_protocol: i64,
    has_thumbnail: bool,
    preview_kind: String,
    version: String,
    line: i64,
    inline_ranges: Vec<Inline>,
}

#[derive(Default, Clone, Debug, Deserialize, Serialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Message {
    pub render_key: String,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub retained_media: bool,
    pub id: String,
    pub aliases: Vec<String>,
    pub role: String,
    pub phase: String,
    pub text: String,
    pub images: Vec<String>,
    pub resources: Vec<Resource>,
    pub activity_kind: String,
    pub activity_status: String,
    pub activity_detail: String,
    pub activity_detail_version: i64,
    pub image_count: i64,
    pub timestamp: f64,
    pub turn_id: String,
    pub turn_state: String,
    pub delivery_state: String,
}

#[derive(Default, Debug, Deserialize, Serialize)]
#[serde(default, rename_all = "camelCase")]
struct Goal {
    goal_id: String,
    objective: String,
    status: String,
    token_budget: f64,
    tokens_used: f64,
    time_used_seconds: f64,
    created_at: f64,
    updated_at: f64,
}

#[derive(Default, Debug, Deserialize, Serialize)]
#[serde(default, rename_all = "camelCase")]
struct Activity {
    id: Option<String>,
    kind: Option<String>,
    title: Option<String>,
    text: String,
    status: Option<String>,
    timestamp: f64,
    turn_id: String,
}

#[derive(Default, Debug, Deserialize, Serialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Thread {
    id: String,
    title: Option<String>,
    preview: String,
    status: Option<String>,
    cwd: String,
    updated_at: f64,
    archived: Option<bool>,
    revision: f64,
    sync_session: String,
    status_source: String,
    status_observed_at: f64,
    status_event: String,
    pub messages: Vec<Message>,
    activities: Vec<Activity>,
    active_turn_id: String,
    completed_turn_id: String,
    has_more_before: bool,
    history_cursor: String,
    context_cursor: Option<String>,
    history_cursor_stale: bool,
    timeline_version: i64,
    update_mode: Option<String>,
    model: String,
    effort: String,
    permission_mode: String,
    service_tier: Option<String>,
    goal: Option<Goal>,
    #[serde(skip_deserializing)]
    context_cursor_known: bool,
    #[serde(skip_deserializing)]
    content_catch_up: String,
    #[serde(skip_deserializing)]
    archived_known: bool,
    #[serde(skip_deserializing)]
    status_known: bool,
    #[serde(skip_deserializing)]
    goal_known: bool,
    #[serde(skip_deserializing)]
    service_tier_known: bool,
}

fn caption(s: &str) -> Option<&str> {
    let body = s.trim_start();
    if !body.starts_with(':') {
        return None;
    }
    let indent = s[..s.len() - body.len()].rsplit('\n').next()?;
    (units(indent) < 4 && !indent.contains('\t')).then_some(body)
}

impl Message {
    pub fn count(&self) -> i64 {
        self.image_count.max(self.images.len() as i64)
    }

    fn normalize(&mut self, index: usize, active: &str) -> bool {
        if self.role != "assistant" || !matches!(self.phase.as_str(), "commentary" | "final_answer")
        {
            self.phase.clear();
        }
        if self.role != "activity" || self.activity_detail_version != 1 {
            self.activity_detail_version = 0;
        }
        self.image_count = self.image_count.max(0);
        let mut len = None;
        self.resources.retain_mut(|r| {
            let kind = r.kind.get_or_insert_with(|| "file".into());
            let title = r
                .title
                .get_or_insert_with(|| r.name.clone().unwrap_or_else(|| "附件".into()));
            r.name.get_or_insert_with(|| title.clone());
            r.mime_type
                .get_or_insert_with(|| "application/octet-stream".into());
            r.line = r.line.max(0);
            r.inline_ranges.truncate(128);
            r.inline_ranges.retain(|span| {
                let bound = *len.get_or_insert_with(|| units(&self.text) as i64);
                span.start >= 0
                    && span.length > 0
                    && span.start <= bound - span.length
                    && (span.kind == "link"
                        || (span.kind == "image"
                            && span.image_index >= 0
                            && span.image_index < self.images.len() as i64))
            });
            (kind == "web" && !r.url.is_empty())
                || !r.resource_id.is_empty()
                || !r.unavailable_reason.is_empty()
                || (kind == "inlineImage" && !r.inline_ranges.is_empty())
        });
        if self.phase == "commentary" && self.images.is_empty() && self.resources.is_empty() {
            const START: &str = "::browser-complete{title=\"";
            if let Some(body) = caption(&self.text) {
                let title = body
                    .trim_end()
                    .strip_prefix(START)
                    .and_then(|s| s.strip_suffix("\"}"))
                    .filter(|s| {
                        !s.contains(['"', '\r', '\n']) && units(s) <= 160 && !s.trim().is_empty()
                    });
                if let Some(s) = title {
                    self.role = "activity".into();
                    self.phase.clear();
                    self.activity_kind = "browser".into();
                    self.activity_status = "completed".into();
                    self.text = s.trim().to_owned();
                } else if self.turn_state == "active"
                    || (self.turn_state.is_empty() && !active.is_empty() && self.turn_id == active)
                {
                    if START.starts_with(body)
                        || body.strip_prefix(START).is_some_and(|s| {
                            let s = s.strip_suffix('"').unwrap_or(s);
                            !s.contains(['"', '\r', '\n']) && units(s) <= 160
                        })
                    {
                        return false;
                    }
                }
            }
        }
        if self.id.is_empty() {
            self.id = format!("{}-{}-{}-{index}", self.role, self.turn_id, self.timestamp);
        }
        if matches!(
            self.delivery_state.as_str(),
            "canceled" | "unconfirmed" | "delivered"
        ) {
            if self.id.starts_with("local-") {
                return false;
            }
            self.delivery_state.clear();
        }
        true
    }
}

pub fn parse(wire: &[u8]) -> serde_json::Result<Thread> {
    let mut t: Thread = serde_json::from_slice(wire)?;
    let partial = matches!(
        t.update_mode
            .get_or_insert_with(|| "latest".into())
            .as_str(),
        "delta" | "summary"
    );
    t.archived_known = !partial || t.archived.is_some();
    t.goal_known = !partial || t.goal.is_some();
    t.service_tier_known = !partial || t.service_tier.is_some();
    t.status_known = !partial
        || t.status.is_some()
        || !t.active_turn_id.is_empty()
        || !t.completed_turn_id.is_empty();
    t.context_cursor_known = t.context_cursor.is_some();
    t.context_cursor.get_or_insert_default();
    t.archived.get_or_insert(false);
    t.title.get_or_insert_with(|| {
        if partial {
            String::new()
        } else {
            "Codex 任务".into()
        }
    });
    t.status.get_or_insert_with(|| {
        if partial && t.active_turn_id.is_empty() && !t.completed_turn_id.is_empty() {
            "idle".into()
        } else {
            "notLoaded".into()
        }
    });
    t.goal.get_or_insert_default();
    t.service_tier.get_or_insert_default();
    t.timeline_version = t.timeline_version.max(0);
    for (i, a) in t.activities.iter_mut().enumerate() {
        a.id.get_or_insert_with(|| format!("activity-{i}"));
        a.kind.get_or_insert_with(|| "tool".into());
        a.title.get_or_insert_with(|| "执行进度".into());
        a.status.get_or_insert_with(|| "completed".into());
    }
    let mut index = 0;
    t.messages.retain_mut(|m| {
        let visible = m.normalize(index, &t.active_turn_id);
        index += 1;
        visible
    });
    Ok(t)
}
