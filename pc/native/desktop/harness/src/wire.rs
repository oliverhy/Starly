//! One bounded multiplexed WS per authorization. Each watch has its own
//! backpressure and receives an explicit gap signal instead of dropped deltas.
use crate::{field, json, lock, rpc, view, Error, Result, AUTH, FRAME_LIMIT, OFFLINE, V, VERSION};
use futures_util::{SinkExt, StreamExt};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{
    net::TcpStream,
    sync::{mpsc, watch, OwnedSemaphorePermit, Semaphore},
    time::{self, timeout},
};
use tokio_tungstenite::{
    client_async_with_config,
    tungstenite::{client::IntoClientRequest, protocol::WebSocketConfig, Message},
    WebSocketStream,
};
use uuid::Uuid;
use zeroize::Zeroizing;

type Socket = WebSocketStream<TcpStream>;
type Cookie = Arc<Mutex<Option<Zeroizing<String>>>>;
const OVERFLOW: &str = "stream-overflow";
struct Mailbox {
    tx: mpsc::Sender<(V, OwnedSemaphorePermit)>,
    fault: watch::Sender<Option<&'static str>>,
}
enum Command {
    Open(String, String, Mailbox),
    Cancel(String),
}
pub struct Stream {
    id: String,
    ctrl: mpsc::Sender<Command>,
    rx: mpsc::Receiver<(V, OwnedSemaphorePermit)>,
    fault: watch::Receiver<Option<&'static str>>,
}
impl Drop for Stream {
    fn drop(&mut self) {
        let _ = self.ctrl.try_send(Command::Cancel(self.id.clone()));
    }
}
impl Stream {
    pub async fn next(&mut self) -> Result<V> {
        loop {
            tokio::select! {biased;
                _=self.fault.changed()=>return Err((*self.fault.borrow()).unwrap_or(OFFLINE).into()),
                item=self.rx.recv()=>{
                    let (mut msg,_permit)=item.ok_or(OFFLINE)?;
                    if msg["type"]!="item"{
                        let code=field(&msg["error"],"code");
                        return Err(if code.is_empty(){"stream-ended"}else{code}.into())
                    }
                    if msg["value"].is_object(){return Ok(msg["value"].take())}
                }
            }
        }
    }
}
pub struct Wire {
    port: u16,
    secret: Cookie,
    ctrl: mpsc::Sender<Command>,
    stop: watch::Sender<bool>,
    limit: Semaphore,
}
impl Wire {
    pub async fn open(port: u16, token: &str) -> Result<Arc<Self>> {
        let cookie = rpc::authorize(port, token).await?;
        let address = rpc::address(port);
        let mut request = format!("ws://{address}/api/remote.mux")
            .into_client_request()
            .map_err(|_| VERSION)?;
        let mut header = hyper::header::HeaderValue::from_str(&cookie).map_err(|_| VERSION)?;
        header.set_sensitive(true);
        request.headers_mut().insert(hyper::header::COOKIE, header);
        let socket = timeout(Duration::from_secs(6), async {
            let tcp = TcpStream::connect(address).await.map_err(|_| OFFLINE)?;
            let options = WebSocketConfig::default()
                .max_message_size(Some(FRAME_LIMIT))
                .max_frame_size(Some(FRAME_LIMIT));
            // Handshake on an already-connected loopback stream, no redirect implementation.
            client_async_with_config(request, tcp, Some(options))
                .await
                .map(|t| t.0)
                .map_err(|_| OFFLINE)
        })
        .await
        .map_err(|_| OFFLINE)??;
        let (ctrl, rx) = mpsc::channel(128);
        let (stop, stopped) = watch::channel(false);
        let secret = Arc::new(Mutex::new(Some(cookie)));
        let runner = secret.clone();
        tokio::spawn(async move {
            drive(socket, rx, stopped, runner.clone()).await;
            *lock(&runner) = None;
        });
        let wire = Arc::new(Self {
            port,
            secret,
            ctrl,
            stop,
            limit: Semaphore::new(12),
        });
        let result = wire.rpc("session/list", json!({"_request":{}})).await?;
        if !result["items"].is_array() || !wire.ready() {
            return Err(VERSION.into());
        }
        Ok(wire)
    }
    pub fn ready(&self) -> bool {
        !self.ctrl.is_closed() && lock(&self.secret).is_some()
    }
    pub fn close(&self) {
        *lock(&self.secret) = None;
        let _ = self.stop.send(true);
    }
    pub async fn rpc(&self, method: &str, args: V) -> Result<V> {
        let _slot = self.limit.try_acquire().map_err(|_| "busy")?;
        let cookie = lock(&self.secret).clone().ok_or(AUTH)?;
        let result = rpc::call(self.port, &cookie, method, args).await;
        if let Err(e) = &result {
            if e.code == AUTH {
                self.close()
            }
        }
        result
    }
    pub fn follow(&self, sid: &str) -> Result<Stream> {
        if !self.ready() {
            return Err(AUTH.into());
        }
        let id = Uuid::new_v4().to_string();
        let (tx, rx) = mpsc::channel(512);
        let (signal, fault) = watch::channel(None);
        self.ctrl
            .try_send(Command::Open(
                id.clone(),
                sid.into(),
                Mailbox { tx, fault: signal },
            ))
            .map_err(|_| Error::new("busy"))?;
        Ok(Stream {
            id,
            ctrl: self.ctrl.clone(),
            rx,
            fault,
        })
    }
}
impl Drop for Wire {
    fn drop(&mut self) {
        self.close()
    }
}
async fn send(socket: &mut Socket, message: Message) -> Result<()> {
    timeout(Duration::from_secs(3), socket.send(message))
        .await
        .map_err(|_| OFFLINE)?
        .map_err(|_| OFFLINE.into())
}
async fn cancel(socket: &mut Socket, id: &str) -> Result<()> {
    send(
        socket,
        Message::Text(json!({"type":"cancel","streamId":id}).to_string().into()),
    )
    .await
}

