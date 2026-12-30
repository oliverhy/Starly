//! Wire-level hermetic tests. The relay never binds other than loopback.
//! Each test uses a new temporary DPAPI profile and has no dispatch engine.
use super::*;
use crate::crypto::Session;
use futures_util::{SinkExt, StreamExt};
use tokio::{
    net::{TcpListener, TcpStream, UdpSocket},
    sync::mpsc,
    time::timeout,
};
use tokio_tungstenite::{accept_async, client_async, tungstenite::Message, WebSocketStream};

type Socket = WebSocketStream<TcpStream>;
type Events = mpsc::Receiver<Event>;
const WAIT: Duration = Duration::from_secs(8);
const ID: &str = "phone-01234567-test";
async fn send(ws: &mut Socket, packet: V) {
    ws.send(Message::text(packet.to_string())).await.unwrap();
}
async fn read(ws: &mut Socket) -> V {
    timeout(WAIT, async {
        loop {
            match ws.next().await.unwrap().unwrap() {
                Message::Text(raw) => return serde_json::from_str(raw.as_str()).unwrap(),
                Message::Ping(p) => ws.send(Message::Pong(p)).await.unwrap(),
                _ => panic!("not a JSON text frame"),
            }
        }
    })
    .await
    .expect("socket timeout")
}
async fn event(rx: &mut Events) -> Event {
    timeout(WAIT, async {
        loop {
            let e = rx.recv().await.unwrap();
            if !matches!(e, Event::Status(_)) {
                return e;
            }
        }
    })
    .await
    .expect("event timeout")
}
async fn status(rx: &mut Events, ty: &str) -> V {
    timeout(WAIT, async {
        loop {
            if let Event::Status(s) = rx.recv().await.unwrap() {
                if s["type"] == ty {
                    return s;
                }
            }
        }
    })
    .await
    .expect("status timeout")
}
async fn client(port: u16, token: &str) -> Socket {
    let tcp = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
    client_async(
        format!("ws://127.0.0.1:{port}/?token={token}&deviceId={ID}"),
        tcp,
    )
    .await
    .unwrap()
    .0
}

