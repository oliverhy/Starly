//! Reconstruct a single page in reverse physical order. Shared handles let a
//! later-seen wrapper or event enrich a row without a second render pass.
use crate::{
    budget::{body, Accept, Budget, CONTEXT},
    json, list, n, row, s,
    window::Cursor,
    Result, V,
};
use std::{
    cell::RefCell,
    collections::{HashMap, HashSet},
    rc::Rc,
};

type Row = Rc<RefCell<V>>;
#[derive(Default)]
struct Calls {
    completed: HashSet<String>,
    results: HashMap<String, V>,
    seen: HashSet<String>,
    commands: HashMap<String, Row>,
    spans: HashMap<String, Vec<(Row, i64)>>,
}

impl Calls {
    fn structured(&mut self, p: &V, visible: &Row) -> bool {
        let m = visible.borrow();
        if !self.seen.insert(s(&m, "id").into()) {
            return false;
        }
        if s(&m, "activityKind") == "command" {
            self.commands
                .insert(s(p, "item_id").into(), visible.clone());
            if s(p, "type") == "item_completed" && self.spans.len() == 1 {
                let commands = self.spans.values_mut().next().unwrap();
                if commands.len() < 32 {
                    commands.push((visible.clone(), n(p, "started_at_ms")))
                }
            }
        }
        true
    }
    fn output(&mut self, record: &V, id: &str) {
        if id.is_empty() {
            return;
        }
        self.completed.insert(id.to_owned());
        self.spans.entry(id.to_owned()).or_default();
        if !record["result"].is_null() && self.results.len() < 128 {
            self.results
                .entry(id.to_owned())
                .or_insert_with(|| record["result"].clone());
        }
    }
    fn wrapper(
        &mut self,
        record: &V,
        closed: bool,
        turn: &str,
        detail: &mut V,
        before: &str,
        found: &mut bool,
    ) -> Option<V> {
        let id = s(&record["payload"], "call_id");
        let candidates = self.spans.remove(id).unwrap_or_default();
        let output = self.results.remove(id);
        let mut visible = row::command(record, self.completed.contains(id), closed)?;
        let required = if s(&visible, "turnId").is_empty() {
            turn
        } else {
            s(&visible, "turnId")
        };
        let same_turn = |r: &Row| {
            let data = r.borrow();
            let t = s(&data, "turnId");
            required.is_empty() || t.is_empty() || t == required
        };
        let start = (row::exact(record) * 1000.0) as i64;
        let canonical = self.commands.get(id).filter(|x| same_turn(x)).or_else(|| {
            candidates
                .iter()
                .find(|(r, ms)| same_turn(r) && (start == 0 || *ms == 0 || *ms >= start))
                .map(|c| &c.0)
        });
        if let Some(c) = canonical {
            let mut m = c.borrow_mut();
            let mut aliases = list(&m, "aliases").to_vec();
            if !aliases.contains(&visible["id"]) {
                aliases.push(visible["id"].clone())
            }
            m["aliases"] = V::Array(aliases);
            if before == s(&visible, "id") {
                *found = true;
            }
            return None;
        }
        if let Some(mut result) = output {
            if n(&result, "exitCode") != 0 {
                visible["activityStatus"] = "failed".into();
                visible["text"] = "命令执行失败".into();
            }
            result["status"] = visible["activityStatus"].clone();
            *detail = result;
        }
        Some(visible)
    }
}

fn remember_gap(gap: &mut String, rows: &[Row]) {
    if gap.is_empty() {
        if let Some(m) = rows.last() {
            *gap = s(&m.borrow(), "id").into();
        }
    }
}

