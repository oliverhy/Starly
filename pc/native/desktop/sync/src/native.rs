use crate::{
    activity, catalog, json, list, lock, n,
    reader::{self, Request, Store},
    rich, s, Result, Rpc, V,
};
use std::{collections::HashSet, sync::Arc};
use tokio::task::spawn_blocking;

pub(crate) async fn page(store: Arc<Store>, rpc: &Rpc, req: Request) -> Result<V> {
    let id = &req.thread;
    let mut has_more = false;
    // Keep a bounded recent history when available. Only a fallback for
    // missing local history or a cursor originating from the native view.
    let thread = if req.anchor.is_empty() {
        let summary = catalog::call(
            rpc,
            "thread/read",
            json!({"threadId":id,"includeTurns":false}),
        );
        let turns = catalog::call(
            rpc,
            "thread/turns/list",
            json!({"threadId":id,"limit":20,"sortDirection":"desc","itemsView":"full"}),
        );
        match tokio::join!(summary, turns) {
            (Ok(mut header), Ok(mut recent))
                if s(&header["thread"], "id") == id && recent["data"].is_array() =>
            {
                has_more = !s(&recent, "nextCursor").is_empty();
                let mut v = recent["data"].take();
                v.as_array_mut().unwrap().reverse();
                header["thread"]["turns"] = v;
                header["thread"].take()
            }
            _ => catalog::call(
                rpc,
                "thread/read",
                json!({"threadId":id,"includeTurns":true}),
            )
            .await?["thread"]
                .take(),
        }
    } else {
        catalog::call(
            rpc,
            "thread/read",
            json!({"threadId":id,"includeTurns":true}),
        )
        .await?["thread"]
            .take()
    };
    if s(&thread, "id") != id {
        return Err("任务返回编号不一致");
    }
    spawn_blocking(move || normalize(&store, &thread, &req, has_more))
        .await
        .map_err(|_| "解析任务失败")
}

fn role(item: &V) -> Option<&'static str> {
    match s(item, "type") {
        "userMessage" => Some("user"),
        "agentMessage" | "imageGeneration" => Some("assistant"),
        _ => None,
    }
}
fn normalize(store: &Store, thread: &V, req: &Request, has_more: bool) -> V {
    let mut meta = catalog::normalize(thread);
    let mut seen = HashSet::new();
    let mut messages = Vec::new();
    for turn in list(thread, "turns") {
        let turn_id = s(turn, "id");
        let state = match s(turn, "status") {
            "inProgress" => "active",
            v => v,
        };
        let start = n(turn, "startedAt");
        let end = n(turn, "completedAt");
        for item in list(turn, "items") {
            let body = role(item).and_then(|r| {
                rich::content(
                    item,
                    r,
                    turn_id,
                    if r == "user" || end == 0 { start } else { end },
                )
            });
            let done = state == "completed"
                || matches!(
                    s(item, "status"),
                    "completed" | "failed" | "declined" | "interrupted" | "cancelled" | "canceled"
                );
            if let Some(mut row) = body.or_else(|| {
                activity::structured(item, turn_id, if start != 0 { start } else { end }, done)
            }) {
                if !seen.insert(s(&row, "id").to_owned()) {
                    continue;
                }
                if row["role"] == "activity" {
                    let detail =
                        activity::detail(s(&row, "activityKind"), s(&row, "activityStatus"), item);
                    lock(&store.details).remember(&req.thread, &mut row, &detail);
                }
                if !state.is_empty() {
                    row["turnState"] = state.into()
                }
                messages.push(row);
            }
        }
    }
    let last = list(thread, "turns").last().unwrap_or(&V::Null);
    let last_id = s(last, "id");
    let state = s(last, "status");
    meta["activeTurnId"] = if state == "inProgress" { last_id } else { "" }.into();
    meta["completedTurnId"] = if matches!(state, "completed" | "failed" | "interrupted") {
        last_id
    } else {
        ""
    }
    .into();
    meta["status"] = match state {
        "inProgress" => "active",
        "interrupted" => "interrupted",
        "failed" => "systemError",
        _ if meta["status"] == "systemError" => "systemError",
        _ => "idle",
    }
    .into();
    meta["messages"] = V::Array(messages);
    meta["activities"] = json!([]);
    meta["timelineVersion"] = 4.into();
    meta["statusSource"] = "app-server".into();
    meta["statusObservedAt"] = crate::now().into();
    reader::paginate(meta, req, has_more)
}

/// Normalize only known items. Never feed raw tool output into the stream.
pub(crate) fn event(store: &Store, method: &str, mut params: V) -> Option<V> {
    let thread = s(&params, "threadId").to_owned();
    if !crate::valid_id(&thread) {
        return None;
    }
    if !matches!(
        method,
        "turn/started"
            | "turn/completed"
            | "item/started"
            | "item/completed"
            | "item/agentMessage/delta"
            | "thread/status/changed"
            | "turn/plan/updated"
            | "turn/diff/updated"
    ) {
        return None;
    }
    let turn = if s(&params["turn"], "id").is_empty() {
        s(&params, "turnId")
    } else {
        s(&params["turn"], "id")
    }
    .to_owned();
    let time = crate::now() as i64;
    let item = params["item"].take();
    let mut event = json!({"method":method,"now":time});
    if matches!(method, "item/started" | "item/completed") {
        let content = role(&item).and_then(|r| rich::content(&item, r, &turn, time));
        if let Some(content) = content {
            event["content"] = content
        } else if let Some(mut row) =
            activity::structured(&item, &turn, time, method == "item/completed")
        {
            let d = activity::detail(s(&row, "activityKind"), s(&row, "activityStatus"), &item);
            lock(&store.details).remember(&thread, &mut row, &d);
            event["activity"] = row;
        } else {
            return None;
        }
        params["item"] =
            json!({"id":s(&item,"id"),"type":s(&item,"type"),"phase":crate::phase(&item)});
    }
    event["params"] = params;
    Some(event)
}
