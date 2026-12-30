//! Track app-server ownership and terminal events *before* delivering network
//! notifications. Never infer writer ownership from a cached status read.
use super::*;
use wire::Link;
#[derive(Default)]
pub(super) struct State {
    pub epoch: String,
    // Never authorize with this field. It only versions detached snapshots,
    // including when a phone missed the unavailable event during a reconnect.
    pub offline_epoch: String,
    pub revision: u64,
    pub approvals: HashMap<String, approvals::Pending>,
    pub retired: VecDeque<V>,
    pub owned: HashSet<String>,
    pub running: HashMap<String, String>,
    pub wire_turn: HashMap<String, String>,
    finished: VecDeque<(String, String, String)>,
}
impl State {
    pub fn cold() -> Self {
        Self {
            offline_epoch: nonce(),
            ..Self::default()
        }
    }
    pub fn reset(&mut self, epoch: &str) {
        if !epoch.is_empty() {
            *self = Self {
                epoch: epoch.into(),
                ..Self::default()
            };
        } else if !self.epoch.is_empty() {
            *self = Self {
                offline_epoch: std::mem::take(&mut self.epoch),
                revision: self.revision + 1,
                ..Self::default()
            };
        }
    }
    pub fn ended(&self, t: &str, turn: &str) -> Option<&str> {
        self.finished
            .iter()
            .rev()
            .find(|(a, b, _)| a == t && b == turn)
            .map(|(_, _, status)| status.as_str())
    }
    pub fn owns(&self, t: &str, turn: &str) -> bool {
        self.owned.contains(t)
            && self.wire_turn.get(t).is_some_and(|v| v == turn)
            && self.running.get(t).is_some_and(|v| v == turn)
            && self.ended(t, turn).is_none()
    }
    pub fn busy(&self, t: &str) -> bool {
        self.running.contains_key(t) || self.approvals.values().any(|p| p.data["threadId"] == t)
    }
    fn incoming(&mut self, method: &str, p: &V) -> Vec<BackendEvent> {
        let t = field(p, "threadId");
        let mut events = Vec::new();
        if !uuid(t) {
            return events;
        }
        let turn = if p["turn"]["id"].is_string() {
            field(&p["turn"], "id")
        } else {
            field(p, "turnId")
        };
        match method {
            "serverRequest/resolved" => {
                let key = self
                    .approvals
                    .iter()
                    .find(|(_, a)| a.original == p["requestId"] && a.data["threadId"] == t)
                    .map(|(key, _)| key.clone());
                if let Some(key) = key {
                    events.push(self.forget(&key))
                }
                return events;
            }
            "turn/started" => {
                if !id(turn) || self.ended(t, turn).is_some() {
                    return events;
                }
                if self.running.get(t).is_some_and(|active| active != turn) {
                    return events;
                }
                self.running.insert(t.into(), turn.into());
                self.wire_turn.insert(t.into(), turn.into());
            }
            "turn/completed" => {
                if !id(turn) || self.ended(t, turn).is_some() {
                    return events;
                }
                let status = match field(&p["turn"], "status") {
                    "completed" => "completed",
                    "interrupted" | "aborted" | "canceled" => "canceled",
                    "failed" | "error" => "failed",
                    _ => return events,
                };
                if self.finished.len() >= 512 {
                    self.finished.pop_front();
                }
                self.finished
                    .push_back((t.into(), turn.into(), status.into()));
                if self.running.get(t).is_some_and(|active| active == turn) {
                    self.running.remove(t);
                }
                if self.wire_turn.get(t).is_some_and(|active| active == turn) {
                    self.wire_turn.remove(t);
                }
                let resolved = self
                    .approvals
                    .iter()
                    .filter(|(_, a)| a.data["threadId"] == t && a.data["turnId"] == turn)
                    .map(|(k, _)| k.clone())
                    .collect::<Vec<_>>();
                for k in resolved {
                    events.push(self.forget(&k))
                }
                events.push(BackendEvent::Terminal {
                    thread: t.into(),
                    turn: turn.into(),
                    status: status.into(),
                });
            }
            "thread/closed" => {
                self.owned.remove(t);
                self.wire_turn.remove(t);
                if let Some(turn) = self.running.remove(t) {
                    events.push(BackendEvent::Terminal {
                        thread: t.into(),
                        turn,
                        status: "unconfirmed".into(),
                    });
                }
                let removed = self
                    .approvals
                    .iter()
                    .filter(|(_, a)| a.data["threadId"] == t)
                    .map(|(k, _)| k.clone())
                    .collect::<Vec<_>>();
                for key in removed {
                    events.push(self.forget(&key))
                }
            }
            _ if !turn.is_empty() && self.ended(t, turn).is_some() => return events,
            "thread/status/changed"
                if self.running.contains_key(t) && p["status"]["type"] != "active" =>
            {
                return events
            }
            _ => (),
        }
        if method.starts_with("item/")
            || method.starts_with("turn/")
            || method.starts_with("thread/")
        {
            events.push(BackendEvent::Native(method.into(), p.clone()));
        }
        events
    }
}
impl Backend {
    pub(super) async fn server_packet(&self, link: &Arc<Link>, v: V) {
        let method = field(&v, "method");
        let p = &v["params"];
        if self.closed() {
            return;
        }
        let result = {
            let mut s = self.0.state.lock().unwrap();
            if s.epoch != link.epoch {
                return;
            }
            if let Some(request) = v.get("id") {
                s.prompt(method, p, request.clone())
                    .map(|event| event.into_iter().collect::<Vec<_>>())
            } else {
                Ok(s.incoming(method, p))
            }
        };
        match result {
            Ok(events) => {
                for event in events {
                    if let BackendEvent::Broadcast(body) = &event {
                        if body["type"] == "codex_approval" {
                            self.expire_prompt(field(&body["approval"], "approvalId"), &link.epoch);
                        }
                    }
                    if let BackendEvent::Terminal { thread, status, .. } = &event {
                        if status != "unconfirmed" {
                            self.release_later(thread.clone(), link.epoch.clone())
                        }
                    }
                    self.emit(event).await;
                }
                if matches!(method, "thread/goal/updated" | "thread/goal/cleared")
                    && uuid(field(p, "threadId"))
                {
                    self.goal_event(p, &link.epoch).await;
                }
            }
            Err(_) => {
                // Never synthesize an approval or text answer for unsupported
                // server methods or a secret/ill-formed form.
                let _=link.send(&json!({"id":v["id"],"error":{"code":-32001,"message":"Starly 暂不支持此交互，请在电脑端处理"}})).await;
            }
        }
    }
    pub(super) async fn disconnected(&self, epoch: &str) {
        let (notice, turns) = {
            let mut s = self.0.state.lock().unwrap();
            if epoch.is_empty() || s.epoch != epoch {
                return;
            }
            let turns = std::mem::take(&mut s.running);
            s.reset("");
            let out = json!({"type":"codex_approval_unavailable","approvalEpoch":s.offline_epoch,"approvalRevision":s.revision});
            (out, turns)
        };
        self.emit(BackendEvent::Broadcast(notice)).await;
        for (thread, turn) in turns {
            self.emit(BackendEvent::Terminal {
                thread,
                turn,
                status: "unconfirmed".into(),
            })
            .await
        }
    }
    pub fn question_owner(&self) -> starly_engine::QuestionOwner {
        let app = Arc::downgrade(&self.0);
        Arc::new(move |t, turn, answer| {
            let weak = app.clone();
            Box::pin(async move {
                let me = Self(weak.upgrade().ok_or(OFFLINE)?);
                let _permit = me.0.fence.acquire().ok_or(OFFLINE)?;
                if !uuid(&t) || !id(&turn) || me.closed() {
                    return Ok(false);
                }
                let _lock = me.0.writer.lock().await;
                let Some(link) = me.0.link.lock().await.clone() else {
                    return Ok(false);
                };
                if !link.writable() {
                    return Ok(false);
                }
                {
                    let s = me.0.state.lock().unwrap();
                    if s.epoch != link.epoch || !s.owns(&t, &turn) {
                        return Ok(false);
                    }
                }
                let Some((key, body)) = answer else {
                    return Ok(true);
                };
                if !key.starts_with("native-question-async-")
                    || !body.starts_with("<send_user_message_question_reply>\n")
                    || !body.ends_with("\n</send_user_message_question_reply>")
                {
                    return Ok(false);
                }
                let payload = json!({"threadId":t,"expectedTurnId":turn,"clientUserMessageId":key,"input":[{"type":"text","text":body}]});
                let r = link
                    .call("turn/steer", payload)
                    .await
                    .map_err(|e| <&str>::from(e))?;
                Ok(r["turnId"] == turn)
            })
        })
    }
    pub(super) fn release_later(&self, t: String, epoch: String) {
        let weak = Arc::downgrade(&self.0);
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(1200)).await;
            let Some(app) = weak.upgrade() else { return };
            let me = Self(app);
            if me.closed() {
                return;
            }
            let _lock = me.0.writer.lock().await;
            let Some(link) = me.0.link.lock().await.clone() else {
                return;
            };
            if link.epoch == epoch {
                let _ = me.release_idle(&link, &t).await;
            }
        });
    }
    pub(super) async fn release_idle(&self, link: &Arc<Link>, t: &str) -> bool {
        let idle = || {
            let s = self.0.state.lock().unwrap();
            s.epoch == link.epoch && !s.busy(t) && link.writable() && !self.closed()
        };
        if !self.0.state.lock().unwrap().owned.contains(t) {
            return true;
        }
        if !idle() {
            return false;
        }
        let Ok(v) = link.call("thread/goal/get", json!({"threadId":t})).await else {
            return false;
        };
        if v.get("goal").is_none_or(|g| {
            !g.is_null() && !matches!(field(g, "status"), "complete" | "completed" | "paused")
        }) || !idle()
        {
            return false;
        }
        let Ok(status) = link
            .call("thread/read", json!({"threadId":t,"includeTurns":false}))
            .await
        else {
            return false;
        };
        if status["thread"]["id"] != t || status["thread"]["status"]["type"] != "idle" || !idle() {
            return false;
        }
        if link
            .call("thread/unsubscribe", json!({"threadId":t}))
            .await
            .is_err()
        {
            return false;
        }
        let mut s = self.0.state.lock().unwrap();
        if s.epoch != link.epoch || s.busy(t) {
            return false;
        }
        s.owned.remove(t);
        true
    }
}
