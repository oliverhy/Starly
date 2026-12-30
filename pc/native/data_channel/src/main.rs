//! Private data-channel helper. Only accepts length-prefixed input inherited
//! from the host, which authenticates encrypted signaling before launch.
//! No control port, outbound model access, files, microphone or video tracks.
use base64::{engine::general_purpose::STANDARD, Engine};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    io::{self, Read},
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::AsyncWriteExt,
    sync::{mpsc, Notify},
    time::{sleep, timeout},
};
use webrtc::{
    api::APIBuilder,
    data_channel::{data_channel_state::RTCDataChannelState, RTCDataChannel},
    ice_transport::ice_server::RTCIceServer,
    peer_connection::{
        configuration::RTCConfiguration, peer_connection_state::RTCPeerConnectionState,
        sdp::session_description::RTCSessionDescription, RTCPeerConnection,
    },
};

const MAX_RESPONSE: usize = 9 * 1024 * 1024;
const FRAGMENT: usize = 8192;
type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Offer {
    session: String,
    verified: bool,
    sdp: String,
    ice: Vec<RTCIceServer>,
}
fn validate(o: &Offer) -> bool {
    let mut tracks = o.sdp.lines().filter(|s| s.starts_with("m="));
    o.verified
        && o.session.len() == 32
        && o.session
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        && o.sdp.len() <= 65536
        && tracks
            .next()
            .is_some_and(|s| s.starts_with("m=application "))
        && tracks.next().is_none()
        && o.ice.len() <= 4
        && o.ice.iter().all(|v| {
            (1..=4).contains(&v.urls.len())
                && (1..=256).contains(&v.credential.len())
                && (1..=256).contains(&v.username.len())
                && v.urls.iter().all(|s| {
                    s.len() <= 512
                        && ["stun:", "turn:", "turns:"]
                            .iter()
                            .any(|prefix| s.starts_with(prefix))
                })
        })
}
fn allowed(data: &[u8]) -> bool {
    if data.len() > 16384 {
        return false;
    }
    let Ok(v) = serde_json::from_slice::<Value>(data) else {
        return false;
    };
    matches!(
        v["type"].as_str(),
        Some(
            "codex_thread_request"
                | "codex_resource_request"
                | "codex_snapshot_request"
                | "codex_queue_snapshot_request"
        )
    )
}
fn input(stream: &mut impl Read, max: usize) -> Result<Vec<u8>> {
    let mut size = [0; 4];
    stream.read_exact(&mut size)?;
    let len = u32::from_le_bytes(size) as usize;
    if !(1..=max).contains(&len) {
        return Err("invalid size".into());
    }
    let mut body = vec![0; len];
    stream.read_exact(&mut body)?;
    Ok(body)
}
async fn emit(tag: u8, bytes: &[u8]) -> Result<()> {
    let mut out = tokio::io::stdout();
    out.write_u8(tag).await?;
    out.write_u32_le(bytes.len() as u32).await?;
    out.write_all(bytes).await?;
    out.flush().await?;
    Ok(())
}

enum Event {
    Ready(Arc<RTCDataChannel>),
    Request(Vec<u8>),
}

fn listen(peer: &RTCPeerConnection, tx: mpsc::Sender<Event>, stop: Arc<Notify>) {
    let done = stop.clone();
    peer.on_peer_connection_state_change(Box::new(move |state| {
        if matches!(
            state,
            RTCPeerConnectionState::Failed | RTCPeerConnectionState::Closed
        ) {
            done.notify_one();
        }
        Box::pin(async {})
    }));
    let accepted = Arc::new(std::sync::atomic::AtomicBool::new(false));
    peer.on_data_channel(Box::new(move |channel| {
        if channel.label() != "starly-read-v1"
            || !channel.ordered()
            || channel.max_retransmits().is_some()
            || channel.max_packet_lifetime().is_some()
            || accepted.swap(true, std::sync::atomic::Ordering::AcqRel)
        {
            return Box::pin(async move {
                let _ = channel.close().await;
            });
        }
        let close = stop.clone();
        channel.on_close(Box::new(move || {
            close.notify_one();
            Box::pin(async {})
        }));
        let failed = stop.clone();
        channel.on_error(Box::new(move |_| {
            failed.notify_one();
            Box::pin(async {})
        }));
        let (messages, invalid) = (tx.clone(), stop.clone());
        channel.on_message(Box::new(move |msg| {
            if !msg.is_string
                || !allowed(&msg.data)
                || messages
                    .try_send(Event::Request(msg.data.to_vec()))
                    .is_err()
            {
                invalid.notify_one();
            }
            Box::pin(async {})
        }));
        let start = tx.clone();
        let weak = Arc::downgrade(&channel);
        channel.on_open(Box::new(move || {
            Box::pin(async move {
                if let Some(ch) = weak.upgrade() {
                    let _ = start.send(Event::Ready(ch)).await;
                }
            })
        }));
        Box::pin(async {})
    }));
}

