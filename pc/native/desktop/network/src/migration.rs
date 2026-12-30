//! Single-writer handoff from the legacy desktop Bridge. This never changes
//! autostart, Codex hooks, gateway addresses, active work, or queue contents.
use crate::{
    now,
    profile::{
        file_present, read_limited, regular, regular_dir, replace, strict, write_new, Mark, CONFIG,
        QUEUE,
    },
    rid, transport, Profile, Res, V,
};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    ptr::null,
    sync::OnceLock,
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS, ERROR_FILE_NOT_FOUND, HANDLE},
    System::Threading::{CreateMutexW, OpenMutexW},
};

const NAME: &str = "Local\\StarlyBridge.SingleInstance";
const BACKUPS: &str = "migration-backups";
const STARTED: &str = "rust-started-v1.json";
const FORMAT: &str = "starly-rust-handoff-v1";
pub type QueueCheck = fn(&Path) -> Res<V>;

fn wide(name: &str) -> Vec<u16> {
    name.encode_utf16().chain(Some(0)).collect()
}

struct Single(usize);
impl Single {
    fn busy(name: &str) -> bool {
        let key = wide(name);
        // SAFETY: valid, NUL-terminated UTF16. OpenMutex is observational only.
        unsafe {
            let h = OpenMutexW(0x00100000, 0, key.as_ptr());
            if h.is_null() {
                return GetLastError() != ERROR_FILE_NOT_FOUND;
            }
            CloseHandle(h);
        }
        true
    }
    fn acquire(name: &str) -> Res<Self> {
        let key = wide(name);
        // SAFETY: valid UTF16; hold the named object for the entire service
        // lifetime. The legacy Bridge relies on existence, not thread ownership.
        unsafe {
            let h = CreateMutexW(null(), 0, key.as_ptr());
            if h.is_null() {
                return Err("无法取得单实例锁".into());
            }
            if GetLastError() == ERROR_ALREADY_EXISTS {
                CloseHandle(h);
                return Err("旧版仍在运行，请勿并行接管".into());
            }
            Ok(Self(h as usize))
        }
    }
}
impl Drop for Single {
    fn drop(&mut self) {
        // SAFETY: only the creating instance owns this HANDLE.
        unsafe {
            CloseHandle(self.0 as HANDLE);
        }
    }
}
#[derive(PartialEq, Eq)]
struct Revision(Mark, Option<Mark>);
fn revision(root: &Path) -> Res<Revision> {
    regular_dir(root)?;
    let config = regular(&root.join(CONFIG))?.1;
    let queue = root.join(QUEUE);
    Ok(Revision(
        config,
        if file_present(&queue)? {
            Some(regular(&queue)?.1)
        } else {
            None
        },
    ))
}
pub(crate) fn digest(mut file: File) -> Res<String> {
    let mut sha = Sha256::new();
    let mut buffer = vec![0u8; 64 * 1024];
    loop {
        let n = file.read(&mut buffer).map_err(|_| "无法核对文件内容")?;
        if n == 0 {
            break;
        }
        sha.update(&buffer[..n]);
    }
    Ok(hex::encode(sha.finalize()))
}
fn release() -> Res<String> {
    static BUILD: OnceLock<String> = OnceLock::new();
    if let Some(value) = BUILD.get() {
        return Ok(value.clone());
    }
    let exe = std::env::current_exe().map_err(|_| "无法检查当前版本")?;
    let value = digest(File::open(exe).map_err(|_| "无法核对当前版本")?)?;
    let _ = BUILD.set(value.clone());
    Ok(value)
}
fn expected(profile: &Profile) -> Res<V> {
    let cfg = profile.data();
    let identity = serde_json::to_vec(&[
        cfg.device.as_str(),
        cfg.pair.as_str(),
        cfg.public.as_str(),
        cfg.token.as_str(),
    ])
    .map_err(|_| "身份编码错误")?;
    Ok(json!({"format":FORMAT,"build":release()?,"profile":hex::encode(Sha256::digest(identity))}))
}
/// Only the two authoritative files are fingerprinted. This runs at clean
/// exit and once at the next startup, never for requests, counters or logs.
fn clean(profile: &Profile, before: &Revision) -> Res<V> {
    let root = profile.root();
    let mut doc = expected(profile)?;
    doc["closed"] = json!({
        "config":digest(regular(&root.join(CONFIG))?.0)?,
        "queue":if before.1.is_some(){Some(digest(regular(&root.join(QUEUE))?.0)?)}else{None},
    });
    if revision(root)? != *before || !profile.checked() {
        return Err("退出期间配置或队列有变化".into());
    }
    Ok(doc)
}
fn accepted(profile: &Profile) -> bool {
    let folder = profile.root().join(BACKUPS);
    if regular_dir(&folder).is_err() {
        return false;
    }
    let Ok(doc) = read_limited(&folder.join(STARTED), 1024).and_then(|x| strict::<V>(&x)) else {
        return false;
    };
    if doc.get("closed").is_some() {
        return revision(profile.root())
            .and_then(|before| clean(profile, &before))
            .is_ok_and(|test| doc == test);
    }
    // A prior force-close has no clean fingerprint. Let the same authorized
    // executable and identity reconcile their durable ledger, never re-send it.
    expected(profile).is_ok_and(|test| doc == test)
}
fn inspect_queue(root: &Path, check: QueueCheck, report: &mut V) -> Res<()> {
    let value = check(root)?;
    let counts = value["queue"].as_object().ok_or("队列状态无效")?;
    if !counts.iter().all(|(k, v)| {
        !k.is_empty()
            && k.len() <= 64
            && k.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
            && v.is_u64()
    }) {
        return Err("队列状态无效".into());
    }
    let mut total = 0;
    for count in counts.values() {
        total = u64::checked_add(total, count.as_u64().unwrap()).ok_or("队列计数溢出")?;
    }
    let pending = value["pending"].as_u64().ok_or("队列未结束条目无效")?;
    let unconfirmed = value["unconfirmed"].as_u64().ok_or("队列未确认条目无效")?;
    if pending > total
        || unconfirmed > pending
        || !value["dedup"].is_u64()
        || counts.get("unconfirmed").and_then(V::as_u64).unwrap_or(0) != unconfirmed
    {
        return Err("队列统计不一致".into());
    }
    for name in ["queue", "pending", "unconfirmed", "dedup"] {
        report[name] = value[name].clone();
    }
    Ok(())
}

