//! One gateway actor owns authentication, presence, manual pairing, revocation
//! and the receive boundary. The encrypted TX queue survives transport loss.
//! A network ACK never certifies a Codex operation.
use crate::{
    crypto::{self, Session},
    field,
    hub::{escape, Hub},
    json, normalize_gateway_url, now,
    outbox::Outbox,
    profile::{self, id_ok},
    quarantine, random,
    rtc::Rtc,
    transport::{Endpoint, Ws},
    Duration, Event, Peer, Res, Route, V,
};
use futures_util::{SinkExt, StreamExt};
use std::{collections::BTreeMap, sync::Arc};
use tokio::{
    sync::{mpsc, oneshot},
    time::{sleep_until, timeout, Instant},
};
use tokio_tungstenite::tungstenite::Message;

type Reply = oneshot::Sender<Res<()>>;
type InviteReply = oneshot::Sender<Res<V>>;
pub(crate) enum Command {
    Admin(V, Reply),
    Invite(String, String, InviteReply),
}
pub(crate) struct Gateway {
    commands: mpsc::Sender<Command>,
    out: Outbox,
}
impl Gateway {
    pub(crate) fn new() -> (Self, mpsc::Receiver<Command>) {
        let (tx, rx) = mpsc::channel(16);
        (
            Self {
                commands: tx,
                out: Outbox::default(),
            },
            rx,
        )
    }
    pub(crate) async fn admin(&self, packet: V) -> Res<()> {
        let (tx, rx) = oneshot::channel();
        self.commands
            .try_send(Command::Admin(packet, tx))
            .map_err(|_| "公网配置操作繁忙")?;
        timeout(Duration::from_secs(15), rx)
            .await
            .map_err(|_| "公网设置等待超时")?
            .map_err(|_| "公网连接已变化")?
    }
    pub(crate) async fn invite(&self, id: &str, public: &str) -> Res<V> {
        let (tx, rx) = oneshot::channel();
        self.commands
            .try_send(Command::Invite(id.into(), public.into(), tx))
            .map_err(|_| "公网邀请繁忙")?;
        timeout(Duration::from_secs(3), rx)
            .await
            .map_err(|_| "公网邀请超时")?
            .map_err(|_| "公网连接已失效")?
    }
    pub(crate) async fn admit(&self, hub: &Hub, peer: &Peer, packet: V) -> Res<()> {
        self.out.admit(hub, peer, packet).await
    }
}

async fn write(socket: &mut Ws, wire: Message) -> Res<()> {
    timeout(Duration::from_secs(20), socket.send(wire))
        .await
        .map_err(|_| "公网发送超时")?
        .map_err(|_| "中继连接已关闭".into())
}
async fn send(socket: &mut Ws, packet: V) -> Res<()> {
    write(socket, Message::text(packet.to_string())).await
}

async fn connect(hub: &Hub) -> Res<(Ws, V)> {
    let cfg = hub.profile.data();
    let endpoint = Endpoint::parse(&cfg.gateway_url, hub.loopback).await?;
    let mut socket = endpoint.open().await?;
    let mut auth = json!({"type":"gateway_auth","role":"bridge","protocol":1,
        "pairingId":cfg.pair,"deviceId":cfg.device,"devicePublicKey":cfg.public,"lastReceivedSeq":cfg.last_seq});
    if !cfg.session.is_empty() {
        auth["sessionToken"] = json!(cfg.session.as_str());
    } else if !cfg.credential.is_empty() {
        auth["deviceCredential"] = json!(cfg.credential.as_str());
    } else {
        auth["token"] = json!(cfg.gateway_token.as_str());
    }
    send(&mut socket, auth).await?;
    let ready = timeout(Duration::from_secs(10), async {
        loop {
            match socket.next().await {
                Some(Ok(Message::Text(raw))) => {
                    let v: V = serde_json::from_str(&raw).map_err(|_| "网关握手失败")?;
                    if v["type"] != "gateway_ready"
                        || v.get("pairingId").is_some_and(|id| id != &cfg.pair)
                        || v.get("deviceId").is_some_and(|id| id != &cfg.device)
                        || v.get("protocol").is_some_and(|p| p != 1)
                    {
                        return Err("公网握手标识不一致".into());
                    }
                    return Ok(v);
                }
                Some(Ok(Message::Ping(data))) => write(&mut socket, Message::Pong(data)).await?,
                Some(Ok(Message::Close(Some(c)))) if u16::from(c.code) == 4001 => {
                    // A connection timeout, server restart or bad certificate
                    // must never clear the session and fall back to bootstrap.
                    if !cfg.session.is_empty() && !cfg.credential.is_empty() {
                        hub.profile.update(|data| {
                            if data.device == cfg.device
                                && data.session.as_str() == cfg.session.as_str()
                            {
                                data.session = profile::Protected::default();
                            }
                            Ok(())
                        })?;
                    }
                    return Err("公网认证被拒绝".to_string());
                }
                _ => return Err("公网连接未就绪".into()),
            }
        }
    })
    .await
    .map_err(|_| "公网认证超时")??;
    Ok((socket, ready))
}