async fn pair(udp: &UdpSocket, req: V) -> V {
    udp.send(req.to_string().as_bytes()).await.unwrap();
    let mut buf = [0; 4096];
    let n = timeout(WAIT, udp.recv(&mut buf)).await.unwrap().unwrap();
    serde_json::from_slice(&buf[..n]).unwrap()
}
#[tokio::test]
async fn harmony_native_websocket_origin_requires_bound_ip_and_token() {
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    let temp = tempfile::tempdir().unwrap();
    let profile = Profile::create(temp.path(), 0).unwrap();
    assert!(Network::start(profile.clone(), false).await.is_err());
    let (net, _events) = Network::start(profile.clone(), true).await.unwrap();
    let port = net.snapshot()["port"].as_u64().unwrap() as u16;
    let cfg = profile.data();
    let valid = cfg.token.as_str();
    let with_port = format!("http://127.0.0.1:{port}");
    for (origin, token, duplicate, ok) in [
        ("http://127.0.0.1", valid, false, true),
        (with_port.as_str(), valid, false, true),
        ("http://127.0.0.1", "not-the-secret", false, false),
        ("http://localhost", valid, false, false),
        ("http://127.0.0.1.bad.invalid", valid, false, false),
        ("http://127.0.0.1", valid, true, false),
    ] {
        let mut req = format!("ws://127.0.0.1:{port}/?token={token}&deviceId={ID}")
            .into_client_request()
            .unwrap();
        req.headers_mut().append("origin", origin.parse().unwrap());
        if duplicate {
            req.headers_mut().append("origin", origin.parse().unwrap());
        }
        let tcp = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
        let (mut ws, _) = client_async(req, tcp).await.unwrap();
        if ok {
            assert_eq!(read(&mut ws).await["type"], "hello");
        } else {
            let answer = timeout(Duration::from_secs(5), ws.next())
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            assert!(answer.is_close());
        }
    }
    net.shutdown().await;
}
#[tokio::test]
async fn lan_discovery_pair_retransmission_device_name_and_rotation() {
    let temp = tempfile::tempdir().unwrap();
    let cfg = Profile::create(temp.path(), 0).unwrap();
    let (net, mut rx) = Network::start(cfg.clone(), true).await.unwrap();
    assert!(Network::start(cfg.clone(), true).await.is_err());
    let snap = net.snapshot();
    let udp = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    udp.connect(("127.0.0.1", snap["pairingPort"].as_u64().unwrap() as u16))
        .await
        .unwrap();
    let offer = pair(
        &udp,
        json!({"version":1,"type":"starly_discover","nonce":"d"}),
    )
    .await;
    assert_eq!(offer["type"], "starly_offer");
    assert_eq!(offer["host"], "127.0.0.1");
    assert!(offer.get("token").is_none());
    assert_eq!(offer["port"], snap["port"]);
    let bad = pair(
        &udp,
        json!({"version":1,"type":"starly_pair","nonce":"e","code":"no"}),
    )
    .await;
    assert_eq!(bad["type"], "starly_pair_error");
    let mut req = json!({"version":1,"type":"starly_pair","nonce":"x","code":snap["pairingCode"]});
    let res = pair(&udp, req.clone()).await;
    assert_eq!(res["type"], "starly_paired");
    assert_eq!(pair(&udp, req.clone()).await, res);
    assert_ne!(net.snapshot()["pairingCode"], snap["pairingCode"]);
    req["nonce"] = json!("y");
    assert_eq!(pair(&udp, req).await["type"], "starly_pair_error");
    let port = snap["port"].as_u64().unwrap() as u16;
    let mut bad = client(port, "no-access").await;
    assert!(matches!(bad.next().await,Some(Ok(Message::Close(Some(c))))if u16::from(c.code)==4001));
    let mut ws = client(port, field(&res, "token")).await;
    let hello = read(&mut ws).await;
    assert_eq!(hello["type"], "hello");
    assert_eq!(hello["syncProtocol"], 2);
    let Event::Connected(peer) = event(&mut rx).await else {
        panic!()
    };
    assert_eq!(peer.device_id, ID);
    assert!(net.is_current(&peer));
    assert!(peer.verified);
    let query =
        json!({"type":"codex_queue_snapshot_request","phoneDisplayName":"小台灯","id":"rq"});
    send(&mut ws, query.clone()).await;
    let Event::Message(issued, p) = event(&mut rx).await else {
        panic!()
    };
    assert_eq!(issued.id, peer.id);
    assert_eq!(p, query);
    net.send(&peer, json!({"type":"ack","id":"rq"}))
        .await
        .unwrap();
    assert_eq!(read(&mut ws).await["id"], "rq");
    assert_eq!(net.snapshot()["devices"][0]["name"], "小台灯");
    net.control(json!({"type":"rename_phone","deviceId":ID,"name":"设备 1"}))
        .await
        .unwrap();
    assert_eq!(net.snapshot()["devices"][0]["name"], "设备 1");
    let id = cfg.sign_resource(b"file\0task\0path\01");
    assert!(net.control(json!({"type":"rotate_token"})).await.is_err());
    assert_eq!(cfg.sign_resource(b"file\0task\0path\01"), id);
    net.control(json!({"type":"rotate_token","confirmed":true}))
        .await
        .unwrap();
    let Event::Disconnected(old) = event(&mut rx).await else {
        panic!()
    };
    assert_eq!(old.id, peer.id);
    assert!(!net.is_current(&peer));
    assert_ne!(cfg.sign_resource(b"file\0task\0path\01"), id);
    let mut stale = client(port, field(&res, "token")).await;
    assert!(
        matches!(stale.next().await,Some(Ok(Message::Close(Some(c))))if u16::from(c.code)==4001)
    );
    net.shutdown().await;
    let (again, _) = Network::start(cfg, true).await.unwrap();
    again.shutdown().await;
}

#[tokio::test]
async fn disconnect_must_not_be_dropped_at_full_capacity() {
    let temp = tempfile::tempdir().unwrap();
    let cfg = Profile::create(temp.path(), 0).unwrap();
    let (net, mut rx) = Network::start(cfg.clone(), true).await.unwrap();
    let port = net.snapshot()["port"].as_u64().unwrap() as u16;
    let mut ws = client(port, cfg.data().token.as_str()).await;
    read(&mut ws).await;
    let Event::Connected(peer) = event(&mut rx).await else {
        panic!()
    };
    for i in 0..127 {
        send(&mut ws, json!({"type":"read_only_sample","id":i})).await;
    }
    timeout(WAIT, async {
        while rx.capacity() != 0 {
            tokio::task::yield_now().await;
        }
    })
    .await
    .unwrap();
    net.control(json!({"type":"remove_phone","public":false,"deviceId":ID}))
        .await
        .unwrap();
    for i in 0..127 {
        let Event::Message(_, packet) = event(&mut rx).await else {
            panic!()
        };
        assert_eq!(packet["id"], i);
    }
    let Event::Disconnected(closed) = event(&mut rx).await else {
        panic!()
    };
    assert_eq!(closed.id, peer.id);
    assert!(!net.is_current(&peer));
    net.shutdown().await;
}