fn check_files(
    root: &Path,
    queue_check: QueueCheck,
    occupied: bool,
    loopback: bool,
) -> (V, Option<(Profile, Revision)>) {
    let mut report = json!({"format":FORMAT,"profileValid":false,"occupied":occupied,"ready":false,"accepted":false});
    let mut issues: Vec<&'static str> = Vec::new();
    if occupied {
        issues.push("occupied");
    }
    if [
        "STARLY_GATEWAY_TOKEN",
        "STARLY_GATEWAY_URL",
        "STARLY_GATEWAY_PAIRING_ID",
    ]
    .iter()
    .any(|k| std::env::var_os(k).is_some_and(|v| !v.is_empty()))
    {
        issues.push("override");
    }
    let mut step = "profile";
    let read = (|| -> Res<(Profile, Revision)> {
        let before = revision(root)?;
        step = "config";
        let profile = Profile::load(root)?;
        let data = profile.data();
        if !loopback && !data.gateway_url.is_empty() && !data.gateway_url.starts_with("wss://") {
            return Err("正式公网必须使用 WSS".into());
        }
        report["port"] = json!(data.port);
        report["questions"] = json!(data.questions);
        report["gatewayConfigured"] = json!(!data.gateway_url.is_empty());
        report["verifiedPins"] = json!(data.verified.len());
        report["knownPeers"] = json!(data.pins.len());
        report["revoked"] = json!(data.revoked.len());
        step = "queue";
        inspect_queue(root, queue_check, &mut report)?;
        step = "attachments";
        for folder in ["phone_attachments", BACKUPS] {
            let p = root.join(folder);
            if file_present(&p)? {
                regular_dir(&p)?;
            }
        }
        let prior = accepted(&profile);
        report["accepted"] = json!(prior);
        step = "changing";
        if before != revision(root)? || !profile.checked() {
            return Err("文件已变化".into());
        }
        report["profileValid"] = json!(true);
        if report["pending"].as_u64().unwrap_or(1) > 0 {
            issues.push("pending");
        }
        if !occupied && transport::bind(data.port, loopback, true).is_err() {
            issues.push("port");
        }
        Ok((profile, before))
    })();
    if read.is_err() {
        issues.push(step);
    }
    report["ready"] = json!(issues.is_empty());
    report["issues"] = json!(issues);
    (report, read.ok())
}
fn copy_original(root: &Path, stage: &Path, name: &str) -> Res<String> {
    let input = root.join(name);
    let output = stage.join(name);
    let (mut reader, _) = regular(&input)?;
    let mut writer = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&output)
        .map_err(|_| "无法创建备份文件")?;
    std::io::copy(&mut reader, &mut writer)
        .and_then(|_| writer.flush())
        .and_then(|_| writer.sync_all())
        .map_err(|_| "安全备份失败")?;
    drop(writer);
    let checksum = digest(regular(&output)?.0)?;
    if checksum != digest(regular(&input)?.0)? {
        return Err("备份一致性校验失败".into());
    }
    Ok(checksum)
}
fn backup(root: &Path, before: &Revision) -> Res<PathBuf> {
    let parent = root.join(BACKUPS);
    if !file_present(&parent)? {
        fs::create_dir(&parent).map_err(|_| "无法建立备份目录")?;
    }
    regular_dir(&parent)?;
    let tag = format!("rust-{}-{}", now(), rid()?);
    let final_path = parent.join(&tag);
    let temp = parent.join(format!("partial-{tag}"));
    fs::create_dir(&temp).map_err(|_| "无法建立临时备份目录")?;
    let result = (|| -> Res<()> {
        let mut hashes = json!({});
        hashes[CONFIG] = json!(copy_original(root, &temp, CONFIG)?);
        if before.1.is_some() {
            hashes[QUEUE] = json!(copy_original(root, &temp, QUEUE)?);
        }
        let doc = json!({"format":FORMAT,"sha256":hashes});
        write_new(&temp.join("manifest.json"), doc.to_string().as_bytes())?;
        if revision(root)? != *before {
            return Err("备份时文件变化".into());
        }
        fs::rename(&temp, &final_path).map_err(|_| "无法保存备份".into())
    })();
    if let Err(e) = result {
        if regular_dir(&temp).is_ok() {
            for file in [CONFIG, QUEUE, "manifest.json"] {
                let _ = fs::remove_file(temp.join(file));
            }
            let _ = fs::remove_dir(&temp);
        }
        return Err(e);
    }
    Ok(final_path)
}

