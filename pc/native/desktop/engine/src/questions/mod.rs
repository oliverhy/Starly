//! Three independent, non-interchangeable paths for ordinary questions.
//! 1. Shared Codex server request, tied to its observer connection.
//! 2. Desktop async tool call already accepted, using an exact turn.
//! 3. User-installed, explicitly trusted local hook before desktop accepts it.
//! No failover or replay after an ambiguous answer.
use super::*;
mod broker;
mod desktop;
mod form;
mod native;
mod tail;
use form::*;
pub use form::{ordinary_questions, question_answer_payload};
use std::collections::{BTreeMap, VecDeque};
use tail::Tail;

pub type Recent =
    Arc<dyn Fn() -> Pin<Box<dyn Future<Output = Vec<(String, PathBuf)>> + Send>> + Send + Sync>;
pub type QuestionOwner = Arc<
    dyn Fn(
            String,
            String,
            Option<(String, String)>,
        ) -> Pin<Box<dyn Future<Output = Result<bool, String>> + Send>>
        + Send
        + Sync,
>;

const EXPIRED: &str = "问题已失效、已处理或不能重复提交";
const UNCERTAIN: &str = "已发送，无法核对原任务的回答结果；请查看电脑，不会重发";
#[derive(Clone, Copy, PartialEq, Eq)]
enum Route {
    ReadOnly,
    Owner,
    Shared,
}
impl Route {
    fn as_str(self) -> &'static str {
        match self {
            Self::ReadOnly => "",
            Self::Owner => "bridge",
            Self::Shared => "shared",
        }
    }
}
struct Answer {
    key: String,
    form: Form,
    peer: String,
    expiry: u64,
    deadline: Option<Instant>,
    payload: V,
    verified: oneshot::Sender<bool>,
}
impl Answer {
    fn valid(&self, me: &Engine) -> bool {
        me.question_peer()
            && me.online(&self.peer)
            && self.expiry > ms()
            && self.deadline.is_none_or(|d| Instant::now() < d)
            && !self.verified.is_closed()
    }
}
enum Destination {
    Desktop {
        path: PathBuf,
        route: Route,
    },
    Native {
        tx: mpsc::Sender<Answer>,
        expires: Option<Instant>,
    },
    First {
        ack: bool,
        deadline: Instant,
        tx: oneshot::Sender<Answer>,
    },
}
struct Entry {
    form: Form,
    to: Destination,
}
impl Entry {
    fn payload(&self) -> V {
        let mut r = self
            .form
            .wire(matches!(self.to, Destination::Native { .. }));
        match &self.to {
            Destination::Desktop { route, .. } => {
                r["replyRoute"] = route.as_str().into();
                r["canReply"] = (*route != Route::ReadOnly).into()
            }
            Destination::First { .. } => {
                r["approvalId"] = self.form.first_key().into();
                r["phoneFirst"] = true.into();
                r["canReply"] = true.into();
                r["replyRoute"] = "bridge".into()
            }
            Destination::Native { .. } => (),
        }
        r
    }
}
struct State {
    epoch: String,
    revision: u64,
    shared: bool,
    desktop: bool,
    hook: bool,
    forms: BTreeMap<String, Entry>,
    retired: VecDeque<String>,
    last: V,
}
impl Default for State {
    fn default() -> Self {
        Self {
            epoch: nonce(),
            revision: 0,
            shared: false,
            desktop: false,
            hook: false,
            forms: Default::default(),
            retired: Default::default(),
            last: V::Null,
        }
    }
}
impl State {
    fn retire(&mut self, key: &str) {
        self.forms.remove(key);
        if !self.retired.iter().any(|x| x == key) {
            if self.retired.len() >= 512 {
                self.retired.pop_front();
            }
            self.retired.push_back(key.to_owned());
        }
    }
    fn snapshot(&self, enabled: bool) -> V {
        let first = self
            .forms
            .values()
            .any(|e| matches!(e.to, Destination::First { .. }));
        let list = if enabled {
            self.forms
                .values()
                .filter(|e| self.shared || !matches!(e.to, Destination::Native { .. }))
                .map(Entry::payload)
                .collect::<Vec<_>>()
        } else {
            Vec::new()
        };
        json!({"enabled":enabled,"available":enabled&&(self.shared||self.desktop||first),"sharedAvailable":enabled&&self.shared,
            "desktopAvailable":enabled&&(self.desktop||first),"epoch":self.epoch,"revision":self.revision,"questions":list})
    }
}
#[derive(Default)]
pub(super) struct Monitor {
    state: SyncMutex<State>,
    recent: OnceLock<Recent>,
    owner: OnceLock<QuestionOwner>,
    changed: Notify,
    toggle: Notify,
    generation: std::sync::atomic::AtomicU64,
}
impl Engine {
    pub fn set_recent(&self, f: Recent) {
        let _ = self.0.monitor.recent.set(f);
    }
    pub fn set_question_owner(&self, f: QuestionOwner) {
        let _ = self.0.monitor.owner.set(f);
    }
    fn question_peer(&self) -> bool {
        self.live()
            && self.0.questions.load(Ordering::Acquire)
            && !self.0.online.read().unwrap().is_empty()
    }
    fn question_generation(&self) -> u64 {
        self.0.monitor.generation.load(Ordering::Acquire)
    }
    fn listening(&self, generation: u64) -> bool {
        self.question_peer() && generation == self.question_generation()
    }
    fn book<T>(&self, change: impl FnOnce(&mut State) -> T) -> T {
        let mon = &self.0.monitor;
        let mut state = mon.state.lock().unwrap();
        let v = change(&mut state);
        let mut snap = state.snapshot(self.0.questions.load(Ordering::Acquire));
        if snap != state.last {
            state.revision += 1;
            snap["revision"] = state.revision.into();
            state.last = snap;
            mon.changed.notify_one();
        }
        v
    }
    pub(super) fn questions_snapshot(&self) -> V {
        self.0
            .monitor
            .state
            .lock()
            .unwrap()
            .snapshot(self.0.questions.load(Ordering::Acquire))
    }
    pub fn question_status(&self) -> String {
        let status = if !self.0.questions.load(Ordering::Acquire) {
            "已关闭"
        } else if !self.live() {
            "监听未启动"
        } else if !self.question_peer() {
            "等待手机连接"
        } else {
            let s = self.0.monitor.state.lock().unwrap();
            if !s.forms.is_empty() {
                "等待回答"
            } else if s.shared && s.desktop {
                "监听就绪"
            } else if s.desktop {
                "桌面监听就绪，共享服务未连接"
            } else if s.shared {
                "共享服务就绪，桌面监听同步中"
            } else {
                "监听同步中"
            }
        };
        status.into()
    }
    pub(super) fn toggle_questions(&self) {
        if !self.question_peer() {
            self.0.monitor.generation.fetch_add(1, Ordering::AcqRel);
            self.book(|s| {
                s.forms.clear();
                s.shared = false;
                s.desktop = false;
            });
        }
        self.0.monitor.toggle.notify_waiters();
    }
    pub(super) fn refresh_question_state(&self) {
        self.book(|_| ())
    }
    pub(super) fn start_questions(&self) {
        let me = self.clone();
        self.track(tokio::spawn(async move {
            me.publish_questions().await;
        }));
        let me = self.clone();
        self.track(tokio::spawn(async move {
            me.monitor_desktop().await;
        }));
        let me = self.clone();
        self.track(tokio::spawn(async move {
            me.monitor_native().await;
        }));
        let me = self.clone();
        self.track(tokio::spawn(async move {
            me.hook_server().await;
        }));
    }
    async fn publish_questions(&self) {
        while self.live() {
            self.0.monitor.changed.notified().await;
            if self.0.online.read().unwrap().is_empty() {
                continue;
            }
            let Ok(slot) = self.0.events.reserve().await else {
                break;
            };
            let mut snapshot = self.questions_snapshot();
            snapshot["type"] = "codex_native_questions".into();
            slot.send(Event::Broadcast(snapshot));
        }
    }
    pub(super) fn seen(&self, key: &str) {
        self.book(|b| {
            if let Some(Entry {
                to: Destination::First { deadline, ack, .. },
                ..
            }) = b.forms.get_mut(key)
            {
                if !*ack && Instant::now() < *deadline {
                    *ack = true;
                    *deadline = Instant::now() + Duration::from_secs(120)
                }
            }
        });
    }
    pub(super) async fn answer_question(&self, peer: &str, p: &V) -> R<V> {
        if !id(field(p, "id")) || !fresh(p, 20_000, false) || !self.question_peer() {
            return Err(EXPIRED);
        }
        let key = field(p, "approvalId");
        let (tx, rx) = oneshot::channel();
        let (destination, answer) = self.book(|b| -> R<_> {
            let entry = b.forms.get(key).ok_or(EXPIRED)?;
            if !self.online(peer)
                || !self.question_peer()
                || !fresh(p, 20_000, false)
                || b.retired.iter().any(|k| k == key)
                || p.get("threadId")
                    .is_some_and(|t| *t != "" && *t != entry.form.thread)
                || p.get("turnId")
                    .is_some_and(|t| *t != "" && *t != entry.form.turn)
                || p.get("approvalEpoch")
                    .is_some_and(|v| *v != "" && *v != b.epoch)
            {
                return Err(EXPIRED);
            }
            match &entry.to {
                Destination::Desktop {
                    route: Route::ReadOnly,
                    ..
                } => return Err("桌面独立会话不支持回传，请在电脑上回答，未发送"),
                Destination::Native { expires, .. }
                    if !b.shared || expires.is_some_and(|d| Instant::now() >= d) =>
                {
                    return Err(EXPIRED)
                }
                Destination::First { deadline, .. } if Instant::now() >= *deadline => {
                    return Err(EXPIRED)
                }
                _ => (),
            }
            let payload = question_answer_payload(&entry.form.rows, &p["answers"])?;
            if matches!(entry.to, Destination::First { .. })
                && payload["answers"].to_string().len() > 12000
            {
                return Err("回答过长，未提交");
            }
            let Entry { form, to } = b.forms.remove(key).unwrap();
            b.retire(key);
            if matches!(to, Destination::Native { .. }) {
                b.retire(&form.call_identity())
            }
            let deadline = match &to {
                Destination::First { deadline, .. } => Some(*deadline),
                Destination::Native { expires, .. } => *expires,
                _ => None,
            };
            let answer = Answer {
                key: key.to_owned(),
                form,
                peer: peer.to_owned(),
                expiry: p["expiresAt"].as_u64().unwrap_or(0),
                deadline,
                payload,
                verified: tx,
            };
            Ok((to, answer))
        })?;
        match destination {
            Destination::First { tx, .. } => tx.send(answer).map_err(|_| EXPIRED)?,
            Destination::Native { tx, .. } => tx.try_send(answer).map_err(|_| EXPIRED)?,
            Destination::Desktop { path, route } => {
                let me = self.clone();
                self.track(tokio::spawn(async move {
                    let ok = tokio::time::timeout(
                        Duration::from_secs(8),
                        me.deliver_desktop(path, route, &answer),
                    )
                    .await
                    .unwrap_or(false);
                    let _ = answer.verified.send(ok);
                }));
            }
        }
        if !matches!(
            tokio::time::timeout(Duration::from_secs(9), rx).await,
            Ok(Ok(true))
        ) {
            return Err(UNCERTAIN);
        }
        Ok(
            json!({"type":"ack","id":field(p,"id"),"operation":"codex_user_input","message":"原任务已收到回答"}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const T: &str = "77777777-1111-4444-3333-aaaaaaaaaaaa";
    #[tokio::test]
    async fn handoff_never_auto_answers_or_extends_twice() {
        let path = std::env::temp_dir().join(format!("starly-phone-timeout-{}", nonce()));
        std::fs::create_dir(&path).unwrap();
        let (me, _rx) = Engine::open(&path, &path, None, true).unwrap();
        me.0.launched.store(true, Ordering::Release);
        me.set_peer("a", true).await;
        let f = Form::desktop(
            T,
            "turn",
            "call",
            desktop_questions(&json!([{"title":"颜色"}])).unwrap(),
            1,
        );
        let key = f.first_key();
        let insert = |deadline: Instant| {
            let (tx, rx) = oneshot::channel();
            me.book(|s| {
                s.forms.insert(
                    key.clone(),
                    Entry {
                        form: f.clone(),
                        to: Destination::First {
                            deadline,
                            ack: false,
                            tx,
                        },
                    },
                );
            });
            rx
        };
        let deadline = || {
            let s = me.0.monitor.state.lock().unwrap();
            let Destination::First { deadline, .. } = s.forms[&key].to else {
                panic!()
            };
            deadline
        };
        let old = Instant::now() - Duration::from_secs(1);
        let expired = insert(old);
        me.seen(&key);
        assert_eq!(deadline(), old);
        let p = json!({"id":"answer","type":"codex_user_input","expiresAt":ms()+19_000,"approvalId":key,"answers":[{"questionId":"q0","value":"蓝"}]});
        assert_eq!(me.handle("a", p).await.unwrap()["type"], "error");
        let now = Instant::now();
        let waiting = insert(now + Duration::from_secs(5));
        assert!(expired.await.is_err());
        me.seen(&key);
        let time = deadline();
        assert!(
            time >= now + Duration::from_secs(120)
                && time <= Instant::now() + Duration::from_secs(120)
        );
        me.seen(&key);
        assert_eq!(time, deadline());
        me.set_peer("a", false).await;
        assert!(waiting.await.is_err());
        assert!(me.questions_snapshot()["questions"] == json!([]));
        me.set_peer("b", true).await;
        let pending = insert(now + Duration::from_secs(5));
        me.set_questions(false).await;
        assert!(pending.await.is_err());
        me.shutdown().await;
        std::fs::remove_dir(path).unwrap();
    }
}
