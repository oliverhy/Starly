//! Independent lab identity. Never read or overwrite the installed configuration.
use crate::{json, node::random, Result, V};
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::{Arc, Mutex},
};
use tokio::sync::watch;
use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};
use zeroize::{Zeroize, Zeroizing};

fn dpapi(data: &[u8], protect: bool) -> Result<Zeroizing<Vec<u8>>> {
    if data.is_empty() || data.len() > 1024 * 1024 {
        return Err("invalid protected data size");
    }
    let blob = |input: &[u8]| CRYPT_INTEGER_BLOB {
        cbData: input.len() as u32,
        pbData: input.as_ptr().cast_mut(),
    };
    let mut result = CRYPT_INTEGER_BLOB::default();
    let entropy = blob(b"StarlyBridge-Lab-Desktop-v1");
    let src = blob(data);

    // SAFETY: input slices remain valid, DPAPI owns the output until LocalFree.
    unsafe {
        let ok = if protect {
            CryptProtectData(
                &src,
                null(),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut result,
            )
        } else {
            CryptUnprotectData(
                &src,
                null_mut(),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut result,
            )
        };
        if ok == 0 || result.pbData.is_null() {
            return Err("Windows profile encryption failed");
        }
        let slice = std::slice::from_raw_parts_mut(result.pbData, result.cbData as usize);
        let out = Zeroizing::new(slice.to_vec());
        slice.zeroize();
        LocalFree(result.pbData.cast());
        Ok(out)
    }
}
#[derive(Serialize, Deserialize, Clone, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Remote {
    pub url: String,
    pub phone: String,
    pub public: String,
    pub credential: String,
    pub session: String,
    pub secret: String,
    pub reserved: u64,
    pub received: u64,
    pub seq: u64,
}
#[derive(Clone, PartialEq, Serialize, Deserialize)]
struct Device {
    token: String,
    reported: String,
    alias: String,
}
#[derive(Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Data {
    version: u8,
    pub bridge: String,
    pub pair: String,
    pub private: String,
    journal: String,
    phones: BTreeMap<String, Device>,
    pub gateway: Option<Remote>,
    #[serde(default)]
    revoked_remote: Option<String>,
}
pub fn phone_id(id: &str) -> bool {
    id.strip_prefix("phone-").is_some_and(|part| {
        (8..=120).contains(&part.len())
            && part
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_' | b'.'))
    })
}
fn label(name: &str) -> bool {
    name.chars().count() <= 48
        && !name.chars().any(|c| {
            c.is_control()
                || ('\u{202a}'..='\u{202e}').contains(&c)
                || ('\u{2066}'..='\u{2069}').contains(&c)
        })
}
struct Store {
    path: PathBuf,
    data: Data,
    // Detect deletion or out-of-band change before replacing anything.
    sealed: Vec<u8>,
    _lock: fs::File,
}
impl Store {
    fn unchanged(&self) -> bool {
        if self.sealed.is_empty() {
            self.path.try_exists().ok() == Some(false)
        } else {
            self.path
                .symlink_metadata()
                .is_ok_and(|m| m.is_file() && m.len() == self.sealed.len() as u64)
                && fs::read(&self.path).is_ok_and(|raw| raw == self.sealed)
        }
    }
    fn persist(&mut self, next: Data) -> Result<()> {
        let plain = Zeroizing::new(serde_json::to_vec(&next).map_err(|_| "settings")?);
        let sealed = dpapi(&plain, true)?.to_vec();
        let tmp = self.path.with_extension(format!("{}.tmp", random()?));
        let mut out = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&tmp)
            .map_err(|_| "profile temporary file")?;
        let write = out.write_all(&sealed).and_then(|_| out.sync_all());
        drop(out);
        if write.is_err() || !self.unchanged() || fs::rename(&tmp, &self.path).is_err() {
            let _ = fs::remove_file(tmp);
            return Err("cannot safely replace lab profile");
        }
        self.data = next;
        self.sealed = sealed;
        Ok(())
    }
}

#[derive(Clone)]
pub struct Profile {
    store: Arc<Mutex<Store>>,
    pub changed: watch::Sender<u64>,
}
impl Profile {
    pub fn open(folder: &Path) -> Result<Self> {
        let path = folder.join("lab-desktop.dpapi");
        let lock_path = folder.join("lab-desktop.lock");
        if lock_path.is_symlink() || path.is_symlink() {
            return Err("profile link refused");
        }
        let lock = OpenOptions::new()
            .read(true)
            .append(true)
            .create(true)
            .open(lock_path)
            .map_err(|_| "profile lock")?;
        lock.try_lock().map_err(|_| "desktop already open")?;
        let (data, sealed) = if path.try_exists().map_err(|_| "profile inaccessible")? {
            let meta = path.symlink_metadata().map_err(|_| "profile metadata")?;
            if !meta.is_file() || meta.len() > 1024 * 1024 {
                return Err("profile invalid");
            }
            let sealed = fs::read(&path).map_err(|_| "profile inaccessible")?;
            let data: Data = serde_json::from_slice(&dpapi(&sealed, false)?)
                .map_err(|_| "invalid desktop profile")?;
            if data.version != 1
                || data.phones.len() > 64
                || data.phones.keys().any(|id| !phone_id(id))
            {
                return Err("invalid desktop profile");
            }
            (data, sealed)
        } else {
            if folder.join("lab-queue.v1").try_exists().unwrap_or(true) {
                return Err("cannot reset missing profile");
            }
            let key = Zeroizing::new(hex::decode(random()?).map_err(|_| "random")?);
            (
                Data {
                    version: 1,
                    bridge: format!("bridge-{}", &random()?[..24]),
                    pair: random()?[..32].to_string(),
                    private: B64.encode(&key[..]),
                    journal: random()?,
                    phones: BTreeMap::new(),
                    gateway: None,
                    revoked_remote: None,
                },
                vec![],
            )
        };
        let mut store = Store {
            data,
            path,
            sealed,
            _lock: lock,
        };
        if store.sealed.is_empty() {
            store.persist(store.data.clone())?;
        }
        Ok(Self {
            store: Arc::new(Mutex::new(store)),
            changed: watch::channel(0).0,
        })
    }

