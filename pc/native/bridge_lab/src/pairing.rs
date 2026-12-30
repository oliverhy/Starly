//! Loopback discovery and one-time pairing. A code grants a short-lived,
//! device-specific ticket, not access to other clients' bearer tokens.
use crate::{
    json,
    node::{field, random},
    profile::{phone_id, Profile},
    Result, V,
};
use std::{
    collections::VecDeque,
    net::{Ipv4Addr, SocketAddr},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use subtle::ConstantTimeEq;
use tokio::net::UdpSocket;

struct State {
    code: String,
    expires: Instant,
    failures: VecDeque<Instant>,
    tickets: Vec<Ticket>,
}
struct Ticket {
    addr: SocketAddr,
    nonce: String,
    code: String,
    public: String,
    expires: Instant,
    token: String,
    device: Option<String>,
}
#[derive(Clone)]
pub struct Access {
    pub profile: Profile,
    state: Arc<Mutex<State>>,
    pub udp: u16,
    pub ws: u16,
}
fn code() -> Result<String> {
    loop {
        let mut raw = [0; 4];
        getrandom::getrandom(&mut raw).map_err(|_| "rng")?;
        let n = u32::from_le_bytes(raw);
        if n < 4_294_000_000 {
            return Ok(format!("{:06}", n % 1_000_000));
        }
    }
}
impl State {
    fn rotate(&mut self) -> Result<()> {
        let mut next = code()?;
        while next == self.code {
            next = code()?;
        }
        self.code = next;
        self.expires = Instant::now() + Duration::from_secs(120);
        Ok(())
    }
    fn purge(&mut self) {
        let now = Instant::now();
        self.tickets.retain(|t| t.expires > now);
        self.failures
            .retain(|time| now.duration_since(*time) < Duration::from_secs(60));
    }
}

impl Access {
    pub fn remote_status(&self) -> &'static str {
        if self.profile.snapshot().gateway.is_some() {
            "已配置测试 WSS"
        } else {
            "未配置"
        }
    }
    pub async fn start(profile: Profile, ws: u16) -> Result<Self> {
        let socket = UdpSocket::bind((Ipv4Addr::LOCALHOST, 0))
            .await
            .map_err(|_| "discovery port")?;
        let udp = socket.local_addr().map_err(|_| "UDP port")?.port();
        let this = Self {
            profile,
            ws,
            udp,
            state: Arc::new(Mutex::new(State {
                code: String::new(),
                expires: Instant::now(),
                failures: VecDeque::new(),
                tickets: vec![],
            })),
        };
        let owner = this.clone();
        tokio::spawn(async move {
            let mut data = [0; 4097];
            while let Ok((n, addr)) = socket.recv_from(&mut data).await {
                if n > 4096 || !addr.ip().is_loopback() {
                    continue;
                }
                let Ok(msg) = serde_json::from_slice(&data[..n]) else {
                    continue;
                };
                if let Some(reply) = owner.reply(addr, &msg) {
                    let _ = socket.send_to(reply.to_string().as_bytes(), addr).await;
                }
            }
        });
        Ok(this)
    }
    pub fn code(&self, renew: bool) -> Result<String> {
        let mut state = self.state.lock().unwrap();
        if renew || state.expires <= Instant::now() {
            if renew {
                state.tickets.clear();
            }
            state.rotate()?;
        }
        Ok(state.code.clone())
    }
    fn reply(&self, addr: SocketAddr, v: &V) -> Option<V> {
        let nonce = field(v, "nonce");
        if v["version"] != 1 || nonce.is_empty() || nonce.len() > 64 {
            return None;
        }
        let mut result = json!({"type":"starly_offer","version":1,"nonce":nonce,"computer":"Starly Rust Lab",
            "deviceId":self.profile.snapshot().bridge,"port":self.ws,"pairingPort":self.udp,"host":"127.0.0.1"});
        if v["type"] == "starly_discover" {
            return Some(result);
        }
        if v["type"] != "starly_pair" {
            return None;
        }
        let mut guard = self.state.lock().ok()?;
        guard.purge();
        let supplied = field(v, "code");
        let public = field(v, "lanPublicKey");
        let error = |reason: &str| {
            Some(json!({"type":"starly_pair_error","version":1,"nonce":nonce,"message":reason}))
        };
        if guard.failures.len() >= 5 {
            return error("配对尝试过多，请稍后再试");
        }
        let now = Instant::now();
        let prior = guard.tickets.iter().find(|t| {
            t.addr == addr
                && t.nonce == nonce
                && t.public == public
                && bool::from(t.code.as_bytes().ct_eq(supplied.as_bytes()))
        });
        let token = if let Some(t) = prior {
            t.token.clone()
        } else {
            if supplied.len() != 6
                || !bool::from(guard.code.as_bytes().ct_eq(supplied.as_bytes()))
                || guard.expires <= now
            {
                guard.failures.push_back(now);
                return error("配对码错误或已过期");
            }
            if guard.tickets.len() >= 16 || public.len() > 128 {
                return error("配对繁忙");
            }
            let token = random().ok()?;
            guard.rotate().ok()?;
            guard.tickets.push(Ticket {
                addr,
                nonce: nonce.into(),
                code: supplied.into(),
                public: public.into(),
                token: token.clone(),
                expires: now + Duration::from_secs(30),
                device: None,
            });
            guard.failures.clear();
            token
        };
        result["type"] = "starly_paired".into();
        result["token"] = token.into();
        Some(result)
    }
    pub fn authenticate(&self, id: &str, token: &str) -> bool {
        if !phone_id(id) || token.len() != 64 {
            return false;
        }
        if self.profile.valid(id, token) {
            return true;
        }
        let mut state = self.state.lock().unwrap();
        state.purge();
        let Some(ticket) = state
            .tickets
            .iter_mut()
            .find(|t| bool::from(t.token.as_bytes().ct_eq(token.as_bytes())))
        else {
            return false;
        };
        if ticket.device.is_some() || self.profile.register(id, token).is_err() {
            return false;
        }
        ticket.device = Some(id.into());
        true
    }
    pub fn remove(&self, id: &str) -> Result<()> {
        let mut state = self.state.lock().unwrap();
        self.profile.remove(id)?;
        state.tickets.retain(|t| t.device.as_deref() != Some(id));
        Ok(())
    }
    // A private parent pipe and the local tray are the only management
    // surfaces; these operations are never dispatched by a phone or relay.
    pub fn control(&self, msg: &V) -> Result<V> {
        let phone = field(msg, "phone");
        match field(msg, "desktop") {
            "pair" => return Ok(json!({"code":self.code(true)?})),
            "status" => {}
            "rename" => self.profile.rename(phone, field(msg, "name"), true)?,
            "remove" => self.remove(phone)?,
            _ => return Err("unknown control"),
        }
        Ok(json!({"devices":self.profile.devices(),"deviceId":self.profile.snapshot().bridge}))
    }
}