fn online(hub: &Hub, ready: &V) -> Res<()> {
    let session = field(ready, "sessionToken");
    let credential = field(ready, "deviceCredential");
    if session.len() > 4096 || credential.len() > 4096 {
        return Err("网关返回凭据长度异常".into());
    }
    let known = ready["knownPeerDevices"].as_array();
    let d = hub.profile.data();
    if !session.is_empty() && session != d.session.as_str()
        || !credential.is_empty() && credential != d.credential.as_str()
        || known.is_some() && !d.initialized
    {
        hub.profile.update(|c| {
            if !session.is_empty() {
                c.session.set(session)?;
            }
            if !credential.is_empty() {
                c.credential.set(credential)?;
            }
            if known.is_some() {
                // Never adopt an unverified relay key. A legacy pin is retained
                // for the UI but requires a local verification before use.
                c.initialized = true;
            }
            Ok(())
        })?;
    }
    let mut devices = BTreeMap::new();
    let mut conflict = false;
    for peer in known.into_iter().flatten() {
        let id = field(peer, "deviceId");
        if !id_ok(id) || d.revoked.contains(id) {
            continue;
        }
        let key = field(peer, "publicKey");
        if d.pins
            .get(id)
            .is_some_and(|pin| !key.is_empty() && pin != key)
        {
            conflict = true;
        }
        devices.insert(id.to_string(), safe_label(field(peer, "displayName")));
    }
    let active = ready["peerDevices"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(V::as_str)
        .filter(|id| id_ok(id) && !d.revoked.contains(*id))
        .map(String::from)
        .collect();
    {
        let mut state = hub.state();
        state.connected = true;
        state.devices = devices;
        state.online = active;
        state.invite = ready["lanPairingInvite"] == true;
    }
    hub.gateway
        .out
        .reconnect(ready["orderedSendWindow"].as_u64().unwrap_or(1));
    hub.notice("gateway_connected", "公网 Gateway 已连接");
    if conflict {
        hub.notice("error", "公网设备指纹不一致，拒绝更新");
    }
    Ok(())
}
fn safe_label(name: &str) -> String {
    if profile::label(name) {
        name.trim().to_owned()
    } else {
        String::new()
    }
}

fn offline(hub: &Hub) {
    {
        let mut state = hub.state();
        state.connected = false;
        state.invite = false;
        state.online.clear();
    }
    hub.gateway.out.resume();
    hub.close_where(4003, |p| p.route != Route::Lan);
}
fn configure(hub: &Hub, packet: &V) -> Res<()> {
    let disable = packet["type"] == "gateway_disable";
    let (url, pair, token) = if disable {
        ("", "", "")
    } else {
        (
            field(packet, "url").trim(),
            field(packet, "pairingId").trim(),
            field(packet, "token").trim(),
        )
    };
    if !disable {
        let normalized = normalize_gateway_url(url)?;
        if normalized.is_empty()
            || hub.loopback
                && !["ws://127.0.0.1:", "wss://127.0.0.1:"]
                    .iter()
                    .any(|p| normalized.starts_with(p))
            || !hub.loopback && !normalized.starts_with("wss://")
        {
            return Err("不能使用此网关地址".into());
        }
    }
    hub.profile.update(|d| {
        d.configure(
            url.to_string(),
            pair.to_string(),
            token,
            packet["confirmed"] == true,
        )
    })?;
    offline(hub);
    hub.state().devices.clear();
    hub.gateway.out.reset();
    hub.notice(
        "gateway_disconnected",
        if disable {
            "已关闭公网连接"
        } else {
            "公网配置已更新，正在重新连接"
        },
    );
    Ok(())
}

struct Question {
    device: String,
    public: String,
    expires: u64,
}
struct Management {
    target: String,
    reply: Option<Reply>,
    deadline: Instant,
    retry: bool,
}
struct Control {
    questions: BTreeMap<String, Question>,
    invitation: Option<(String, InviteReply)>,
    management: Option<Management>,
    rtc: Rtc,
}
fn manage_command(packet: &V) -> bool {
    matches!(
        field(packet, "type"),
        "gateway_disable" | "gateway_configure"
    )
}
impl Control {
    fn new() -> Self {
        Self {
            questions: BTreeMap::new(),
            invitation: None,
            management: None,
            rtc: Rtc::default(),
        }
    }

    async fn command(&mut self, hub: &Arc<Hub>, socket: &mut Ws, cmd: Command) -> Res<bool> {
        let (packet, done) = match cmd {
            Command::Invite(id, public, reply) => {
                if reply.is_closed()
                    || !hub.state().invite
                    || self
                        .invitation
                        .as_ref()
                        .is_some_and(|(_, r)| !r.is_closed())
                {
                    let _ = reply.send(Err("邀请不可用".into()));
                } else {
                    send(socket,json!({"type":"gateway_pairing_create","pairingProtocol":2,"lanRequestId":id,"lanPublicKey":public})).await?;
                    self.invitation = Some((id, reply));
                }
                return Ok(false);
            }
            Command::Admin(packet, done) => (packet, done),
        };
        if done.is_closed() {
            return Ok(false);
        }
        if manage_command(&packet) {
            let res = configure(hub, &packet);
            let changed = res.is_ok();
            let _ = done.send(res);
            return Ok(changed);
        }
        match field(&packet, "type") {
            "gateway_pairing_create" => {
                send(
                    socket,
                    json!({"type":"gateway_pairing_create","pairingProtocol":2}),
                )
                .await?;
            }
            "gateway_pairing_decision" => {
                let request = field(&packet, "requestId");
                let Some(submitted) = self.questions.remove(request) else {
                    let _ = done.send(Err("配对请求已处理或失效".into()));
                    return Ok(false);
                };
                let approved = packet["approved"] == true;
                if approved {
                    let id = field(&packet, "deviceId");
                    let key = field(&packet, "publicKey");
                    if id != submitted.device
                        || key != submitted.public
                        || submitted.expires <= now()
                    {
                        let _ = done.send(Err("设备信息变化或已过期".into()));
                        return Ok(false);
                    }
                    let result = hub.profile.update(|d| {
                        if d.pins.get(id).is_some_and(|k| k != key)
                            || d.verified.get(id).is_some_and(|k| k != key)
                        {
                            return Err("设备公钥发生变化，请使用新的设备标识重新配对".into());
                        }
                        d.pins.insert(id.to_owned(), key.to_owned());
                        d.verified.insert(id.to_owned(), key.to_owned());
                        d.revoked.remove(id);
                        d.initialized = true;
                        Ok(())
                    });
                    if result.is_err() {
                        let _ = done.send(result);
                        return Ok(false);
                    }
                }
                send(
                    socket,
                    json!({"type":"gateway_pairing_decision","requestId":request,
                    "approved":approved,"verificationProtocol":2}),
                )
                .await?;
            }
            "remove_phone" => {
                let id = field(&packet, "deviceId");
                if self.management.is_some() || !id_ok(id) || id == hub.profile.data().device {
                    let _ = done.send(Err("已有设备操作或设备编号无效".into()));
                    return Ok(false);
                }
                hub.gateway.out.pause(id);
                send(
                    socket,
                    json!({"type":"gateway_device_revoke","deviceId":id}),
                )
                .await?;
                self.management = Some(Management {
                    target: id.into(),
                    reply: Some(done),
                    deadline: Instant::now() + Duration::from_secs(5),
                    retry: true,
                });
                return Ok(false);
            }
            _ => {
                let _ = done.send(Err("无效的公网命令".into()));
                return Ok(false);
            }
        }
        let _ = done.send(Ok(()));
        Ok(false)
    }
    async fn timeout(&mut self, socket: &mut Ws) -> Res<()> {
        if let Some(m) = &mut self.management {
            if m.retry {
                m.retry = false;
                send(socket, json!({"type":"gateway_device_list"})).await?;
                m.deadline = Instant::now() + Duration::from_secs(5);
            } else {
                if let Some(done) = m.reply.take() {
                    let _ = done.send(Err("未确认撤销，请核对连接".into()));
                }
                // Don't accept an uncorrelated late list as confirmation of a
                // subsequent operation on this socket.
                return Err("公网设备管理超时".into());
            }
        }
        Ok(())
    }

    async fn devices(&mut self, hub: &Hub, msg: &V) -> Res<()> {
        let mut seen = BTreeMap::new();
        let Some(list) = msg["devices"].as_array() else {
            return Ok(());
        };
        for entry in list {
            let id = field(entry, "deviceId");
            if !id_ok(id) || entry.get("role").is_some_and(|r| r != "phone") {
                return Ok(());
            }
            seen.insert(id.to_owned(), safe_label(field(entry, "displayName")));
        }
        if let Some(check) = self.management.take() {
            let device = check.target;
            let absent = !seen.contains_key(&device);
            if absent {
                // A presence snapshot alone is never proof of revocation.
                hub.gateway.out.forget(&device);
                self.rtc.drop_device(&device);
                if check.reply.is_some() {
                    let result = hub.profile.update(|d| {
                        d.revoked.insert(device.clone());
                        Ok(())
                    });
                    hub.close_where(4003, |p| p.device_id == device);
                    if let Err(err) = result {
                        hub.notice("error", "公网已撤销但本机记录保存失败");
                        return Err(err);
                    }
                } else {
                    hub.close_where(4003, |p| p.route != Route::Lan && p.device_id == device);
                    hub.notice("server", "该设备已不在网关配对列表，已停止发送积压数据");
                }
            }
            hub.gateway.out.resume();
            if let Some(reply) = check.reply {
                let _ = reply.send(if absent {
                    Ok(())
                } else {
                    Err("网关尚未确认移除设备".into())
                });
            }
        }
        hub.state().devices = seen;
        hub.notice("devices_changed", "公网设备列表已更新");
        Ok(())
    }
    async fn pairing(&mut self, hub: &Hub, socket: &mut Ws, msg: &V) -> Res<()> {
        match field(msg, "type") {
            "gateway_pairing_created" => {
                let id = field(msg, "lanRequestId");
                if !id.is_empty() {
                    if self.invitation.as_ref().is_some_and(|(k, _)| k == id) {
                        let (_, reply) = self.invitation.take().unwrap();
                        let _ = reply.send(Ok(msg.clone()));
                    }
                    return Ok(());
                }
                let cfg = hub.profile.data();
                let address = normalize_gateway_url(&cfg.gateway_url)?;
                let url = escape(&format!("{address}?pair=1"));
                let session = field(msg, "sessionId");
                let secret = field(msg, "secret");
                let expires = msg["expiresAt"].as_u64().unwrap_or(0);
                if msg["pairingProtocol"] != 2
                    || session.is_empty()
                    || session.len() > 256
                    || secret.is_empty()
                    || secret.len() > 512
                    || expires <= now()
                    || expires > now() + 300
                {
                    return Ok(());
                }
                let uri = format!(
                    "starly://public-pair?v=2&url={url}&session={}&secret={}&expires={expires}",
                    escape(session),
                    escape(secret)
                );
                hub.emit(Event::Status(json!({"type":"gateway_pairing_created","code":field(msg,"code"),"sessionId":session,
                    "secret":secret,"expiresAt":expires,"pairingUri":uri}))).await?;
            }
            "gateway_pairing_request" => {
                let id = field(msg, "phoneDeviceId");
                let key = field(msg, "phonePublicKey");
                let request = field(msg, "requestId");
                let expires = msg["expiresAt"].as_u64().unwrap_or(0);
                let label = safe_label(field(msg, "phoneName"));
                self.questions.retain(|_, q| q.expires > now());
                if msg["pairingProtocol"] != 2
                    || !id_ok(id)
                    || !id_ok(request)
                    || crypto::public(key).is_err()
                    || self.questions.len() >= 16
                    || self.questions.contains_key(request)
                    || expires <= now()
                    || expires > now() + 300
                {
                    if id_ok(request) {
                        send(socket,json!({"type":"gateway_pairing_decision","approved":false,"requestId":request,"verificationProtocol":2})).await?;
                    }
                    hub.notice("error", "收到无效或过期的公网配对请求");
                    return Ok(());
                }
                let bridge = crypto::fingerprint(&hub.profile.data().public)?;
                let phone = crypto::fingerprint(key)?;
                self.questions.insert(
                    request.into(),
                    Question {
                        device: id.into(),
                        public: key.into(),
                        expires,
                    },
                );
                hub.emit(Event::Status(json!({"type":"gateway_pairing_request","requestId":request,"deviceId":id,
                   "phoneDeviceId":id,"phonePublicKey":key,"publicKey":key,"deviceFingerprint":phone,
                   "phoneName":label,"bridgeFingerprint":bridge,"expiresAt":expires}))).await?;
            }
            "gateway_pairing_approved" => {
                let id = field(msg, "phoneDeviceId");
                if hub.profile.data().verified(id) {
                    hub.state()
                        .devices
                        .insert(id.into(), safe_label(field(msg, "phoneName")));
                    hub.notice("gateway_pairing_approved", "手机已通过公网安全配对");
                }
            }
            _ => (),
        }
        Ok(())
    }
}

struct Wire {
    ctl: Control,
    keys: BTreeMap<String, Session>,
}
impl Wire {
    fn new() -> Self {
        Self {
            ctl: Control::new(),
            keys: BTreeMap::new(),
        }
    }
    fn decrypt(
        &mut self,
        d: &profile::Data,
        id: &str,
        public: &str,
        payload: &V,
    ) -> Result<(V, u64), &'static str> {
        if !id_ok(id) || !d.verified(id) {
            return Err("UnknownPeerKeyError");
        }
        let pin = &d.verified[id];
        if !public.is_empty() && public != pin {
            return Err("PeerKeyChangedError");
        }
        if !self.keys.get(id).is_some_and(|s| &s.pin == pin) {
            if self.keys.len() >= 64 {
                self.keys.clear();
            }
            let key = crypto::private(d.private.as_str()).map_err(|_| "InvalidIdentity")?;
            let cipher =
                Session::new(&d.device, &key, id, pin, &d.pair).map_err(|_| "InvalidIdentity")?;
            self.keys.insert(id.to_string(), cipher);
        }
        self.keys[id].open(payload, d.received.get(id).copied().unwrap_or_default())
    }
    async fn deliver(&mut self, hub: &Arc<Hub>, msg: &V) -> Res<u64> {
        let cfg = hub.profile.data();
        let seq = msg["seq"]
            .as_u64()
            .filter(|n| *n > 0 && *n <= i64::MAX as u64)
            .ok_or("网关未提供有效序号")?;
        if seq <= cfg.last_seq {
            return Ok(seq);
        }
        let id = field(msg, "fromDeviceId");
        let checkpoint = |counter: Option<u64>| -> Res<()> {
            hub.profile.update(|d| {
                if d.device != cfg.device || d.pair != cfg.pair || d.last_seq != cfg.last_seq {
                    return Err("公网接收游标已变化".into());
                }
                if let Some(n) = counter {
                    if !d.verified(id) || d.received.get(id).is_some_and(|prev| *prev >= n) {
                        return Err("设备状态或计数发生变化".into());
                    }
                    d.received.insert(id.to_owned(), n);
                }
                d.last_seq = seq;
                Ok(())
            })
        };
        if cfg.revoked.contains(id) {
            checkpoint(None)?;
            return Ok(seq);
        }
        let decrypted = self.decrypt(&cfg, id, field(msg, "fromDevicePublicKey"), &msg["payload"]);
        let (packet, counter) = match decrypted {
            Ok(result) => result,
            Err("ReplayMessageError") => {
                checkpoint(None)?;
                return Ok(seq);
            }
            Err(reason) => {
                // Keep encrypted evidence before advancing the relay cursor.
                // Do not consume the authenticated sender's counter on failure.
                quarantine::record(
                    hub.profile.root(),
                    &cfg.pair,
                    &cfg.device,
                    seq,
                    id,
                    &msg["payload"],
                    reason,
                )?;
                checkpoint(None)?;
                hub.notice("error", "公网消息校验失败，已隔离且未执行");
                return Ok(seq);
            }
        };
        let peer = if let Some(active) = hub.gateway_peer(id) {
            active
        } else {
            let (peer, _) = hub
                .register(id.to_owned(), Route::Gateway, None, None)
                .await?;
            hub.state().online.insert(id.to_string());
            peer
        };
        let ty = field(&packet, "type");
        let deferred =
            matches!(ty, "codex_send" | "codex_image_send") && !field(&packet, "id").is_empty();
        if deferred {
            // Only durable idempotent original requests may cross a retry
            // boundary. Do not advance the receive cursor before the queue commit.
            let (request, done) = peer.with_receipt();
            hub.dispatch(request, packet).await?;
            if !matches!(timeout(Duration::from_secs(45), done).await, Ok(Ok(true))) {
                return Err("等待指令持久化，暂不确认网关收件".into());
            }
            checkpoint(Some(counter))?;
        } else {
            // Mutations without a durable request ID are never auto-replayed.
            checkpoint(Some(counter))?;
            if ty == "codex_webrtc_offer" {
                self.ctl.rtc.offer(hub.clone(), peer, packet).await;
            } else if ty != "gateway_move_request" {
                hub.dispatch(peer, packet).await?;
            }
        }
        Ok(seq)
    }
    async fn message(&mut self, hub: &Arc<Hub>, socket: &mut Ws, msg: &V) -> Res<()> {
        match field(msg, "type") {
            "gateway_message" => {
                let seq = self.deliver(hub, msg).await?;
                send(socket, json!({"type":"gateway_ack","seq":seq})).await?;
            }
            "gateway_accepted" => hub.gateway.out.accepted(field(msg, "clientMessageId")),
            "gateway_devices" => self.ctl.devices(hub, msg).await?,
            "gateway_presence" if msg["role"] == "phone" => {
                let id = field(msg, "deviceId");
                let cfg = hub.profile.data();
                if !id_ok(id) || cfg.revoked.contains(id) {
                    return Ok(());
                }
                let key = field(msg, "devicePublicKey");
                if msg["online"] == true {
                    if !key.is_empty() && cfg.pins.get(id).is_some_and(|p| p != key) {
                        hub.notice("error", "设备公钥变化，未接入");
                        hub.close_where(4003, |p| p.device_id == id && p.route != Route::Lan);
                        self.ctl.rtc.drop_device(id);
                        return Ok(());
                    }
                    hub.state().online.insert(id.into());
                } else {
                    hub.state().online.remove(id);
                    self.ctl.rtc.drop_device(id);
                    hub.close_where(1000, |p| p.device_id == id && p.route != Route::Lan);
                }
                hub.notice("devices_changed", "公网设备在线状态变化");
            }
            "gateway_turn_credentials" | "gateway_turn_unavailable" => {
                self.ctl.rtc.credentials(msg)
            }
            "gateway_error" => {
                let id = field(msg, "clientMessageId");
                let message = field(msg, "message");
                if field(msg, "code") == "rate_limited"
                    || message.to_ascii_lowercase().contains("rate limit")
                {
                    hub.gateway
                        .out
                        .limited(id, msg["retryAfterMs"].as_u64().unwrap_or(3000));
                    hub.notice("server", "公网限速，等待按顺序重试");
                } else if message == "target device is not paired" && self.ctl.management.is_none()
                {
                    if let Some(target) = hub.gateway.out.inflight_target(id) {
                        send(socket, json!({"type":"gateway_device_list"})).await?;
                        self.ctl.management = Some(Management {
                            target,
                            reply: None,
                            deadline: Instant::now() + Duration::from_secs(5),
                            retry: false,
                        });
                    }
                } else {
                    hub.notice("error", "网关未接受请求");
                }
            }
            t if t.starts_with("gateway_pairing_") => self.ctl.pairing(hub, socket, msg).await?,
            _ => (),
        }
        Ok(())
    }

    async fn serve(
        &mut self,
        hub: &Arc<Hub>,
        socket: &mut Ws,
        commands: &mut mpsc::Receiver<Command>,
        ready: V,
    ) -> Res<()> {
        online(hub, &ready)?;
        if ready["turnEnabled"] == true && self.ctl.rtc.enabled() {
            send(socket, json!({"type":"gateway_turn_request"})).await?;
        }
        let mut ping = Instant::now() + Duration::from_secs(20);
        let mut missed = false;
        loop {
            while let Some(frame) = hub.gateway.out.take() {
                write(socket, Message::Text(frame)).await?;
            }
            let management = self
                .ctl
                .management
                .as_ref()
                .map(|x| x.deadline)
                .unwrap_or_else(|| Instant::now() + Duration::from_secs(90));
            tokio::select! {
                _=hub.gateway.out.wake.notified()=>(),
                _=sleep_until(hub.gateway.out.deadline())=>(),
                _=sleep_until(management)=>self.ctl.timeout(socket).await?,
                _=sleep_until(ping)=>{
                    if missed{return Err("公网心跳超时".into());}
                    write(socket,Message::Ping(Vec::new().into())).await?;
                    missed=true;ping=Instant::now()+Duration::from_secs(20);
                }
                _=sleep_until(self.ctl.rtc.refresh())=>{
                    if self.ctl.rtc.refresh_due(){send(socket,json!({"type":"gateway_turn_request"})).await?;}
                }
                cmd=commands.recv()=>{
                    let Some(cmd)=cmd else{return Ok(());};
                    if self.ctl.command(hub,socket,cmd).await?{return Ok(());}
                }
                event=socket.next()=>match event{
                    Some(Ok(Message::Text(raw)))=>{
                        if let Ok(msg)=serde_json::from_str::<V>(&raw){
                            if msg.is_object(){self.message(hub,socket,&msg).await?;}
                        }
                    }
                    Some(Ok(Message::Pong(_)))=>missed=false,
                    Some(Ok(Message::Ping(data)))=>write(socket,Message::Pong(data)).await?,
                    Some(Ok(Message::Close(Some(c)))) if u16::from(c.code)==4001=>{
                        let d=hub.profile.data();
                        if !d.session.is_empty()&&!d.credential.is_empty(){
                            hub.profile.update(|cfg|{cfg.session=profile::Protected::default();Ok(())})?;
                        }
                        return Err("公网认证过期，正在重新连接".into());
                    }
                    Some(Ok(Message::Binary(_)))=>continue,
                    _=>return Err("公网 Gateway 已断开，正在重连".into())
                }
            }
        }
    }
}

