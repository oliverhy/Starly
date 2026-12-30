//! Per-thread FIFO scheduler. All mutations hold the corresponding lane.
//! Queue receipt probes are reads, not dispatch triggers.
use super::*;
use rpc::Failure;
use tokio::task::JoinSet;

pub(super) const MISSING_NATIVE: &str =
    "Codex 队列里已没有这条指令，执行结果不确定；可关闭待确认，不会重发";
pub(super) const RESTORED: &str = "已入队，正在同步执行状态；可取消";
pub(super) const UNKNOWN: &str = "已入队，无法确认能否自动开始；可等待或取消，不会自动重发";
pub(super) const STEER_SENDING: &str = "引导结果待核对；请勿重复发送";
const DISCONNECTED: &str = "原生队列暂时断开，正在等待恢复";
const DELIVERED: &str = "电脑已收到并开始执行，未找到本轮结束记录；不会重发";

pub(super) fn matching<'a>(entries: &'a [V], r: &Row) -> R<Option<(usize, &'a str)>> {
    let mut found = None;
    for (i, q) in entries.iter().enumerate() {
        if q["clientUserMessageId"] != r.queue_id {
            continue;
        }
        if found.is_some() || !id(field(q, "id")) || !r.body.matches(&q["input"], &r.body.text) {
            return Err(CONFLICT);
        }
        found = Some((i + 1, field(q, "id")));
    }
    Ok(found)
}