struct Fixture {
    _dir: tempfile::TempDir,
    listener: TcpListener,
    cfg: Profile,
    cipher: Session,
    phone: String,
    net: Network,
    rx: Events,
}
impl Fixture {
    async fn new(verified: bool) -> Self {
        let temp = tempfile::tempdir().unwrap();
        let cfg = Profile::create(temp.path(), 0).unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let (key, phone) = crypto::identity().unwrap();
        let d = cfg.data();
        let cipher = Session::new(
            ID,
            &crypto::private(&key).unwrap(),
            &d.device,
            &d.public,
            &d.pair,
        )
        .unwrap();
        cfg.update(|c| {
            c.gateway_url = format!("ws://{}/ws", listener.local_addr().unwrap());
            c.pins.insert(ID.into(), phone.clone());
            if verified {
                c.verified.insert(ID.into(), phone.clone());
            }
            Ok(())
        })
        .unwrap();
        let (net, rx) = Network::start(cfg.clone(), true).await.unwrap();
        Self {
            _dir: temp,
            listener,
            cfg,
            cipher,
            phone,
            net,
            rx,
        }
    }
    async fn accept(&mut self, last: u64) -> Socket {
        let (tcp, addr) = timeout(WAIT, self.listener.accept())
            .await
            .unwrap()
            .unwrap();
        assert!(addr.ip().is_loopback());
        let mut ws = accept_async(tcp).await.unwrap();
        let auth = read(&mut ws).await;
        assert_eq!(auth["type"], "gateway_auth");
        assert_eq!(auth["role"], "bridge");
        assert_eq!(auth["lastReceivedSeq"], last);
        let d = self.cfg.data();
        assert_eq!(auth["pairingId"], d.pair);
        assert_eq!(auth["devicePublicKey"], d.public);
        if d.session.is_empty() {
            assert_eq!(auth["token"], d.gateway_token.as_str());
        } else {
            assert_eq!(auth["sessionToken"], d.session.as_str());
            assert!(auth.get("token").is_none());
        }
        send(&mut ws,json!({"type":"gateway_ready","protocol":1,"pairingId":d.pair,"deviceId":d.device,
          "sessionToken":"temporary-session","deviceCredential":"temporary-credential","orderedSendWindow":5,
          "peerDevices":[ID],"knownPeerDevices":[{"deviceId":ID,"publicKey":self.phone,"displayName":"Phone"}]})).await;
        status(&mut self.rx, "gateway_connected").await;
        ws
    }
    fn relay(&self, packet: V, seq: u64, counter: u64) -> V {
        json!({"type":"gateway_message","seq":seq,"fromDeviceId":ID,"fromDevicePublicKey":self.phone,
            "payload":self.cipher.seal(&packet,counter).unwrap()})
    }
}
#[tokio::test]
async fn same_phone_lan_and_relay_are_one_identity_but_independent_leases() {
    let mut f = Fixture::new(true).await;
    let mut relay = f.accept(0).await;
    send(&mut relay, f.relay(json!({"type":"ping","id":"r1"}), 1, 1)).await;
    let Event::Connected(remote) = event(&mut f.rx).await else {
        panic!()
    };
    assert!(matches!(event(&mut f.rx).await,Event::Message(_,v) if v["id"]=="r1"));
    assert_eq!(read(&mut relay).await["seq"], 1);
    let port = f.net.snapshot()["port"].as_u64().unwrap() as u16;
    let mut lan = client(port, f.cfg.data().token.as_str()).await;
    let hello = read(&mut lan).await;
    assert_eq!(hello["version"], "2.0.0");
    for key in ["resourceReadControl", "threadReadControl", "readLanes"] {
        assert_eq!(hello[key], 1);
    }
    for key in ["nativeSettings", "dshProtocol"] {
        assert_eq!(hello[key], 0);
    }
    assert_eq!(hello["codexPrediction"], false);
    let Event::Connected(local) = event(&mut f.rx).await else {
        panic!()
    };
    assert_ne!(remote.id, local.id);
    assert_eq!(remote.device_id, local.device_id);
    f.net
        .control(json!({"type":"rename_phone","deviceId":ID,"name":"备用测试设备"}))
        .await
        .unwrap();
    let view = f.net.snapshot();
    assert_eq!(view["devices"].as_array().unwrap().len(), 1);
    let device = &view["devices"][0];
    assert!(device["lan"] == true && device["online"] == true && device["publicOnline"] == true);
    assert_eq!(device["name"], "备用测试设备");
    send(
        &mut relay,
        json!({"type":"gateway_presence","role":"phone","online":false,"deviceId":ID}),
    )
    .await;
    assert!(matches!(event(&mut f.rx).await,Event::Disconnected(p) if p.id==remote.id));
    assert!(f.net.is_current(&local) && !f.net.is_current(&remote));
    assert!(f.net.send(&remote, json!({"type":"ack"})).await.is_err());
    send(&mut lan, json!({"type":"ping","id":"l1"})).await;
    assert!(matches!(event(&mut f.rx).await,Event::Message(p,v) if p.id==local.id&&v["id"]=="l1"));
    send(
        &mut relay,
        json!({"type":"gateway_presence","role":"phone","online":true,"deviceId":ID,
        "devicePublicKey":f.phone}),
    )
    .await;
    send(&mut relay, f.relay(json!({"type":"ping","id":"r2"}), 2, 2)).await;
    let Event::Connected(second) = event(&mut f.rx).await else {
        panic!()
    };
    assert_ne!(second.id, remote.id);
    assert!(matches!(event(&mut f.rx).await,Event::Message(p,v) if p.id==second.id&&v["id"]=="r2"));
    assert_eq!(read(&mut relay).await["seq"], 2);
    lan.close(None).await.unwrap();
    assert!(matches!(event(&mut f.rx).await,Event::Disconnected(p) if p.id==local.id));
    assert!(f.net.is_current(&second) && !f.net.is_current(&local));
    assert_eq!(f.net.snapshot()["devices"][0]["name"], "备用测试设备");
    f.net.shutdown().await;
}

