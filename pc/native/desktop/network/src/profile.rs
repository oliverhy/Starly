//! Legacy StarlyBridge config.json, including per-field user-DPAPI protection.
//! The store retains original ciphertext for unchanged secrets and merges
//! unknown fields. A failed save cannot commit a pin or a counter in memory.
use crate::{crypto, normalize_gateway_url, protect_secret, random, rid, unprotect_secret, Res, V};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine as _};
use serde::{
    de::{DeserializeOwned, Error, MapAccess, Visitor},
    ser::Serializer,
    Deserialize, Deserializer, Serialize,
};
use serde_json::json;
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt,
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    os::windows::{
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
    sync::{Arc, Mutex},
};
use windows_sys::Win32::Storage::FileSystem::*;
use zeroize::Zeroizing;

const LIMIT: usize = 4 * 1024 * 1024;
pub(crate) const CONFIG: &str = "config.json";
pub(crate) const QUEUE: &str = "codex_queue.json";

#[derive(Clone, Default)]
pub(crate) struct Protected {
    sealed: Arc<str>,
    raw: Arc<Zeroizing<String>>,
}
impl Protected {
    pub fn new(value: &str) -> Res<Self> {
        if value.is_empty() {
            return Ok(Self::default());
        }
        Ok(Self {
            sealed: protect_secret(value)?.into(),
            raw: Arc::new(Zeroizing::new(value.to_owned())),
        })
    }
    pub fn as_str(&self) -> &str {
        self.raw.as_str()
    }
    pub fn is_empty(&self) -> bool {
        self.raw.is_empty()
    }
    pub fn set(&mut self, value: &str) -> Res<()> {
        if self.as_str() != value {
            *self = Self::new(value)?;
        }
        Ok(())
    }
}
impl Serialize for Protected {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(&self.sealed)
    }
}
impl<'de> Deserialize<'de> for Protected {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let encoded = String::deserialize(d)?;
        if encoded.is_empty() {
            return Ok(Self::default());
        }
        let raw = unprotect_secret(&encoded).map_err(|_| D::Error::custom("credential invalid"))?;
        Ok(Self {
            sealed: encoded.into(),
            raw: Arc::new(Zeroizing::new(raw)),
        })
    }
}

/// Also reject duplicate keys in nested peer and counter maps. Parsing into an
/// ordinary serde_json::Value first would silently accept the final copy.
struct Unique(V);
impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct One;
        impl<'de> Visitor<'de> for One {
            type Value = Unique;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                write!(f, "a JSON document")
            }
            fn visit_bool<E: Error>(self, v: bool) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_u64<E: Error>(self, v: u64) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_i64<E: Error>(self, v: i64) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_f64<E: Error>(self, v: f64) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_str<E: Error>(self, v: &str) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_unit<E: Error>(self) -> Result<Unique, E> {
                Ok(Unique(V::Null))
            }
            fn visit_seq<S: serde::de::SeqAccess<'de>>(
                self,
                mut seq: S,
            ) -> Result<Unique, S::Error> {
                let mut items = Vec::new();
                while let Some(Unique(item)) = seq.next_element()? {
                    items.push(item);
                }
                Ok(Unique(V::Array(items)))
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Unique, A::Error> {
                let mut obj = serde_json::Map::new();
                while let Some(key) = map.next_key::<String>()? {
                    if obj.contains_key(&key) {
                        return Err(A::Error::custom("duplicate field"));
                    }
                    obj.insert(key, map.next_value::<Unique>()?.0);
                }
                Ok(Unique(V::Object(obj)))
            }
        }
        d.deserialize_any(One)
    }
}
pub(crate) fn strict<T: DeserializeOwned>(data: &[u8]) -> Res<T> {
    let input: Unique = serde_json::from_slice(data).map_err(|_| "文件存在格式错误或重复的字段")?;
    serde_json::from_value(input.0).map_err(|_| "文件缺少必要字段或无法解密".into())
}

