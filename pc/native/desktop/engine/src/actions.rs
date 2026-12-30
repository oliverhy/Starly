//! Explicit queue mutations. Never emulate edit with delete + enqueue.
//! Preserve uncertainty across process loss at every steering boundary.
use super::*;
use rpc::Failure;
use worker::{matching, RESTORED, STEER_SENDING};
const TAKING: &str = "原队列移出结果待核对；不会发送引导或重发";
const DETACHED: &str = "未引导：原队列项已移出，指令仍保留，可手动放回队列";
const CHECKING: &str = "已恢复会话，正在核对原指令是否开始；不会重发";
const CLOSED: &str = "已关闭待确认：此前是否执行仍未知，Starly 不会重发";
const STALE: &str = "当前轮已变化或无法核对，未引导；请刷新队列";
impl Engine {
    pub(super) async fn action(&self, peer: &str, p: &V) -> R<V> {
        let key = field(p, "queueId");
        let op = field(p, "type");
        let legacy = matches!(op, "codex_queue_cancel" | "codex_queue_retry");
        let valid = || self.online(peer) && fresh(p, if legacy { 20_000 } else { 60_000 }, legacy);
        if !id(key) || !id(field(p, "id")) || !valid() {
            return Err(LATE);
        }
        let before = self.row(key).await?;
        let legacy_no_hint = legacy && p.get("threadId").is_none_or(|v| *v == "");
        if !thread_id(&before.thread_id)
            || (!legacy_no_hint && field(p, "threadId") != before.thread_id)
        {
            return Err(MISSING);
        }
        let lane = self.lane(&before.thread_id);
        let guard = lane.lock().await;
        let r = self.row(key).await?;
        if !valid() || r.thread_id != before.thread_id {
            return Err(LATE);
        }
        if r.dispatching || r.state.terminal() {
            return Err("这条指令已开始处理或已结束，请核对原任务");
        }
        let (row, msg) = match op {
            "codex_queue_retry" => {
                if r.state != WaitingUser
                    || (r.native() && !r.can_retry())
                    || (!r.native() && r.started_at > 0 && r.body.delivery_mode == "background")
                {
                    return Err("执行状态未确认，不能重试；不会重发");
                }
                let row = self
                    .change(key, "", |row| {
                        row.transition(Queued, "")?;
                        row.wake = row.native();
                        Ok(())
                    })
                    .await?;
                (row, "已请求重试原指令")
            }
            "codex_queue_cancel" => self.cancel(r, valid).await?,
            "codex_queue_edit" => self.edit(peer, p, r).await?,
            "codex_queue_steer" => self.steer(&r, field(p, "turnId"), valid).await?,
            "codex_queue_continue" if p["restoreQueuedItem"] == true => {
                self.restore(&r, valid).await?
            }
            "codex_queue_continue" => self.continue_once(&r, valid).await?,
            _ => return Err("未知队列操作"),
        };
        let mut out = ack(p, &row, msg);
        if legacy {
            let v = self.store(move |db| Ok(db.item(&row))).await?;
            out["queueItem"] = v;
        }
        drop(guard);
        self.0.trigger.notify_one();
        Ok(out)
    }
    async fn cancel(&self, r: Row, valid: impl Fn() -> bool) -> R<(Row, &'static str)> {
        if r.state == Running {
            return Err("任务已开始，无法取消排队；执行中请使用停止功能");
        }
        if r.native()
            && !r.can_restore()
            && (matches!(r.state, NativeSubmitting | NativeQueued)
                || r.started_at > 0
                || r.phase != Phase::None)
        {
            if !self.live() {
                return Err(LATE);
            }
            let entries = self.0.rpc.list(&r.thread_id, false).await?;
            let hit = matching(&entries, &r)?;
            let evidence = self.evidence(&r).await;
            if !valid() {
                return Err(LATE);
            }
            match (hit, evidence) {
                (Some(_), Some(_)) => return Err("原生队列与执行记录不一致；不会撤销已开始的指令"),
                (None, Some((state, turn))) => {
                    self.apply_receipt(&r, state, turn).await?;
                    return Err("未取消：已找到执行记录；执行中请使用停止功能");
                }
                (None, None) => {
                    return Ok((self.transition(&r, Unconfirmed, CLOSED).await?, CLOSED))
                }
                (Some((_, native)), None) => {
                    if self.0.rpc.delete(&r.thread_id, native).await.is_err() {
                        // A lost delete acknowledgement must never be followed by
                        // automatic queue/start, even if a stale list still shows it.
                        self.change(&r.queue_id, "", |x| {
                            x.fast_until = None;
                            x.error = "取消结果待核对，请勿重复发送".to_owned();
                            Ok(())
                        })
                        .await?;
                        return Err("Codex 未确认取消；刷新核对，勿重复发送");
                    }
                }
            }
        }
        Ok((self.transition(&r, Canceled, "").await?, "排队任务已取消"))
    }
    async fn edit(&self, peer: &str, p: &V, r: Row) -> R<(Row, &'static str)> {
        let mut text = field(p, "text").trim().to_owned();
        if !self.authorized(peer, p)
            || !r.editable()
            || p["textRevision"].as_u64() != Some(r.body.text_revision)
        {
            return Err("指令已变更或开始执行，本次未修改");
        }
        if text.is_empty() || text.contains(ATTACH) {
            return Err("请只修改指令正文，原附件会自动保留");
        }
        if let Some((_, paths)) = r.body.text.split_once(ATTACH) {
            text.push_str("\n\n");
            text.push_str(ATTACH);
            text.push_str(paths)
        }
        if text == r.body.text || text.chars().count() > 8000 {
            return Err("内容未变化或含附件后过长，请检查正文");
        }
        if r.state == NativeQueued {
            if !self.live() {
                return Err(LATE);
            }
            let entries = self.0.rpc.list(&r.thread_id, false).await?;
            let (_, native) = matching(&entries, &r)?.ok_or(CONFLICT)?;
            if !self.authorized(peer, p) {
                return Err(LATE);
            }
            let new_text = text.clone();
            self.change(&r.queue_id, "editing", move |current| {
                current.body_mut().pending_text = new_text;
                Ok(())
            })
            .await?;
            if !self.authorized(peer, p) {
                let old = r.body.text.clone();
                self.change(&r.queue_id, "edit_checked", move |x| x.commit_text(&old))
                    .await?;
                return Err(LATE);
            }
            self.0
                .rpc
                .edit(&r, native, &text)
                .await
                .map_err(|_| "未确认修改，请刷新核对原指令，不会重新发送")?;
        }
        let row = self
            .change(&r.queue_id, "edited", move |x| x.commit_text(&text))
            .await?;
        Ok((row, "已更新原排队指令"))
    }
    async fn steer(&self, r: &Row, turn: &str, valid: impl Fn() -> bool) -> R<(Row, &'static str)> {
        if !self.live()
            || !id(turn)
            || r.steer_target() != turn
            || self.active_turn(&r.thread_id).await? != turn
        {
            return Err(STALE);
        }
        let rpc = &self.0.rpc;
        if self.evidence(r).await.is_some() {
            return Err(STALE);
        }
        let entries = rpc.list(&r.thread_id, false).await?;
        let (_, native) = matching(&entries, r)?.ok_or(STALE)?;
        if !valid() {
            return Err(LATE);
        }
        let target = turn.to_owned();
        self.change(&r.queue_id, "", move |x| {
            x.fast_until = None;
            x.phase = Phase::Taking;
            x.phase_turn = target;
            x.steer_turn.clear();
            x.transition(WaitingUser, TAKING)
        })
        .await?;
        let deleted = if valid() {
            rpc.delete(&r.thread_id, native).await
        } else {
            Err(Failure::Offline)
        };
        match deleted {
            Ok(()) => (),
            Err(Failure::Offline | Failure::Rejected) => {
                self.change(&r.queue_id, "", |x| {
                    x.phase = Phase::None;
                    x.phase_turn.clear();
                    x.transition(NativeQueued, RESTORED)
                })
                .await?;
                return Err("未确认移出原队列，引导未发送；请刷新核对");
            }
            Err(_) => return Err(TAKING),
        }
        self.change(&r.queue_id, "", |x| {
            x.phase = Phase::Detached;
            x.transition(WaitingUser, DETACHED)
        })
        .await?;
        if !valid() {
            return Err(DETACHED);
        }
        self.change(&r.queue_id, "", |x| {
            x.phase = Phase::Sending;
            x.transition(WaitingUser, STEER_SENDING)
        })
        .await?;
        let sent = if valid() {
            rpc.steer(r, turn).await
        } else {
            Err(Failure::Offline)
        };
        match sent {
            Err(Failure::Offline | Failure::Rejected) => {
                self.change(&r.queue_id, "", |x| {
                    x.phase = Phase::Detached;
                    x.transition(WaitingUser, DETACHED)
                })
                .await?;
                Err(DETACHED)
            }
            Err(_) => Err(STEER_SENDING),
            Ok(()) => {
                let row = self
                    .change(&r.queue_id, "", |x| {
                        x.phase = Phase::Accepted;
                        x.steering_check = Some(Instant::now());
                        x.transition(Running, "已引导当前轮，等待同步执行记录")
                    })
                    .await?;
                Ok((row, "已引导当前轮；原指令不会再次排队执行"))
            }
        }
    }
    async fn restore(&self, r: &Row, valid: impl Fn() -> bool) -> R<(Row, &'static str)> {
        if !self.live() || !r.can_restore() {
            return Err("这条指令目前不能放回队列，请刷新核对");
        }
        let entries = self.0.rpc.list(&r.thread_id, false).await?;
        let original = matching(&entries, r)?;
        if self.evidence(r).await.is_some() || !valid() {
            return Err("原指令状态已变化，未放回队列；请在电脑核对");
        }
        if let Some((position, _)) = original {
            let restored = self
                .change(&r.queue_id, "", move |x| {
                    x.position = position;
                    x.phase = Phase::None;
                    x.phase_turn.clear();
                    x.transition(NativeQueued, RESTORED)
                })
                .await?;
            return Ok((restored, "原指令已在 Codex 队列，没有重复提交"));
        }
        Ok((
            self.transition(r, Queued, "").await?,
            "已放回 Starly 队列，等待 Codex 入队确认",
        ))
    }
    async fn continue_once(&self, r: &Row, valid: impl Fn() -> bool) -> R<(Row, &'static str)> {
        const HEAD: &str = "原指令已不在可核对的队首；不会启动另一条指令";
        if !self.live() || !r.can_continue() {
            return Err("原指令现在不能继续，请刷新队列核对");
        }
        let rpc = Rpc::new(self.0.endpoint.clone());
        let t = &r.thread_id;
        let entries = rpc.list(t, false).await?;
        let Some((1, native)) = matching(&entries, r)? else {
            return Err(HEAD);
        };
        let unloaded = match rpc.status(t).await?.as_str() {
            "idle" => false,
            "notLoaded" if entries.len() == 1 => true,
            _ => return Err("Codex 当前不空闲或有其他排队任务"),
        };
        let latest = rpc.latest(t).await?;
        if latest.1 != "completed" || !rpc.no_goal(t).await? || self.evidence(r).await.is_some() {
            return Err("任务有未完成目标、轮次或已有回执；不会重复启动");
        }
        let again = rpc.list(t, false).await?;
        if matching(&again, r)? != Some((1, native)) || (unloaded && again.len() != 1) {
            return Err(HEAD);
        }
        if unloaded && self.writer(t).await != Some(false) {
            return Err("电脑正在使用此会话或无法核验写入权；不会抢占");
        }
        if !valid() {
            return Err(LATE);
        }
        self.latch(&r.queue_id).await?;
        if !valid() {
            self.after_start(&r.queue_id, Err(Failure::Offline), &r.error, false)
                .await?;
            return Err(LATE);
        }
        if unloaded {
            if let Err(err) = rpc.resume(t).await {
                self.after_start(&r.queue_id, Err(err), &r.error, false)
                    .await?;
                return Err(UNCERTAIN);
            }
            let checking = self.transition(r, NativeQueued, CHECKING).await?;
            if rpc.status(t).await? != "idle"
                || rpc.latest(t).await? != latest
                || !rpc.no_goal(t).await?
                || matching(&rpc.list(t, false).await?, r)? != Some((1, native))
                || !valid()
            {
                return Ok((checking, CHECKING));
            }
        }
        let result = rpc.start(t, native).await;
        let updated = self
            .after_start(&r.queue_id, result, &r.error, unloaded)
            .await?;
        if result.is_ok() {
            Ok((updated, ACCEPTED))
        } else {
            Err(UNCERTAIN)
        }
    }
}