#[tokio::test]
async fn relay_commit_replay_reconnect_and_revoke() {
    let mut f = Fixture::new(true).await;
    let mut ws = f.accept(0).await;
    let packet =
        json!({"type":"codex_send","id":"logical-1","text":"synthetic","threadId":"sample"});
    let first = f.relay(packet.clone(), 1, 5);
    send(&mut ws, first.clone()).await;
    let Event::Connected(peer) = event(&mut f.rx).await else {
        panic!()
    };
    assert_eq!(peer.route, Route::Gateway);
    let Event::Message(request, got) = event(&mut f.rx).await else {
        panic!()
    };
    assert_eq!(got, packet);
    assert_eq!(f.cfg.data().last_seq, 0);
    assert!(timeout(Duration::from_millis(100), ws.next())
        .await
        .is_err());
    request.finish(true);
    request.finish(false);
    assert_eq!(read(&mut ws).await, json!({"type":"gateway_ack","seq":1}));
    assert_eq!(f.cfg.data().received.get(ID), Some(&5));
    send(&mut ws, first).await;
    assert_eq!(read(&mut ws).await["seq"], 1);
    send(&mut ws, f.relay(packet, 2, 5)).await;
    assert_eq!(read(&mut ws).await["seq"], 2);
    let response = json!({"type":"codex_queue_update","id":"logical-1","status":"queued"});
    f.net.send(&peer, response.clone()).await.unwrap();
    let wire = read(&mut ws).await;
    assert_eq!(wire["type"], "gateway_send");
    assert_eq!(wire["targetDeviceId"], ID);
    assert_eq!(f.cipher.open(&wire["payload"], 0).unwrap(), (response, 1));
    assert!(f.cfg.data().reserved >= 1);
    drop(ws);
    let Event::Disconnected(closed) = event(&mut f.rx).await else {
        panic!()
    };
    assert_eq!(closed.id, peer.id);
    assert!(!f.net.is_current(&peer));
    let mut ws = f.accept(2).await;
    assert_eq!(read(&mut ws).await, wire);
    send(
        &mut ws,
        json!({"type":"gateway_accepted","clientMessageId":wire["clientMessageId"]}),
    )
    .await;
    send(&mut ws, f.relay(json!({"type":"ping"}), 3, 8)).await;
    assert_eq!(read(&mut ws).await["seq"], 3);
    let Event::Connected(reconnected) = event(&mut f.rx).await else {
        panic!()
    };
    assert_ne!(reconnected.id, peer.id);
    let Event::Message(_, pong) = event(&mut f.rx).await else {
        panic!()
    };
    assert_eq!(pong["type"], "ping");
    let net = f.net.clone();
    let revoke = tokio::spawn(async move {
        net.control(json!({"type":"remove_phone","public":true,"deviceId":ID}))
            .await
    });
    assert_eq!(
        read(&mut ws).await,
        json!({"type":"gateway_device_revoke","deviceId":ID})
    );
    assert!(f
        .net
        .send(&reconnected, json!({"type":"pong"}))
        .await
        .is_err());
    send(&mut ws, json!({"type":"gateway_devices","devices":[]})).await;
    revoke.await.unwrap().unwrap();
    assert!(f.cfg.data().revoked.contains(ID));
    assert!(!f.net.is_current(&reconnected));
    send(&mut ws, f.relay(json!({"type":"ping"}), 4, 9)).await;
    assert_eq!(read(&mut ws).await["seq"], 4);
    assert_eq!(f.cfg.data().received.get(ID), Some(&8));
    f.net.shutdown().await;
}
#[tokio::test]
async fn relay_commit_failure_requires_replay() {
    let mut f = Fixture::new(true).await;
    let mut ws = f.accept(0).await;
    let wire = f.relay(json!({"type":"codex_image_send","id":"image-1"}), 7, 1);
    send(&mut ws, wire.clone()).await;
    let Event::Connected(_) = event(&mut f.rx).await else {
        panic!()
    };
    let Event::Message(first, _) = event(&mut f.rx).await else {
        panic!()
    };
    first.finish(false);
    let Event::Disconnected(_) = event(&mut f.rx).await else {
        panic!()
    };
    assert_eq!(f.cfg.data().last_seq, 0);
    assert!(f.cfg.data().received.is_empty());
    let mut ws = f.accept(0).await;
    send(&mut ws, wire).await;
    let Event::Connected(_) = event(&mut f.rx).await else {
        panic!()
    };
    let Event::Message(second, _) = event(&mut f.rx).await else {
        panic!()
    };
    second.finish(true);
    assert_eq!(read(&mut ws).await["seq"], 7);
    assert_eq!(f.cfg.data().received.get(ID), Some(&1));
    f.net.shutdown().await;
}
#[tokio::test]
async fn relay_unverified_and_pairing_confirmation() {
    let mut f = Fixture::new(false).await;
    let mut ws = f.accept(0).await;
    send(
        &mut ws,
        f.relay(json!({"type":"codex_thread_request"}), 1, 1),
    )
    .await;
    assert_eq!(read(&mut ws).await["seq"], 1);
    assert!(f.cfg.data().received.is_empty());
    assert!(timeout(Duration::from_millis(50), event(&mut f.rx))
        .await
        .is_err());
    let question = json!({"type":"gateway_pairing_request","phoneDeviceId":ID,
        "phonePublicKey":f.phone,"phoneName":"Phone","pairingProtocol":2,
        "requestId":"pair-1","expiresAt":now()+120});
    send(&mut ws, question.clone()).await;
    let status1 = status(&mut f.rx, "gateway_pairing_request").await;
    assert_eq!(
        status1["deviceFingerprint"],
        crypto::fingerprint(&f.phone).unwrap()
    );
    assert!(f
        .net
        .control(
            json!({"type":"gateway_pairing_decision","requestId":"pair-1","approved":true,
        "deviceId":ID,"publicKey":"wrong"})
        )
        .await
        .is_err());
    assert!(!f.cfg.data().verified(ID));
    let mut q = question;
    q["requestId"] = json!("pair-2");
    send(&mut ws, q).await;
    status(&mut f.rx, "gateway_pairing_request").await;
    f.net
        .control(
            json!({"type":"gateway_pairing_decision","requestId":"pair-2","approved":true,
        "deviceId":ID,"publicKey":f.phone}),
        )
        .await
        .unwrap();
    let decision = read(&mut ws).await;
    assert_eq!(decision["approved"], true);
    assert_eq!(decision["verificationProtocol"], 2);
    send(
        &mut ws,
        f.relay(json!({"type":"codex_thread_request","id":"r"}), 2, 2),
    )
    .await;
    assert_eq!(read(&mut ws).await["seq"], 2);
    let Event::Connected(_) = event(&mut f.rx).await else {
        panic!()
    };
    let Event::Message(_, req) = event(&mut f.rx).await else {
        panic!()
    };
    assert_eq!(req["type"], "codex_thread_request");
    f.net.shutdown().await;
}
