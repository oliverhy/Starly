//! This proxy joins only a *loaded* turn explicitly waiting for ordinary input.
//! It is deliberately separate from the queue, history and settings clients.
use super::*;
use rpc::{Failure, Session};
use tokio::time::{sleep, timeout};
const IDLE: Duration = Duration::from_secs(4);

struct Live {
    request: V,
    form: Form,
    expires: Option<Instant>,
    answer: Option<Answer>,
}
struct Observer<'e> {
    me: &'e Engine,
    generation: u64,
    wire: Session,
    tx: mpsc::Sender<Answer>,
    rx: mpsc::Receiver<Answer>,
    attached: HashMap<String, Instant>,
    cooldown: HashMap<String, Instant>,
    pending: HashMap<String, Live>,
    cursor: String,
    seen: HashSet<String>,
}
fn waiting(status: &V) -> bool {
    status["type"] == "active"
        && status["activeFlags"]
            .as_array()
            .is_some_and(|flags| flags.iter().any(|f| f == "waitingOnUserInput"))
}
impl Engine {
    pub(super) async fn monitor_native(&self) {
        while self.live() {
            let g = self.question_generation();
            if self.listening(g) {
                let connected = tokio::select! {
                    r=self.0.endpoint.open(false,"starly_native_questions")=>r,
                    _=self.0.monitor.toggle.notified()=>continue
                };
                if let Ok(wire) = connected {
                    let (tx, rx) = mpsc::channel(32);
                    let mut observer = Observer {
                        me: self,
                        generation: g,
                        wire,
                        tx,
                        rx,
                        attached: Default::default(),
                        cooldown: Default::default(),
                        pending: Default::default(),
                        cursor: String::new(),
                        seen: Default::default(),
                    };
                    let _ = observer.run().await;
                }
                self.book(|b| {
                    b.shared = false;
                    b.forms.retain(|_, entry| match &mut entry.to {
                        Destination::Native { .. } => false,
                        Destination::Desktop { route, .. } if *route == Route::Shared => {
                            *route = Route::ReadOnly;
                            true
                        }
                        _ => true,
                    });
                });
            }
            tokio::select! {
                _=self.0.monitor.toggle.notified()=>(),
                _=sleep(Duration::from_secs(3))=>()
            }
        }
    }
    async fn verify_answer(&self, answer: Answer) {
        let Some(path) = self.resolve(&answer.form.thread).await else {
            return;
        };
        let mut stamp = None;
        let mut matched = false;
        for _ in 0..14 {
            let path = path.clone();
            let call = answer.form.call.clone();
            let payload = answer.payload.clone();
            let Ok((result, new)) = tokio::task::spawn_blocking(move || {
                let ok = tail::verified(&path, &call, &payload, &mut stamp);
                (ok, stamp)
            })
            .await
            else {
                break;
            };
            stamp = new;
            if result {
                matched = true;
                break;
            }
            sleep(Duration::from_millis(230)).await;
        }
        let _ = answer.verified.send(matched);
    }
}
impl Observer<'_> {
    fn online(&self) -> bool {
        self.me.listening(self.generation)
    }
    fn close(&mut self, t: &str, turn: &str, retire: bool) {
        let keys = self
            .pending
            .iter()
            .filter(|(_, x)| {
                x.form.thread == t && (turn.is_empty() || turn == x.form.turn) && x.answer.is_none()
            })
            .map(|(k, _)| k.clone())
            .collect::<Vec<_>>();
        if keys.is_empty() {
            return;
        }
        self.me.book(|b| {
            for k in keys {
                self.pending.remove(&k);
                if retire {
                    b.retire(&k)
                } else {
                    b.forms.remove(&k);
                }
            }
        });
    }
    fn consume(&mut self, p: V) {
        let params = &p["params"];
        let t = field(params, "threadId");
        if !self.attached.contains_key(t) || !self.online() {
            return;
        }
        match field(&p, "method") {
            "serverRequest/resolved" => {
                let key = self
                    .pending
                    .iter()
                    .find(|(_, x)| x.form.thread == t && x.request == params["requestId"])
                    .map(|(k, _)| k.clone());
                if let Some(key) = key {
                    self.me.book(|b| b.retire(&key));
                    if let Some(answer) = self.pending.remove(&key).and_then(|x| x.answer) {
                        let me = self.me.clone();
                        self.me.track(tokio::spawn(async move {
                            me.verify_answer(answer).await;
                        }));
                    }
                }
            }
            "turn/completed" => {
                let turn = field(&params["turn"], "id");
                if !turn.is_empty() {
                    self.close(t, turn, true)
                }
            }
            "thread/closed" => self.close(t, "", true),
            "thread/status/changed" if !waiting(&params["status"]) => self.close(t, "", true),
            METHOD if params["isBlocking"] == true => {
                let original = &p["id"];
                let turn = field(params, "turnId");
                let call = field(params, "itemId");
                if self.pending.len() >= 32
                    || !id(turn)
                    || turn.chars().count() > 128
                    || !id(call)
                    || !(original.as_i64().is_some() || original.as_str().is_some_and(id))
                    || self.pending.values().any(|x| x.request == *original)
                {
                    return;
                }
                let Some(rows) = ordinary_questions(&params["questions"]) else {
                    return;
                };
                let epoch = self.me.0.monitor.state.lock().unwrap().epoch.clone();
                let key = format!(
                    "native-question-{}",
                    key_for(&json!([epoch, t, turn, call, original]).to_string())
                );
                let expires = params["autoResolutionMs"]
                    .as_u64()
                    .filter(|ms| *ms > 0)
                    .and_then(|ms| Instant::now().checked_add(Duration::from_millis(ms)));
                let form = Form {
                    key: key.clone(),
                    thread: t.into(),
                    turn: turn.into(),
                    call: call.into(),
                    rows,
                    stamp: now() as i64,
                };
                let tx = self.tx.clone();
                let accepted = self.me.book(|b| {
                    if !self.online()
                        || b.retired.contains(&key)
                        || b.retired.contains(&form.call_identity())
                        || b.forms.contains_key(&key)
                        || b.forms.len() >= 32
                    {
                        return false;
                    }
                    let to = Destination::Native { tx, expires };
                    b.forms.insert(
                        key.clone(),
                        Entry {
                            form: form.clone(),
                            to,
                        },
                    );
                    true
                });
                if accepted {
                    self.pending.insert(
                        key,
                        Live {
                            form,
                            request: original.clone(),
                            expires,
                            answer: None,
                        },
                    );
                }
            }
            _ => (),
        }
    }
    async fn submit(&mut self, a: Answer) -> rpc::Result<()> {
        if !self.online() || !a.valid(self.me) {
            return Ok(());
        }
        let Some(live) = self.pending.get_mut(&a.key) else {
            return Ok(());
        };
        if live.answer.is_some()
            || live.form != a.form
            || live.expires.is_some_and(|d| d <= Instant::now())
        {
            return Ok(());
        }
        let response = json!({"id":live.request,"result":a.payload});
        live.answer = Some(a);
        timeout(Duration::from_secs(2), self.wire.send(&response))
            .await
            .map_err(|_| Failure::Uncertain)?
    }
    async fn request(&mut self, method: &str, params: V) -> rpc::Result<V> {
        if !self.online() {
            return Err(Failure::Offline);
        }
        let key = nonce();
        timeout(Duration::from_secs(4),async{
            self.wire.send(&json!({"id":key,"method":method,"params":params})).await?;
            loop{
                tokio::select!{
                    msg=self.wire.recv()=>{
                        let mut msg=msg?;
                        if msg.get("method").is_none()&&msg["id"]==key{
                            if msg.get("error").is_some(){return Err(Failure::Rejected)}
                            return if msg["result"].is_object(){Ok(msg["result"].take())}else{Err(Failure::Uncertain)}
                        }
                        self.consume(msg);
                    }
                    Some(a)=self.rx.recv()=>self.submit(a).await?,
                    _=self.me.0.monitor.toggle.notified()=>if !self.online(){return Err(Failure::Offline)}
                }
            }
        }).await.map_err(|_|Failure::Uncertain)?
    }
    async fn waiting(&mut self, t: &str) -> rpc::Result<bool> {
        match self
            .request("thread/read", json!({"threadId":t,"includeTurns":false}))
            .await
        {
            Ok(r) => Ok(r["thread"]["id"] == t && waiting(&r["thread"]["status"])),
            Err(Failure::Rejected) => Ok(false),
            Err(e) => Err(e),
        }
    }
    async fn scan(&mut self) -> rpc::Result<()> {
        let mut params = json!({"limit":32});
        if !self.cursor.is_empty() {
            params["cursor"] = self.cursor.clone().into()
        }
        let page = match self.request("thread/loaded/list", params).await {
            Err(Failure::Rejected) if !self.cursor.is_empty() => {
                self.cursor.clear();
                self.seen.clear();
                self.request("thread/loaded/list", json!({"limit":32}))
                    .await?
            }
            value => value?,
        };
        let next = field(&page, "nextCursor");
        if !next.is_empty()
            && next.len() <= 2048
            && self.seen.len() < 256
            && self.seen.insert(next.into())
        {
            self.cursor = next.into()
        } else {
            self.cursor.clear();
            self.seen.clear()
        }
        let loaded = page["data"]
            .as_array()
            .ok_or(Failure::Uncertain)?
            .iter()
            .take(32)
            .filter_map(V::as_str)
            .filter(|t| thread_id(t))
            .map(str::to_owned)
            .collect::<HashSet<_>>();
        let instant = Instant::now();
        self.cooldown.retain(|_, d| *d > instant);
        let expired = self
            .pending
            .iter()
            .filter(|(_, x)| {
                x.expires.is_some_and(|d| d <= instant) && x.answer.is_none()
                    || x.answer.as_ref().is_some_and(|a| a.verified.is_closed())
            })
            .map(|(k, _)| k.clone())
            .collect::<Vec<_>>();
        if !expired.is_empty() {
            self.me.book(|b| {
                for key in expired {
                    self.pending.remove(&key);
                    b.retire(&key);
                }
            });
        }
        for (thread, since) in self.attached.clone() {
            if self
                .pending
                .values()
                .any(|entry| entry.form.thread == thread && entry.answer.is_some())
            {
                continue;
            }
            if !self.waiting(&thread).await?
                || since.elapsed() >= IDLE
                    && !self
                        .pending
                        .values()
                        .any(|entry| entry.form.thread == thread)
            {
                self.request("thread/unsubscribe", json!({"threadId":thread}))
                    .await?;
                self.close(&thread, "", false);
                self.attached.remove(&thread);
                self.cooldown.insert(thread, Instant::now() + IDLE);
            }
        }
        for t in loaded {
            if self.attached.len() >= 8 {
                break;
            }
            if self.attached.contains_key(&t)
                || self.cooldown.contains_key(&t)
                || !self.waiting(&t).await?
                || !self.waiting(&t).await?
            {
                continue;
            }
            if !self.online() {
                return Err(Failure::Offline);
            }
            self.attached.insert(t.clone(), Instant::now());
            match self
                .request("thread/resume", json!({"threadId":t,"excludeTurns":true}))
                .await
            {
                Ok(v) if v["thread"]["id"] == t => (),
                Err(Failure::Rejected) => {
                    self.attached.remove(&t);
                    self.close(&t, "", false);
                    self.cooldown.insert(t, Instant::now() + IDLE);
                }
                _ => return Err(Failure::Uncertain),
            }
        }
        if self.online() {
            self.me.book(|s| s.shared = true);
        }
        Ok(())
    }
    async fn run(&mut self) -> rpc::Result<()> {
        let mut poll = tokio::time::interval(Duration::from_millis(1500));
        poll.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        while self.online() {
            tokio::select! {
                msg=self.wire.recv()=>self.consume(msg?),
                Some(a)=self.rx.recv()=>self.submit(a).await?,
                _=poll.tick()=>self.scan().await?,
                _=self.me.0.monitor.toggle.notified()=>()
            }
        }
        Ok(())
    }
}
