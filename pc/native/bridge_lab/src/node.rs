//! Private lab node. The parent supplies only a disposable fixture directory,
//! anonymous port numbers and independent test keys. No daemon discovery.
use crate::{
    json, output,
    queue::Queue,
    read_packet, relay,
    rpc::{self, Rpc, FRAME},
    tasks::Task,
    Result, V,
};
use std::{
    collections::BTreeMap,
    io,
    net::Ipv4Addr,
    path::Path,
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use subtle::ConstantTimeEq;
use tokio::{
    net::{TcpListener, TcpStream},
    sync::{broadcast, mpsc, Semaphore},
    time::timeout,
};
use tokio_tungstenite::{
    accept_hdr_async_with_config,
    tungstenite::{
        handshake::server::{ErrorResponse, Request, Response},
        protocol::WebSocketConfig,
    },
};
pub type Bus = broadcast::Sender<V>;
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_suppress_obsolete_updates_for_the_same_object() {
        let mut p = Peer::new().unwrap();
        let event = |key: &str, r: u64| json!({"type":"codex_queue_event","queueRevision":r,"item":{"queueId":key}});
        p.stamp(json!({"type":"codex_queue_snapshot","queueRevision":2}));
        p.stamp(json!({"type":"ack","queueRevision":6,"queueId":"a"}));
        assert!(p.push(event("b", 2)).is_none());
        assert!(p.push(event("b", 4)).is_some());
        assert!(p.push(event("a", 4)).is_none());
        assert!(p.push(event("a", 7)).is_some());
        p.watch = "a".into();
        let detail = |t: &str, mode: &str, r: u64| json!({"type":"codex_thread","thread":{"id":t,"updateMode":mode,"contentSequence":r}});
        p.stamp(detail("a", "latest", 7));
        p.stamp(detail("a", "older", 9));
        assert!(p.push(detail("a", "delta", 7)).is_none());
        assert!(p.push(detail("a", "delta", 8)).is_some());
        assert_eq!(
            p.push(detail("b", "delta", 7)).unwrap()["type"],
            "codex_task_delta"
        );
    }
}
pub fn field<'a>(v: &'a V, k: &str) -> &'a str {
    v[k].as_str().unwrap_or_default()
}
pub fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
pub fn random() -> Result<String> {
    let mut data = [0; 32];
    getrandom::getrandom(&mut data).map_err(|_| "rng")?;
    Ok(hex::encode(data))
}
pub fn port(v: &V) -> Result<u16> {
    v.as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .filter(|n| *n >= 10240)
        .ok_or("expected private test port")
}
fn identifier(id: &str) -> bool {
    (1..=80).contains(&id.len())
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}
pub struct Hub {
    pub tasks: BTreeMap<String, Task>,
    queue: Queue,
    pub bus: Bus,
    session: String,
}
pub struct Peer {
    watch: String,
    stream: String,
    seq: u64,
    queue_floor: u64,
    seen_items: BTreeMap<String, u64>,
    seen_pages: BTreeMap<String, u64>,
}

