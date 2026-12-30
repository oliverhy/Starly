//! Starly LAN bootstrap v1 and WebSocket transport, including the encrypted
//! one-time LAN-to-public invitation and authenticated endpoint move.
use crate::{
    crypto::{self, Session},
    field,
    hub::{host_for, Hub},
    json,
    profile::{self, lan_id},
    rid, transport, Duration, Res, Route, V,
};
use futures_util::{SinkExt, StreamExt};
use percent_encoding::percent_decode_str;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    net::{Ipv4Addr, SocketAddr},
    sync::Arc,
};
use subtle::ConstantTimeEq;
use tokio::{
    net::{TcpListener, TcpStream, UdpSocket},
    sync::{mpsc, Semaphore},
    task::JoinSet,
    time::{interval_at, timeout, Instant, MissedTickBehavior},
};
use tokio_tungstenite::{
    accept_hdr_async_with_config,
    tungstenite::{
        handshake::server::{Request, Response},
        protocol::{frame::coding::CloseCode, CloseFrame},
        Message,
    },
};
const PING: Duration = Duration::from_secs(20);

fn allowed(addr: SocketAddr, loopback: bool) -> Option<Ipv4Addr> {
    match addr.ip() {
        std::net::IpAddr::V4(x)
            if x.is_loopback() || !loopback && (x.is_private() || x.is_link_local()) =>
        {
            Some(x)
        }
        _ => None,
    }
}
fn query_value(query: &str, wanted: &str) -> String {
    for kv in query.split('&') {
        if let Some((key, value)) = kv.split_once('=') {
            if key == wanted {
                return percent_decode_str(value)
                    .decode_utf8()
                    .unwrap_or_default()
                    .to_string();
            }
        }
    }
    String::new()
}
fn rate_limited(ty: &str) -> bool {
    matches!(
        ty,
        "input"
            | "enter"
            | "ping"
            | "codex_question_seen"
            | "codex_snapshot_request"
            | "codex_metrics_request"
            | "codex_prediction_request"
            | "codex_queue_snapshot_request"
            | "codex_queue_receipt_request"
            | "codex_queue_cancel"
            | "codex_queue_retry"
            | "codex_queue_continue"
            | "codex_queue_steer"
            | "codex_queue_edit"
            | "codex_native_settings_get"
            | "codex_native_settings_apply"
            | "codex_queued_settings_get"
            | "codex_queued_settings_apply"
            | "codex_thread_request"
            | "codex_resource_request"
            | "codex_activity_detail_request"
            | "codex_image_send"
            | "codex_send"
            | "codex_create"
            | "codex_interrupt"
            | "codex_approval_decision"
            | "codex_user_input"
            | "codex_archive"
            | "codex_rename"
            | "codex_goal_update"
    )
}
pub(crate) fn session_id(id: &str) -> bool {
    id.len() == 32
        && id
            .bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}
fn can_move(hub: &Hub, id: &str) -> bool {
    let data = hub.profile.data();
    let source = &data.gateway_migration_from;
    let dest = &data.gateway_url;
    !source.is_empty()
        && source != dest
        && source.starts_with("wss://")
        && dest.starts_with("wss://")
        && lan_id(id)
        && data.verified(id)
        && !data.credential.is_empty()
        && hub.state().connected
        && transport::normalize_gateway_url(source).is_ok_and(|s| s == *source)
        && transport::normalize_gateway_url(dest).is_ok_and(|s| s == *dest)
}
fn movement(hub: &Hub, id: &str, challenge: &str) -> Res<V> {
    if !session_id(challenge) || !can_move(hub, id) {
        return Err("未启用网关迁移".into());
    }
    let data = hub.profile.data();
    let private = crypto::private(data.private.as_str())?;
    let crypto = Session::new(
        &data.device,
        &private,
        id,
        data.verified.get(id).ok_or("未知设备")?,
        &format!("starly-lan-endpoint-v1:{challenge}"),
    )?;
    let sealed = crypto.seal(
        &json!({"type":"gateway_move","challenge":challenge,"pairingId":data.pair,
            "phoneId":id,"fromUrl":data.gateway_migration_from,"url":data.gateway_url}),
        1,
    )?;
    Ok(json!({"type":"gateway_move","sealed":sealed}))
}

