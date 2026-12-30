//! Native Codex JSON-RPC. The lab uses a private, authenticated loopback
//! proxy stub. No daemon discovery, process start, resume or writer takeover.
use crate::{
    json,
    node::{field, random},
    Result, V,
};
use futures_util::{SinkExt, StreamExt};
use std::collections::HashSet;
use tokio::{
    net::TcpStream,
    time::{timeout, Duration},
};
use tokio_tungstenite::{
    client_async_with_config,
    tungstenite::{protocol::WebSocketConfig, Message},
    WebSocketStream,
};

pub const FRAME: usize = 17 * 1024 * 1024;
pub const AUTH_REJECTED: &str = "explicit auth rejection (4001)";
pub trait Duplex: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send {}
impl<T: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send> Duplex for T {}
pub type Wire = Box<dyn Duplex>;
pub type Socket = WebSocketStream<Wire>;

pub async fn connect(port: u16, route: &str) -> Result<Socket> {
    timeout(Duration::from_secs(3), async {
        let tcp = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, port))
            .await
            .map_err(|_| "offline")?;
        let _ = tcp.set_nodelay(true);
        let config = WebSocketConfig::default()
            .max_message_size(Some(FRAME))
            .max_frame_size(Some(FRAME));
        let (socket, _) = client_async_with_config(
            format!("ws://127.0.0.1:{port}/{route}"),
            Box::new(tcp) as Wire,
            Some(config),
        )
        .await
        .map_err(|_| "handshake failed")?;
        Ok(socket)
    })
    .await
    .map_err(|_| "connect timeout")?
}
pub async fn send(ws: &mut Socket, packet: &V) -> Result<()> {
    let raw = packet.to_string();
    if raw.len() > FRAME {
        return Err("frame limit");
    }
    timeout(Duration::from_secs(3), ws.send(Message::Text(raw.into())))
        .await
        .map_err(|_| "send timeout")?
        .map_err(|_| "send failed")
}
pub async fn read(ws: &mut Socket) -> Result<V> {
    loop {
        match ws.next().await {
            Some(Ok(Message::Text(raw))) => {
                let value: V = serde_json::from_str(&raw).map_err(|_| "invalid json")?;
                if !value.is_object() {
                    return Err("invalid message");
                }
                return Ok(value);
            }
            Some(Ok(Message::Ping(_) | Message::Pong(_))) => continue,
            Some(Ok(Message::Close(Some(frame)))) if u16::from(frame.code) == 4001 => {
                return Err(AUTH_REJECTED);
            }
            _ => return Err("connection closed"),
        }
    }
}

pub struct Rpc {
    listener_only: bool,
    port: u16,
    key: String,
    counter: u64,
    ws: Option<Socket>,
}
impl Rpc {
    pub fn new(port: u16, key: String) -> Self {
        Self {
            listener_only: false,
            port,
            key,
            counter: 0,
            ws: None,
        }
    }
    async fn request(ws: &mut Socket, id: u64, method: &str, params: V) -> Result<V> {
        send(ws, &json!({"id":id,"method":method,"params":params})).await?;
        for _ in 0..128 {
            let mut packet = read(ws).await?;
            if packet["id"] != id || packet.get("method").is_some() {
                continue;
            }
            if packet.get("error").is_some() || !packet["result"].is_object() {
                return Err("native request not confirmed");
            }
            return Ok(packet["result"].take());
        }
        Err("response unavailable")
    }
    pub fn listener(&self) -> Self {
        Self {
            listener_only: true,
            ..Self::new(self.port, self.key.clone())
        }
    }
    pub async fn open(&mut self) -> Result<Socket> {
        let mut ws = connect(self.port, "lab-codex").await?;
        let nonce = random()?;
        self.counter += 1;
        let init = Self::request(
            &mut ws,
            self.counter,
            "initialize",
            json!({
                "clientInfo":{"name":"starly_native_queue","version":"1.0"},
                "capabilities":{"experimentalApi":true},"labNonce":nonce,"labEventsOnly":self.listener_only
            }),
        )
        .await?;
        // A normal daemon cannot satisfy this lab-only handshake.
        if init["labNonce"] != nonce || init["labTestKey"] != self.key {
            return Err("not the lab proxy");
        }
        send(&mut ws, &json!({"method":"initialized","params":{}})).await?;
        Ok(ws)
    }
    pub async fn call(&mut self, method: &str, params: V) -> Result<V> {
        if self.listener_only {
            return Err("read-only notification connection");
        }
        // Drop a timed-out socket, never replay the mutating RPC.
        timeout(Duration::from_secs(5), async {
            let mut socket = match self.ws.take() {
                Some(ws) => ws,
                None => self.open().await?,
            };
            self.counter += 1;
            let reply = Self::request(&mut socket, self.counter, method, params).await?;
            self.ws = Some(socket);
            Ok(reply)
        })
        .await
        .map_err(|_| "rpc timeout")?
    }
    pub async fn list(&mut self, thread: &str) -> Result<Vec<V>> {
        let mut seen = HashSet::new();
        let mut cursor = String::new();
        let mut entries = Vec::new();
        let mut total = 0;
        for _ in 0..100 {
            let mut args = json!({"threadId":thread,"limit":100});
            if !cursor.is_empty() {
                args["cursor"] = cursor.clone().into();
            }
            let mut page = self.call("thread/queue/list", args).await?;
            total += page.to_string().len();
            if total > FRAME * 2 {
                return Err("queue too large");
            }
            let V::Array(mut rows) = page["data"].take() else {
                return Err("invalid queue");
            };
            if rows.len() > 100 || rows.iter().any(|r| field(r, "id").is_empty()) {
                return Err("invalid entries");
            }
            entries.append(&mut rows);
            if page["nextCursor"].is_null() || page["nextCursor"] == "" {
                return Ok(entries);
            }
            cursor = field(&page, "nextCursor").to_string();
            if cursor.is_empty() || !seen.insert(cursor.clone()) {
                return Err("queue cursor");
            }
        }
        Err("queue truncated")
    }

    pub async fn status(&mut self, t: &str) -> Result<String> {
        let result = self
            .call("thread/read", json!({"threadId":t,"includeTurns":false}))
            .await?;
        let v = &result["thread"];
        let kind = field(&v["status"], "type");
        if v["id"] != t || !matches!(kind, "idle" | "active" | "notLoaded" | "systemError") {
            return Err("wrong thread");
        }
        Ok(kind.into())
    }
    pub async fn latest(&mut self, t: &str, expected: &str) -> Result<String> {
        let result = self
            .call(
                "thread/turns/list",
                json!({"threadId":t,"limit":1,"sortDirection":"desc","itemsView":"notLoaded"}),
            )
            .await?;
        let data = result["data"].as_array().ok_or("missing turn")?;
        if data.len() != 1 || data[0]["status"] != expected || field(&data[0], "id").is_empty() {
            return Err("turn changed");
        }
        Ok(field(&data[0], "id").to_owned())
    }
    pub async fn can_start(&mut self, thread: &str) -> Result<()> {
        if self.status(thread).await? != "idle" {
            return Err("not idle");
        }
        self.latest(thread, "completed").await?;
        let goal = self
            .call("thread/goal/get", json!({"threadId":thread}))
            .await?;
        if goal.get("goal").is_none()
            || (!goal["goal"].is_null()
                && !matches!(field(&goal["goal"], "status"), "complete" | "completed"))
        {
            return Err("unresolved goal");
        }
        Ok(())
    }
}