#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Data {
    pub port: u16,
    pub pairing_code: String,
    #[serde(rename = "token_protected")]
    pub token: Protected,
    #[serde(rename = "gateway_token_protected")]
    pub gateway_token: Protected,
    #[serde(rename = "gateway_private_key_protected")]
    pub private: Protected,
    #[serde(rename = "gateway_session_token_protected", default)]
    pub session: Protected,
    #[serde(rename = "gateway_device_credential_protected", default)]
    pub credential: Protected,
    #[serde(default)]
    pub gateway_url: String,
    #[serde(default)]
    pub gateway_migration_from: String,
    #[serde(rename = "gateway_pairing_id")]
    pub pair: String,
    #[serde(rename = "gateway_device_id")]
    pub device: String,
    #[serde(rename = "gateway_public_key")]
    pub public: String,
    #[serde(rename = "gateway_last_seq", default)]
    pub last_seq: u64,
    #[serde(rename = "gateway_send_counter", default)]
    pub reserved: u64,
    #[serde(rename = "gateway_received_counters", default)]
    pub received: BTreeMap<String, u64>,
    #[serde(rename = "gateway_peer_public_keys", default)]
    pub pins: BTreeMap<String, String>,
    #[serde(rename = "gateway_verified_peer_keys", default)]
    pub verified: BTreeMap<String, String>,
    #[serde(rename = "gateway_peer_trust_initialized", default)]
    pub initialized: bool,
    #[serde(rename = "revoked_phone_ids", default)]
    pub revoked: BTreeSet<String>,
    #[serde(rename = "phone_display_names", default)]
    pub names: BTreeMap<String, String>,
    #[serde(rename = "reported_phone_names", default)]
    pub reported: BTreeMap<String, String>,
    #[serde(rename = "autostart_enabled", default = "yes")]
    pub autostart: bool,
    #[serde(rename = "native_questions_enabled", default = "yes")]
    pub questions: bool,
    #[serde(flatten)]
    extra: BTreeMap<String, V>,
}
fn yes() -> bool {
    true
}
pub(crate) fn id_ok(id: &str) -> bool {
    (1..=128).contains(&id.len())
        && id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-' | b'.'))
}
pub(crate) fn lan_id(id: &str) -> bool {
    id.strip_prefix("phone-")
        .is_some_and(|part| (8..=120).contains(&part.len()) && id_ok(part))
}
pub(crate) fn label(name: &str) -> bool {
    name.chars().count()<=48 && !name.chars().any(|c| c.is_control()||
        matches!(c,'\u{200b}'..='\u{200f}'|'\u{2028}'..='\u{202e}'|'\u{2066}'..='\u{2069}'|'\u{feff}'))
}
pub(crate) fn new_token() -> Res<Protected> {
    Protected::new(&URL_SAFE_NO_PAD.encode(random::<32>()?))
}
pub(crate) fn code(old: &str) -> Res<String> {
    loop {
        let n = u32::from_le_bytes(random()?);
        if n >= u32::MAX / 1_000_000 * 1_000_000 {
            continue;
        }
        let value = format!("{:06}", n % 1_000_000);
        if old != value {
            return Ok(value);
        }
    }
}
impl Data {
    fn create(port: u16) -> Res<Self> {
        let (key, public) = crypto::identity()?;
        Ok(Self {
            port,
            pairing_code: code("")?,
            token: new_token()?,
            gateway_token: new_token()?,
            private: Protected::new(&key)?,
            session: Protected::default(),
            credential: Protected::default(),
            gateway_url: String::new(),
            gateway_migration_from: String::new(),
            pair: rid()?,
            device: format!("bridge-{}", hex::encode(random::<12>()?)),
            public,
            last_seq: 0,
            reserved: 0,
            received: BTreeMap::new(),
            pins: BTreeMap::new(),
            verified: BTreeMap::new(),
            initialized: false,
            revoked: BTreeSet::new(),
            names: BTreeMap::new(),
            reported: BTreeMap::new(),
            autostart: false,
            questions: true,
            extra: BTreeMap::new(),
        })
    }
    pub fn configure(
        &mut self,
        endpoint: String,
        pair: String,
        token: &str,
        confirmed: bool,
    ) -> Res<()> {
        let url = normalize_gateway_url(&endpoint)?;
        if !confirmed {
            return Err("请先在本机确认变更公网服务器".into());
        }
        if (!url.is_empty() && (!id_ok(&pair) || pair.len() < 8))
            || (!token.is_empty() && !(32..=512).contains(&token.chars().count()))
        {
            return Err("请检查公网凭据和 Pairing ID".into());
        }
        if !url.is_empty() && pair != self.pair && token.is_empty() {
            return Err("更换配对标识需要新的凭据".into());
        }
        if endpoint.is_empty() || self.pair != pair || self.gateway_url != url || !token.is_empty()
        {
            self.gateway_migration_from.clear();
        }
        if url.is_empty() || pair != self.pair || (!token.is_empty() && self.gateway_url != url) {
            let (private, public) = crypto::identity()?;
            self.private = Protected::new(&private)?;
            self.public = public;
            self.device = format!("bridge-{}", hex::encode(random::<12>()?));
            self.last_seq = 0;
            self.reserved = 0;
            self.received.clear();
            self.pins.clear();
            self.verified.clear();
            self.initialized = false;
            self.session = Protected::default();
            self.credential = Protected::default();
        }
        if url.is_empty() {
            self.gateway_token = new_token()?;
            self.pair = rid()?;
        } else {
            if !token.is_empty() {
                self.gateway_token.set(token)?;
                self.session = Protected::default();
                self.credential = Protected::default();
            }
            self.pair = pair;
        }
        self.gateway_url = url;
        Ok(())
    }
    pub fn validate(&self) -> Res<()> {
        for k in [
            "token",
            "gateway_token",
            "gateway_private_key",
            "gateway_session_token",
            "gateway_device_credential",
        ] {
            if self.extra.get(k).is_some_and(|v| !v.is_null() && v != "") {
                return Err("检测到未保护的配置".into());
            }
        }
        if self.port == 0
            || self.pairing_code.len() != 6
            || !self.pairing_code.bytes().all(|c| c.is_ascii_digit())
            || self.token.as_str().len() < 32
            || self.gateway_token.as_str().len() < 32
            || !id_ok(&self.device)
            || !id_ok(&self.pair)
        {
            return Err("设备配置不完整".into());
        }
        if crypto::public_of(&crypto::private(self.private.as_str())?) != self.public {
            return Err("本机公私钥不匹配".into());
        }
        for (id, key) in self.pins.iter().chain(self.verified.iter()) {
            if !id_ok(id) {
                return Err("配对设备编号不正确".into());
            }
            crypto::public(key)?;
        }
        for (id, key) in &self.verified {
            if !self.revoked.contains(id) && self.pins.get(id).is_some_and(|pin| pin != key) {
                return Err("设备指纹不一致".into());
            }
        }
        if self.revoked.iter().any(|id| !id_ok(id)) {
            return Err("撤销记录不正确".into());
        }
        if !self.gateway_url.is_empty() {
            // Legacy profiles sometimes omit /ws. Preserve the exact stored
            // value, normalize only when opening a socket or creating an invite.
            normalize_gateway_url(&self.gateway_url)?;
            if !self.gateway_url.starts_with("wss://")
                && !self.gateway_url.starts_with("ws://127.0.0.1:")
            {
                return Err("网关地址无效".into());
            }
        }
        Ok(())
    }
    pub fn verified(&self, id: &str) -> bool {
        !self.revoked.contains(id)
            && self
                .verified
                .get(id)
                .is_some_and(|pin| self.pins.get(id) == Some(pin))
    }
    pub fn settings(&self) -> V {
        json!({"port":self.port,"gatewayUrl":self.gateway_url,"gatewayPairingId":self.pair,"gatewayDeviceId":self.device,
               "nativeQuestionsEnabled":self.questions,"autostartEnabled":self.autostart})
    }
}