impl Hub {
    fn snapshot(&self, id: &str) -> V {
        let tasks: Vec<_> = self.tasks.values().map(Task::summary).collect();
        json!({"type":"codex_snapshot","id":id,"threads":tasks,"available":true,"syncProtocol":2,
            "projects":[],"quota":{},"readLanes":1,"syncSession":self.session})
    }
    pub async fn initial(&self) -> Result<Vec<V>> {
        Ok(vec![
            json!({"type":"hello","syncProtocol":2,"readLanes":1,"labOnly":true,
            "syncSession":self.session,"computer":"Starly Rust Lab"}),
            self.snapshot(""),
            self.queue
                .call(json!({"type":"codex_queue_snapshot_request"}))
                .await?,
        ])
    }
}
impl Peer {
    pub fn new() -> Result<Self> {
        Ok(Self {
            watch: String::new(),
            stream: random()?,
            seq: 0,
            queue_floor: 0,
            seen_items: BTreeMap::new(),
            seen_pages: BTreeMap::new(),
        })
    }
    pub fn stamp(&mut self, mut msg: V) -> V {
        if let Some(rev) = msg["queueRevision"].as_u64() {
            match field(&msg, "type") {
                "codex_queue_snapshot" => {
                    self.queue_floor = rev;
                    self.seen_items.retain(|_, r| *r > rev);
                }
                "ack" | "codex_queue_receipt"
                    if msg["type"] == "ack" || msg["status"] == "found" =>
                {
                    self.seen_items.insert(field(&msg, "queueId").into(), rev);
                }
                _ => {}
            }
        }
        if msg["type"] == "codex_thread" && msg["thread"]["updateMode"] != "older" {
            if let Some(seq) = msg["thread"]["contentSequence"].as_u64() {
                self.seen_pages
                    .insert(field(&msg["thread"], "id").into(), seq);
            }
        }
        self.seq += 1;
        msg["syncStreamId"] = self.stream.clone().into();
        msg["syncStreamSeq"] = self.seq.into();
        msg
    }
    pub fn push(&self, push: V) -> Option<V> {
        // While a request was in flight the bus could buffer older events.
        // Never rewind this item or page; unrelated events still go through.
        if push["type"] == "codex_queue_event" {
            let key = field(&push["item"], "queueId");
            let high = self
                .seen_items
                .get(key)
                .copied()
                .unwrap_or(0)
                .max(self.queue_floor);
            if push["queueRevision"].as_u64().is_some_and(|r| r <= high) {
                return None;
            }
        }
        let row = &push["thread"];
        if self
            .seen_pages
            .get(field(row, "id"))
            .is_some_and(|seq| row["contentSequence"].as_u64().is_some_and(|r| r <= *seq))
        {
            return None;
        }
        if push["type"] == "codex_thread" && push["thread"]["id"] != self.watch {
            let row = &push["thread"];
            return Some(json!({"type":"codex_task_delta","thread":{"id":row["id"],
                "status":row["status"],"syncSession":row["syncSession"],"revision":row["revision"],
                "contentSequence":row["contentSequence"],"updateMode":"summary"}}));
        }
        Some(push)
    }
    pub async fn dispatch(&mut self, hub: &Hub, msg: V) -> Option<V> {
        let id = field(&msg, "id").to_owned();
        let op = field(&msg, "type").to_owned();
        if id.len() > 256 || op.len() > 80 {
            return Some(json!({"type":"error","message":"invalid request"}));
        }
        self.route(hub, msg).await.unwrap_or_else(|reason| {
            Some(json!({"type":"error","id":id,"operation":op,"message":reason,"error":reason}))
        })
    }
    async fn route(&mut self, hub: &Hub, msg: V) -> Result<Option<V>> {
        let id = field(&msg, "id");
        let t = field(&msg, "threadId");
        let task = hub.tasks.get(t);
        let reply = match field(&msg, "type") {
            "ping" => json!({"type":"pong","id":id}),
            "codex_snapshot_request" => hub.snapshot(id),
            "codex_watch" if task.is_some() || msg["threadId"] == "" => {
                self.watch = t.to_owned();
                return Ok(None);
            }
            "codex_thread_request" => task.ok_or("unknown task")?.page(msg).await?,
            "codex_queue_snapshot_request" => hub.queue.call(msg).await?,
            "codex_queue_receipt_request" if task.is_some() => hub.queue.call(msg).await?,
            "codex_send"
            | "codex_image_send"
            | "codex_queue_cancel"
            | "codex_queue_edit"
            | "codex_queue_continue"
            | "codex_queue_steer" => {
                if task.is_none() || self.watch != t || msg["syncSession"] != hub.session {
                    return Err("需要重新同步原任务");
                }
                hub.queue.call(msg).await?
            }
            _ => return Err("unsupported lab request"),
        };
        Ok(Some(reply))
    }
}
async fn local(
    stream: TcpStream,
    hub: Arc<Hub>,
    token: Arc<String>,
    access: Option<crate::pairing::Access>,
) -> Result<()> {
    let _ = stream.set_nodelay(true);
    let mut identity = String::new();
    let mut bearer = String::new();
    let mut revoked = access.as_ref().map(|a| a.profile.changed.subscribe());
    let authorize = |req: &Request, resp: Response| {
        let raw = req.uri().query().unwrap_or_default();
        let (key, device) = raw.split_once("&deviceId=").unwrap_or((raw, "lab"));
        let key = key.strip_prefix("token=").unwrap_or_default();
        if req.uri().path() == "/"
            && !req.headers().contains_key("origin")
            && match &access {
                Some(a) => a.authenticate(device, key),
                None => identifier(device) && bool::from(token.as_bytes().ct_eq(key.as_bytes())),
            }
        {
            identity = device.into();
            bearer = key.into();
            Ok(resp)
        } else {
            let mut err = ErrorResponse::new(None);
            *err.status_mut() = tokio_tungstenite::tungstenite::http::StatusCode::FORBIDDEN;
            Err(err)
        }
    };
    let config = WebSocketConfig::default()
        .max_message_size(Some(FRAME))
        .max_frame_size(Some(FRAME));
    let mut ws = timeout(
        Duration::from_secs(2),
        accept_hdr_async_with_config(Box::new(stream) as rpc::Wire, authorize, Some(config)),
    )
    .await
    .map_err(|_| "handshake timeout")?
    .map_err(|_| "unauthorized")?;
    let mut peer = Peer::new()?;
    let mut bus = hub.bus.subscribe();
    let valid = || {
        access
            .as_ref()
            .is_none_or(|a| a.profile.valid(&identity, &bearer))
    };
    for item in hub.initial().await? {
        if !valid() {
            return Err("revoked");
        }
        rpc::send(&mut ws, &peer.stamp(item)).await?;
    }
    loop {
        let msg = tokio::select! {
            biased;
            _=async{
                if let Some(watch)=&mut revoked{let _=watch.changed().await;}
                else{std::future::pending::<()>().await;}
            }=>{
                if !valid(){return Err("revoked");}
                continue;
            }
            packet=rpc::read(&mut ws)=>{
                let packet=packet?;
                if !valid(){return Err("revoked");}
                if packet["type"]=="codex_queue_snapshot_request"{
                    if let (Some(a),Some(name))=(&access,packet["phoneDisplayName"].as_str()){
                        let _=a.profile.rename(&identity,name,false);
                    }
                }
                peer.dispatch(&hub,packet).await
            },
            push=bus.recv()=>peer.push(push.map_err(|_|"resync required")?),
        };
        if let Some(msg) = msg {
            if !valid() {
                return Err("revoked");
            }
            rpc::send(&mut ws, &peer.stamp(msg)).await?;
        }
    }
}

