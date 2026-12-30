//! Explicit desktop delivery is serialized. Capturing the pre-click turn id
//! prevents an identical, older message from becoming a receipt. No click is
//! retried: loss of a receipt is an uncertain terminal state.
use super::*;
use tokio::time::{sleep, timeout};
const BUSY: &str = "等待当前轮结束，尚未提交";
const LOCKED: &str = "电脑已锁屏，等待解锁";
const RECEIPT_WAIT: Duration = Duration::from_secs(45);
const POLL: Duration = Duration::from_millis(620);
fn terminal(row: &V) -> Option<&'static str> {
    match field(row, "status") {
        "completed" | "complete" => Some("completed"),
        "interrupted" | "canceled" | "aborted" => Some("canceled"),
        "failed" | "error" => Some("failed"),
        _ => None,
    }
}
fn matches_user(turn: &V, text: &str, images: usize) -> bool {
    let Some(items) = turn["items"].as_array() else {
        return false;
    };
    let mut entries = items.iter().filter(|it| it["type"] == "userMessage");
    let Some(first) = entries.next() else {
        return false;
    };
    let Some(parts) = first["content"]
        .as_array()
        .or_else(|| first["input"].as_array())
    else {
        return false;
    };
    let mut buf = String::new();
    let mut count = 0;
    for part in parts {
        match field(part, "type") {
            "text" => buf.push_str(field(part, "text")),
            "localImage" | "image" => count += 1,
            _ => return false,
        }
    }
    count == images && buf.trim() == text.trim() && (!text.trim().is_empty() || images > 0)
}
fn receipt(rows: &[V], baseline: &str, text: &str, count: usize) -> Option<(String, &'static str)> {
    // A lagging/reconnected read can contain only older turns. Without
    // the last observed id, even one exact text match is not proof that
    // desktop accepted a new message.
    let row = rows.first()?;
    let new_id = field(row, "id");
    if !id(new_id) || new_id == baseline || !matches_user(row, text, count) {
        return None;
    }
    // Only the immediate successor of our observed baseline is eligible.
    // A matching text above/below an intervening turn is not our receipt.
    if (baseline.is_empty() && rows.len() != 1)
        || (!baseline.is_empty() && rows.get(1).is_none_or(|v| field(v, "id") != baseline))
        || rows.iter().skip(1).any(|v| field(v, "id") == new_id)
    {
        return None;
    }
    Some((new_id.into(), terminal(row).unwrap_or("running")))
}
impl Backend {
    async fn turns(&self, t: &str, full: bool) -> Option<Vec<V>> {
        let params = json!({"threadId":t,"limit":if full{2}else{4},"sortDirection":"desc","deferImages":true,
            "itemsView":if full{"full"}else{"notLoaded"}});
        // Public proxy failure is not evidence of submission failure.
        // Use a separate read-only RPC on the private App Server. Neither
        // path resumes, steers or otherwise takes ownership of the thread.
        let method = "thread/turns/list";
        let shared = if let Some(read) = self.0.read_rpc.get() {
            timeout(Duration::from_secs(3), read(method.into(), params.clone()))
                .await
                .ok()
                .and_then(Result::ok)
        } else {
            None
        };
        let mut out = match shared {
            Some(v) => v,
            None if !self.closed() => timeout(Duration::from_secs(4), self.rpc(method, params))
                .await
                .ok()?
                .ok()?,
            None => return None,
        };
        if out.get("threadId").is_some_and(|id| id != t) {
            return None;
        }
        if let V::Array(rows) = out.get_mut("data")?.take() {
            rows.iter()
                .all(|row| id(field(row, "id")) && row.get("threadId").is_none_or(|id| id == t))
                .then_some(rows)
        } else {
            None
        }
    }
    // No UI, writer, or app-wide lock while waiting for history to persist.
    // Failure here is final for this attempt, never a new click.
    pub(super) async fn wait_receipt(
        &self,
        t: &str,
        baseline: &str,
        text: &str,
        images: usize,
    ) -> Option<(String, &'static str)> {
        timeout(RECEIPT_WAIT, async {
            while !self.closed() {
                sleep(POLL).await;
                if let Some(rows) = self.turns(t, true).await {
                    if let Some(hit) = receipt(&rows, baseline, text, images) {
                        return Some(hit);
                    }
                }
            }
            None
        })
        .await
        .ok()
        .flatten()
    }
    fn observe(&self, t: String, turn: String) {
        let me = Arc::downgrade(&self.0);
        tokio::spawn(async move {
            let mut misses = 0;
            loop {
                sleep(Duration::from_millis(2500)).await;
                let Some(app) = me.upgrade() else { return };
                let app = Self(app);
                if app.closed() {
                    return;
                }
                let rows = app.turns(&t, false).await.unwrap_or_default();
                let status = if let Some(row) = rows.iter().find(|r| r["id"] == turn) {
                    misses = 0;
                    if let Some(status) = terminal(row) {
                        status
                    } else {
                        continue;
                    }
                } else {
                    misses += 1;
                    if misses < 12 {
                        continue;
                    }
                    "unconfirmed"
                };
                app.emit(BackendEvent::Terminal {
                    thread: t,
                    turn,
                    status: status.into(),
                })
                .await;
                return;
            }
        });
    }
    pub(super) async fn desktop(&self, mut item: V) -> V {
        let thread = field(&item, "threadId").to_owned();
        let t = thread.as_str();
        if input::locked() {
            return delivery("waiting_unlock", LOCKED);
        }
        let Some(info) = self.0.summary.get() else {
            return delivery("waiting_user", "无法核对 Codex 任务");
        };
        let Ok(ui) = timeout(Duration::from_secs(5), self.0.ui.clone().lock_owned()).await else {
            return delivery("deferred", "桌面输入通道正忙，尚未提交");
        };
        if self.0.state.lock().unwrap().busy(t) {
            return delivery("deferred", BUSY);
        }
        let Some(before) = info(thread.clone()).await else {
            return delivery("waiting_user", "无法核对 Codex 任务");
        };
        if before["id"] != t && before["threadId"] != t {
            return delivery("waiting_user", "任务编号已变化，尚未提交");
        }
        if before["archived"] == true {
            return delivery("waiting_user", "该任务已归档");
        }
        if !field(&before, "activeTurnId").is_empty()
            || matches!(
                field(&before, "status"),
                "active" | "running" | "inProgress"
            )
        {
            return delivery("deferred", BUSY);
        }
        let owned = self.0.state.lock().unwrap().owned.contains(t);
        if owned {
            let _guard = self.0.writer.lock().await;
            let Some(link) = self.0.link.lock().await.clone() else {
                return delivery("waiting_user", OFFLINE);
            };
            if !self.release_idle(&link, t).await {
                return delivery(
                    "waiting_user",
                    "该任务仍由后台占用，请等待后台任务或目标结束后重试",
                );
            }
        }
        let history = self.turns(t, false).await;
        let head = history.as_deref().and_then(|v| v.first());
        if head.is_some_and(|v| {
            matches!(
                field(v, "status"),
                "active" | "inProgress" | "in_progress" | "running"
            )
        }) {
            return delivery("deferred", BUSY);
        }
        let baseline = head
            .map(|v| field(v, "id"))
            .unwrap_or_else(|| field(&before, "completedTurnId"));
        if !id(baseline) && history.as_ref().is_none_or(|v| !v.is_empty()) {
            return delivery("waiting_user", "无法核对上一轮状态，尚未提交");
        }
        if self.closed() || self.0.state.lock().unwrap().busy(t) {
            return delivery("deferred", BUSY);
        }
        if input::locked() {
            return delivery("waiting_unlock", LOCKED);
        }
        let text = field(&item, "text").to_owned();
        let images = item["images"].as_array().map_or(0, Vec::len);
        let result = if field(&item, "deliveryMode") == "cdp" {
            let result = cdp::send(&item).await;
            drop(ui);
            result
        } else {
            let title = field(&before, "title").to_owned();
            for key in ["model", "effort", "permissionMode", "serviceTier"] {
                if before[key] == item[key]
                    || key == "permissionMode"
                        && item[key] == "default"
                        && field(&before, key).is_empty()
                {
                    item[key] = "".into()
                }
            }
            let owner = self.clone();
            let Some(permit) = self.0.fence.acquire() else {
                return delivery("waiting_user", STALE);
            };
            tokio::task::spawn_blocking(move || {
                let (_ui, _permit) = (ui, permit);
                input::send(&item, &title, &owner)
            })
            .await
            .unwrap_or(Err((true, UNCERTAIN)))
        };
        if let Err((false, reason)) = result {
            return delivery("waiting_user", reason);
        }
        if let Some((turn, state)) = self.wait_receipt(t, baseline, &text, images).await {
            if state == "running" {
                self.emit(BackendEvent::Native(
                    "turn/started".into(),
                    json!({"threadId":t,"turn":{"id":turn,"status":"inProgress"}}),
                ))
                .await;
                self.observe(thread, turn.clone())
            }
            return json!({"state":state,"turnId":turn});
        }
        delivery("unconfirmed", UNCERTAIN)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn matching_desktop_receipt_requires_new_turn_matching_body_images_and_no_ambiguity() {
        let row = |k: &str| json!({"id":k,"status":"inProgress","items":[{"type":"userMessage","content":[{"type":"text","text":"same"},{"type":"localImage"}]}]});
        assert!(receipt(&[row("old")], "old", "same", 1).is_none());
        assert!(receipt(&[row("even-older")], "old", "same", 1).is_none());
        assert_eq!(
            receipt(&[row("new")], "", "same", 1),
            Some(("new".into(), "running"))
        );
        assert!(receipt(&[row("new")], "old", "same", 0).is_none());
        assert!(receipt(&[row("new")], "old", "other", 1).is_none());
        assert!(receipt(&[row("new"), row("second"), row("old")], "old", "same", 1).is_none());
        assert!(receipt(&[row("old"), row("previous")], "", "same", 1).is_none());
        assert!(receipt(
            &[row("new"), json!({"id":"another"}), row("old")],
            "old",
            "same",
            1
        )
        .is_none());
        assert!(receipt(&[row("mismatch"), row("old")], "old", "same.", 1).is_none());
        assert_eq!(
            receipt(&[row("new"), row("old")], "old", "same", 1),
            Some(("new".into(), "running"))
        );
    }
}