fn close(code: u16, reason: &'static str) -> Message {
    Message::Close(Some(CloseFrame {
        code: CloseCode::from(code),
        reason: reason.into(),
    }))
}
pub(crate) async fn run(hub: Arc<Hub>, listener: TcpListener) {
    let slots = Arc::new(Semaphore::new(32));
    let mut clients = JoinSet::new();
    loop {
        tokio::select! {
            _=hub.stopping()=>break,
            Some(_)=clients.join_next(),if !clients.is_empty()=>(),
            accepted=listener.accept()=>{
                let Ok((socket,addr))=accepted else{
                    hub.notice("error","局域网监听短暂中断");
                    tokio::time::sleep(Duration::from_millis(200)).await;
                    continue;
                };
                if allowed(addr,hub.loopback).is_none(){continue;}
                let Ok(permit)=slots.clone().try_acquire_owned() else{continue;};
                let h=hub.clone();
                clients.spawn(async move{
                    let _guard=permit;
                    tokio::select!{_=h.stopping()=>(),_=serve(h.clone(),socket,addr)=>()}
                });
            }
        }
    }
    clients.shutdown().await;
}

// HarmonyOS native WebSocket clients supply a same-server Origin even though
// ArkTS has not set one. Accept only a single exact bound destination address,
// never an arbitrary Host value, DNS suffix or cross-origin browser request.
fn local_origin(req: &Request, local: SocketAddr) -> bool {
    let mut values = req.headers().get_all("origin").iter();
    let Some(first) = values.next() else {
        return true;
    };
    if values.next().is_some() {
        return false;
    }
    let Ok(value) = first.to_str() else {
        return false;
    };
    value == format!("http://{}", local.ip()) || value == format!("http://{local}")
}

async fn serve(hub: Arc<Hub>, tcp: TcpStream, remote: SocketAddr) -> Res<()> {
    let _ = tcp.set_nodelay(true);
    let local = tcp.local_addr().map_err(|_| "无法确定本地连接地址")?;
    let mut params = String::new();
    let mut origin_ok = false;
    let mut ws = timeout(
        Duration::from_secs(6),
        accept_hdr_async_with_config(
            tcp,
            |request: &Request, response: Response| {
                params = request.uri().query().unwrap_or("").to_string();
                origin_ok = local_origin(request, local);
                Ok(response)
            },
            Some(transport::bounds()),
        ),
    )
    .await
    .map_err(|_| "握手超时")?
    .map_err(|_| "握手失败")?;
    let provided = query_value(&params, "token");
    let config = hub.profile.data();
    if !origin_ok || !bool::from(provided.as_bytes().ct_eq(config.token.as_str().as_bytes())) {
        let _ = timeout(PING, ws.send(close(4001, "invalid token"))).await;
        hub.notice("error", "已拒绝无效的局域网配对请求");
        return Ok(());
    }
    let phone = query_value(&params, "deviceId");
    let device = if lan_id(phone.trim()) {
        phone.trim().to_string()
    } else {
        remote.to_string()
    };
    if config.revoked.contains(&device) {
        let _ = timeout(PING, ws.send(close(4003, "pairing revoked"))).await;
        return Ok(());
    }
    let mut allow_move = can_move(&hub, &device);
    let hello = json!({"type":"hello","gatewayMove":allow_move,"imageBatchLimit":9,"computer":hub.computer,
        "version":"2.0.0","syncProtocol":2,"readLanes":1,"threadReadControl":1,"resourceReadControl":1,
        "codexMetrics":true,"nativeSettings":u8::from(!hub.loopback),"codexPrediction":!hub.loopback,
        "dshProtocol":u8::from(!hub.loopback),"dshHost":config.device});
    if !matches!(
        timeout(PING, ws.send(Message::text(hello.to_string()))).await,
        Ok(Ok(()))
    ) {
        return Ok(());
    }
    let (tx, mut rx) = mpsc::channel(48);
    let (peer, mut closed) = hub
        .register(device, Route::Lan, Some(tx), Some(&provided))
        .await?;
    if config.token.as_str() != hub.profile.data().token.as_str() {
        hub.retire(&peer);
        return Ok(());
    }
    drop(config);
    let mut tick = interval_at(Instant::now() + PING, PING);
    tick.set_missed_tick_behavior(MissedTickBehavior::Delay);
    let mut ping_pending = false;
    let mut recent: HashMap<String, Instant> = HashMap::new();
    loop {
        let response = tokio::select! {
            _=closed.changed()=>{
                let code=*closed.borrow();
                let _=timeout(Duration::from_secs(2),ws.send(close(code,"connection retired"))).await;
                break;
            }
            _=tick.tick()=>{
                if ping_pending{break;}
                ping_pending=true;
                Message::Ping(Vec::new().into())
            }
            item=rx.recv()=>{
                let Some(item)=item else{break;};
                if !hub.current(&peer){break;}
                Message::text(item.wire)
            }
            next=ws.next()=>{
                let text=match next {
                    Some(Ok(Message::Text(text)))=>text,
                    Some(Ok(Message::Pong(_)))=>{ping_pending=false;continue;}
                    Some(Ok(Message::Ping(data)))=>{
                        if !matches!(timeout(PING,ws.send(Message::Pong(data))).await,Ok(Ok(()))){break;}
                        continue;
                    }
                    Some(Ok(Message::Binary(_)))=>{
                        let _=hub.send(&peer,json!({"type":"error","id":"","message":"不支持二进制消息"})).await;
                        continue;
                    }
                    _=>break
                };
                if !hub.current(&peer){break;}
                let packet=match serde_json::from_str::<V>(text.as_ref()){
                    Ok(p) if p.is_object()=>p,
                    _=>{
                        if hub.send(&peer,json!({"type":"error","id":"","message":"消息格式错误"})).await.is_err(){break;}
                        continue;
                    }
                };
                let ty=field(&packet,"type");
                let id=field(&packet,"id");
                if ty=="gateway_move_request"{
                    if allow_move{
                        allow_move=false;
                        if let Ok(reply)=movement(&hub,&peer.device_id,id){let _=hub.send(&peer,reply).await;}
                    }
                    continue;
                }
                if ty=="codex_webrtc_offer"{continue;}
                if rate_limited(ty){
                    let now=Instant::now();
                    if recent.get(ty).is_some_and(|v|now.duration_since(*v)<Duration::from_millis(120)){
                        if hub.send(&peer,json!({"type":"error","id":id,"operation":ty,"message":"操作过于频繁"})).await.is_err(){break;}
                        continue;
                    }
                    recent.insert(ty.into(),now);
                }
                if hub.dispatch(peer.clone(),packet).await.is_err(){break;}
                continue;
            }
        };
        if !matches!(timeout(PING, ws.send(response)).await, Ok(Ok(()))) {
            break;
        }
    }
    hub.retire(&peer);
    Ok(())
}

