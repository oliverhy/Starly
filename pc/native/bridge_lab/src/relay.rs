//! One pre-verified test peer per lab node. The ephemeral WS mode remains
//! independent of desktop WSS, whose identity and counters survive restarts.
use crate::{
    json,
    node::{field, now_ms, port, random, Hub, Peer},
    rpc::{self, Socket, FRAME},
    Result, V,
};
use crate::{
    profile::{Profile, Remote},
    transport::Endpoint,
};
use aes_gcm::{
    aead::{Aead, Payload},
    Aes256Gcm, KeyInit, Nonce,
};
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use futures_util::FutureExt;
use sha2::{Digest, Sha256};
use std::{collections::VecDeque, sync::Arc, time::Duration};
use tokio::time::{sleep, timeout, Instant};
use x25519_dalek::{PublicKey, StaticSecret};
use zeroize::Zeroizing;

const PREFIX: &[u8] = b"\x30\x2a\x30\x05\x06\x03\x2b\x65\x6e\x03\x21\x00";
const PHONE: &str = "phone-lab";
const DEVICE: &str = "bridge-lab";
fn bytes(v: &V, k: &str) -> Result<Vec<u8>> {
    B64.decode(field(v, k)).map_err(|_| "base64")
}
struct Crypto {
    device: String,
    phone: String,
    cipher: Aes256Gcm,
    public: String,
    peer: String,
    pair: String,
    out: u64,
    incoming: u64,
}
impl Crypto {
    fn new(cfg: &V) -> Result<Self> {
        let mut secret = Zeroizing::new([0; 32]);
        getrandom::getrandom(secret.as_mut()).map_err(|_| "rng")?;
        Self::from_key(
            cfg,
            StaticSecret::from(*secret),
            format!("lab-{}", &random()?[..24]),
            DEVICE.into(),
            PHONE.into(),
        )
    }
    fn from_key(
        cfg: &V,
        private: StaticSecret,
        pair: String,
        device: String,
        phone: String,
    ) -> Result<Self> {
        let raw = bytes(cfg, "publicKey")?;
        let key: [u8; 32] = raw
            .strip_prefix(PREFIX)
            .and_then(|s| s.try_into().ok())
            .ok_or("test peer key")?;
        let public = B64.encode([PREFIX, PublicKey::from(&private).as_bytes()].concat());
        let shared = private.diffie_hellman(&PublicKey::from(key));
        if !shared.was_contributory() {
            return Err("test peer key");
        }
        let mut k = Sha256::new()
            .chain_update(b"starly-e2ee-v2\0")
            .chain_update(pair.as_bytes())
            .chain_update(b"\0")
            .chain_update(shared.as_bytes())
            .finalize();
        let cipher = Aes256Gcm::new(&k);
        k.fill(0);
        Ok(Self {
            device,
            phone,
            cipher,
            pair,
            public,
            peer: B64.encode(raw),
            out: 0,
            incoming: 0,
        })
    }
    fn aad(&self, sender: &str, n: u64, ts: u64) -> String {
        format!("starly|{}|{sender}|{n}|{ts}", self.pair)
    }
    fn encrypt(&mut self, v: V) -> Result<V> {
        let mut nonce = [0; 12];
        getrandom::getrandom(&mut nonce).map_err(|_| "rng")?;
        self.out += 1;
        let ts = now_ms() / 1000;
        let raw = serde_json::to_vec(&v).map_err(|_| "invalid message")?;
        if raw.len() > 12 * 1024 * 1024 {
            return Err("relay message too large");
        }
        let sealed = self
            .cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &raw,
                    aad: self.aad(&self.device, self.out, ts).as_bytes(),
                },
            )
            .map_err(|_| "encrypt")?;
        let (data, tag) = sealed.split_at(sealed.len() - 16);
        Ok(
            json!({"type":"e2ee","version":2,"senderDeviceId":self.device,"counter":self.out,
            "timestamp":ts,"nonce":B64.encode(nonce),"ciphertext":B64.encode(data),"tag":B64.encode(tag)}),
        )
    }
    fn decrypt(&self, frame: &V) -> Result<(V, u64)> {
        let e = &frame["payload"];
        let counter = e["counter"].as_u64().ok_or("counter")?;
        let ts = e["timestamp"].as_u64().ok_or("timestamp")?;
        if frame["fromDeviceId"] != self.phone
            || frame["fromDevicePublicKey"] != self.peer
            || e["senderDeviceId"] != self.phone
            || e["type"] != "e2ee"
            || e["version"] != 2
            || counter <= self.incoming
            || ts.abs_diff(now_ms() / 1000) > 48 * 3600
        {
            return Err("rejected envelope");
        }
        let nonce = bytes(e, "nonce")?;
        let tag = bytes(e, "tag")?;
        if nonce.len() != 12 || tag.len() != 16 {
            return Err("invalid envelope");
        }
        let mut data = bytes(e, "ciphertext")?;
        data.extend_from_slice(&tag);
        let raw = self
            .cipher
            .decrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &data,
                    aad: self.aad(&self.phone, counter, ts).as_bytes(),
                },
            )
            .map_err(|_| "decrypt")?;
        let v: V = serde_json::from_slice(&raw).map_err(|_| "invalid message")?;
        if !v.is_object() {
            return Err("invalid message");
        }
        Ok((v, counter))
    }
}