    pub fn snapshot(&self) -> Data {
        self.store.lock().unwrap().data.clone()
    }
    pub fn journal(&self) -> Result<Zeroizing<[u8; 32]>> {
        let mut key = Zeroizing::new([0; 32]);
        hex::decode_to_slice(
            self.store.lock().unwrap().data.journal.as_str(),
            key.as_mut(),
        )
        .map_err(|_| "journal key")?;
        Ok(key)
    }
    fn update(&self, f: impl FnOnce(&mut Data) -> Result<()>) -> Result<()> {
        let mut store = self.store.lock().map_err(|_| "profile lock")?;
        let mut new = store.data.clone();
        f(&mut new)?;
        if new != store.data {
            store.persist(new)?;
        }
        Ok(())
    }
    pub fn remote(&self, op: impl FnOnce(&mut Remote) -> Result<()>) -> Result<()> {
        self.update(|data| op(data.gateway.as_mut().ok_or("no lab gateway")?))
    }
    pub fn check_remote(&self, phone: &str) -> Result<()> {
        let store = self.store.lock().map_err(|_| "profile lock")?;
        if !store
            .data
            .gateway
            .as_ref()
            .is_some_and(|peer| peer.phone == phone)
            || !store.unchanged()
        {
            return Err("revoked or changed profile");
        }
        Ok(())
    }
    pub fn bind_remote(&self, remote: Remote) -> Result<()> {
        self.update(|data| {
            if !phone_id(&remote.phone) {
                return Err("invalid peer id");
            }
            if data.revoked_remote.is_some() {
                return Err("public pairing was revoked");
            }
            if let Some(active) = &data.gateway {
                if active.url != remote.url
                    || active.phone != remote.phone
                    || active.public != remote.public
                {
                    return Err("gateway or peer changed");
                }
            } else {
                data.gateway = Some(remote);
            }
            Ok(())
        })
    }
    pub fn valid(&self, id: &str, token: &str) -> bool {
        use subtle::ConstantTimeEq;
        self.store
            .lock()
            .unwrap()
            .data
            .phones
            .get(id)
            .is_some_and(|d| bool::from(d.token.as_bytes().ct_eq(token.as_bytes())))
    }
    pub fn register(&self, id: &str, token: &str) -> Result<()> {
        self.update(|data| {
            if !phone_id(id) || data.phones.len() >= 64 || data.phones.contains_key(id) {
                return Err("invalid or paired device");
            }
            data.phones.insert(
                id.into(),
                Device {
                    token: token.into(),
                    alias: String::new(),
                    reported: String::new(),
                },
            );
            Ok(())
        })
    }

    pub fn rename(&self, id: &str, name: &str, manual: bool) -> Result<()> {
        let name = name.trim();
        if !label(name) || (!manual && name.is_empty()) {
            return Err("invalid name");
        }
        self.update(|data| {
            let device = data.phones.get_mut(id).ok_or("not paired")?;
            if manual {
                device.alias = name.into();
            } else {
                device.reported = name.into();
            }
            Ok(())
        })
    }
    pub fn remove(&self, id: &str) -> Result<()> {
        self.update(|data| {
            let local = data.phones.remove(id).is_some();
            let public = data.gateway.as_ref().is_some_and(|g| g.phone == id);
            if public {
                data.gateway = None;
                data.revoked_remote = Some(id.to_owned());
            }
            if !local && !public {
                return Err("not paired");
            }
            Ok(())
        })?;
        self.changed.send_modify(|n| *n += 1);
        Ok(())
    }
    pub fn devices(&self) -> Vec<V> {
        let store = self.store.lock().unwrap();
        let data = &store.data;
        let mut rows:Vec<_>=data.phones.iter().map(|(id,d)|{
            let name=if !d.alias.is_empty(){&d.alias}else if !d.reported.is_empty(){&d.reported}else{id};
            json!({"id":id,"name":name,"lan":true,"remote":data.gateway.as_ref().is_some_and(|r|r.phone==*id)})
        }).collect();
        if let Some(g) = &data.gateway {
            if !data.phones.contains_key(&g.phone) {
                rows.push(json!({"id":g.phone,"name":g.phone,"lan":false,"remote":true}));
            }
        }
        rows
    }
}
