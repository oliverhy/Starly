//! A local handle is separate from every authenticated phone. No wire packet
//! can be interpreted as a local configuration or desktop pairing decision.
use crate::{
    field,
    gateway::{self, Gateway},
    json, lan,
    profile::{self, id_ok, lan_id},
    transport, Duration, Event, Peer, Profile, Res, Route, FRAME, V,
};
use percent_encoding::{utf8_percent_encode, AsciiSet, NON_ALPHANUMERIC};
use std::{
    collections::{BTreeMap, BTreeSet},
    net::Ipv4Addr,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex, MutexGuard,
    },
};
use tokio::{
    net::{TcpListener, UdpSocket},
    sync::{mpsc, watch, OwnedSemaphorePermit, Semaphore},
    task::JoinSet,
    time::timeout,
};
use windows_sys::Win32::System::WindowsProgramming::GetComputerNameW;
const URL: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'-')
    .remove(b'.')
    .remove(b'_')
    .remove(b'~');
pub(crate) fn escape(v: &str) -> String {
    utf8_percent_encode(v, URL).to_string()
}
fn computer() -> String {
    let mut name = [0; 256];
    let mut length = name.len() as u32;
    // SAFETY: UTF16 output and size are valid and bounded by the array.
    if unsafe { GetComputerNameW(name.as_mut_ptr(), &mut length) } != 0 {
        String::from_utf16_lossy(&name[..length as usize])
    } else {
        "Starly PC".into()
    }
}
pub(crate) fn host_for(ip: Ipv4Addr) -> Ipv4Addr {
    if ip.is_loopback() {
        return Ipv4Addr::LOCALHOST;
    }
    // UDP connect without send: only ask Windows which local address routes to
    // this private LAN peer. No public DNS lookup or probe traffic.
    std::net::UdpSocket::bind((Ipv4Addr::UNSPECIFIED, 0))
        .and_then(|s| {
            s.connect((ip, 9))?;
            s.local_addr()
        })
        .ok()
        .and_then(|a| {
            if let std::net::IpAddr::V4(x) = a.ip() {
                Some(x)
            } else {
                None
            }
        })
        .unwrap_or(Ipv4Addr::LOCALHOST)
}
pub(crate) struct Outgoing {
    pub wire: String,
    _permit: OwnedSemaphorePermit,
}
struct Connection {
    peer: Peer,
    tx: Option<mpsc::Sender<Outgoing>>,
    close: watch::Sender<u16>,
    disconnect: Option<mpsc::OwnedPermit<Event>>,
}
#[derive(Default)]
pub(crate) struct State {
    peers: BTreeMap<u64, Connection>,
    pub devices: BTreeMap<String, String>,
    pub online: BTreeSet<String>,
    pub connected: bool,
    pub invite: bool,
}
pub(crate) struct Hub {
    pub profile: Profile,
    pub port: u16,
    pub udp: u16,
    pub loopback: bool,
    pub computer: String,
    pub gateway: Gateway,
    events: mpsc::Sender<Event>,
    stop: watch::Sender<bool>,
    shared: Mutex<State>,
    send_budget: Arc<Semaphore>,
    input_budget: Arc<Semaphore>,
    next: AtomicU64,
}
fn packet_cost(packet: &V) -> usize {
    let extra = match packet {
        V::String(v) => v.capacity(),
        V::Array(a) => a.iter().map(packet_cost).sum(),
        V::Object(o) => o
            .iter()
            .map(|(k, v)| 96 + k.capacity() + packet_cost(v))
            .sum(),
        _ => 0,
    };
    extra + size_of::<V>()
}
impl Hub {
    pub fn state(&self) -> MutexGuard<'_, State> {
        self.shared.lock().unwrap_or_else(|e| e.into_inner())
    }
    pub async fn stopping(&self) {
        let mut stop = self.stop.subscribe();
        let _ = stop.wait_for(|v| *v).await;
    }
    pub fn stopped(&self) -> bool {
        *self.stop.borrow()
    }
    pub fn status(&self, value: V) {
        let _ = self.events.try_send(Event::Status(value));
    }
    pub async fn emit(&self, event: Event) -> Res<()> {
        tokio::select! {
            _=self.stopping()=>Err("服务已关闭".into()),
            r=timeout(Duration::from_secs(10),self.events.send(event))=>r.map_err(|_|"业务处理繁忙")?.map_err(|_|"业务通道已关闭".into())
        }
    }
    pub fn notice(&self, kind: &str, message: &str) {
        self.status(json!({"type":kind,"message":message}));
    }
    pub fn current(&self, peer: &Peer) -> bool {
        if self.stopped() {
            return false;
        }
        let data = self.profile.data();
        if data.revoked.contains(&peer.device_id) {
            return false;
        }
        let s = self.state();
        if !s.peers.get(&peer.id).is_some_and(|existing| {
            existing.peer.device_id == peer.device_id
                && existing.peer.route == peer.route
                && existing.peer.verified == peer.verified
                && *existing.close.borrow() == 0
        }) {
            return false;
        }
        match peer.route {
            Route::Lan => peer.verified,
            Route::Gateway => s.connected && data.verified(&peer.device_id),
            Route::Rtc => s.connected && data.verified(&peer.device_id) && !peer.verified,
        }
    }
    pub async fn register(
        &self,
        device_id: String,
        route: Route,
        tx: Option<mpsc::Sender<Outgoing>>,
        lan_token: Option<&str>,
    ) -> Res<(Peer, watch::Receiver<u16>)> {
        let (close, rx) = watch::channel(0);
        // Reserve an eventual disconnect event BEFORE reporting this peer.
        // Even a saturated application channel cannot strand a subscription.
        let permit = timeout(Duration::from_secs(10), self.events.clone().reserve_owned())
            .await
            .map_err(|_| "连接注册繁忙")?
            .map_err(|_| "服务已关闭")?;
        let open = timeout(Duration::from_secs(10), self.events.reserve())
            .await
            .map_err(|_| "连接注册繁忙")?
            .map_err(|_| "服务已关闭")?;
        let peer = Peer {
            id: self.next.fetch_add(1, Ordering::Relaxed),
            device_id,
            route,
            verified: route != Route::Rtc,
            receipt: None,
            input_credit: None,
        };
        {
            let mut state = self.state();
            if state.peers.len() >= 96 {
                return Err("连接数已达到上限".into());
            }
            let current = self.profile.data();
            if self.stopped()
                || current.revoked.contains(&peer.device_id)
                || match route {
                    Route::Lan => lan_token != Some(current.token.as_str()),
                    Route::Gateway | Route::Rtc => {
                        !state.connected || !current.verified(&peer.device_id)
                    }
                }
            {
                return Err("连接认证已失效".into());
            }
            state.peers.insert(
                peer.id,
                Connection {
                    peer: peer.clone(),
                    tx,
                    close,
                    disconnect: Some(permit),
                },
            );
            open.send(Event::Connected(peer.clone()));
        }
        Ok((peer, rx))
    }
    pub fn gateway_peer(&self, device: &str) -> Option<Peer> {
        self.state()
            .peers
            .values()
            .find(|v| v.peer.route == Route::Gateway && v.peer.device_id == device)
            .map(|v| v.peer.clone())
    }
    pub fn retire(&self, peer: &Peer) {
        let removed = self.state().peers.remove(&peer.id);
        if let Some(c) = removed {
            c.close.send_replace(4003);
            if let Some(permit) = c.disconnect {
                permit.send(Event::Disconnected(c.peer));
            }
        }
    }
    pub fn close_where(&self, code: u16, matches: impl Fn(&Peer) -> bool) {
        let mut state = self.state();
        state.peers.retain(|_, entry| {
            if !matches(&entry.peer) {
                return true;
            }
            entry.close.send_replace(code);
            if let Some(permit) = entry.disconnect.take() {
                permit.send(Event::Disconnected(entry.peer.clone()));
            }
            false
        });
    }
    pub async fn dispatch(&self, mut peer: Peer, packet: V) -> Res<()> {
        let weight = packet_cost(&packet);
        if weight > 32 * 1024 * 1024 {
            return Err("请求体过大".into());
        }
        let credit = timeout(
            Duration::from_secs(6),
            self.input_budget.clone().acquire_many_owned(weight as u32),
        )
        .await
        .map_err(|_| "接收队列繁忙")?
        .map_err(|_| "接收通道关闭")?;
        peer.input_credit = Some(Arc::new(credit));
        if !self.current(&peer) {
            return Err("原连接已失效".into());
        }
        if peer.route != Route::Rtc
            && packet["type"] == "codex_queue_snapshot_request"
            && lan_id(&peer.device_id)
        {
            if let Some(label) = packet["phoneDisplayName"].as_str() {
                if self.profile.set_name(&peer.device_id, label, true) == Ok(true) {
                    self.notice("devices_changed", "手机名称已更新");
                }
            }
        }
        self.emit(Event::Message(peer, packet)).await
    }
    pub async fn send(&self, peer: &Peer, packet: V) -> Res<()> {
        if !packet.is_object() || !self.current(peer) {
            return Err("连接已失效".into());
        }
        if peer.route == Route::Gateway {
            return self.gateway.admit(self, peer, packet).await;
        }
        let tx = self
            .state()
            .peers
            .get(&peer.id)
            .and_then(|p| p.tx.clone())
            .ok_or("连接已关闭")?;
        let wire = serde_json::to_string(&packet).map_err(|_| "序列化响应失败")?;
        if wire.len() > FRAME || (peer.route == Route::Rtc && wire.len() > 9 * 1024 * 1024) {
            return Err("响应超过传输上限".into());
        }
        timeout(Duration::from_secs(20), async {
            let count = wire.len() as u32;
            let permit = self
                .send_budget
                .clone()
                .acquire_many_owned(count)
                .await
                .map_err(|_| "发送通道关闭")?;
            if !self.current(peer) {
                return Err("连接已失效".into());
            }
            tx.send(Outgoing {
                wire,
                _permit: permit,
            })
            .await
            .map_err(|_| "连接已关闭".into())
        })
        .await
        .map_err(|_| "发送超时")?
    }
    fn snapshot(&self) -> V {
        let data = self.profile.data();
        let host = if self.loopback {
            Ipv4Addr::LOCALHOST
        } else {
            host_for(Ipv4Addr::new(192, 0, 2, 1))
        };
        let uri = format!(
            "starly://pair?host={host}&port={}&token={}",
            self.port,
            escape(data.token.as_str())
        );
        let state = self.state();
        let lan = state
            .peers
            .values()
            .filter(|c| c.peer.route == Route::Lan)
            .map(|x| x.peer.device_id.clone())
            .collect::<BTreeSet<_>>();
        let mut devices = Vec::new();
        let mut ids = lan.clone();
        ids.extend(state.devices.keys().cloned());
        ids.extend(data.pins.keys().cloned());
        for id in ids {
            if data.revoked.contains(&id) {
                continue;
            }
            let fallback = state.devices.get(&id).filter(|n| !n.is_empty());
            let reported = data.reported.get(&id).or(fallback);
            let name = data.names.get(&id).or(reported).unwrap_or(&id);
            let online = state.connected && state.online.contains(&id);
            devices.push(json!({"deviceId":id,"name":name,"reportedName":reported.map(String::as_str).unwrap_or(""),
                "alias":data.names.get(&id).map(String::as_str).unwrap_or(""),"lan":lan.contains(&id),
                "public":state.devices.contains_key(&id)||data.pins.contains_key(&id),
                "online":online||lan.contains(&id),"publicOnline":online,"verified":data.verified(&id)}));
        }
        let mut result = data.settings();
        result.as_object_mut().unwrap().extend(
            json!({"computer":self.computer,"host":host.to_string(),"port":self.port,
            "pairingPort":self.udp,"pairingCode":data.pairing_code,"pairingUri":uri,
            "gatewayConnected":state.connected,"devices":devices})
            .as_object()
            .unwrap()
            .clone(),
        );
        result
    }
}
struct Run {
    hub: Arc<Hub>,
    tasks: tokio::sync::Mutex<JoinSet<()>>,
}
impl Drop for Run {
    fn drop(&mut self) {
        self.hub.stop.send_replace(true);
        self.hub.send_budget.close();
    }
}
#[derive(Clone)]
pub struct Network(Arc<Run>);
impl Network {
    /// Reserve the original port, revalidate the migration and record the
    /// takeover before the first phone can change profile or queue data.
    pub async fn activate(migration: &crate::Migration) -> Res<(Self, mpsc::Receiver<Event>)> {
        let profile = migration.profile();
        profile.acquire()?;
        let result = Self::bind(profile.clone(), false, Some(migration));
        if result.is_err() {
            profile.release();
        }
        result
    }
    pub async fn start(
        profile: Profile,
        loopback_only: bool,
    ) -> Res<(Self, mpsc::Receiver<Event>)> {
        if !loopback_only {
            return Err("正式服务必须先经本机接管确认".into());
        }
        profile.acquire()?;
        let result = Self::bind(profile.clone(), loopback_only, None);
        if result.is_err() {
            profile.release();
        }
        result
    }
    fn bind(
        profile: Profile,
        local: bool,
        owner: Option<&crate::Migration>,
    ) -> Res<(Self, mpsc::Receiver<Event>)> {
        if !profile.checked() {
            return Err("配置已变化，请重新检查".into());
        }
        let data = profile.data();
        if !local {
            data.validate()?;
        }
        if !data.gateway_url.is_empty() && !local && !data.gateway_url.starts_with("wss://") {
            return Err("正式连接必须使用 WSS".into());
        }
        if local
            && !data.gateway_url.is_empty()
            && !["ws://127.0.0.1:", "wss://127.0.0.1:"]
                .iter()
                .any(|p| data.gateway_url.starts_with(p))
        {
            return Err("隔离模式不连接已配置的远端服务器".into());
        }
        let tcp = transport::bind(data.port, local, true)?;
        tcp.listen(128).map_err(|_| "无法监听原端口")?;
        let listener = TcpListener::from_std(tcp.into()).map_err(|_| "无法启用 TCP 服务")?;
        let port = listener
            .local_addr()
            .map_err(|_| "无法读取 TCP 地址")?
            .port();
        let udp = transport::bind(if local { 0 } else { 8766 }, local, false)
            .and_then(|s| UdpSocket::from_std(s.into()).map_err(|_| "无法监听配对端口".into()));
        let pairing = udp
            .as_ref()
            .ok()
            .and_then(|s| s.local_addr().ok())
            .map(|a| a.port())
            .unwrap_or(0);
        let (events, rx) = mpsc::channel(128);
        let (gateway, commands) = Gateway::new();
        if let Some(owner) = owner {
            owner.verify()?;
            owner.mark_started()?;
        }
        let hub = Arc::new(Hub {
            profile,
            port,
            udp: pairing,
            loopback: local,
            computer: computer(),
            gateway,
            events,
            stop: watch::channel(false).0,
            shared: Mutex::new(State::default()),
            input_budget: Arc::new(Semaphore::new(64 * 1024 * 1024)),
            send_budget: Arc::new(Semaphore::new(48 * 1024 * 1024)),
            next: AtomicU64::new(1),
        });
        let mut tasks = JoinSet::new();
        tasks.spawn(lan::run(hub.clone(), listener));
        match udp {
            Ok(s) => {
                tasks.spawn(lan::discover(hub.clone(), s));
            }
            Err(_) => hub.notice("error", "自动发现端口 8766 启动失败，可使用已有配对"),
        }
        tasks.spawn(gateway::run(hub.clone(), commands));
        Ok((
            Self(Arc::new(Run {
                hub,
                tasks: tokio::sync::Mutex::new(tasks),
            })),
            rx,
        ))
    }
    /// Validity must be rechecked for asynchronous write requests.
    pub fn is_current(&self, peer: &Peer) -> bool {
        self.0.hub.current(peer)
    }
    /// Retire one stalled route, never its device's pairing or unrelated jobs.
    pub fn retire(&self, peer: &Peer) {
        let hub = &self.0.hub;
        if hub.current(peer) {
            hub.retire(peer);
        }
    }
    pub fn snapshot(&self) -> V {
        self.0.hub.snapshot()
    }
    pub async fn send(&self, peer: &Peer, packet: V) -> Res<()> {
        self.0.hub.send(peer, packet).await
    }
    pub async fn control(&self, packet: V) -> Res<()> {
        let hub = &self.0.hub;
        if hub.stopped() {
            return Err("服务已退出".into());
        }
        let id = field(&packet, "deviceId");
        let enabled = || {
            packet["enabled"]
                .as_bool()
                .ok_or_else(|| String::from("缺少本地设置"))
        };
        let ty = field(&packet, "type");
        match ty {
            "rotate_token" | "rotate_code" => {
                if ty == "rotate_token" && packet["confirmed"] != true {
                    return Err("请先确认是否断开原配对".into());
                }
                hub.profile.update(|d| {
                    d.pairing_code = profile::code(&d.pairing_code)?;
                    if ty == "rotate_token" {
                        d.token = profile::new_token()?;
                    }
                    Ok(())
                })?;
                if ty == "rotate_token" {
                    hub.close_where(4003, |p| p.route == Route::Lan);
                }
                hub.notice("pairing_code_changed", "已更换本机配对信息");
            }
            "set_questions" => hub.profile.update(|d| {
                d.questions = enabled()?;
                Ok(())
            })?,
            "set_autostart" => hub.profile.update(|d| {
                d.autostart = enabled()?;
                Ok(())
            })?,
            "rename_phone" => {
                let name = packet["name"].as_str().ok_or("缺少设备名称")?;
                hub.profile.set_name(id, name, false)?;
                hub.notice("devices_changed", "设备名称已更新");
            }
            "remove_phone" if packet["public"] == false => {
                if id.is_empty() || id.len() > 128 {
                    return Err("缺少设备编号".into());
                }
                hub.close_where(1000, |p| p.route == Route::Lan && p.device_id == id);
                hub.notice("devices_changed", "已断开局域网连接");
            }
            "remove_phone" if packet["public"] == true && id_ok(id) => {
                hub.gateway.admin(packet).await?
            }
            "gateway_pairing_create"
            | "gateway_pairing_decision"
            | "gateway_configure"
            | "gateway_disable" => hub.gateway.admin(packet).await?,
            _ => return Err("不支持的本机操作".into()),
        }
        Ok(())
    }
    pub async fn shutdown(&self) {
        let hub = &self.0.hub;
        hub.stop.send_replace(true);
        hub.send_budget.close();
        hub.input_budget.close();
        let mut tasks = self.0.tasks.lock().await;
        if tasks.is_empty() {
            return;
        }
        if timeout(Duration::from_secs(5), async {
            while tasks.join_next().await.is_some() {}
        })
        .await
        .is_err()
        {
            tasks.shutdown().await;
        }
        hub.close_where(1000, |_| true);
        hub.profile.release();
    }
}
