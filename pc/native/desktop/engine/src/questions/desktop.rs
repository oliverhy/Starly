use super::*;
use broker::refresh;
use tokio::time::{sleep, timeout};
type Index = HashMap<String, Tail>;

fn scan(mut tails: Index, files: BTreeMap<String, PathBuf>) -> (Index, Vec<(Form, PathBuf)>) {
    tails.retain(|t, tail| files.contains_key(t) || !tail.pending.is_empty());
    for (t, path) in files {
        if tails.len() >= 64 && !tails.contains_key(&t) {
            continue;
        }
        if tails.get(&t).is_none_or(|tail| tail.path != path) {
            tails.insert(t.clone(), Tail::new(&t, path));
        }
    }
    let mut out = Vec::new();
    tails.retain(|_, tail| {
        if tail.refresh().is_err() {
            return false;
        }
        for form in tail.pending.values() {
            if out.len() < 32 {
                out.push((form.clone(), tail.path.clone()))
            }
        }
        true
    });
    (tails, out)
}

impl Engine {
    async fn desktop_route(&self, rpc: &Rpc, f: &Form) -> Route {
        if let Some(owner) = self.0.monitor.owner.get() {
            match owner(f.thread.clone(), f.turn.clone(), None).await {
                Ok(true) => return Route::Owner,
                Err(_) => return Route::ReadOnly,
                Ok(false) => (),
            }
        }
        if !self.0.monitor.state.lock().unwrap().shared {
            return Route::ReadOnly;
        }
        let Ok(v) = rpc
            .call(
                "thread/read",
                json!({"threadId":f.thread,"includeTurns":false}),
            )
            .await
        else {
            return Route::ReadOnly;
        };
        let thread = &v["thread"];
        if thread["id"] == f.thread
            && thread
                .get("canAcceptDirectInput")
                .is_none_or(|x| *x == true)
            && thread["status"]["type"] == "active"
            && field(thread, "attachedToThreadId").is_empty()
        {
            return Route::Shared;
        }
        Route::ReadOnly
    }

    pub(super) async fn monitor_desktop(&self) {
        let mut tails = Index::new();
        let rpc = Rpc::new(self.0.endpoint.clone());
        while self.live() {
            let generation = self.question_generation();
            if self.listening(generation) {
                let mut files = BTreeMap::new();
                if let Some(recent) = self.0.monitor.recent.get() {
                    for (thread, path) in recent()
                        .await
                        .into_iter()
                        .filter(|(t, _)| thread_id(t))
                        .take(32)
                    {
                        files.insert(thread, path);
                    }
                }
                let watched = self
                    .0
                    .online
                    .read()
                    .unwrap()
                    .values()
                    .filter(|t| thread_id(t))
                    .take(32)
                    .cloned()
                    .collect::<HashSet<_>>();
                for t in watched {
                    if !files.contains_key(&t) {
                        if let Some(path) = self.resolve(&t).await {
                            files.insert(t, path);
                        }
                    }
                }
                let result = tokio::task::spawn_blocking(move || scan(tails, files)).await;
                let ok = result.is_ok()
                    && (self.0.monitor.recent.get().is_some() || self.0.rollout.get().is_some());
                let (new, forms) = result.unwrap_or_default();
                tails = new;
                if !self.listening(generation) {
                    continue;
                }
                // Publish each new form immediately as read-only. Only upgrade
                // once a specific, currently available answer route is proven.
                self.book(|b| {
                    if !self.listening(generation) {
                        return;
                    }
                    b.desktop = ok;
                    b.forms.retain(|_, entry| {
                        !matches!(entry.to, Destination::Desktop { .. })
                            || forms.iter().any(|(f, _)| f == &entry.form)
                    });
                    for (f, path) in &forms {
                        if !b.retired.contains(&f.key) && b.forms.len() < 32 {
                            b.forms.entry(f.key.clone()).or_insert_with(|| Entry {
                                form: f.clone(),
                                to: Destination::Desktop {
                                    path: path.clone(),
                                    route: Route::ReadOnly,
                                },
                            });
                        }
                    }
                });
                if !forms.is_empty() {
                    let routes = async {
                        let mut choices = HashMap::new();
                        for (form, _) in &forms {
                            if !self.listening(generation) {
                                break;
                            }
                            choices.insert(form.key.clone(), self.desktop_route(&rpc, form).await);
                        }
                        choices
                    };
                    let found = timeout(Duration::from_secs(3), routes)
                        .await
                        .unwrap_or_default();
                    self.book(|b| {
                        if !self.listening(generation) {
                            return;
                        }
                        for (form, path) in forms {
                            if let Some(entry) =
                                b.forms.get_mut(&form.key).filter(|e| e.form == form)
                            {
                                entry.to = Destination::Desktop {
                                    path,
                                    route: found.get(&form.key).copied().unwrap_or(Route::ReadOnly),
                                };
                            }
                        }
                    });
                }
            } else {
                tails.clear();
                rpc.close().await;
            }
            tokio::select! {
                _=self.0.monitor.toggle.notified()=>(),
                _=sleep(Duration::from_millis(900))=>()
            }
        }
    }
    pub(super) async fn deliver_desktop(
        &self,
        path: PathBuf,
        route: Route,
        answer: &Answer,
    ) -> bool {
        let f = &answer.form;
        let rpc = Rpc::new(self.0.endpoint.clone());
        if !answer.valid(self) || self.desktop_route(&rpc, f).await != route {
            return false;
        }
        let Ok(mut tail) = refresh(Tail::new(&f.thread, path)).await else {
            return false;
        };
        if !answer.valid(self) || tail.pending.get(&f.call) != Some(f) {
            return false;
        }
        let reply = f.reply(&answer.payload["answers"]);
        match route {
            Route::ReadOnly => return false,
            Route::Owner => {
                let Some(owner) = self.0.monitor.owner.get() else {
                    return false;
                };
                if owner(
                    f.thread.clone(),
                    f.turn.clone(),
                    Some((answer.key.clone(), reply.clone())),
                )
                .await
                    != Ok(true)
                {
                    return false;
                }
            }
            Route::Shared => {
                let Ok(v) = rpc
                    .call(
                        "turn/steer",
                        json!({"threadId":f.thread,"expectedTurnId":f.turn,
                    "clientUserMessageId":answer.key,"input":[{"type":"text","text":reply}]}),
                    )
                    .await
                else {
                    return false;
                };
                if v["turnId"] != f.turn {
                    return false;
                }
            }
        }
        for _ in 0..24 {
            let Ok(new) = refresh(tail).await else {
                return false;
            };
            tail = new;
            if tail.confirmed(f, &reply) {
                return true;
            }
            if !tail.pending.contains_key(&f.call) {
                return false;
            }
            sleep(Duration::from_millis(220)).await;
        }
        false
    }
}