async fn answer(peer: &RTCPeerConnection, sdp: String) -> Result<String> {
    peer.set_remote_description(RTCSessionDescription::offer(sdp)?)
        .await?;
    let response = peer.create_answer(None).await?;
    let mut gather = peer.gathering_complete_promise().await;
    peer.set_local_description(response).await?;
    gather.recv().await;
    let desc = peer.local_description().await.ok_or("no answer")?;
    Ok(desc.sdp)
}

async fn send(channel: &RTCDataChannel, session: &str, bytes: &[u8]) -> Result<()> {
    let mut id = [0u8; 16];
    getrandom::getrandom(&mut id).map_err(|_| "random")?;
    let transfer = format!("{:032x}", u128::from_be_bytes(id));
    let count = bytes.len().div_ceil(FRAGMENT);
    for (index, chunk) in bytes.chunks(FRAGMENT).enumerate() {
        timeout(Duration::from_secs(15),async{
            while channel.buffered_amount().await>256*1024 && channel.ready_state()==RTCDataChannelState::Open{
                sleep(Duration::from_millis(10)).await;
            }
            let packet=json!({"type":"rtc_fragment","sessionId":session,"transferId":transfer,
                              "count":count,"size":bytes.len(),"index":index,"data":STANDARD.encode(chunk)});
            channel.send_text(packet.to_string()).await
        }).await??;
    }
    emit(b'D', b"").await
}

async fn run() -> Result<()> {
    let offer: Offer = serde_json::from_slice(&input(&mut io::stdin().lock(), 128 * 1024)?)?;
    if !validate(&offer) {
        return Err("invalid offer".into());
    }
    let (tx, mut evt) = mpsc::channel(5);
    let (bodies, mut responses) = mpsc::channel(1);
    // Blocking stdin must not keep the runtime alive after a remote close.
    let stop = Arc::new(Notify::new());
    let eof = stop.clone();
    std::thread::spawn(move || {
        let mut pipe = io::stdin().lock();
        while let Ok(v) = input(&mut pipe, MAX_RESPONSE) {
            if bodies.blocking_send(v).is_err() {
                return;
            }
        }
        eof.notify_one();
    });
    let api = APIBuilder::new().build();
    let peer = api
        .new_peer_connection(RTCConfiguration {
            ice_servers: offer.ice,
            ..Default::default()
        })
        .await?;
    listen(&peer, tx, stop.clone());
    let session = offer.session;
    let serve = async {
        let sdp = timeout(Duration::from_secs(14), answer(&peer, offer.sdp)).await??;
        emit(b'A', sdp.as_bytes()).await?;
        let mut channel = None;
        let deadline = sleep(Duration::from_secs(30));
        tokio::pin!(deadline);
        loop {
            tokio::select! {
                _=&mut deadline, if channel.is_none()=>break,
                msg=evt.recv()=>match msg{
                    Some(Event::Ready(ch))=>channel=Some(ch),
                    Some(Event::Request(text))=>emit(b'R',&text).await?,
                    None=>break,
                },
                data=responses.recv(), if channel.is_some()=>match data{
                    Some(bytes)=>send(channel.as_ref().unwrap(),&session,&bytes).await?,
                    None=>break,
                }
            }
        }
        Ok::<(), Box<dyn std::error::Error + Send + Sync>>(())
    };
    let result = tokio::select! {biased; _=stop.notified()=>Ok(()), result=serve=>result };
    let _ = timeout(Duration::from_secs(2), peer.close()).await;
    result
}

fn main() {
    if std::env::args().nth(1).as_deref() != Some("--channel-v1") {
        return;
    }
    std::panic::set_hook(Box::new(|_| {}));
    let Ok(rt) = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    else {
        return;
    };
    let ok = rt.block_on(run()).is_ok();
    rt.shutdown_timeout(Duration::from_millis(500));
    if !ok {
        std::process::exit(2);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reads_only() {
        assert!(allowed(br#"{"type":"codex_resource_request"}"#));
        assert!(!allowed(br#"{"type":"codex_send"}"#));
        assert!(!allowed(br#"{"type":"codex_cancel"}"#));
        assert!(!allowed(br#"{"type":"codex_settings_apply"}"#));
        assert!(!allowed(&vec![32; 16385]));
    }
    #[test]
    fn requires_verification_and_one_data_track() {
        let mut o = Offer {
            verified: false,
            sdp: "m=application 7".to_owned(),
            session: "a".repeat(32),
            ice: vec![],
        };
        assert!(!validate(&o));
        o.verified = true;
        assert!(validate(&o));
        o.sdp.push_str("\r\nm=audio 9");
        assert!(!validate(&o));
    }
}
