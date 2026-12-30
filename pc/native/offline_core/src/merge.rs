//! Merge a persisted timeline with an in-memory desktop view, without changing
//! either input. Preserve the log's order, enrich by id/alias before matching text.
use crate::{list, n, s, V};
use std::collections::HashMap;

fn legacy(id: &str) -> bool {
    id.len() == 24
        && id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn enrich(row: &mut V, live: &V) {
    let incoming = s(live, "turnId");
    if !incoming.is_empty() && !s(row, "turnId").is_empty() && incoming != s(row, "turnId") {
        return;
    }
    if !incoming.is_empty() && s(row, "turnId").is_empty() {
        row["turnId"] = live["turnId"].clone();
    }
    let state = s(live, "turnState");
    let prior_active = s(row, "turnState") == "active";
    let prior_terminal = matches!(s(row, "turnState"), "completed" | "failed" | "interrupted");
    if !state.is_empty()
        && (s(row, "turnState").is_empty()
            || s(row, "turnState") == "active"
                && matches!(state, "completed" | "interrupted" | "failed"))
    {
        row["turnState"] = state.into();
    }
    if s(row, "role") == "assistant" && s(live, "role") == "assistant" {
        let phase = s(live, "phase");
        if !phase.is_empty() && s(row, "phase").is_empty() {
            row["phase"] = phase.into();
        }
        let (old, new) = (s(row, "text"), s(live, "text"));
        if (row["id"] == live["id"]
            || list(row, "aliases").contains(&live["id"])
            || list(live, "aliases").contains(&row["id"]))
            && row["text"].is_string()
            && !new.is_empty()
            && new != old
            && (old.is_empty() || !prior_terminal)
            && (new.starts_with(old)
                || (prior_active
                    && matches!(state, "completed" | "failed" | "interrupted")
                    && old.starts_with(new)))
            && (phase.is_empty() || s(row, "phase") == phase)
            && list(row, "images") == list(live, "images")
            && list(row, "resources") == list(live, "resources")
        {
            row["text"] = live["text"].clone();
        }
    }
    if n(live, "activityDetailVersion") != 0
        && row.get("turnId") == live.get("turnId")
        && row["id"] == live["id"]
    {
        row["activityDetailVersion"] = live["activityDetailVersion"].clone()
    }
    if s(row, "role") == "activity"
        && s(row, "activityStatus") == "running"
        && live["activityStatus"].is_string()
        && s(live, "activityStatus") != "running"
    {
        for k in ["text", "activityStatus", "activityDetail"] {
            if let Some(v) = live.get(k) {
                row[k] = v.clone()
            }
        }
    }
}

pub fn timeline(mut native: V, local: &V) -> V {
    let mut pool: Vec<_> = list(local, "messages")
        .iter()
        .filter(|x| x.is_object())
        .cloned()
        .collect();
    if pool.is_empty() {
        return native;
    }
    let initial = pool.len();
    let first = n(&pool[0], "timestamp");
    let include_prefix = local["hasMoreBefore"].as_bool() == Some(false);
    let mut ids: HashMap<String, usize> = HashMap::new();
    for (i, row) in pool.iter().enumerate() {
        let id = s(row, "id");
        if !id.is_empty() {
            ids.insert(id.to_owned(), i);
        }
    }
    for (i, row) in pool.iter().enumerate() {
        for alias in list(row, "aliases").iter().filter_map(V::as_str) {
            if !alias.is_empty() {
                ids.entry(alias.to_owned()).or_insert(i);
            }
        }
    }

    // Place each run just before its next common anchor. Native timestamps
    // often refer to turn start, not to the individual message.
    let mut before = vec![Vec::<usize>::new(); initial + 1];
    let mut matched = vec![false; initial];
    let mut pending: Vec<usize> = Vec::new();
    let mut left = 0;
    for m in list(&native, "messages") {
        let id = s(m, "id");
        if id.is_empty() {
            continue;
        }
        let keys = || std::iter::once(id).chain(list(m, "aliases").iter().filter_map(V::as_str));
        let mut target = keys().find_map(|key| ids.get(key).copied());
        let at = n(m, "timestamp");
        if target.is_none() && at > 0 && matches!(s(m, "role"), "user" | "assistant") {
            let mut candidates = pool[..initial].iter().enumerate().filter(|(j, p)| {
                !matched[*j]
                    && p.get("role") == m.get("role")
                    && p.get("turnId") == m.get("turnId")
                    && n(p, "timestamp").abs_diff(at) <= 2
                    && p.get("text") == m.get("text")
                    && list(p, "images") == list(m, "images")
                    && list(p, "resources") == list(m, "resources")
                    && (legacy(id) || legacy(s(p, "id")))
            });
            if let (Some((j, _)), None) = (candidates.next(), candidates.next()) {
                target = Some(j);
            }
        }
        let Some(j) = target else {
            let j = pool.len();
            for key in keys().filter(|k| !k.is_empty()) {
                ids.entry(key.to_owned()).or_insert(j);
            }
            pool.push(m.clone());
            pending.push(j);
            continue;
        };
        for key in keys().filter(|k| !k.is_empty()) {
            if let std::collections::hash_map::Entry::Vacant(entry) = ids.entry(key.to_owned()) {
                entry.insert(j);
                let mut aliases = list(&pool[j], "aliases").to_vec();
                aliases.push(key.into());
                pool[j]["aliases"] = V::Array(aliases);
            }
        }
        enrich(&mut pool[j], m);
        if j >= initial {
            continue;
        }
        matched[j] = true;
        if j < left {
            continue;
        }
        if j == 0 && !include_prefix {
            pending.retain(|&k| {
                let t = n(&pool[k], "timestamp");
                t == 0 || t >= first
            });
        }
        before[j].append(&mut pending);
        left = j + 1;
    }
    let mut cursor = left;
    for j in pending {
        let at = n(&pool[j], "timestamp");
        if !include_prefix && left == 0 && at != 0 && at < first {
            continue;
        }
        while cursor < initial && (at == 0 || n(&pool[cursor], "timestamp") <= at) {
            cursor += 1;
        }
        before[cursor].push(j);
    }
    let mut woven = Vec::with_capacity(pool.len());
    for (i, group) in before.into_iter().enumerate() {
        for j in group {
            woven.push(pool[j].take());
        }
        if i < initial {
            woven.push(pool[i].take());
        }
    }
    native["mergedHistory"] = V::Bool(woven.len() > list(local, "messages").len());
    native["messages"] = V::Array(woven);
    let source = if local["hasMoreBefore"].as_bool() == Some(true) {
        local
    } else {
        &native
    };
    let more = source["hasMoreBefore"].as_bool().unwrap_or(false);
    let history_cursor = source
        .get("historyCursor")
        .cloned()
        .unwrap_or_else(|| "".into());
    native["hasMoreBefore"] = V::Bool(more);
    native["historyCursor"] = history_cursor;

    native["timelineVersion"] = 4.into();
    native["updateMode"] = "latest".into();
    native
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn truncated_disk_history_keeps_native_prefix_and_routing() {
        let head = json!({"id":"first", "timestamp":3});
        let tail = json!({"id":"log-id","timestamp":15,"text":"a","role":"assistant","turnId":"b","turnState":"active"});
        let live = json!({"id":"rpc-id","aliases":["log-id"],"text":"ab","role":"assistant","turnId":"b","turnState":"completed"});
        let local = json!({"messages":[tail],"hasMoreBefore":false,"historyCursor":""});
        let native =
            json!({"messages":[head,live],"hasMoreBefore":true,"historyCursor":"native:first"});
        let result = timeline(native, &local);
        assert_eq!(result["historyCursor"], "native:first");
        assert_eq!(result["hasMoreBefore"], true);
        assert_eq!(result["messages"][0]["id"], "first");
        assert_eq!(result["messages"][1]["aliases"], json!(["rpc-id"]));
        assert_eq!(result["messages"][1]["text"], "ab");
        assert_eq!(result["messages"][1]["turnState"], "completed");
    }

    #[test]
    fn completed_text_is_not_extended_by_a_discarded_draft() {
        let local = json!({"messages":[{"id":"m","role":"assistant","turnId":"b","text":"final","turnState":"failed"}]});
        let native = json!({"messages":[{"id":"m","role":"assistant","turnId":"b","text":"final plus draft","turnState":"active"}]});
        let result = timeline(native, &local);
        assert_eq!(result["messages"][0]["text"], "final");
        assert_eq!(result["messages"][0]["turnState"], "failed");
    }

    #[test]
    fn live_run_is_not_moved_before_its_shared_predecessor() {
        let local = json!({"messages":[{"id":"user","timestamp":30},{"id":"end","timestamp":33}]});
        let native = json!({"messages":[{"id":"user"},{"id":"cmd","timestamp":10},{"id":"end"},{"id":"tail","timestamp":9}]});
        let result = timeline(native, &local);
        let ids: Vec<_> = list(&result, "messages")
            .iter()
            .map(|m| s(m, "id"))
            .collect();
        assert_eq!(ids, ["user", "cmd", "end", "tail"]);
    }

    #[test]
    fn repeat_in_different_turns_stays_distinct() {
        let mut msg = json!({"id":"1234567890abcdef12345678","turnId":"a","role":"user","timestamp":5,"text":"好"});
        let local = json!({"messages":[msg]});
        msg["id"] = "from-live".into();
        msg["turnId"] = "b".into();
        let result = timeline(json!({"messages":[msg]}), &local);
        assert_eq!(list(&result, "messages").len(), 2);
        msg["turnId"] = "a".into();
        let result = timeline(json!({"messages":[msg]}), &local);
        assert_eq!(list(&result, "messages").len(), 1);
        assert_eq!(result["messages"][0]["aliases"], json!(["from-live"]));
    }
}