impl Engine {
    pub fn start(&self) {
        let Some(startup) = self.0.fence.acquire() else {
            return;
        };
        if self.0.closed.load(Ordering::Acquire) || self.0.launched.swap(true, Ordering::AcqRel) {
            return;
        }
        self.0.session.get_or_init(nonce);
        self.start_questions();
        let me = self.clone();
        self.track(tokio::spawn(async move {
            me.schedule(startup).await;
        }));
    }
    pub(super) fn track(&self, j: JoinHandle<()>) {
        let mut tasks = self.0.tasks.lock().unwrap();
        if self.0.closed.load(Ordering::Acquire) {
            j.abort();
            return;
        }
        tasks.retain(|x| !x.is_finished());
        tasks.push(j);
    }
    // Startup never sends to prove a past delivery. Rust can resume from
    // a confirmed backend turn ID; Python rows must first match a user
    // message bearing the original client ID in this specific thread.
    pub(super) async fn restore_legacy(&self, startup: WritePermit) -> R<()> {
        let initial = std::mem::take(&mut *self.0.initial.lock().unwrap());
        let (initial, running) = self
            .store(move |db| {
                let rows = db
                    .rows()
                    .iter()
                    .filter(|r| initial.contains(&r.queue_id) && r.state == Running && !r.native())
                    .cloned()
                    .collect::<Vec<_>>();
                Ok((initial, rows))
            })
            .await?;
        let mut verified = HashMap::new();
        // A stale file or slow storage must not block other threads' queues.
        let _ = tokio::time::timeout(Duration::from_secs(3), async {
            for row in running {
                if let Some((status @ (Completed | Canceled), turn)) = self.evidence(&row).await {
                    if row.background_turn.is_empty() || row.background_turn == turn {
                        verified.insert(row.queue_id, status);
                    }
                }
            }
        })
        .await;
        let me = self.clone();
        self.store(move |db| {
            let _permit = startup;
            if me.0.closed.load(Ordering::Acquire) {
                return Err(LATE);
            }
            for key in db.pause_legacy(&initial, &verified)? {
                if let Ok(row) = db.get(&key).cloned() {
                    me.queue_events(db, &row, row.state.as_str());
                }
            }
            Ok(())
        })
        .await
    }
    async fn schedule(&self, startup: WritePermit) {
        if self.restore_legacy(startup).await.is_err() {
            self.0.closed.store(true, Ordering::Release);
            return;
        }
        let mut jobs = JoinSet::new();
        let mut current = HashSet::<String>::new();
        let mut poll = tokio::time::interval(Duration::from_millis(1500));
        poll.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        while self.live() {
            tokio::select! {
                _=poll.tick()=>(),
                _=self.0.trigger.notified()=>(),
                Some(result)=jobs.join_next(),if !jobs.is_empty()=>{
                    if let Ok(thread)=result{current.remove(&thread);}else{current.clear()}
                    continue
                }
            }
            let Ok(threads) = self
                .store(|db| {
                    Ok(db
                        .rows()
                        .iter()
                        .filter(|r| !r.state.terminal() && thread_id(&r.thread_id))
                        .map(|r| r.thread_id.clone())
                        .collect::<HashSet<_>>())
                })
                .await
            else {
                break;
            };
            for t in threads {
                if !current.insert(t.clone()) {
                    continue;
                }
                let me = self.clone();
                jobs.spawn(async move {
                    let lane = me.lane(&t);
                    if let Ok(_guard) = lane.try_lock() {
                        let _ = me.tick(&t).await;
                    }
                    t
                });
            }
        }
    }
    pub(super) async fn tick(&self, t: &str) -> R<()> {
        if !self.live() {
            return Err(LATE);
        }
        let thread = t.to_owned();
        let rows = self
            .store(move |db| {
                Ok(db
                    .rows()
                    .iter()
                    .filter(|r| {
                        r.thread_id == thread
                            && r.native()
                            && matches!(
                                r.state,
                                NativeQueued | NativeSubmitting | Running | WaitingUser
                            )
                            && !r.unsent
                            && r.phase != Phase::Detached
                            && (r.state != WaitingUser
                                || r.started_at > 0
                                || r.phase != Phase::None)
                    })
                    .cloned()
                    .collect::<Vec<_>>())
            })
            .await?;
        let mut pending = Vec::new();
        for r in rows {
            if !r.receipt.is_empty() {
                if let Some((state, turn)) = self.evidence(&r).await {
                    if state != r.state {
                        self.apply_receipt(&r, state, turn).await?;
                    }
                }
            } else {
                pending.push(r)
            }
        }
        if !pending.is_empty() {
            let entries = self.0.rpc.list(t, false).await.ok();
            for row in pending {
                self.reconcile(row, entries.as_deref()).await?;
            }
        }
        for _ in 0..8 {
            if !self.live() {
                return Err(LATE);
            }
            let thread = t.to_owned();
            let Some(row) = self.store(move |db| Ok(db.next(&thread))).await? else {
                break;
            };
            if !matches!(row.state, Queued | WaitingUnlock) || row.dispatching || row.waking {
                break;
            }
            if row.native() {
                if row.state != Queued || !self.submit_native(row).await? {
                    break;
                }
            } else {
                self.send_backend(row).await?;
                break;
            }
        }
        Ok(())
    }
    pub(super) async fn transition(&self, r: &Row, state: State, reason: &'static str) -> R<Row> {
        self.change(&r.queue_id, "", move |row| row.transition(state, reason))
            .await
    }
    pub(super) async fn apply_receipt(&self, r: &Row, state: State, turn: String) -> R<Row> {
        self.change(&r.queue_id, "", move |row| {
            if !id(&turn) || !row.native() || (!row.receipt.is_empty() && row.receipt != turn) {
                return Err(CONFLICT);
            }
            row.receipt = turn;
            if !row.body.pending_text.is_empty() {
                row.body_mut().pending_text.clear();
            }
            row.transition(state, if state == Delivered { DELIVERED } else { "" })
        })
        .await
    }
    async fn submit_native(&self, mut row: Row) -> R<bool> {
        let _permit = self.0.fence.acquire().ok_or(LATE)?;
        if !row.error.is_empty() && !row.wake {
            self.change(&row.queue_id, "", |r| {
                r.transition(WaitingUser, "上次未提交的指令已暂停，请重试或取消")?;
                r.unsent = true;
                Ok(())
            })
            .await?;
            return Ok(false);
        }
        {
            if !self.live() {
                return Err(LATE);
            }
            // Durable intent precedes the first byte written to Codex.
            row = self.transition(&row, NativeSubmitting, "").await?;
            if !self.live() {
                return Err(LATE);
            }
            match self.0.rpc.add(&row).await {
                Ok(()) => {
                    let item = self
                        .change(&row.queue_id, "", |r| {
                            r.transition(NativeQueued, RESTORED)?;
                            r.wake = false;
                            r.fast_until = Some(Instant::now() + Duration::from_secs(120));
                            Ok(())
                        })
                        .await?;
                    let entries = self.0.rpc.list(&item.thread_id, false).await.ok();
                    self.reconcile(item, entries.as_deref()).await?;
                    return Ok(true);
                }
                Err(Failure::Offline) => {
                    let wake = row.wake;
                    let queued = self
                        .change(&row.queue_id, "", move |r| {
                            r.transition(Queued, "正在检查 Codex 共享后台，指令尚未提交")?;
                            r.waking = wake;
                            r.wake = false;
                            if !wake {
                                Self::pause_unsent(r)?
                            }
                            Ok(())
                        })
                        .await?;
                    if wake {
                        // Do not hold the lane while the daemon starts. A user
                        // may still cancel/edit this unsent row during startup.
                        let me = self.clone();
                        self.track(tokio::spawn(async move {
                            let ok = me.0.endpoint.wake(&me.0.cooldown, || me.live()).await;
                            me.finish_wake(queued, ok).await;
                        }));
                    }
                    return Ok(false);
                }
                Err(Failure::Rejected) => {
                    self.transition(&row, Failed, "Codex 不支持或拒绝原生队列请求，请在电脑核对")
                        .await?;
                    return Ok(false);
                }
                Err(_) => {
                    // Disconnection after write: leave the durable latch and
                    // reconcile client identity via reads only.
                    self.transition(&row, NativeSubmitting, "提交结果待核对，不会重新发送")
                        .await?;
                    return Ok(false);
                }
            }
        }
    }
    fn pause_unsent(r: &mut Row) -> R<()> {
        r.transition(
            WaitingUser,
            "Codex 共享后台未连接，指令尚未提交，已暂停自动重试",
        )?;
        r.unsent = true;
        Ok(())
    }
    pub(super) async fn finish_wake(&self, queued: Row, ok: bool) {
        let lane = self.lane(&queued.thread_id);
        let guard = lane.lock().await;
        if !self.live() {
            return;
        }
        let _ = self
            .change(&queued.queue_id, "", move |r| {
                if !r.waking || r.state != Queued || r.started_at != 0 {
                    return Err(LATE);
                }
                r.waking = false;
                if ok {
                    r.error.clear();
                    Ok(())
                } else {
                    Self::pause_unsent(r)
                }
            })
            .await;
        drop(guard);
        self.0.trigger.notify_one();
    }
    async fn send_backend(&self, r: Row) -> R<()> {
        let _permit = self.0.fence.acquire().ok_or(LATE)?;
        if r.retry_after.is_some_and(|at| at > Instant::now()) {
            return Ok(());
        }
        if let Some(check) = self.0.ready.get() {
            let pending = match check(&r.thread_id, &r.body.delivery_mode) {
                DispatchCheck::Ready => None,
                DispatchCheck::Busy => Some((Queued, "等待当前轮结束，尚未提交")),
                DispatchCheck::Offline => Some((WaitingUser, "电脑端暂不可用，尚未提交")),
                DispatchCheck::Locked => Some((WaitingUnlock, "电脑已锁屏，等待解锁")),
            };
            if let Some((state, reason)) = pending {
                if r.state != state || r.error != reason {
                    self.transition(&r, state, reason).await?;
                }
                return Ok(());
            }
        }
        let permit = self.0.events.reserve().await.map_err(|_| LATE)?;
        let row = self
            .change(&r.queue_id, "", |row| {
                if row.native() || row.dispatching || !matches!(row.state, Queued | WaitingUnlock) {
                    return Err(LATE);
                }
                row.transition(Running, "")?;
                row.dispatching = true;
                Ok(())
            })
            .await?;
        if !self.live() {
            return Err(LATE);
        }
        let (answer, rx) = oneshot::channel();
        let mut item = row.backend();
        item["dispatchBefore"] = ms().saturating_add(8_000).into();
        permit.send(Event::Backend { item, answer });
        let reply = tokio::time::timeout(Duration::from_secs(90), rx)
            .await
            .ok()
            .and_then(Result::ok)
            .unwrap_or(V::Null);
        let mut turn = field(&reply, "turnId").to_owned();
        if !id(&turn) {
            turn.clear()
        }
        let state = match field(&reply, "state") {
            "completed" => Completed,
            "failed" => Failed,
            "canceled" => Canceled,
            "waiting_unlock" if turn.is_empty() => WaitingUnlock,
            "waiting_user" if turn.is_empty() => WaitingUser,
            "deferred" if turn.is_empty() => Queued,
            "running" if !turn.is_empty() => Running,
            _ => Unconfirmed,
        };
        let mut message = field(&reply, "error").chars().take(300).collect::<String>();
        if state == Unconfirmed && message.is_empty() {
            message = "发送结果待核对，不会重新发送".into()
        }
        let row = self
            .change(&r.queue_id, "", move |r| {
                r.dispatching = false;
                r.background_turn = turn;
                r.transition(state, &message)?;
                if matches!(state, WaitingUser | WaitingUnlock | Queued) {
                    r.started_at = 0;
                }
                if state == Queued {
                    r.retry_after = Some(Instant::now() + Duration::from_secs(8));
                }
                Ok(())
            })
            .await?;
        if row.state == Running {
            let early = self
                .0
                .terminal
                .lock()
                .unwrap()
                .remove(&(row.thread_id.clone(), row.background_turn.clone()));
            if let Some((_, end)) = early {
                self.transition(
                    &row,
                    end,
                    if end == Unconfirmed {
                        "执行通道中断，结果待核对，不会重发"
                    } else {
                        ""
                    },
                )
                .await?;
            }
        }
        if row.state.terminal() {
            self.0.trigger.notify_one()
        }
        Ok(())
    }
    pub async fn terminal(&self, thread: &str, turn: &str, status: &str) {
        if !self.live() || !thread_id(thread) || !id(turn) {
            return;
        }
        let end = match status {
            "completed" | "complete" => Completed,
            "failed" | "error" => Failed,
            "canceled" | "interrupted" | "aborted" => Canceled,
            "unconfirmed" => Unconfirmed,
            _ => return,
        };
        let t = thread.to_owned();
        let token = turn.to_owned();
        {
            let mut early = self.0.terminal.lock().unwrap();
            early.retain(|_, (i, _)| i.elapsed() < Duration::from_secs(120));
            if early.len() >= 128 {
                early.clear()
            }
            early.insert((t.clone(), token.clone()), (Instant::now(), end));
        }
        // May arrive on the same receiver that owns Event::Backend's reply.
        // Do not wait for its lane; the row lock + exact turn is sufficient.
        let active = self
            .store(move |db| {
                Ok(db
                    .rows()
                    .iter()
                    .find(|r| {
                        !r.native()
                            && r.state == Running
                            && r.thread_id == t
                            && r.background_turn == token
                    })
                    .cloned())
            })
            .await;
        if let Ok(Some(row)) = active {
            let _ = self
                .change(&row.queue_id, "", move |r| {
                    if r.native() || r.state != Running || r.background_turn != row.background_turn
                    {
                        return Err(LATE);
                    }
                    r.transition(
                        end,
                        if end == Unconfirmed {
                            "执行通道中断，结果待核对，不会重发"
                        } else {
                            ""
                        },
                    )
                })
                .await;
        }
        self.0.trigger.notify_one();
    }
}