#[derive(PartialEq, Eq, Debug)]
pub(crate) struct Mark {
    volume: u32,
    index: u64,
    length: u64,
    written: u64,
}
pub(crate) fn regular_dir(p: &Path) -> Res<()> {
    let info = p.symlink_metadata().map_err(|_| "数据目录不存在")?;
    if !info.is_dir() || info.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err("目录类型异常".into());
    }
    Ok(())
}
pub(crate) fn regular(p: &Path) -> Res<(File, Mark)> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(p)
        .map_err(|_| "无法打开原文件")?;
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: file owns this handle for the duration of the Win32 query.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0
        || info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY) != 0
        || info.nNumberOfLinks != 1
    {
        return Err("文件类型异常".into());
    }
    let wide = |hi: u32, lo: u32| ((hi as u64) << 32) | lo as u64;
    let mark = Mark {
        volume: info.dwVolumeSerialNumber,
        index: wide(info.nFileIndexHigh, info.nFileIndexLow),
        length: wide(info.nFileSizeHigh, info.nFileSizeLow),
        written: wide(
            info.ftLastWriteTime.dwHighDateTime,
            info.ftLastWriteTime.dwLowDateTime,
        ),
    };
    Ok((file, mark))
}
pub(crate) fn file_present(p: &Path) -> Res<bool> {
    match p.symlink_metadata() {
        Ok(_) => Ok(true),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        _ => Err("无法核对配置目录".into()),
    }
}
pub(crate) fn read_limited(p: &Path, limit: usize) -> Res<Vec<u8>> {
    let (file, mark) = regular(p)?;
    if mark.length > limit as u64 {
        return Err("配置过大".into());
    }
    let mut bytes = Vec::with_capacity(mark.length as usize);
    file.take(limit as u64 + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| "读取配置失败")?;
    if bytes.len() as u64 != mark.length {
        return Err("读取时文件大小改变".into());
    }
    Ok(bytes)
}

