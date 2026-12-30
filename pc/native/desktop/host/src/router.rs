//! Per-connection bounded lanes. A slow media/history response never occupies
//! the input/approval lane or the application-level dispatch loop.
use super::*;
use futures_util::{future::BoxFuture, stream::FuturesUnordered, StreamExt};

type Input = (Peer, V);
struct Client {
    peer: Peer,
    inbox: mpsc::Sender<Input>,
    frames: mpsc::Sender<V>,
    urgent: mpsc::Sender<V>,
    closed: watch::Sender<bool>,
}
impl Client {
    fn stop(&self) {
        self.closed.send_replace(true);
    }
    fn respond(&self, v: V, priority: bool) {
        // A sustained overload invalidates this connection instead of
        // producing a silent permanent gap in its accepted event sequence.
        let target = if priority { &self.urgent } else { &self.frames };
        if target.try_send(v).is_err() {
            self.stop();
        }
    }
}
type Clients = HashMap<String, Client>;
fn private(p: &Peer) -> bool {
    p.verified && p.route != Route::Rtc
}
/// Sync can fan out the same terminal event to every watcher. Consume it
/// exactly once and only when the local reader supplies an unambiguous outcome.
fn terminal<'a>(p: &'a V, session: &str) -> Option<(&'a str, &'a str, &'static str)> {
    let params = &p["params"];
    if p["type"] != "codex_event"
        || params["liveTurn"] != true
        || field(params, "syncSession") != session
    {
        return None;
    }
    let status = match (field(p, "event"), field(params, "status")) {
        ("turn/completed", "completed") => "completed",
        ("turn/interrupted", "interrupted") => "interrupted",
        ("turn/failed", "failed") => "failed",
        _ => return None,
    };
    let thread = field(params, "threadId");
    let turn = field(params, "turnId");
    if thread.is_empty() || turn.is_empty() || thread.len() > 128 || turn.len() > 256 {
        return None;
    }
    Some((thread, turn, status))
}
pub(super) async fn run(
    app: Arc<App>,
    mut network: mpsc::Receiver<NetEvent>,
    mut engine: mpsc::Receiver<EngineEvent>,
    mut frames: mpsc::Receiver<Addressed>,
    mut stop: watch::Receiver<bool>,
) {
    let mut clients = Clients::new();
    let mut tasks = JoinSet::<String>::new();
    let mut deliveries = JoinSet::<()>::new();
    let mut observed = std::collections::VecDeque::<(String, String)>::new();
    let session = app.reader.session_id();
    loop {
        tokio::select! {
            _=stop.changed()=>break,
            _=deliveries.join_next(),if !deliveries.is_empty()=>(),
            Some(outcome)=tasks.join_next(),if !tasks.is_empty()=>{
                if let Ok(id)=outcome{
                    if let Some(client)=clients.get(&id){
                        app.network.retire(&client.peer);
                    }
                    disconnect(&app,&mut clients,&id).await;
                }
            }
            event=network.recv()=>match event{
                Some(NetEvent::Connected(peer))=>{
                    if app.network.is_current(&peer){
                        attach(&app,&mut clients,&mut tasks,peer).await;
                    }
                }
                Some(NetEvent::Disconnected(peer))=>disconnect(&app,&mut clients,&peer.id.to_string()).await,
                Some(NetEvent::Message(peer,packet))=>{
                    if let Some(client)=clients.get(&peer.id.to_string()).filter(|_|app.network.is_current(&peer)){
                        if let Err(full)=client.inbox.try_send((peer,packet)){
                            let (peer,packet)=full.into_inner();
                            peer.finish(false);
                            client.respond(error(&packet,"请求过多，请稍后重试"),true);
                        }
                    }else{peer.finish(false);}
                }
                Some(NetEvent::Status(_status))=>{
                    #[cfg(feature="desktop")]
                    if let Some(side)=app.live.as_ref(){side.feed.event(_status);}
                },
                None=>break,
            },
            event=engine.recv()=>match event{
                Some(EngineEvent::Broadcast(v))=>{
                    for client in clients.values().filter(|c|private(&c.peer)){client.respond(v.clone(),true);}
                }
                Some(EngineEvent::Reply(id,v))=>{
                    if let Some(client)=clients.get(&id).filter(|c|private(&c.peer)){client.respond(v,true);}
                }
                Some(EngineEvent::Backend{item:_item,answer})=>{
                    #[cfg(feature="desktop")]
                    if let Some(side)=app.live.as_ref(){
                        let backend=side.backend.clone();
                        deliveries.spawn(async move{let _=answer.send(backend.deliver(_item).await);});
                        continue;
                    }
                    let _=answer.send(json!({"state":"waiting_user","error":"未启动执行端，指令尚未提交"}));
                }
                None=>break,
            },
            item=frames.recv()=>match item{
                Some((id,v))=> {
                  if app.mode.live(){
                    if let Some((thread,turn,status))=terminal(&v,&session){
                        if !observed.iter().any(|(t,r)|t==thread&&r==turn){
                            if observed.len()>=256{observed.pop_front();}
                            observed.push_back((thread.to_owned(),turn.to_owned()));
                            let (thread,turn,engine)=(thread.to_owned(),turn.to_owned(),app.engine.clone());
                            deliveries.spawn(async move{engine.terminal(&thread,&turn,status).await;});
                        }
                    }
                  }
                  if id.is_empty()&&app.mode.live(){
                    // Only locally emitted backend events can target all
                    // private peers. Wire peer keys are always nonempty.
                    for client in clients.values().filter(|c|private(&c.peer)){client.respond(v.clone(),true);}
                  }else if let Some(client)=clients.get(&id){client.respond(v,false);}
                },
                None=>break,
            }
        }
    }
    let ids: Vec<_> = clients.keys().cloned().collect();
    for id in ids {
        disconnect(&app, &mut clients, &id).await;
    }
    tasks.shutdown().await;
    deliveries.shutdown().await;
}
async fn disconnect(app: &App, clients: &mut Clients, id: &str) {
    if let Some(client) = clients.remove(id) {
        client.stop();
        app.media.disconnect(id);
        if private(&client.peer) {
            app.engine.set_peer(id, false).await;
            #[cfg(feature = "desktop")]
            if let Some(side) = app.live.as_ref() {
                side.set_peer(id, false).await;
            }
        }
        app.reader.disconnect(id);
    }
}
async fn attach(app: &Arc<App>, clients: &mut Clients, jobs: &mut JoinSet<String>, peer: Peer) {
    let id = peer.id.to_string();
    let paired = private(&peer);
    app.reader.set_private(&id, paired);
    app.reader.set_push(&id, paired);
    // RTC is verified by the gateway identity pin; it has read-only resource
    // rights and is never exposed to a writer or a push subscription.
    app.media.set_peer(
        &id,
        &peer.device_id,
        paired || peer.route == Route::Rtc,
        peer.route != Route::Lan,
    );
    if paired {
        app.engine.set_peer(&id, true).await;
        #[cfg(feature = "desktop")]
        if let Some(side) = app.live.as_ref() {
            side.set_peer(&id, true).await;
        }
    }
    let (closed, mut retired) = watch::channel(false);
    let (inbox, input) = mpsc::channel(24);
    let (frames, out) = mpsc::channel(64);
    let (urgent, control) = mpsc::channel(48);
    let client = Client {
        peer: peer.clone(),
        closed,
        inbox,
        frames,
        urgent: urgent.clone(),
    };
    if peer.route == Route::Lan {
        let _ = client.inbox.try_send((
            peer.clone(),
            json!({"type":"codex_snapshot_request","id":""}),
        ));
    }
    if paired {
        let _ = client.inbox.try_send((
            peer.clone(),
            json!({"type":"codex_queue_snapshot_request","id":""}),
        ));
    }
    clients.insert(id.clone(), client);
    let app = app.clone();
    jobs.spawn(async move {
        tokio::select! {
            _=retired.changed()=>(),
            _=pump(&app,&peer,out,control)=>(),
            _=drive(&app,&id,input,&urgent)=>(),
        }
        app.reader.disconnect(&id);
        id
    });
}
async fn pump(
    app: &App,
    peer: &Peer,
    mut normal: mpsc::Receiver<V>,
    mut urgent: mpsc::Receiver<V>,
) {
    loop {
        let value = tokio::select! {
            biased;
            packet=urgent.recv()=>packet,
            packet=normal.recv()=>packet,
        };
        let Some(value) = value else {
            break;
        };
        #[cfg(feature = "desktop")]
        let value = if let Some(side) = app.live.as_ref() {
            side.decorate(value, &app.reader).await
        } else {
            value
        };
        if app.network.send(peer, value).await.is_err() {
            break;
        }
    }
}
async fn drive(app: &Arc<App>, id: &str, input: mpsc::Receiver<Input>, replies: &mpsc::Sender<V>) {
    let (tx, commands) = mpsc::channel(16);
    let control = commands_loop(app, id, commands, replies);
    drive_lanes(app, id, input, replies, tx, control).await;
}
async fn drive_lanes(
    app: &Arc<App>,
    id: &str,
    mut input: mpsc::Receiver<Input>,
    replies: &mpsc::Sender<V>,
    tx: mpsc::Sender<Input>,
    control: impl std::future::Future<Output = ()>,
) {
    tokio::pin!(control);
    // First poll each newly queued reader before a later cancellation/watch
    // update. No detached watch task can re-subscribe a disconnected client.
    let mut reads = FuturesUnordered::<BoxFuture<'_, ()>>::new();
    loop {
        let (peer, p) = tokio::select! {
            biased;
            _=&mut control=>break,
            Some(())=reads.next(),if !reads.is_empty()=>continue,
            next=input.recv()=>match next{Some(v)=>v,None=>break},
        };
        if !app.network.is_current(&peer) {
            peer.finish(false);
            break;
        }
        let ty = field(&p, "type");
        if !private(&peer) && !matches!(ty, "codex_thread_request" | "codex_resource_request") {
            peer.finish(false);
            continue;
        }
        if ty == "ping" {
            peer.finish(true);
            if replies
                .try_send(
                    json!({"type":"ack","id":field(&p,"id"),"operation":"ping","message":"pong"}),
                )
                .is_err()
            {
                break;
            }
        } else if ty == "codex_question_seen" && app.mode.live() {
            // The desktop broker waits just a few seconds for proof the
            // prompt reached a phone. Only this local receipt may bypass a
            // slow upload, prediction or Harness command. Never bypass the
            // engine's peer/fence checks or reorder answers and writes.
            let result = command(app, id, &peer, p).await;
            if let Some((reply, true)) = finish_command(&peer, result) {
                if replies.try_send(reply).is_err() {
                    break;
                }
            }
        } else if matches!(ty, "codex_watch" | "codex_thread_read_cancel") {
            if ty == "codex_watch" {
                app.engine.watch(id, field(&p, "threadId")).await;
            }
            app.reader.handle(id, p).await;
            peer.finish(true);
        } else if ty == "codex_resource_read_cancel" {
            app.media.handle(id, p).await;
            peer.finish(true);
        } else if starly_sync::handles(ty) || ty == "codex_resource_request" {
            let Ok(slot) = app.permits.clone().try_acquire_owned() else {
                peer.finish(true);
                if replies
                    .try_send(error(&p, "正在读取其他任务，请稍后重试"))
                    .is_err()
                {
                    break;
                }
                continue;
            };
            if reads.len() >= 16 {
                peer.finish(true);
                if replies.try_send(error(&p, "此设备的读取任务已满")).is_err() {
                    break;
                }
                continue;
            }
            reads.push(Box::pin(async move {
                let _guard = slot;
                if app.network.is_current(&peer) {
                    if p["type"] == "codex_resource_request" {
                        app.media.handle(id, p).await;
                    } else {
                        app.reader.handle(id, p).await;
                    }
                }
                peer.finish(true);
            }));
        } else if let Err(full) = tx.try_send((peer, p)) {
            let (peer, p) = full.into_inner();
            peer.finish(false);
            if replies
                .try_send(error(&p, "当前设备请求过多，请稍后重试"))
                .is_err()
            {
                break;
            }
        }
    }
}
fn finish_command(peer: &Peer, mut result: Option<V>) -> Option<(V, bool)> {
    let retry = result
        .as_mut()
        .and_then(V::as_object_mut)
        .and_then(|obj| obj.remove("retryDelivery"))
        .is_some_and(|v| v == true);
    peer.finish(!retry);
    // Log the rejection locally even if it will be retried by the gateway.
    result.map(|reply| (reply, !retry || peer.route != Route::Gateway))
}
async fn commands_loop(
    app: &App,
    id: &str,
    mut commands: mpsc::Receiver<Input>,
    replies: &mpsc::Sender<V>,
) {
    while let Some((peer, p)) = commands.recv().await {
        if !app.network.is_current(&peer) {
            peer.finish(false);
            break;
        }
        #[cfg(feature = "desktop")]
        let event = match field(&p, "type") {
            "codex_send" | "codex_image_send" => Some("queue_accepted"),
            "codex_queue_cancel" => Some("queue_cancelled"),
            "codex_user_input" | "codex_approval_decision" => Some("question_updated"),
            _ => None,
        };
        let out = command(app, id, &peer, p).await;
        if let Some((reply, deliver)) = finish_command(&peer, out) {
            #[cfg(feature = "desktop")]
            if let (Some(side), Some(event)) = (app.live.as_ref(), event) {
                let label = match (event, field(&reply, "type"), reply["duplicate"] == true) {
                    ("queue_accepted", "ack", true) => Some("queue_recovered"),
                    (_, "ack", _) => Some(event),
                    ("queue_accepted", _, _) => Some("queue_rejected"),
                    _ => None,
                };
                if let Some(kind) = label {
                    side.feed.event(json!({"type":kind}));
                }
            }
            if !deliver {
                continue;
            }
            if !matches!(
                timeout(Duration::from_secs(4), replies.send(reply)).await,
                Ok(Ok(()))
            ) {
                break;
            }
        }
    }
}
async fn command(app: &App, id: &str, peer: &Peer, p: V) -> Option<V> {
    let ty = field(&p, "type");
    let read = matches!(
        ty,
        "codex_queue_snapshot_request" | "codex_queue_receipt_request"
    );
    let write = matches!(
        ty,
        "codex_send" | "codex_image_send" | "codex_queue_cancel" | "codex_queue_edit"
    );
    let upload = starly_media::handles(ty);
    if !private(peer) || !app.mode.live() && !(read || app.mode.mutable() && (write || upload)) {
        return Some(error(&p, "此连接不允许该操作"));
    }
    if upload {
        app.media.handle(id, p).await;
        return None;
    }
    let native_answer =
        ty == "codex_user_input" && field(&p, "approvalId").starts_with("native-question-");
    let engine = read
        || write
        || native_answer
        || matches!(
            ty,
            "codex_queue_retry"
                | "codex_queue_steer"
                | "codex_queue_continue"
                | "codex_native_settings_get"
                | "codex_native_settings_apply"
                | "codex_queued_settings_get"
                | "codex_queued_settings_apply"
                | "codex_question_seen"
                | "codex_prediction_request"
        );
    let p = if matches!(ty, "codex_send" | "codex_image_send" | "codex_create") {
        let reference = json!({"type":ty,"id":field(&p,"id")});
        match app.media.resolve_send(id, p).await {
            Ok(p) => p,
            Err(msg) => {
                let mut failure = error(&reference, &msg);
                if !app.network.is_current(peer) {
                    failure["retryDelivery"] = true.into();
                }
                return Some(failure);
            }
        }
    } else {
        p
    };
    if !app.network.is_current(peer) {
        let mut err = error(&p, "连接已切换，操作未提交");
        err["retryDelivery"] = true.into();
        return Some(err);
    }
    if engine {
        return app.engine.handle(id, p).await;
    }
    #[cfg(feature = "desktop")]
    if let Some(side) = app.live.as_ref() {
        return side.direct(id, p).await;
    }
    Some(error(&p, "不支持的请求"))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(feature = "desktop")]
    #[tokio::test]
    async fn seen_bypasses_blocked_write_lane_without_bypassing_peer_or_engine_checks() {
        use tokio::net::TcpStream;
        use tokio_tungstenite::client_async;
        let temp = tempfile::tempdir().unwrap();
        let home = temp.path().join("synthetic");
        std::fs::create_dir(&home).unwrap();
        let profile = Profile::create(temp.path(), 0).unwrap();
        let (network, mut events) = Network::start(profile, true).await.unwrap();
        let panel = network.snapshot();
        let port = panel["port"].as_u64().unwrap() as u16;
        let token = field(&panel, "pairingUri").split("token=").last().unwrap();
        let uri = format!("ws://127.0.0.1:{port}/?token={token}&deviceId=phone-lane-1234");
        let (phone, _) = client_async(uri, TcpStream::connect(("127.0.0.1", port)).await.unwrap())
            .await
            .unwrap();
        let peer = timeout(Duration::from_secs(5), async {
            loop {
                if let NetEvent::Connected(p) = events.recv().await.unwrap() {
                    break p;
                }
            }
        })
        .await
        .unwrap();
        assert!(private(&peer));
        let id = peer.id.to_string();
        let (engine, _events) = Engine::open(temp.path(), &home, None, false).unwrap();
        let (output, _frames) = mpsc::channel(8);
        let app = Arc::new(App {
            mode: Mode::Production,
            network: network.clone(),
            reader: Reader::new(home.clone(), output.clone()),
            media: Media::with_signer(
                home,
                temp.path().join("attachments"),
                Arc::new(|_| "test".into()),
                output,
            ),
            engine: engine.clone(),
            live: None,
            permits: Arc::new(Semaphore::new(8)),
        });
        for state in ["disconnected", "quiescing", "available", "retired"] {
            if state == "quiescing" {
                engine.set_peer(&id, true).await;
                assert!(engine.try_quiesce());
            } else if state == "available" {
                engine.resume();
            } else if state == "retired" {
                network.retire(&peer);
            }
            let (send, input) = mpsc::channel(8);
            let (replies, mut ack) = mpsc::channel(8);
            let (tx, mut blocked) = mpsc::channel(8);
            for ty in [
                "dsh_list",
                "codex_question_seen",
                "codex_user_input",
                "codex_queue_edit",
                "ping",
            ] {
                send.send((
                    peer.clone(),
                    json!({"id":ty, "type":ty, "approvalId":"native-question-synthetic"}),
                ))
                .await
                .unwrap();
            }
            drop(send);
            // No serial command can finish. Proof of receipt must still hit
            // the engine, while answers and edits stay in arrival order.
            timeout(
                Duration::from_secs(1),
                drive_lanes(&app, &id, input, &replies, tx, std::future::pending()),
            )
            .await
            .unwrap();
            if state == "retired" {
                assert!(blocked.try_recv().is_err());
                assert!(ack.try_recv().is_err());
                continue;
            }
            for ty in ["dsh_list", "codex_user_input", "codex_queue_edit"] {
                assert_eq!(blocked.try_recv().unwrap().1["type"], ty);
            }
            assert!(blocked.try_recv().is_err());
            if state != "available" {
                let rejected = ack.try_recv().unwrap();
                assert_eq!(rejected["type"], "error");
                assert_eq!(rejected["id"], "codex_question_seen");
            }
            assert_eq!(ack.try_recv().unwrap()["message"], "pong");
            assert!(ack.try_recv().is_err());
        }
        drop(phone);
        engine.set_peer(&id, false).await;
        network.shutdown().await;
        engine.shutdown().await;
        assert!(!temp.path().join("codex_queue.json").exists());
    }
    #[test]
    fn only_exact_live_terminal_is_evidence() {
        let p = json!({"type":"codex_event","event":"turn/completed",
             "params":{"syncSession":"s","threadId":"t","turnId":"r","liveTurn":true,"status":"completed"}});
        assert_eq!(terminal(&p, "s"), Some(("t", "r", "completed")));
        assert_eq!(terminal(&p, "another"), None);
        for (key, v) in [
            ("status", json!("inactive")),
            ("liveTurn", json!(false)),
            ("threadId", json!("")),
            ("turnId", V::Null),
        ] {
            let mut altered = p.clone();
            altered["params"][key] = v;
            assert!(terminal(&altered, "s").is_none());
        }
        for (event, status) in [
            ("turn/failed", "failed"),
            ("turn/interrupted", "interrupted"),
        ] {
            let mut failed = p.clone();
            failed["event"] = event.into();
            assert!(terminal(&failed, "s").is_none());
            failed["params"]["status"] = status.into();
            assert_eq!(terminal(&failed, "s"), Some(("t", "r", status)));
        }
    }
}