impl Engine {
    async fn reconcile(&self, mut r: Row, entries: Option<&[V]>) -> R<()> {
        let key = r.queue_id.clone();
        let Some(list) = entries else {
            if r.phase == Phase::None
                && (matches!(r.state, NativeQueued | NativeSubmitting) || r.error == MISSING_NATIVE)
            {
                if let Some((state, turn)) = self.evidence(&r).await {
                    self.apply_receipt(&r, state, turn).await?;
                    return Ok(());
                }
            }
            self.change(&key, "", |row| {
                row.sample = None;
                row.steer_turn.clear();
                row.position = 0;
                row.probe_at = None;
                if !row.pending && matches!(row.state, NativeQueued | NativeSubmitting) {
                    row.error = DISCONNECTED.to_owned()
                }
                Ok(())
            })
            .await?;
            return Ok(());
        };
        if !r.body.pending_text.is_empty() {
            let mut same = list.iter().filter(|q| q["clientUserMessageId"] == key);
            if let Some(q) = same.next().filter(|_| same.next().is_none()) {
                for text in [r.body.pending_text.clone(), r.body.text.clone()] {
                    if r.body.matches(&q["input"], &text) {
                        r = self
                            .change(&key, "edit_checked", move |row| row.commit_text(&text))
                            .await?;
                        break;
                    }
                }
            }
        }
        let found = matching(list, &r);
        if r.phase != Phase::None {
            let Ok(match_info) = found else { return Ok(()) };
            if match_info.is_none() {
                if let Some((state, turn)) = self.evidence(&r).await {
                    self.apply_receipt(&r, state, turn).await?;
                    return Ok(());
                }
            }
            if r.phase == Phase::Taking {
                if let Some((pos, _)) = match_info {
                    if self.evidence(&r).await.is_none() {
                        self.change(&key, "", move |row| {
                            row.phase = Phase::None;
                            row.phase_turn.clear();
                            row.position = pos;
                            row.transition(NativeQueued, RESTORED)
                        })
                        .await?;
                    }
                }
            } else if r.phase == Phase::Accepted
                && r.steering_check
                    .is_none_or(|time| time.elapsed() >= Duration::from_secs(8))
            {
                let target = self.active_turn(&r.thread_id).await;
                self.change(&key, "", move |row| {
                    row.steering_check = Some(Instant::now());
                    if let Ok(t) = target {
                        if t != row.phase_turn {
                            row.phase = Phase::Sending;
                            row.transition(WaitingUser, STEER_SENDING)?
                        }
                    }
                    Ok(())
                })
                .await?;
            }
            return Ok(());
        }
        match found {
            Err(_) => {
                self.transition(&r, WaitingUser, CONFLICT).await?;
            }
            Ok(Some((position, native))) => {
                if r.state == WaitingUser && self.evidence(&r).await.is_some() {
                    self.transition(
                        &r,
                        WaitingUser,
                        "原生队列与执行记录不一致，请在电脑核对；不会重发",
                    )
                    .await?;
                    return Ok(());
                }
                let fast = r
                    .fast_until
                    .is_some_and(|deadline| deadline > Instant::now())
                    && position == 1;
                let probe = !r.pending
                    && (fast
                        || r.probe_at
                            .is_none_or(|time| time.elapsed() >= Duration::from_secs(10))
                        || r.position != position);
                let (notice, target) = if probe {
                    self.notice(&r, list.len())
                        .await
                        .unwrap_or((UNKNOWN.to_owned(), String::new()))
                } else if r.state == NativeQueued {
                    (r.error.clone(), r.steer_turn.clone())
                } else {
                    (RESTORED.to_owned(), String::new())
                };
                let start = fast && notice == IDLE && !r.pending && r.body.pending_text.is_empty();
                let latest = self
                    .change(&key, "native_queued", move |row| {
                        row.sample = None;
                        row.elapsed = Duration::ZERO;
                        row.position = position;
                        row.steer_turn = target;
                        if probe {
                            row.probe_at = Some(Instant::now())
                        }
                        row.transition(NativeQueued, &notice)
                    })
                    .await?;
                if start && self.live() {
                    let again = self.0.rpc.list(&latest.thread_id, false).await?;
                    if matching(&again, &latest)? == Some((1, native))
                        && latest
                            .fast_until
                            .is_some_and(|deadline| deadline > Instant::now())
                        && self.live()
                    {
                        self.latch(&key).await?;
                        let result = self.0.rpc.start(&latest.thread_id, native).await;
                        self.after_start(&key, result, IDLE, false).await?;
                    }
                }
            }
            Ok(None) => {
                if let Some((state, turn)) = self.evidence(&r).await {
                    self.apply_receipt(&r, state, turn).await?;
                } else if r.state != WaitingUser {
                    self.change(&key, "checking_receipt", |row| {
                        row.position = 0;
                        row.steer_turn.clear();
                        row.probe_at = None;
                        if row.missing(Instant::now()) {
                            row.transition(WaitingUser, MISSING_NATIVE)?;
                        }
                        Ok(())
                    })
                    .await?;
                }
            }
        }
        Ok(())
    }
    async fn notice(&self, row: &Row, count: usize) -> R<(String, String)> {
        let rpc = &self.0.rpc;
        let thread = &row.thread_id;
        let state = rpc.status(thread).await?;
        let mut target = String::new();
        let msg = match state.as_str() {
            "active" => {
                let (turn, status) = rpc.latest(thread).await?;
                if status == "inProgress" {
                    target = turn;
                    ACTIVE
                } else {
                    "已入队，等待当前任务结束；是否执行以 Codex 回执为准"
                }
            }
            "idle" | "notLoaded" => {
                if state == "notLoaded" {
                    match self.writer(thread).await {
                        Some(false) => (),
                        Some(true) => {
                            return Ok((
                                "已入队，电脑正在使用此任务；请等待或在电脑查看".into(),
                                target,
                            ))
                        }
                        None => return Ok((UNKNOWN.to_owned(), target)),
                    }
                }
                let (_, last) = rpc.latest(thread).await?;
                if last == "interrupted" {
                    "已入队，任务此前已中断；请在电脑确认后手动处理"
                } else if last != "completed" {
                    UNKNOWN
                } else if !rpc.no_goal(thread).await? {
                    "已入队，任务有未结束的目标；可等待或取消"
                } else if state == "idle" {
                    IDLE
                } else if count == 1 {
                    UNLOADED
                } else {
                    "已入队，后台未加载且还有其他排队指令；请在电脑核对或取消"
                }
            }
            _ => UNKNOWN,
        };
        Ok((msg.to_owned(), target))
    }
    pub(super) async fn active_turn(&self, t: &str) -> R<String> {
        if self.0.rpc.status(t).await? != "active" {
            return Ok(String::new());
        }
        let (turn, status) = self.0.rpc.latest(t).await?;
        Ok(if status == "inProgress" {
            turn
        } else {
            String::new()
        })
    }
    pub(super) async fn latch(&self, key: &str) -> R<Row> {
        self.change(key, "", |row| {
            if row.pending || !row.can_continue() {
                return Err(LATE);
            }
            row.fast_until = None;
            row.pending = true;
            row.transition(NativeQueued, UNCERTAIN)
        })
        .await
    }
    pub(super) async fn after_start(
        &self,
        key: &str,
        result: rpc::Result<()>,
        fallback: &str,
        resumed: bool,
    ) -> R<Row> {
        let prior = fallback.to_owned();
        self.change(key, "", move |row| match result {
            Ok(()) => row.transition(NativeQueued, ACCEPTED),
            Err(Failure::Offline) if !resumed => {
                row.pending = false;
                row.transition(NativeQueued, &prior)
            }
            _ => row.transition(NativeQueued, UNCERTAIN),
        })
        .await
    }
}