fn offline_command(hub: &Hub, cmd: Command) -> bool {
    match cmd {
        Command::Admin(msg, done) if manage_command(&msg) && !done.is_closed() => {
            let result = configure(hub, &msg);
            let applied = result.is_ok();
            let _ = done.send(result);
            applied
        }
        Command::Admin(_, done) => {
            let _ = done.send(Err("公网服务未连接".into()));
            false
        }
        Command::Invite(_, _, done) => {
            let _ = done.send(Err("公网邀请不可用".into()));
            false
        }
    }
}
pub(crate) async fn run(hub: Arc<Hub>, mut commands: mpsc::Receiver<Command>) {
    let mut delay = 1u64;
    'reconnect: loop {
        if hub.stopped() {
            break;
        }
        if hub.profile.data().gateway_url.is_empty() {
            tokio::select! {
                _=hub.stopping()=>break,
                cmd=commands.recv()=>{let Some(cmd)=cmd else{break;};offline_command(&hub,cmd);}
            }
            continue;
        }
        let opening = connect(&hub);
        tokio::pin!(opening);
        let established = loop {
            tokio::select! {
                _=hub.stopping()=>break 'reconnect,
                cmd=commands.recv()=>{
                    let Some(cmd)=cmd else{break 'reconnect;};
                    if offline_command(&hub,cmd){continue 'reconnect;}
                }
                result=&mut opening=>break result,
            }
        };
        match established {
            Ok((mut socket, ready)) => {
                delay = 1;
                let mut wire = Wire::new();
                let result = tokio::select! {
                    _=hub.stopping()=>Ok(()),
                    res=wire.serve(&hub,&mut socket,&mut commands,ready)=>res,
                };
                offline(&hub);
                wire.ctl.rtc.shutdown().await;
                let _ = timeout(Duration::from_secs(1), socket.close(None)).await;
                match result {
                    Ok(()) => continue,
                    Err(err) => hub.notice("gateway_disconnected", &err),
                }
            }
            Err(err) => hub.notice("gateway_disconnected", &err),
        }
        let noise =
            u16::from_le_bytes(random().unwrap_or_default()) as u64 % (delay * 250).min(1000);
        let retry = Instant::now() + Duration::from_millis(delay * 1000 + noise);
        loop {
            tokio::select! {
                _=hub.stopping()=>break 'reconnect,
                cmd=commands.recv()=>{
                    let Some(cmd)=cmd else{break 'reconnect;};
                    if offline_command(&hub,cmd){delay=1;continue 'reconnect;}
                }
                _=sleep_until(retry)=>break
            }
        }
        delay = (delay * 2).min(30);
    }
    offline(&hub);
}