async fn drive(
    mut socket: Socket,
    mut commands: mpsc::Receiver<Command>,
    mut stopped: watch::Receiver<bool>,
    secret: Cookie,
) {
    let mut routes: HashMap<String, Mailbox> = HashMap::new();
    let mut ping = time::interval(Duration::from_secs(20));
    ping.set_missed_tick_behavior(time::MissedTickBehavior::Delay);
    ping.tick().await;
    let mut pending = false;
    let budget = Arc::new(Semaphore::new(FRAME_LIMIT * 2));
    loop {
        tokio::select! {
            _=stopped.changed()=>break,
            _=ping.tick()=>{
                if pending||send(&mut socket,Message::Ping(Bytes::new())).await.is_err(){break}
                pending=true;
                let closed:Vec<_>=routes.iter().filter(|(_,r)|r.tx.is_closed()).map(|(id,_)|id.clone()).collect();
                for id in closed{
                    routes.remove(&id);let _=cancel(&mut socket,&id).await;
                }
            }
            command=commands.recv()=>match command{
                Some(Command::Open(id,sid,mailbox))=>{
                    if mailbox.tx.is_closed(){continue}
                    if routes.len()>=64{let _=mailbox.fault.send(Some("busy"));continue}
                    let mut request=view::history_request(&sid,0);
                    request["assistantStream"]=true.into();
                    let msg=json!({"type":"open","streamId":id,"endpoint":"session/follow","payload":{"args":{"request":request}}});
                    routes.insert(id,mailbox);
                    if send(&mut socket,Message::Text(msg.to_string().into())).await.is_err(){break}
                }
                Some(Command::Cancel(id))=>{
                    if routes.remove(&id).is_some()&&cancel(&mut socket,&id).await.is_err(){break}
                }
                None=>break,
            },
            incoming=socket.next()=>{
                let raw=match incoming{
                    Some(Ok(Message::Text(text)))=>Bytes::from(text),
                    Some(Ok(Message::Binary(raw)))=>raw,
                    Some(Ok(Message::Pong(_)))=>{pending=false;continue},
                    Some(Ok(Message::Ping(bytes)))=>{
                        if send(&mut socket,Message::Pong(bytes)).await.is_err(){break}
                        continue
                    }
                    _=>break,
                };
                let len=raw.len();
                let parse=move||serde_json::from_slice::<V>(&raw).ok();
                let msg=if len>128*1024{tokio::task::spawn_blocking(parse).await.ok().flatten()}else{parse()};
                let Some(msg)=msg else{break};
                let key=field(&msg,"streamId");
                if key.is_empty()||key.len()>120{continue}
                let id=key.to_string();
                let Some(mailbox)=routes.get(&id)else{continue};
                let sent=budget.clone().try_acquire_many_owned(len.max(1) as u32).is_ok_and(|permit|mailbox.tx.try_send((msg,permit)).is_ok());
                if !sent{
                    let _=mailbox.fault.send(Some(OVERFLOW));
                    routes.remove(&id);
                    if cancel(&mut socket,&id).await.is_err(){break}
                }
            }
        }
    }
    *lock(&secret) = None;
    for (_, mailbox) in routes {
        let _ = mailbox.fault.send(Some(OFFLINE));
    }
    let _ = timeout(Duration::from_secs(2), socket.close(None)).await;
}
use hyper::body::Bytes;