pub struct Migration {
    _single: Single,
    profile: Profile,
    backup: Option<PathBuf>,
    initial: Revision,
}
impl Migration {
    /// Observation only; neither creates nor takes ownership of the mutex.
    pub fn busy() -> bool {
        Single::busy(NAME)
    }
    /// Explicit first install only. Never recreate anything when an existing
    /// profile, queue, migration folder, or other user file is present.
    pub fn fresh(root: &Path, check: QueueCheck, prompt: impl FnOnce(&V) -> bool) -> Res<Self> {
        Self::fresh_with(root, check, NAME, false, prompt)
    }
    fn fresh_with(
        root: &Path,
        check: QueueCheck,
        name: &str,
        local: bool,
        prompt: impl FnOnce(&V) -> bool,
    ) -> Res<Self> {
        let single = Single::acquire(name)?;
        let empty = || -> Res<bool> {
            if !file_present(root)? {
                return Ok(true);
            }
            regular_dir(root)?;
            Ok(fs::read_dir(root)
                .map_err(|_| "无法检查安装目录")?
                .next()
                .is_none())
        };
        if !empty()?
            || [
                "STARLY_GATEWAY_TOKEN",
                "STARLY_GATEWAY_URL",
                "STARLY_GATEWAY_PAIRING_ID",
            ]
            .iter()
            .any(|k| std::env::var_os(k).is_some_and(|s| !s.is_empty()))
        {
            return Err("检测到旧数据或临时配置，拒绝重新生成身份".into());
        }
        let port = if local {
            transport::bind(0, true, true)?
                .local_addr()
                .map_err(|_| "端口不可用")?
                .as_socket()
                .ok_or("端口不可用")?
                .port()
        } else {
            8765
        };
        let probe = transport::bind(port, local, true)?;
        if !prompt(&json!({"fresh":true,"port":port})) || !empty()? {
            return Err("尚未确认新建配置，已停止".into());
        }
        let profile = Profile::create(root, port)?;
        let initial = revision(root)?;
        let mut verified = json!({});
        inspect_queue(root, check, &mut verified)?;
        if verified["pending"] != 0 || initial != revision(root)? || !profile.checked() {
            return Err("初始化期间检测到文件变化，未接管".into());
        }
        fs::create_dir(root.join(BACKUPS)).map_err(|_| "不能创建接管记录目录")?;
        drop(probe);
        Ok(Self {
            _single: single,
            profile,
            backup: None,
            initial,
        })
    }
    /// Read-only. Does not create a mutex, regenerate credentials, reconnect, or
    /// touch the queue. Verify the current account before asking for confirmation.
    pub fn inspect(root: &Path, check: QueueCheck) -> V {
        check_files(root, check, Single::busy(NAME), false).0
    }
    pub fn begin(root: &Path, confirmed: bool, check: QueueCheck) -> Res<Self> {
        Self::confirm(root, check, |_| confirmed)
    }
    /// The prompt runs inside the original singleton guard. A YES authorizes
    /// ONLY the exact queue and profile that were observed before the prompt.
    pub fn confirm(root: &Path, check: QueueCheck, prompt: impl FnOnce(&V) -> bool) -> Res<Self> {
        Self::guarded(root, check, NAME, false, prompt)
    }
    #[cfg(test)]
    fn locked(
        root: &Path,
        confirmed: bool,
        check: QueueCheck,
        name: &str,
        local: bool,
    ) -> Res<Self> {
        Self::guarded(root, check, name, local, |_| confirmed)
    }
    fn guarded(
        root: &Path,
        check: QueueCheck,
        name: &str,
        local: bool,
        prompt: impl FnOnce(&V) -> bool,
    ) -> Res<Self> {
        let single = Single::acquire(name)?;
        let (report, opened) = check_files(root, check, false, local);
        let (profile, initial) = opened.ok_or("现有配对、队列或文件校验失败，未接管")?;
        let prior = report["accepted"] == true;
        if report["ready"] != true && !(prior && report["issues"] == json!(["pending"])) {
            return Err(if report["issues"]
                .as_array()
                .is_some_and(|x| x.contains(&json!("pending")))
            {
                "旧版还有未结束记录，请先核对，不要重发"
            } else {
                "端口被占用或存在临时配置，未切换"
            }
            .into());
        }
        if !prior && !prompt(&report) {
            return Err("首次启动请在本机核对并确认接管".into());
        }
        if revision(root)? != initial
            || !profile.checked()
            || transport::bind(profile.data().port, local, true).is_err()
        {
            return Err("确认期间配置、队列或端口发生变化，请重新核对".into());
        }
        let saved = if prior {
            None
        } else {
            Some(backup(root, &initial)?)
        };
        if revision(root)? != initial || !profile.checked() {
            return Err("接管期间配置或队列发生变化".into());
        }
        Ok(Self {
            _single: single,
            profile,
            backup: saved,
            initial,
        })
    }
    pub fn profile(&self) -> Profile {
        self.profile.clone()
    }
    pub fn backup(&self) -> Option<&Path> {
        self.backup.as_deref()
    }
    /// Call just before letting the old-format queue create a writer.
    pub fn verify(&self) -> Res<()> {
        if revision(self.profile.root())? != self.initial || !self.profile.checked() {
            return Err("接管前文件发生变化".into());
        }
        Ok(())
    }
    pub(crate) fn mark_started(&self) -> Res<()> {
        self.verify()?;
        self.store_marker(expected(&self.profile)?, &self.initial)
    }
    /// Call only after draining the network and queue, before dropping the
    /// singleton guard. If a previous Bridge subsequently edits either file,
    /// this binary cannot reclaim the profile as a background startup.
    pub fn mark_stopped(&self) -> Res<()> {
        if self.profile.active() {
            return Err("服务仍在运行，不能记录退出状态".into());
        }
        let before = revision(self.profile.root())?;
        let marker = clean(&self.profile, &before)?;
        self.store_marker(marker, &before)
    }
    fn store_marker(&self, doc: V, before: &Revision) -> Res<()> {
        let folder = self.profile.root().join(BACKUPS);
        regular_dir(&folder)?;
        let marker = folder.join(STARTED);
        let payload = doc.to_string();
        replace(&marker, payload.as_bytes(), || {
            regular_dir(&folder).is_ok()
                && (!file_present(&marker).unwrap_or(true) || regular(&marker).is_ok())
                && revision(self.profile.root()).is_ok_and(|r| r == *before)
                && self.profile.checked()
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;
    fn empty(_: &Path) -> Res<V> {
        Ok(json!({"queue":{"completed":1},"pending":0,"unconfirmed":0,"dedup":1}))
    }
    #[test]
    fn fresh_profile_explicit_only() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("isolated");
        let name = format!("Local\\Starly.Test.{}", rid().unwrap());
        assert!(Migration::fresh_with(&path, empty, &name, true, |_| false).is_err());
        assert!(!path.exists());
        let m = Migration::fresh_with(&path, empty, &name, true, |v| v["fresh"] == true).unwrap();
        let data = fs::read(path.join(CONFIG)).unwrap();
        m.mark_started().unwrap();
        drop(m);
        assert!(Migration::fresh_with(&path, empty, &name, true, |_| true).is_err());
        assert_eq!(fs::read(path.join(CONFIG)).unwrap(), data);
    }
    fn busy(_: &Path) -> Res<V> {
        Ok(json!({"queue":{"running":1},"pending":1,"unconfirmed":0,"dedup":1}))
    }
    fn failed(_: &Path) -> Res<V> {
        Err("never send this detail to a report".into())
    }
    #[test]
    fn isolated_handoff() {
        let tmp = tempdir().unwrap();
        let root = tmp.path();
        let socket = transport::bind(0, true, true).unwrap();
        let port = socket.local_addr().unwrap().as_socket().unwrap().port();
        Profile::create(root, port).unwrap();
        fs::write(root.join(QUEUE), b"synthetic queue").unwrap();
        let name = format!("Local\\Starly.Test.{}", rid().unwrap());
        assert_eq!(
            check_files(root, empty, false, true).0["issues"],
            json!(["port"])
        );
        drop(socket);
        assert_eq!(
            check_files(root, failed, false, true).0["issues"],
            json!(["queue"])
        );
        assert!(Migration::locked(root, true, busy, &name, true).is_err());
        assert!(Migration::locked(root, false, empty, &name, true).is_err());
        assert!(!root.join(BACKUPS).exists());
        let first = Migration::locked(root, true, empty, &name, true).unwrap();
        assert!(Single::busy(&name));
        assert!(Migration::locked(root, true, empty, &name, true).is_err());
        for name in [CONFIG, QUEUE] {
            assert_eq!(
                fs::read(root.join(name)).unwrap(),
                fs::read(first.backup().unwrap().join(name)).unwrap()
            );
        }
        first.verify().unwrap();
        first.mark_started().unwrap();
        drop(first);
        assert!(!Single::busy(&name));
        let next = Migration::locked(root, false, busy, &name, true).unwrap();
        assert!(next.backup().is_none());
        fs::write(root.join(QUEUE), b"changed").unwrap();
        assert!(next.verify().is_err());
    }
    #[test]
    fn clean_exit_fences_a_different_writer_but_ignores_logs() {
        let tmp = tempdir().unwrap();
        let root = tmp.path();
        let sock = transport::bind(0, true, true).unwrap();
        let port = sock.local_addr().unwrap().as_socket().unwrap().port();
        drop(sock);
        Profile::create(root, port).unwrap();
        let name = format!("Local\\Starly.Test.{}", rid().unwrap());
        let background = || Migration::locked(root, false, empty, &name, true);
        let first = Migration::locked(root, true, empty, &name, true).unwrap();
        first.mark_started().unwrap();
        fs::write(root.join(QUEUE), b"acknowledged during Rust run").unwrap();
        first.mark_stopped().unwrap();
        drop(first);
        fs::write(root.join("bridge.log"), b"unrelated").unwrap();
        fs::write(root.join("endpoint.json"), b"local helper").unwrap();
        let normal = background().unwrap();
        assert!(normal.backup().is_none());
        normal.mark_started().unwrap();
        fs::write(root.join(QUEUE), b"interrupted by force-close").unwrap();
        drop(normal);
        let recovered = Migration::locked(root, false, busy, &name, true).unwrap();
        recovered.mark_started().unwrap();
        recovered.mark_stopped().unwrap();
        drop(recovered);
        fs::write(root.join(QUEUE), b"changed by another bridge").unwrap();
        assert!(background().is_err());
        assert!(Migration::locked(root, true, busy, &name, true).is_err());
        let accepted = Migration::locked(root, true, empty, &name, true).unwrap();
        assert!(accepted.backup().is_some());
        accepted.mark_started().unwrap();
        accepted.mark_stopped().unwrap();
        drop(accepted);
        Profile::load(root)
            .unwrap()
            .set_name("phone-00000000", "old-bridge", false)
            .unwrap();
        assert!(background().is_err());
        assert_eq!(
            fs::read(root.join(QUEUE)).unwrap(),
            b"changed by another bridge"
        );
    }
    #[test]
    fn prompt_cannot_authorize_changed_profile() {
        let tmp = tempdir().unwrap();
        let root = tmp.path();
        let sock = transport::bind(0, true, true).unwrap();
        let port = sock.local_addr().unwrap().as_socket().unwrap().port();
        drop(sock);
        let profile = Profile::create(root, port).unwrap();
        let name = format!("Local\\Starly.Test.{}", rid().unwrap());
        let result = Migration::guarded(root, empty, &name, true, |_| {
            profile.set_name("phone-00000000", "other", false).unwrap();
            true
        });
        assert!(result.is_err());
        assert!(!root.join(BACKUPS).exists());
    }
    #[test]
    fn link_guard() {
        let dir = tempdir().unwrap();
        Profile::create(dir.path(), 8765).unwrap();
        fs::hard_link(dir.path().join(CONFIG), dir.path().join("alias")).unwrap();
        assert!(Profile::load(dir.path()).is_err());
    }
}