fn pair(prior: &mut V, visible: &V, event_turn: &str, delta: f64) -> bool {
    if !(0.0..=2.0).contains(&delta)
        || prior["text"] != visible["text"]
        || prior["images"] != visible["images"]
        || (!event_turn.is_empty()
            && !s(prior, "turnId").is_empty()
            && event_turn != s(prior, "turnId"))
    {
        return false;
    }
    prior["aliases"] = if prior["id"] != visible["id"] {
        json!([visible["id"]])
    } else {
        json!([])
    };
    if !s(visible, "phase").is_empty() && s(prior, "phase").is_empty() {
        prior["phase"] = visible["phase"].clone()
    }
    if !event_turn.is_empty() && s(prior, "turnId").is_empty() {
        prior["turnId"] = event_turn.into();
    }
    true
}

pub fn page(cursor: &mut Cursor, args: &V) -> Result<V> {
    let before = s(args, "before");
    let limit = match n(args, "limit") {
        0 => 15,
        v => v.clamp(1, 100) as usize,
    };
    let text = args["textHistory"].as_bool().unwrap_or(true);
    let mut quota = Budget::new(limit, before.is_empty());
    let mut found = before.is_empty();
    let anchor = cursor.window.position(before);
    let mut group_end = 0;
    let mut gap = String::new();
    let mut has_more = false;
    let mut rows: Vec<Row> = Vec::new();
    let mut metadata = HashMap::new();
    let mut event = String::new();
    let mut latest_turn = String::new();
    let mut closed = false;
    let mut turn = String::new();
    let mut turn_state = "";
    let mut unassigned: Vec<Row> = Vec::new();
    let mut paired: Option<(Row, f64)> = None;
    let mut calls = Calls::default();
    loop {
        let stop = anchor.map_or(0, |at| at + 1);
        let seeking = !found && cursor.end > stop && anchor.is_some();
        if seeking {
            cursor.seek_boundary(stop, !event.is_empty());
        }
        let fast =
            text && quota.recent && quota.omitted && quota.context >= CONTEXT && quota.text < limit;
        let record = cursor.previous(
            seeking || (found && has_more && paired.is_none()),
            fast,
            if seeking { stop } else { 0 },
        )?;
        let Some(mut record) = record else {
            if seeking {
                continue;
            } else {
                break;
            }
        };
        let visible = record["visible"].take();
        let mut detail = record["detail"].take();
        let p = &record["payload"];
        let kind = s(p, "type");
        let boundary = matches!(kind, "task_started" | "task_complete" | "turn_aborted");
        if boundary || s(p, "role") == "user" {
            paired = None
        }
        if boundary {
            group_end = 0;
            calls = Calls::default();
            let t = s(p, "turn_id");
            closed = kind != "task_started";
            if closed {
                turn = t.to_owned();
                turn_state = if kind == "task_complete" {
                    "completed"
                } else {
                    "interrupted"
                };
            } else {
                if !t.is_empty() && turn.is_empty() {
                    for r in &unassigned {
                        let mut m = r.borrow_mut();
                        if s(&m, "turnId").is_empty() || s(&m, "turnId") == t {
                            m["turnId"] = t.into();
                            m["turnState"] = "active".into();
                        }
                    }
                }
                turn.clear();
                turn_state = "";
            }
            unassigned.clear();
            if event.is_empty() {
                event = kind.to_owned();
                latest_turn = t.to_owned();
            }
        }
        let mut item = if visible.is_null() {
            None
        } else {
            Some(Rc::new(RefCell::new(visible)))
        };
        match kind {
            "item_started" | "item_completed" => {
                if item.as_ref().is_some_and(|m| !calls.structured(p, m)) {
                    item = None
                }
            }
            "custom_tool_call_output" | "function_call_output" => {
                calls.output(&record, s(p, "call_id"))
            }
            "custom_tool_call" | "function_call" => {
                item = calls
                    .wrapper(&record, closed, &turn, &mut detail, before, &mut found)
                    .map(|v| Rc::new(RefCell::new(v)));
            }
            _ => (),
        }
        if let Some(r) = item {
            let exact = row::exact(&record);
            let mut m = r.borrow_mut();
            let id = s(&m, "id").to_owned();
            if kind == "agent_message" {
                if let Some((prior, t)) = paired.take().filter(|_| exact > 0.) {
                    let mut previous = prior.borrow_mut();
                    let counted = text
                        && rows.last().is_some_and(|v| Rc::ptr_eq(&prior, v))
                        && body(&previous);
                    if pair(&mut previous, &m, s(p, "turn_id"), t - exact) {
                        if counted && !body(&previous) && !quota.reclassify() {
                            rows.pop();
                            remember_gap(&mut gap, &rows);
                            if unassigned.last().is_some_and(|v| Rc::ptr_eq(&prior, v)) {
                                unassigned.pop();
                            }
                        }
                        if before == id {
                            found = true
                        }
                        continue;
                    }
                }
            } else if kind == "message" && s(p, "role") == "assistant" {
                paired = Some((r.clone(), exact));
            } else {
                paired = None
            }
            if s(&m, "role") != "activity" {
                group_end = 0
            }
            if !id.is_empty() && (found || before == id) {
                cursor.window.remember(&id, group_end.max(cursor.end));
            }
            if !found {
                if before == id {
                    found = true;
                    group_end = cursor.end;
                    if args["includeAnchor"] == true {
                        rows.push(r.clone())
                    }
                }
            } else {
                let keep = if has_more {
                    Accept::End
                } else if text {
                    quota.accept(&m)
                } else {
                    Accept::Keep
                };
                match keep {
                    Accept::End => has_more = true,
                    Accept::Skip => remember_gap(&mut gap, &rows),
                    Accept::Keep => {
                        rows.push(r.clone());
                        if !text && rows.len() > limit {
                            has_more = true
                        }
                        if !detail.is_null() {
                            metadata.insert(id, detail);
                        }
                        if !turn.is_empty()
                            && (s(&m, "turnId").is_empty() || s(&m, "turnId") == turn)
                        {
                            m["turnId"] = turn.as_str().into();
                            m["turnState"] = turn_state.into();
                        } else if turn.is_empty() {
                            unassigned.push(r.clone());
                        }
                    }
                }
            }
        }
        if found && has_more && !event.is_empty() && paired.is_none() {
            break;
        }
    }
    if !found {
        rows.clear()
    }
    if !text {
        rows.truncate(limit)
    }
    let mut details = serde_json::Map::new();
    let mut messages = Vec::with_capacity(rows.len());
    for r in rows.iter().rev() {
        let mut m = r.borrow_mut().take();
        let id = s(&m, "id").to_owned();
        if (1..=160).contains(&s(&m, "turnId").chars().count())
            && (1..=160).contains(&id.chars().count())
        {
            if let Some(detail) = metadata.remove(&id) {
                details.insert(id, detail);
                m["activityDetailVersion"] = 1.into();
            }
        }
        messages.push(m);
    }
    let mut out = json!({"timelineVersion":4,"activities":[],
        "activeTurnId":if event=="task_started"{&latest_turn}else{""},
        "completedTurnId":if matches!(event.as_str(), "task_complete" | "turn_aborted"){&latest_turn}else{""},
        "historyCursorStale":!found,"updateMode":if before.is_empty(){"latest"}else{"older"},
        "rolloutEvent":event});
    let head = messages.first().map_or("", |m| s(m, "id"));
    if text && quota.recent {
        out["contextCursor"] = if !gap.is_empty() && !head.is_empty() && gap != head {
            format!("rollout:{gap}")
        } else {
            String::new()
        }
        .into();
        has_more |= quota.omitted;
    }
    out["hasMoreBefore"] = has_more.into();
    out["historyCursor"] = if has_more && !head.is_empty() {
        format!("rollout:{head}")
    } else {
        String::new()
    }
    .into();
    // Move the page rather than serializing the entire history three times
    // as it crosses the reader, timeline and WebSocket layers.
    out["messages"] = V::Array(messages);
    let mut result = json!({"bytesRead":cursor.read,"hits":cursor.hits,"decoded":cursor.decoded});
    result["page"] = out;
    result["details"] = V::Object(details);
    Ok(result)
}