struct Link {
    secure: Option<(Profile, Endpoint)>,
    reserved: u64,
    crypto: Crypto,
    port: u16,
    token: String,
    seq: u64,
    // Only command responses survive a transport reconnect. A fresh sync
    // supersedes older snapshots, initial greetings and partial stream deltas.
    pending: VecDeque<(V, usize, bool)>,
    bytes: usize,
}

// Allow-list only. A new operation must get its own durable checkpoint
// until its side effects have been reviewed.
fn read_only(v: &V) -> bool {
    matches!(
        field(v, "type"),
        "ping"
            | "codex_snapshot_request"
            | "codex_thread_request"
            | "codex_queue_snapshot_request"
            | "codex_queue_receipt_request"
            | "codex_watch"
    )
}

impl Link {
    fn store(&mut self, body: V) -> Result<()> {
        let durable = matches!(
            field(&body, "type"),
            "ack" | "error" | "codex_queue_receipt"
        );
        if let Some((profile, _)) = &self.secure {
            if self.crypto.out >= self.reserved {
                let high = self.crypto.out.checked_add(64).ok_or("counter exhausted")?;
                profile.remote(|r| {
                    if r.reserved != self.reserved {
                        return Err("reservation mismatch");
                    }
                    r.reserved = high;
                    Ok(())
                })?;
                self.reserved = high;
            }
        }
        let frame = json!({"type":"gateway_send","targetDeviceId":self.crypto.phone,"clientMessageId":random()?,
            "payload":self.crypto.encrypt(body)?});
        let n = frame.to_string().len();
        if self.pending.len() >= 32 || self.bytes + n > 2 * FRAME || n > FRAME {
            return Err("relay backpressure");
        }
        self.bytes += n;
        self.pending.push_back((frame, n, durable));
        Ok(())
    }
    async fn auth(&mut self) -> Result<Socket> {
        let mut auth = json!({"type":"gateway_auth","protocol":1,"role":"bridge","pairingId":self.crypto.pair,
            "deviceId":self.crypto.device,"devicePublicKey":self.crypto.public,"lastReceivedSeq":self.seq});
        let mut ws = if let Some((profile, endpoint)) = &self.secure {
            let stream = endpoint.open().await?;
            let remote = profile.snapshot().gateway.ok_or("revoked")?;
            if !remote.session.is_empty() {
                auth["sessionToken"] = remote.session.into();
            } else if !remote.credential.is_empty() {
                auth["deviceCredential"] = remote.credential.into();
            } else {
                auth["token"] = remote.secret.into();
            }
            stream
        } else {
            auth["token"] = self.token.clone().into();
            rpc::connect(self.port, "lab-gateway").await?
        };
        rpc::send(&mut ws, &auth).await?;
        let ready = timeout(Duration::from_secs(4), rpc::read(&mut ws))
            .await
            .map_err(|_| "ready timeout")??;
        let peers = ready["knownPeerDevices"]
            .as_array()
            .ok_or("unknown phone")?;
        if ready["type"] != "gateway_ready"
            || peers
                .iter()
                .filter(|x| x["deviceId"] == self.crypto.phone)
                .count()
                != 1
            || !peers
                .iter()
                .any(|x| x["deviceId"] == self.crypto.phone && x["publicKey"] == self.crypto.peer)
        {
            return Err("untrusted gateway pair");
        }
        if let Some((profile, _)) = &self.secure {
            profile.remote(|r| {
                for (key, value) in [
                    ("sessionToken", &mut r.session),
                    ("deviceCredential", &mut r.credential),
                ] {
                    let fresh = field(&ready, key);
                    if fresh.len() > 4096 {
                        return Err("invalid gateway credential");
                    }
                    if !fresh.is_empty() {
                        *value = fresh.into();
                    }
                }
                Ok(())
            })?;
        }
        Ok(ws)
    }