fn monitor(hub: &Arc<Hub>) -> Result<()> {
    // Compare metadata off the network thread. The task worker verifies
    // identity and prefix before trusting append-only reads.
    let stamp = |p: &Path| {
        p.symlink_metadata()
            .ok()
            .filter(|m| m.is_file())
            .map(|m| (m.len(), m.modified().ok(), m.created().ok()))
    };
    let mut seen: BTreeMap<_, _> = hub
        .tasks
        .values()
        .map(|t| (t.id.clone(), stamp(&t.path)))
        .collect();
    let weak = Arc::downgrade(hub);
    std::thread::Builder::new()
        .name("history-hints".into())
        .spawn(move || loop {
            std::thread::sleep(Duration::from_millis(750));
            let Some(hub) = weak.upgrade() else {
                break;
            };
            if hub.bus.receiver_count() == 0 {
                continue;
            }
            for (id, prior) in &mut seen {
                let task = &hub.tasks[id];
                let current = stamp(&task.path);
                if *prior != current && current.is_some() && task.refresh() {
                    *prior = current;
                }
            }
        })
        .map_err(|_| "history monitor")?;
    Ok(())
}
pub async fn serve(root: &Path, demo: Option<bool>) -> Result<()> {
    if !root.is_absolute() || root.is_symlink() {
        return Err("expected test folder");
    }
    let folder = root.canonicalize().map_err(|_| "lab root")?;
    let tmp = std::env::temp_dir()
        .canonicalize()
        .map_err(|_| "temp folder")?;
    if folder.parent() != Some(tmp.as_path())
        || !folder
            .file_name()
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.starts_with("starly-node-") && s.len() > 12)
    {
        return Err("use a disposable starly-node-* folder under TEMP");
    }
    let settings = if demo.is_some() {
        json!({"desktop":true, "tray":true, "threads":[], "proxyKey":random()?})
    } else {
        read_packet(&mut io::stdin().lock())?.ok_or("lab config")?
    };
    let session = random()?;
    let token = Arc::new(random()?);
    let mut tasks = BTreeMap::new();
    let (bus, _) = broadcast::channel(48);
    let threads = settings["threads"].as_array().ok_or("threads")?;
    if demo.is_none() && !(1..=16).contains(&threads.len()) {
        return Err("expected 1-16 fixture tasks");
    }
    for thread in threads {
        let id = field(thread, "id");
        let title = field(thread, "title");
        if !identifier(id) || tasks.contains_key(id) || title.len() > 512 {
            return Err("fixture task");
        }
        let folder_path = folder.join(id);
        if folder_path.is_symlink()
            || folder_path
                .canonicalize()
                .map_err(|_| "fixture path")?
                .parent()
                != Some(folder.as_path())
        {
            return Err("not a fixture");
        }
        tasks.insert(
            id.to_owned(),
            Task::start(
                id.into(),
                title.into(),
                folder_path.join("snapshot.jsonl"),
                session.clone(),
                bus.clone(),
            )?,
        );
    }
    let desktop = if settings["desktop"] == true {
        if !settings["relay"].is_null() || settings.get("journalKey").is_some() {
            return Err("mixed desktop and node settings");
        }
        Some(crate::profile::Profile::open(&folder)?)
    } else {
        None
    };
    let key = if let Some(profile) = &desktop {
        profile.journal()?
    } else {
        let mut key = zeroize::Zeroizing::new([0u8; 32]);
        hex::decode_to_slice(field(&settings, "journalKey"), key.as_mut())
            .map_err(|_| "lab journal key")?;
        key
    };
    let test_key = field(&settings, "proxyKey");
    if test_key.len() != 64
        || !test_key.bytes().all(|b| b.is_ascii_hexdigit())
        || test_key == field(&settings, "journalKey")
    {
        return Err("independent proxy key");
    }
    let proxy = if demo.is_some() {
        0
    } else {
        port(&settings["proxyPort"])?
    };
    let rpc = Rpc::new(proxy, test_key.into());
    let paths = tasks
        .values()
        .map(|t| (t.id.clone(), t.path.clone()))
        .collect();
    let event_source = (settings["listenEvents"] == true).then(|| rpc.listener());
    let queue = Queue::start(
        &folder,
        &key,
        rpc,
        settings["fastStart"] == true,
        bus.clone(),
        paths,
    )?;
    let hub = Arc::new(Hub {
        tasks,
        queue,
        bus,
        session,
    });
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
        .await
        .map_err(|_| "bind")?;
    let port = listener.local_addr().map_err(|_| "port")?.port();
    if !hub.tasks.is_empty() {
        monitor(&hub)?;
    }
    let access = if let Some(profile) = desktop {
        Some(crate::pairing::Access::start(profile, port).await?)
    } else {
        None
    };
    if !settings["relay"].is_null() {
        relay::start(&settings["relay"], hub.clone())?;
    }
    if !settings["gateway"].is_null() {
        let profile = access.as_ref().ok_or("desktop required")?.profile.clone();
        relay::secure(&settings["gateway"], profile, hub.clone())?;
    }
    if let Some(source) = event_source {
        crate::feed::start(hub.clone(), source);
    }
    let mut tray = if settings["tray"] == true {
        Some(crate::tray::Tray::start(
            access.clone().ok_or("desktop required")?,
        )?)
    } else {
        None
    };
    drop(settings);

    let (tx, mut feed) = mpsc::channel(12);
    let _keep_open = if let Some(smoke) = demo {
        if smoke {
            tokio::time::sleep(Duration::from_millis(300)).await;
            if tray
                .as_mut()
                .is_none_or(|t| !matches!(t.exit.try_recv(), Err(mpsc::error::TryRecvError::Empty)))
            {
                return Err("tray stopped before smoke test");
            }
            return Ok(());
        }
        Some(tx)
    } else {
        std::thread::spawn(move || {
            let mut input = io::stdin().lock();
            while let Ok(Some(event)) = read_packet(&mut input) {
                if tx.blocking_send(event).is_err() {
                    break;
                }
            }
        });
        if let Some(a) = &access {
            output(
                json!({"port":port,"session":hub.session,"pairingPort":a.udp,"deviceId":a.profile.snapshot().bridge,"tray":tray.is_some()}),
            )?;
        } else {
            output(json!({"token":token.as_str(),"port":port,"session":hub.session}))?;
        }
        None
    };
    let clients = Arc::new(Semaphore::new(8));
    loop {
        tokio::select! {
            _=async{
                if let Some(ui)=&mut tray{let _=ui.exit.recv().await;}
                else{std::future::pending::<()>().await;}
            }=>return Ok(()),
            item=feed.recv()=>{
                let Some(mut item)=item else{return Ok(());};
                if let Some(a)=&access{
                    if item.get("desktop").is_some(){
                        output(a.control(&item).unwrap_or_else(|e|json!({"error":e})))?;
                        continue;
                    }
                }
                if let Some(t)=hub.tasks.get(field(&item,"refresh")){t.refresh();}
                else if let Some(t)=hub.tasks.get(field(&item["events"][0]["params"],"threadId")){
                    t.input(item["events"].take()).await?;
                }
            }
            accepted=listener.accept()=>{
                let (stream,_)=accepted.map_err(|_|"accept")?;
                let Ok(permit)=clients.clone().try_acquire_owned() else{continue;};
                let (hub,token)=(hub.clone(),token.clone());
                let access=access.clone();
                tokio::spawn(async move{
                    let _permit=permit;
                    let _=local(stream,hub,token,access).await;
                });
            }
        }
    }
}
