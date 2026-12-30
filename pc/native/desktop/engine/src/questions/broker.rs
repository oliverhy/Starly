//! Authenticate only opaque call identifiers on a loopback stream. The
//! transcript, *not* the hook request, is the authority for phone prompts.
use super::*;
use hmac::{Hmac, Mac};
use sha2::Sha256;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::time::{sleep, timeout};
use zeroize::Zeroizing;
type Auth = Hmac<Sha256>;
const BAD: &str = "提问扩展未连接";
struct Registration {
    file: PathBuf,
    stamp: safe::Stamp,
}
impl Drop for Registration {
    fn drop(&mut self) {
        if safe::unchanged(&self.file, Some(self.stamp)).is_ok() {
            let _ = std::fs::remove_file(&self.file);
        }
    }
}
fn publish(path: PathBuf, port: u16, key: &[u8]) -> R<Registration> {
    let root = path.parent().ok_or(BAD)?;
    if let Err(e) = std::fs::create_dir(root) {
        if e.kind() != std::io::ErrorKind::AlreadyExists {
            return Err(BAD);
        }
    }
    let old = safe::open(&path)?.map(|f| f.1);
    let stamp = safe::save(&path, old, &json!({"port":port,"secret":hex::encode(key)}))?;
    Ok(Registration { file: path, stamp })
}
fn sign(key: &[u8], body: &V) -> Auth {
    let mut mac = Auth::new_from_slice(key).expect("32 byte HMAC key");
    mac.update(body.to_string().as_bytes());
    mac
}
async fn read_request(stream: &mut TcpStream, key: &[u8]) -> R<[String; 4]> {
    let mut buf = Vec::new();
    while buf.len() <= 1024 {
        let b = stream.read_u8().await.map_err(|_| BAD)?;
        if b == b'\n' {
            break;
        }
        buf.push(b);
    }
    if buf.len() > 1024 {
        return Err(BAD);
    }
    let (fields, proof): ([String; 4], String) = serde_json::from_slice(&buf).map_err(|_| BAD)?;
    if !fields.iter().all(|s| safe_id(s)) || !thread_id(&fields[1]) {
        return Err(BAD);
    }
    sign(key, &json!(fields))
        .verify_slice(&hex::decode(proof).map_err(|_| BAD)?)
        .map_err(|_| BAD)?;
    Ok(fields)
}
pub(super) async fn refresh(mut tail: Tail) -> R<Tail> {
    tokio::task::spawn_blocking(move || {
        tail.refresh()?;
        Ok(tail)
    })
    .await
    .map_err(|_| BAD)?
}
impl Engine {
    /// The shipped StarlyQuestion helper reads LOCALAPPDATA/StarlyBridge,
    /// never the roaming APPDATA directory holding the queue and config.
    /// Validate the destination without publishing or creating anything.
    pub fn set_question_root(&self, root: PathBuf) -> Result<(), String> {
        use std::{
            os::windows::fs::MetadataExt,
            path::{Component, Prefix},
        };
        use windows_sys::Win32::Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT;
        let invalid = "电脑提问扩展的本机目录不可用，未改变共享服务或配对";
        if self.0.launched.load(Ordering::Acquire)
            || self.0.closed.load(Ordering::Acquire)
            || !root.is_absolute()
            || !matches!(root.components().next(),Some(Component::Prefix(p)) if matches!(p.kind(),Prefix::Disk(_)|Prefix::VerbatimDisk(_)))
            || root.components().any(|p| matches!(p, Component::ParentDir))
            || root.file_name().is_none()
        {
            return Err(invalid.into());
        }
        let parent = root.parent().ok_or(invalid)?;
        let dir = parent.symlink_metadata().map_err(|_| invalid)?;
        if !dir.is_dir() || dir.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(invalid.into());
        }
        if let Ok(dir) = root.symlink_metadata() {
            if !dir.is_dir() || dir.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(invalid.into());
            }
        }
        let target = parent
            .canonicalize()
            .map_err(|_| invalid)?
            .join(root.file_name().ok_or(invalid)?);
        let roaming = self.0.data_root.canonicalize().map_err(|_| invalid)?;
        let alias = target.to_string_lossy().to_lowercase();
        let other = roaming.to_string_lossy().to_lowercase();
        if Path::new(&alias).starts_with(other) {
            return Err(invalid.into());
        }
        self.0
            .question_root
            .set(root)
            .map_err(|_| "本机提问端点目录已初始化".into())
    }
    pub(super) async fn hook_server(&self) {
        let Some(local) = self.0.question_root.get() else {
            return;
        };
        let Ok(listener) = TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0)).await else {
            return;
        };
        let Ok(addr) = listener.local_addr() else {
            return;
        };
        let mut secret = Zeroizing::new([0u8; 32]);
        if getrandom::getrandom(&mut *secret).is_err() {
            return;
        }
        let key = Arc::new(secret);
        let path = local.join("phone-question.json");
        let signing = key.clone();
        let Ok(Ok(_guard)) =
            tokio::task::spawn_blocking(move || publish(path, addr.port(), &signing[..])).await
        else {
            return;
        };
        self.book(|s| s.hook = true);
        let permits = Arc::new(tokio::sync::Semaphore::new(12));
        let seen = Arc::new(SyncMutex::new(HashMap::<String, Instant>::new()));
        while self.live() {
            let Ok((mut stream, who)) = listener.accept().await else {
                break;
            };
            if !who.ip().is_loopback() || !self.question_peer() {
                continue;
            }
            let Ok(slot) = permits.clone().try_acquire_owned() else {
                continue;
            };
            let me = self.clone();
            let key = key.clone();
            let seen = seen.clone();
            let generation = self.question_generation();
            self.track(tokio::spawn(async move {
                let _slot = slot;
                let prepare = async {
                    let [nonce, t, call, identity] = read_request(&mut stream, &key[..]).await?;
                    let mut tail = Tail::new(&t, me.resolve(&t).await.ok_or(BAD)?);
                    for _ in 0..8 {
                        tail = refresh(tail).await?;
                        if tail.proposed.contains_key(&call) {
                            break;
                        }
                        sleep(Duration::from_millis(100)).await;
                    }
                    let f = tail.proposed.get(&call).ok_or(BAD)?.clone();
                    if f.key != identity || !(-4..40).contains(&(now() as i64 - f.stamp)) {
                        return Err(BAD);
                    }
                    Ok::<_, &str>((nonce, tail, f))
                };
                let Ok(Ok((nonce, tail, form))) = timeout(Duration::from_secs(2), prepare).await
                else {
                    return;
                };
                if !me.listening(generation) {
                    return;
                }
                {
                    let now = Instant::now();
                    let mut seen = seen.lock().unwrap();
                    seen.retain(|_, until| *until > now);
                    if seen.contains_key(&form.key) || seen.len() >= 256 {
                        return;
                    }
                    seen.insert(form.key.clone(), now + Duration::from_secs(180));
                }
                let id = form.first_key();
                let (tx, rx) = oneshot::channel();
                let added = me.book(|s| {
                    if !me.listening(generation)
                        || s.forms.len() >= 32
                        || s.forms.contains_key(&id)
                        || s.retired.contains(&id)
                        || s.forms
                            .values()
                            .filter(|f| matches!(f.to, Destination::First { .. }))
                            .count()
                            >= 8
                    {
                        return false;
                    }
                    let to = Destination::First {
                        tx,
                        deadline: Instant::now() + Duration::from_secs(5),
                        ack: false,
                    };
                    s.forms.insert(
                        id.clone(),
                        Entry {
                            form: form.clone(),
                            to,
                        },
                    );
                    true
                });
                if !added {
                    return;
                }
                let _ = me
                    .wait_for_phone(stream, key, nonce, tail, form, rx, generation)
                    .await;
                me.book(|s| s.retire(&id));
            }));
        }
        self.book(|s| s.hook = false);
    }

    #[allow(clippy::too_many_arguments)]
    async fn wait_for_phone(
        &self,
        mut stream: TcpStream,
        key: Arc<Zeroizing<[u8; 32]>>,
        nonce: String,
        mut tail: Tail,
        form: Form,
        mut rx: oneshot::Receiver<Answer>,
        generation: u64,
    ) -> R<()> {
        let id = form.first_key();
        let mut deadline = Instant::now();
        let mut byte = [0u8; 1];
        let answer = loop {
            if !self.listening(generation) {
                return Err(BAD);
            }
            let time = {
                let state = self.0.monitor.state.lock().unwrap();
                match state.forms.get(&id) {
                    Some(Entry {
                        to: Destination::First { deadline: d, .. },
                        ..
                    }) => *d,
                    // Claim removes the entry synchronously. Keep its last
                    // checked deadline only while awaiting the claimed reply.
                    _ => deadline,
                }
            };
            deadline = time;
            tokio::select! {
                biased;
                _=stream.read(&mut byte)=>return Err(BAD),
                answer=&mut rx=>break answer.map_err(|_|BAD)?,
                _=self.0.monitor.toggle.notified()=>(),
                _=sleep(deadline.saturating_duration_since(Instant::now()).min(Duration::from_millis(200)))=>{
                    if Instant::now()>=deadline{
                        let pending=self.0.monitor.state.lock().unwrap().forms.get(&id).is_some_and(|e|
                            matches!(e.to,Destination::First{deadline,..} if deadline>Instant::now()));
                        if !pending{return Err(BAD)}
                    }
                }
            }
        };
        tail = refresh(tail).await?;
        if !answer.valid(self)
            || !self.listening(generation)
            || tail.proposed.get(&form.call) != Some(&form)
            || answer.form != form
        {
            return Err(BAD);
        }
        let payload = &answer.payload["answers"];
        tail.expected = Some((form.key.clone(), format!("{REASON}{}", form.reply(payload))));
        let proof = sign(&key[..], &json!([nonce, form.key, payload]));
        let response = format!(
            "{}\n",
            json!([payload, hex::encode(proof.finalize().into_bytes())])
        );
        if response.len() > 65536 {
            return Err(BAD);
        }
        timeout(
            Duration::from_millis(700),
            stream.write_all(response.as_bytes()),
        )
        .await
        .map_err(|_| BAD)?
        .map_err(|_| BAD)?;
        let _ = stream.shutdown().await;
        for _ in 0..28 {
            sleep(Duration::from_millis(200)).await;
            tail = refresh(tail).await?;
            if tail.received || !tail.proposed.contains_key(&form.call) {
                break;
            }
        }
        let _ = answer.verified.send(tail.received);
        Ok(())
    }
}