    fn commit_input(&mut self, seq: u64, counter: u64) -> Result<()> {
        if let Some((profile, _)) = &self.secure {
            profile.remote(|r| {
                r.received = counter;
                r.seq = seq;
                Ok(())
            })?;
        }
        self.crypto.incoming = counter;
        self.seq = seq;
        Ok(())
    }

    async fn received(
        &mut self,
        ws: &mut Socket,
        peer: &mut Peer,
        hub: &Hub,
        msg: V,
        deferred: &mut Option<V>,
    ) -> Result<()> {
        let seq = msg["seq"]
            .as_u64()
            .filter(|n| *n > 0)
            .ok_or("missing relay cursor")?;
        if seq > self.seq {
            // Relay delivery is not an application receipt. Reject a poisoned
            // envelope without consuming the authenticated sender's counter.
            if let Ok((packet, counter)) = self.crypto.decrypt(&msg) {
                if self.secure.is_some() && read_only(&packet) {
                    // Drain only frames already available on this socket.
                    // Never wait for a timer to serve a single reader. Keep
                    // mutations, receipts and unexpected frames in wire order.
                    let mut reads = vec![(seq, packet)];
                    let mut high = (seq, counter);
                    while reads.len() < 16 && reads.len() + self.pending.len() < 30 {
                        let Some(next) = rpc::read(ws).now_or_never() else {
                            break;
                        };
                        let frame = next?;
                        let n = frame["seq"].as_u64().unwrap_or(0);
                        if frame["type"] == "gateway_message"
                            && n > high.0
                            && field(&frame["payload"], "ciphertext").len() <= 8192
                        {
                            if let Ok((other, count)) = self.crypto.decrypt(&frame) {
                                if count > high.1 && read_only(&other) {
                                    reads.push((n, other));
                                    high = (n, count);
                                    continue;
                                }
                            }
                        }
                        *deferred = Some(frame);
                        break;
                    }
                    // Persist BEFORE any reply or acknowledgement. A failed
                    // write cannot make an accepted replay look fresh at boot.
                    self.commit_input(high.0, high.1)?;
                    for (at, request) in reads {
                        if let Some(reply) = peer.dispatch(hub, request).await {
                            self.store(peer.stamp(reply))?;
                        }
                        rpc::send(ws, &json!({"type":"gateway_ack","seq":at})).await?;
                    }
                    return Ok(());
                }
                // For submissions the native worker journals the immutable
                // client ID before its first write. Do not tell the gateway
                // to skip one until that worker has returned. A crash leaves
                // the envelope replayable, but an old syncSession cannot
                // submit; the client can query the journal by original ID.
                let submit = matches!(field(&packet, "type"), "codex_send" | "codex_image_send");
                if submit {
                    if let Some((profile, _)) = &self.secure {
                        profile.check_remote(&self.crypto.phone)?;
                    }
                } else {
                    // Controls like steering must never run on replay.
                    self.commit_input(seq, counter)?;
                }
                let reply = peer.dispatch(hub, packet).await;
                if submit {
                    self.commit_input(seq, counter)?;
                }
                if let Some(reply) = reply {
                    self.store(peer.stamp(reply))?;
                }
            }
            self.seq = seq;
        }
        rpc::send(ws, &json!({"type":"gateway_ack","seq":seq})).await
    }

