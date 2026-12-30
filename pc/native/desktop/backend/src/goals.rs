//! Goal changes are explicit optimistic edits via app-server only. Never
//! resume a writer, interrupt a turn or edit the underlying task database.
use super::*;
fn normalize(mut goal: V, durable: &V, fallback: &str) -> V {
    let id = field(durable, "goalId");
    goal["goalId"] = if id.is_empty() { fallback } else { id }.into();
    match field(&goal, "status") {
        "usageLimited" => goal["status"] = "usage_limited".into(),
        "budgetLimited" => goal["status"] = "budget_limited".into(),
        _ => (),
    }
    goal["tokenBudget"] = goal["tokenBudget"].as_u64().unwrap_or(0).into();
    for k in ["createdAt", "updatedAt"] {
        let n = goal[k].as_u64().unwrap_or(0);
        goal[k] = if n < 100_000_000_000 { n * 1000 } else { n }.into();
    }
    if durable["objective"] == goal["objective"] && durable["status"] == goal["status"] {
        if let Some(map) = durable.as_object() {
            for (k, v) in map {
                goal[k] = v.clone();
            }
        }
    }
    goal
}
fn change(p: &V, goal: &V, durable: &V) -> R<Option<V>> {
    let t = field(p, "threadId");
    let key = field(p, "goalId");
    let current = field(durable, "goalId");
    let current = if current.is_empty() { t } else { current };
    if !uuid(t)
        || !id(key)
        || key != current
        || field(p, "expectedObjective").is_empty()
        || p["expectedObjective"] != goal["objective"]
    {
        return Err("电脑端目标已修改，请刷新后再操作");
    }
    let status = field(goal, "status");
    let mut body = json!({"threadId":t,"origin":"user"});
    match field(p, "action") {
        "pause" => match status {
            "paused" => return Ok(None),
            "active" => body["status"] = "paused".into(),
            _ => return Err("目标当前不是进行中，请刷新后再操作"),
        },
        "resume" => match status {
            "active" => return Ok(None),
            "paused" | "blocked" | "usageLimited" | "budgetLimited" => {
                body["status"] = "active".into()
            }
            _ => return Err("已完成的目标不能直接继续，请先修改为新目标"),
        },
        "edit" => {
            let text = field(p, "objective").trim();
            if text.is_empty() || text.chars().count() > 4000 || text.contains('\0') {
                return Err("目标内容应为 1～4000 个字符");
            }
            if !p["tokenBudget"].is_null()
                && !p["tokenBudget"]
                    .as_u64()
                    .is_some_and(|n| (1..=1_000_000_000_000).contains(&n))
            {
                return Err("Token 预算应为正整数，或留空表示不限");
            }
            body["objective"] = text.into();
            body["tokenBudget"] = p["tokenBudget"].clone();
            body["status"] = if matches!(status, "active" | "paused" | "blocked") {
                status
            } else {
                "paused"
            }
            .into();
        }
        _ => return Err(INVALID),
    }
    Ok(Some(body))
}
impl Backend {
    pub(super) async fn goal_event(&self, p: &V, epoch: &str) {
        let t = field(p, "threadId");
        let goal = if p["goal"].is_object() {
            let current = self.goal_record(t).await;
            normalize(p["goal"].clone(), &current, t)
        } else {
            json!({"updatedAt":ms()})
        };
        if self.0.state.lock().unwrap().epoch == epoch {
            self.emit(BackendEvent::Broadcast(
                json!({"type":"codex_goal","threadId":t,"id":"","goal":goal}),
            ))
            .await
        }
    }
    async fn goal_record(&self, t: &str) -> V {
        if let Some(f) = self.0.goal.get() {
            f(t.into()).await.unwrap_or(V::Null)
        } else {
            V::Null
        }
    }
    pub(super) async fn goal_update(&self, peer: &str, p: &V) -> R<V> {
        let t = field(p, "threadId");
        let key = field(p, "goalId");
        if !uuid(t) || field(p, "id").len() > 160 {
            return Err(INVALID);
        }
        let _lock = self.0.writer.lock().await;
        if !self.online(peer) {
            return Err(STALE);
        }
        let link = self.connection().await?;
        let result = link.call("thread/goal/get", json!({"threadId":t})).await?;
        if !result["goal"].is_object() {
            return Err("该目标已被清除，请刷新任务");
        }
        let current = self.goal_record(t).await;
        let changed = change(p, &result["goal"], &current)?;
        let goal = if let Some(params) = changed {
            if !self.online(peer) {
                return Err(STALE);
            }
            let mut out = link.call("thread/goal/set", params).await?;
            if !out["goal"].is_object() {
                return Err(UNCERTAIN);
            }
            normalize(out["goal"].take(), &self.goal_record(t).await, key)
        } else {
            normalize(result["goal"].clone(), &current, key)
        };
        let mut msg = ack(
            p,
            match field(p, "action") {
                "resume" => "目标已继续",
                "pause" => "目标已暂停",
                _ => "目标已修改",
            },
        );
        msg["type"] = "codex_goal".into();
        msg["goal"] = goal;
        msg["threadId"] = t.into();
        let mut notice = msg.clone();
        notice["id"] = "".into();
        self.emit(BackendEvent::Broadcast(notice)).await;
        Ok(msg)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_blind_edit_or_terminal_resume() {
        let goal = json!({"objective":"before","status":"completed","createdAt":3});
        let local = json!({"goalId":"current"});
        let mut p = json!({"threadId":"11111111-2222-3333-4444-555555555555","action":"resume","goalId":"current","expectedObjective":"before"});
        assert!(change(&p, &goal, &local).is_err());
        p["action"] = "edit".into();
        p["objective"] = "after".into();
        assert_eq!(
            change(&p, &goal, &local).unwrap().unwrap()["status"],
            "paused"
        );
        p["tokenBudget"] = false.into();
        assert!(change(&p, &goal, &local).is_err());
        p["tokenBudget"] = 4.into();
        p["expectedObjective"] = "stale".into();
        assert!(change(&p, &goal, &local).is_err());
        assert_eq!(normalize(goal, &local, "id")["createdAt"], 3000);
    }
}