pub(crate) fn write_new(p: &Path, bytes: &[u8]) -> Res<()> {
    let mut f = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(p)
        .map_err(|_| "无法创建临时文件")?;
    if f.write_all(bytes).and_then(|_| f.sync_all()).is_err() {
        drop(f);
        let _ = fs::remove_file(p);
        return Err("保存文件失败".into());
    }
    Ok(())
}
pub(crate) fn replace(p: &Path, bytes: &[u8], check: impl FnOnce() -> bool) -> Res<()> {
    let tmp = p.with_extension(format!("{}.tmp", rid()?));
    write_new(&tmp, bytes)?;
    if !check() || fs::rename(&tmp, p).is_err() {
        let _ = fs::remove_file(tmp);
        return Err("数据发生变化或无法保存，原文件已保留".into());
    }
    Ok(())
}

struct Store {
    raw: Vec<u8>,
    data: Arc<Data>,
}
struct Shared {
    root: PathBuf,
    store: Mutex<Store>,
    active: AtomicBool,
}
#[derive(Clone)]
pub struct Profile(Arc<Shared>);
impl Profile {
    pub fn create(root: &Path, port: u16) -> Res<Self> {
        if !file_present(root)? {
            fs::create_dir_all(root).map_err(|_| "无法创建数据目录")?;
        }
        regular_dir(root)?;
        let path = root.join(CONFIG);
        if file_present(&path)?
            || file_present(&root.join(QUEUE))?
            || file_present(&root.join("migration-backups"))?
        {
            return Err("拒绝覆盖已有配置或重新建立有历史记录的设备".into());
        }
        let data = Data::create(port)?;
        let raw = serde_json::to_vec(&data).map_err(|_| "生成配置失败")?;
        write_new(&path, &raw)?;
        Ok(Self::from_parts(root, raw, data))
    }
    fn from_parts(root: &Path, raw: Vec<u8>, data: Data) -> Self {
        Self(Arc::new(Shared {
            root: root.to_path_buf(),
            store: Mutex::new(Store {
                raw,
                data: Arc::new(data),
            }),
            active: AtomicBool::new(false),
        }))
    }
    pub(crate) fn load(root: &Path) -> Res<Self> {
        regular_dir(root)?;
        let raw = read_limited(&root.join(CONFIG), LIMIT)?;
        let data: Data = strict(&raw)?;
        data.validate()?;
        Ok(Self::from_parts(root, raw, data))
    }
    pub fn root(&self) -> &Path {
        &self.0.root
    }
    pub fn settings(&self) -> V {
        self.data().settings()
    }
    /// Legacy attachment IDs without exposing the LAN bearer to other modules.
    pub fn sign_resource(&self, identity: &[u8]) -> String {
        use hmac::{Hmac, Mac};
        let data = self.data();
        let mut signer = Hmac::<sha2::Sha256>::new_from_slice(data.token.as_str().as_bytes())
            .expect("arbitrary-length HMAC key");
        signer.update(identity);
        hex::encode(&signer.finalize().into_bytes()[..16])
    }
    pub(crate) fn acquire(&self) -> Res<()> {
        self.0
            .active
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
            .map(|_| ())
            .map_err(|_| "已启动".into())
    }
    pub(crate) fn release(&self) {
        self.0.active.store(false, Ordering::Release);
    }
    pub(crate) fn active(&self) -> bool {
        self.0.active.load(Ordering::Acquire)
    }
    pub(crate) fn data(&self) -> Arc<Data> {
        self.0
            .store
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .data
            .clone()
    }
    pub(crate) fn checked(&self) -> bool {
        let Ok(store) = self.0.store.lock() else {
            return false;
        };
        regular_dir(self.root()).is_ok()
            && read_limited(&self.root().join(CONFIG), LIMIT).is_ok_and(|bytes| bytes == store.raw)
    }
    pub(crate) fn update<T>(&self, op: impl FnOnce(&mut Data) -> Res<T>) -> Res<T> {
        let mut state = self.0.store.lock().map_err(|_| "无法锁定配置")?;
        let mut data = (*state.data).clone();
        let result = op(&mut data)?;
        let bytes = serde_json::to_vec(&data).map_err(|_| "编码配置失败")?;
        let p = self.root().join(CONFIG);
        let unchanged = || {
            regular_dir(self.root()).is_ok()
                && read_limited(&p, LIMIT).is_ok_and(|raw| raw == state.raw)
        };
        if bytes == state.raw {
            return if unchanged() {
                Ok(result)
            } else {
                Err("配置已被其他程序更改".into())
            };
        }
        if bytes.len() > LIMIT {
            return Err("配置大小超过限制".into());
        }
        replace(&p, &bytes, unchanged)?;
        state.data = Arc::new(data);
        state.raw = bytes;
        Ok(result)
    }
    pub(crate) fn set_name(&self, id: &str, value: &str, reported: bool) -> Res<bool> {
        let value = value.trim();
        if !id_ok(id) || !label(value) {
            return Err("设备名须为 48 字以内的单行文字".into());
        }
        if reported && value.is_empty() {
            return Ok(false);
        }
        let current = self.data();
        let existing = if reported {
            &current.reported
        } else {
            &current.names
        };
        if existing.get(id).map(String::as_str).unwrap_or("") == value {
            return Ok(false);
        }
        self.update(|data| {
            if data.revoked.contains(id) {
                return Err("配对已撤销".into());
            }
            let names = if reported {
                &mut data.reported
            } else {
                &mut data.names
            };
            if value.is_empty() {
                names.remove(id);
            } else {
                if reported && names.len() >= 128 && !names.contains_key(id) {
                    if let Some(first) = names
                        .keys()
                        .find(|key| !data.pins.contains_key(*key))
                        .cloned()
                        .or_else(|| names.keys().next().cloned())
                    {
                        names.remove(&first);
                    }
                }
                names.insert(id.into(), value.into());
            }
            Ok(true)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;
    #[test]
    fn preserves_secrets_and_rejects_foreign_changes() {
        let dir = tempdir().unwrap();
        let p = Profile::create(dir.path(), 8765).unwrap();
        assert!(Profile::create(dir.path(), 8765).is_err());
        let path = dir.path().join(CONFIG);
        let before = fs::read(&path).unwrap();
        assert!(!String::from_utf8_lossy(&before).contains(p.data().token.as_str()));
        let p = Profile::load(dir.path()).unwrap();
        p.set_name("phone-00000000", "我的设备", true).unwrap();
        p.set_name("phone-00000000", "家人手机", false).unwrap();
        let reloaded = Profile::load(dir.path()).unwrap();
        assert_eq!(reloaded.data().names["phone-00000000"], "家人手机");
        assert_eq!(reloaded.data().reported["phone-00000000"], "我的设备");
        let old: V = strict(&before).unwrap();
        let new: V = strict(&fs::read(&path).unwrap()).unwrap();
        assert_eq!(old["token_protected"], new["token_protected"]);
        fs::write(&path, b"replacement").unwrap();
        assert!(p.set_name("phone-00000000", "other", false).is_err());
        assert_eq!(fs::read(&path).unwrap(), b"replacement");
    }
    #[test]
    fn duplicate_fields_rejected() {
        assert!(strict::<V>(br#"{"field":{"a":1,"a":2}}"#).is_err());
    }
    #[test]
    fn omitted_path_preserved_on_save() {
        let dir = tempdir().unwrap();
        let p = Profile::create(dir.path(), 8765).unwrap();
        for url in [
            "wss://example.invalid:8443",
            "wss://example.invalid:8443/",
            "wss://example.invalid:8443/ws/",
        ] {
            p.update(|d| {
                d.gateway_url = url.to_owned();
                Ok(())
            })
            .unwrap();
            let loaded = Profile::load(dir.path()).unwrap();
            assert_eq!(loaded.data().gateway_url, url);
            assert_eq!(
                normalize_gateway_url(&loaded.data().gateway_url).unwrap(),
                "wss://example.invalid:8443/ws"
            );
        }
    }
}