    async fn serve(&mut self, hub: &Hub) -> Result<()> {
        let mut ws = self.auth().await?;
        self.pending.retain(|(_, _, durable)| *durable);
        self.bytes = self.pending.iter().map(|(_, n, _)| *n).sum();
        let mut bus = hub.bus.subscribe();
        let mut peer = Peer::new()?;
        let mut bootstrap = true;
        let mut deferred = None;
        let mut in_flight = false;
        let mut deadline = Instant::now();
        loop {
            if self.pending.is_empty() && bootstrap {
                for v in hub.initial().await? {
                    self.store(peer.stamp(v))?;
                }
                bootstrap = false;
            }
            if !in_flight {
                if let Some((frame, _, _)) = self.pending.front() {
                    rpc::send(&mut ws, frame).await?;
                    in_flight = true;
                    deadline = Instant::now() + Duration::from_secs(6);
                }
            }
            tokio::select! {
                _=tokio::time::sleep_until(deadline),if in_flight=>return Err("relay acceptance timeout"),
                packet=async {
                    match deferred.take() {
                        Some(msg) => Ok(msg),
                        None => rpc::read(&mut ws).await,
                    }
                }=>{
                    let frame=packet?;
                    match field(&frame,"type"){
                        "gateway_accepted" if in_flight && self.pending.front().is_some_and(|(p,_,_)|p["clientMessageId"]==frame["clientMessageId"])=>{
                            self.bytes-=self.pending.pop_front().unwrap().1;
                            in_flight=false;
                        }
                        "gateway_message"=>{
                            if self.pending.len()>=32||self.bytes>FRAME{return Err("slow relay");}
                            self.received(&mut ws,&mut peer,hub,frame, &mut deferred).await?;
                        }
                        "gateway_error"=>return Err("gateway rejected"),
                        _=>{}
                    }
                }
                event=bus.recv(),if !bootstrap && self.pending.len()<28 && self.bytes<FRAME=>{
                    if let Some(v)=peer.push(event.map_err(|_|"resync required")?){
                        self.store(peer.stamp(v))?;
                    }
                }
            }
        }
    }
}
pub fn start(cfg: &V, hub: Arc<Hub>) -> Result<()> {
    let link = Link {
        secure: None,
        reserved: 0,
        port: port(&cfg["port"])?,
        crypto: Crypto::new(cfg)?,
        token: random()?,
        seq: 0,
        pending: VecDeque::new(),
        bytes: 0,
    };
    spawn(link, hub);
    Ok(())
}

pub fn secure(cfg: &V, profile: Profile, hub: Arc<Hub>) -> Result<()> {
    let url = field(cfg, "url");
    let ca = if cfg.get("testCa").is_some() {
        Some(bytes(cfg, "testCa")?)
    } else {
        None
    };
    let endpoint = Endpoint::lab(url, ca)?;
    let data = profile.snapshot();
    let phone = field(cfg, "phoneId");
    let mut secret = Zeroizing::new([0; 32]);
    let raw = Zeroizing::new(B64.decode(data.private).map_err(|_| "lab identity")?);
    if raw.len() != 32 {
        return Err("lab identity");
    }
    secret.copy_from_slice(&raw);
    let mut crypto = Crypto::from_key(
        cfg,
        StaticSecret::from(*secret),
        data.pair,
        data.bridge,
        phone.into(),
    )?;
    profile.bind_remote(Remote {
        url: url.into(),
        phone: phone.into(),
        public: crypto.peer.clone(),
        credential: String::new(),
        session: String::new(),
        secret: random()?,
        reserved: 0,
        received: 0,
        seq: 0,
    })?;
    let remote = profile.snapshot().gateway.ok_or("gateway")?;
    crypto.incoming = remote.received;
    crypto.out = remote.reserved;
    let link = Link {
        crypto,
        port: 0,
        token: String::new(),
        seq: remote.seq,
        bytes: 0,
        pending: VecDeque::new(),
        reserved: remote.reserved,
        secure: Some((profile, endpoint)),
    };
    spawn(link, hub);
    Ok(())
}
fn spawn(mut link: Link, hub: Arc<Hub>) {
    tokio::spawn(async move {
        let mut backoff = 200;
        let mut revoked = link
            .secure
            .as_ref()
            .map(|(p, _)| (p.changed.subscribe(), p.clone()));
        loop {
            if link
                .secure
                .as_ref()
                .is_some_and(|(p, _)| p.snapshot().gateway.is_none())
            {
                break;
            }
            let start = Instant::now();
            tokio::select! {
                biased;
                _=async{
                    if let Some((watch,profile))=&mut revoked{
                        while watch.changed().await.is_ok() && profile.snapshot().gateway.is_some() {}
                    }
                    else{std::future::pending::<()>().await;}
                }=>break,
                result=link.serve(&hub)=>{
                    // Normal transport loss, a bad cert or a peer mismatch
                    // must never invalidate the cached device session.
                    if result == Err(rpc::AUTH_REJECTED) {
                        if let Some((profile, _)) = &link.secure {
                            let _ = profile.remote(|r| {
                                if !r.credential.is_empty() { r.session.clear(); }
                                Ok(())
                            });
                        }
                    }
                }
            }
            if start.elapsed() > Duration::from_secs(10) {
                backoff = 200;
            }
            sleep(Duration::from_millis(backoff)).await;
            backoff = (backoff * 2).min(8000);
        }
    });
}
