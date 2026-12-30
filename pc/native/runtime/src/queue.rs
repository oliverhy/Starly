//! Reducers only. No disk writer, process spawn, or authority to issue RPCs.
use crate::{data, response, Result};
use serde::Deserialize;
use serde_json::{json, Value as V};

fn terminal(s: &str) -> bool {
    matches!(
        s,
        "completed" | "failed" | "canceled" | "unconfirmed" | "delivered"
    )
}

#[derive(Deserialize)]
struct Change<'a> {
    old: &'a str,
    to: &'a str,
    now: i64,
    start: i64,
    end: i64,
    native: bool,
    pending: bool,
    phase: &'a str,
    target: &'a str,
    unsent: bool,
    existing: &'a str,
    receipt: &'a str,
}

fn transition(c: Change<'_>) -> Result<V> {
    let state = c.to;
    if !(terminal(state)
        || matches!(
            state,
            "native_submitting"
                | "native_queued"
                | "waiting_user"
                | "waiting_unlock"
                | "queued"
                | "running"
        ))
        || !matches!(c.phase, "" | "taking" | "detached" | "sending" | "accepted")
    {
        return Err("invalid transition");
    }
    if (!c.existing.is_empty() && c.existing != c.receipt)
        || (state == "delivered" && c.receipt.is_empty())
        || (!c.receipt.is_empty()
            && (!c.native
                || c.receipt.chars().count() > 256
                || !matches!(
                    state,
                    "running" | "delivered" | "completed" | "canceled" | "failed"
                )
                || (terminal(c.old) && state != c.old)))
    {
        return Ok(json!(false));
    }
    let (start, end) = match state {
        "queued" => (0, 0),
        "running" | "native_submitting" => (if c.start == 0 { c.now } else { c.start }, 0),
        s if terminal(s) => (
            c.start,
            if s == c.old && c.end != 0 {
                c.end
            } else {
                c.now
            },
        ),
        _ => (c.start, c.end),
    };
    let clear = state == "queued" || terminal(state) || !c.receipt.is_empty();
    Ok(json!([
        start,
        end,
        !clear && c.pending,
        if clear { "" } else { c.phase },
        if clear { "" } else { c.target },
        c.unsent && c.old == "queued" && state == "waiting_user"
    ]))
}

// Serde ignores message bodies and media without building attachment trees.
#[derive(Deserialize)]
struct Event<'a> {
    #[serde(rename = "type")]
    kind: &'a str,
    timestamp: Option<&'a str>,
    #[serde(borrow)]
    payload: Payload<'a>,
}
#[derive(Deserialize)]
struct Payload<'a> {
    #[serde(rename = "type")]
    kind: &'a str,
    #[serde(alias = "turnId")]
    turn_id: Option<&'a str>,
    #[serde(borrow)]
    item: Option<Item<'a>>,
}
#[derive(Deserialize)]
struct Item<'a> {
    #[serde(rename = "type")]
    kind: &'a str,
    #[serde(alias = "clientId")]
    client_id: Option<&'a str>,
}
#[derive(Deserialize)]
struct Evidence<'a> {
    client: &'a str,
    since: i64,
    known: &'a str,
    turn: &'a str,
    state: &'a str,
}

fn observe(e: Evidence<'_>, raw: &[u8]) -> Result<V> {
    let msg: Event<'_> = serde_json::from_slice(raw).map_err(|_| "legacy event")?;
    let p = msg.payload;
    if msg.kind != "event_msg" {
        return Ok(V::Null);
    }
    let turn = p.turn_id.unwrap_or("");
    if turn.trim().is_empty() || turn.chars().count() > 256 {
        return Ok(V::Null);
    }
    if let Some(stamp) = msg.timestamp.filter(|s| !s.is_empty() && e.since > 0) {
        let ts = chrono::DateTime::parse_from_rfc3339(stamp)
            .map_err(|_| "legacy time")?
            .timestamp();
        if ts != 0 && ts + 5 < e.since {
            return Ok(V::Null);
        }
    }
    match p.kind {
        "item_completed"
            if e.turn.is_empty()
                && (e.known.is_empty() || e.known == turn)
                && p.item.is_some_and(|i| {
                    i.kind.eq_ignore_ascii_case("usermessage") && i.client_id == Some(e.client)
                }) =>
        {
            Ok(json!([turn, "running"]))
        }
        "task_complete" | "turn_aborted"
            if turn == if e.turn.is_empty() { e.known } else { e.turn } =>
        {
            Ok(json!([
                turn,
                if p.kind == "task_complete" {
                    "completed"
                } else {
                    "canceled"
                }
            ]))
        }
        "task_started" if !e.turn.is_empty() && e.turn != turn && e.state == "running" => {
            Ok(json!([e.turn, "delivered"]))
        }
        _ => Ok(V::Null),
    }
}

/// # Safety
/// The two byte buffers remain readable throughout; out is writable. No
/// action is taken by this function: even a rejected request cannot send.
#[no_mangle]
pub unsafe extern "C" fn starly_queue(
    meta: *const u8,
    n: usize,
    line: *const u8,
    size: usize,
    out: *mut usize,
) -> *mut u8 {
    unsafe {
        response(out, || {
            let meta = data(meta, n)?;
            let state = if size == 0 {
                transition(serde_json::from_slice(meta).map_err(|_| "queue intent")?)?
            } else {
                observe(
                    serde_json::from_slice(meta).map_err(|_| "receipt cursor")?,
                    data(line, size)?,
                )?
            };
            serde_json::to_vec(&state).map_err(|_| "encode")
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_wrong_slot_or_second_completion() {
        let e = Evidence {
            client: "X",
            known: "",
            turn: "",
            since: 1,
            state: "",
        };
        assert_eq!(observe(e, br#"{"type":"event_msg","payload":{"type":"item_completed","item":{"client_id":"other","type":"UserMessage"},"turn_id":"t"}}"#).unwrap(),V::Null);
        let c = Change {
            old: "completed",
            to: "running",
            now: 2,
            start: 0,
            end: 1,
            native: true,
            pending: false,
            phase: "",
            target: "",
            unsent: false,
            existing: "t",
            receipt: "t",
        };
        assert_eq!(transition(c).unwrap(), false);
    }
}