struct Voucher {
    issued: Instant,
    request: [u8; 32],
    reply: V,
}
type Key = (Ipv4Addr, String);
type Invitation = (Key, SocketAddr, Res<V>);

async fn answer(udp: &UdpSocket, addr: SocketAddr, reply: &V) {
    if let Ok(data) = serde_json::to_vec(reply) {
        if data.len() <= 4096 {
            let _ = udp.send_to(&data, addr).await;
        }
    }
}
async fn issue(hub: Arc<Hub>, public: String) -> Res<V> {
    let id = rid()?;
    let response = hub.gateway.invite(&id, &public).await?;
    let (key, ours) = crypto::identity()?;
    let cipher = Session::new(
        &format!("lan-invite-{id}"),
        &crypto::private(&key)?,
        "recipient",
        &public,
        "starly-lan-invite-v1",
    )?;
    let gateway = hub.profile.data();
    if !gateway.gateway_url.starts_with("wss://")
        || !hub.state().connected
        || response["lanRequestId"] != id
    {
        return Err("连接已变化".into());
    }
    let sealed=cipher.seal(&json!({"sessionId":response["sessionId"],"secret":response["secret"],
        "expiresAt":response["expiresAt"],"gatewayUrl":format!("{}?pair=1",transport::normalize_gateway_url(&gateway.gateway_url)?)}),1)?;
    Ok(json!({"publicInvite":sealed,"publicInviteKey":ours}))
}
pub(crate) async fn discover(hub: Arc<Hub>, socket: UdpSocket) {
    let mut failed: HashMap<Ipv4Addr, Vec<Instant>> = HashMap::new();
    let mut paired: HashMap<Key, Voucher> = HashMap::new();
    let mut buf = [0u8; 4097];
    let mut invitations: JoinSet<Invitation> = JoinSet::new();
    loop {
        let incoming = tokio::select! {
            _=hub.stopping()=>break,
            Some(invite)=invitations.join_next(),if !invitations.is_empty()=>{
                if let Ok((key,addr,result))=invite{
                    if let Some(entry)=paired.get_mut(&key){
                        if field(&entry.reply,"token")!=hub.profile.data().token.as_str(){continue;}
                        if let Some(obj)=entry.reply.as_object_mut(){
                            obj.remove("publicInvitePending");
                            if let Ok(V::Object(fields))=result{obj.extend(fields);}
                        }
                        answer(&socket,addr,&entry.reply).await;
                    }
                }
                continue;
            }
            incoming=socket.recv_from(&mut buf)=>incoming,
        };
        let Ok((n, addr)) = incoming else {
            tokio::time::sleep(Duration::from_millis(80)).await;
            continue;
        };
        if n > 4096 {
            continue;
        }
        let Some(ip) = allowed(addr, hub.loopback) else {
            continue;
        };
        let Ok(packet) = serde_json::from_slice::<V>(&buf[..n]) else {
            continue;
        };
        let nonce = field(&packet, "nonce");
        if packet["version"] != 1
            || nonce.is_empty()
            || nonce.len() > 64
            || nonce.chars().any(char::is_control)
        {
            continue;
        }
        let data = hub.profile.data();
        let host = host_for(ip).to_string();
        let mut reply = json!({"type":"starly_offer","version":1,"nonce":nonce,"computer":hub.computer,
            "deviceId":data.device,"host":host,"port":hub.port});
        if packet["type"] == "starly_discover" {
            reply["pairingPort"] = json!(hub.udp);
            answer(&socket, addr, &reply).await;
            continue;
        }
        if packet["type"] != "starly_pair" {
            continue;
        }
        let now = Instant::now();
        paired.retain(|_, v| {
            now.duration_since(v.issued) < Duration::from_secs(30)
                && field(&v.reply, "token") == data.token.as_str()
        });
        let key = (ip, nonce.to_string());
        let public = field(&packet, "lanPublicKey");
        let code = field(&packet, "code");
        let request: [u8; 32] = Sha256::new()
            .chain_update(code.as_bytes())
            .chain_update([0])
            .chain_update(public.as_bytes())
            .finalize()
            .into();
        if let Some(entry) = paired.get(&key) {
            if bool::from(entry.request.ct_eq(&request)) {
                answer(&socket, addr, &entry.reply).await;
            }
            continue;
        }
        failed.retain(|_, v| {
            v.retain(|t| now.duration_since(*t) < Duration::from_secs(60));
            !v.is_empty()
        });
        if !failed.contains_key(&ip) && failed.len() >= 1024 {
            continue;
        }
        let attempts = failed.entry(ip).or_default();
        let permitted = attempts.len() < 5;
        if !permitted || !bool::from(data.pairing_code.as_bytes().ct_eq(code.as_bytes())) {
            if permitted {
                attempts.push(now);
            }
            let error = if permitted {
                "配对码不正确"
            } else {
                "尝试次数过多，请一分钟后再试"
            };
            answer(
                &socket,
                addr,
                &json!({"type":"starly_pair_error","version":1,"nonce":nonce,"message":error}),
            )
            .await;
            if permitted {
                hub.notice("error", "收到错误的局域网配对码");
            }
            continue;
        }
        if paired.len() >= 64 {
            continue;
        }
        if hub
            .profile
            .update(|current| {
                if current.pairing_code != data.pairing_code
                    || current.token.as_str() != data.token.as_str()
                {
                    return Err("配对码已变更".into());
                }
                current.pairing_code = profile::code(&current.pairing_code)?;
                Ok(())
            })
            .is_err()
        {
            hub.notice("error", "配对码无法保存，未提供连接凭据");
            continue;
        }
        failed.remove(&ip);
        reply["type"] = json!("starly_paired");
        reply["token"] = json!(data.token.as_str());
        if public.len() == 60
            && crypto::public(public).is_ok()
            && data.gateway_url.starts_with("wss://")
            && hub.state().invite
            && invitations.is_empty()
        {
            reply["publicInvitePending"] = json!(true);
            let (h, who, pubkey) = (hub.clone(), key.clone(), public.to_owned());
            invitations.spawn(async move { (who, addr, issue(h, pubkey).await) });
        }
        answer(&socket, addr, &reply).await;
        paired.insert(
            key,
            Voucher {
                issued: now,
                request,
                reply,
            },
        );
        hub.notice("pairing_code_changed", "手机已通过六位码配对");
    }
    invitations.shutdown().await;
}
