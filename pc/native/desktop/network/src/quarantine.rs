//! Keep the original bounded ciphertext-only SQLite quarantine. Windows
//! ships this API; no bundled database engine or extension loading.
use crate::{
    now,
    profile::{file_present, id_ok, regular, regular_dir},
    Res, V,
};
use sha2::{Digest, Sha256};
use std::{
    ffi::{c_char, c_int, c_void, CStr, CString},
    path::Path,
    ptr::{null, null_mut},
};
type Ptr = *mut c_void;
#[link(name = "winsqlite3")]
extern "C" {
    fn sqlite3_open_v2(
        name: *const c_char,
        db: *mut Ptr,
        flags: c_int,
        vfs: *const c_char,
    ) -> c_int;
    fn sqlite3_close_v2(db: Ptr) -> c_int;
    fn sqlite3_busy_timeout(db: Ptr, ms: c_int) -> c_int;
    fn sqlite3_prepare_v2(
        db: Ptr,
        sql: *const c_char,
        len: c_int,
        stmt: *mut Ptr,
        end: *mut *const c_char,
    ) -> c_int;
    fn sqlite3_bind_text(
        stmt: Ptr,
        i: c_int,
        data: *const c_char,
        len: c_int,
        dropper: Option<unsafe extern "C" fn(Ptr)>,
    ) -> c_int;
    fn sqlite3_bind_int64(stmt: Ptr, i: c_int, data: i64) -> c_int;
    fn sqlite3_step(stmt: Ptr) -> c_int;
    fn sqlite3_finalize(stmt: Ptr) -> c_int;
}
struct Db(Ptr);
struct Stmt(Ptr);
// SAFETY: each wrapper uniquely owns one object and is only used on the opening thread.
impl Drop for Db {
    fn drop(&mut self) {
        unsafe {
            sqlite3_close_v2(self.0);
        }
    }
}
impl Drop for Stmt {
    fn drop(&mut self) {
        unsafe {
            sqlite3_finalize(self.0);
        }
    }
}
fn check(code: c_int) -> Res<()> {
    if code == 0 {
        Ok(())
    } else {
        Err("网关隔离库写入失败".into())
    }
}
impl Db {
    fn open(file: &Path) -> Res<Self> {
        let path = CString::new(file.to_str().ok_or("隔离文件路径无效")?)
            .map_err(|_| "隔离路径格式错误")?;
        let mut handle = null_mut();
        // SAFETY: the NUL-terminated UTF-8 buffer lives through sqlite3_open_v2.
        let status = unsafe { sqlite3_open_v2(path.as_ptr(), &mut handle, 2 | 4, null()) };
        if handle.is_null() {
            return Err("无法打开隔离库".into());
        }
        let db = Db(handle);
        check(status)?;
        check(unsafe { sqlite3_busy_timeout(db.0, 3000) })?;
        Ok(db)
    }
    fn exec(&self, sql: &CStr, text: &[&str], numbers: &[i64]) -> Res<()> {
        let mut raw = null_mut();
        // SAFETY: the statement is finalized on every path before any borrowed
        // parameter is dropped. SQL is static and only bound parameters vary.
        unsafe {
            check(sqlite3_prepare_v2(
                self.0,
                sql.as_ptr(),
                -1,
                &mut raw,
                null_mut(),
            ))?;
            let statement = Stmt(raw);
            let mut i = 1;
            for data in text {
                check(sqlite3_bind_text(
                    statement.0,
                    i,
                    data.as_ptr().cast(),
                    data.len().try_into().map_err(|_| "记录过大")?,
                    None,
                ))?;
                i += 1;
            }
            for &data in numbers {
                check(sqlite3_bind_int64(statement.0, i, data))?;
                i += 1;
            }
            if sqlite3_step(statement.0) != 101 {
                return Err("无法写入隔离记录".into());
            }
        }
        Ok(())
    }
}
pub(crate) fn record(
    root: &Path,
    pair: &str,
    recipient: &str,
    seq: u64,
    sender: &str,
    wire: &V,
    reason: &str,
) -> Res<()> {
    let path = root.join("gateway_quarantine.sqlite3");
    regular_dir(root)?;
    for suffix in ["", "-wal", "-shm", "-journal"] {
        let file = root.join(format!("gateway_quarantine.sqlite3{suffix}"));
        if file_present(&file)? {
            regular(&file)?;
        }
    }
    let mut safe = serde_json::Map::new();
    // Only authenticated-envelope shape, never arbitrary attacker-provided data.
    if wire["type"] == "e2ee" {
        safe.insert("type".into(), "e2ee".into());
        for k in ["version", "counter", "timestamp"] {
            if wire[k].is_u64() {
                safe.insert(k.into(), wire[k].clone());
            }
        }
        if wire["senderDeviceId"].as_str().is_some_and(id_ok) {
            safe.insert("senderDeviceId".into(), wire["senderDeviceId"].clone());
        }
        for k in ["nonce", "ciphertext", "tag"] {
            if wire[k].as_str().is_some_and(|s| {
                s.len() <= crate::FRAME
                    && s.bytes()
                        .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'+' | b'/' | b'='))
            }) {
                safe.insert(k.into(), wire[k].clone());
            }
        }
    }
    let body = V::Object(safe).to_string();
    let digest = hex::encode(Sha256::digest(body.as_bytes()));
    let sender = if id_ok(sender) { sender } else { "" };
    let db = Db::open(&path)?;
    db.exec(c"BEGIN IMMEDIATE", &[], &[])?;
    db.exec(
        c"CREATE TABLE IF NOT EXISTS rejected_messages (
        id INTEGER PRIMARY KEY,pairing_id TEXT NOT NULL,receiver TEXT NOT NULL,
        seq INTEGER NOT NULL,source TEXT NOT NULL,reason TEXT NOT NULL,digest TEXT NOT NULL,
        rejected_at INTEGER NOT NULL,payload TEXT NOT NULL,UNIQUE(pairing_id,receiver,seq,digest))",
        &[],
        &[],
    )?;
    db.exec(
        c"INSERT OR IGNORE INTO rejected_messages
        (pairing_id,receiver,source,reason,digest,payload,seq,rejected_at) VALUES(?,?,?,?,?,?,?,?)",
        &[pair, recipient, sender, reason, &digest, &body],
        &[seq.try_into().map_err(|_| "隔离序号无效")?, now() as i64],
    )?;
    db.exec(
        c"DELETE FROM rejected_messages WHERE id IN (
        SELECT id FROM (SELECT id, ROW_NUMBER() OVER (ORDER BY id DESC) AS n,
        SUM(length(CAST(payload AS BLOB))) OVER (ORDER BY id DESC) AS bytes FROM rejected_messages)
        WHERE n>128 OR bytes>33554432)",
        &[],
        &[],
    )?;
    db.exec(c"COMMIT", &[], &[])
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn no_plaintext_in_quarantine() {
        let dir = tempfile::tempdir().unwrap();
        for _ in 0..2 {
            record(
                dir.path(),
                "pair",
                "pc",
                19,
                "phone",
                &json!({"type":"input","text":"PRIVATE_BODY_12345"}),
                "InvalidTag",
            )
            .unwrap();
        }
        let bytes = std::fs::read(dir.path().join("gateway_quarantine.sqlite3")).unwrap();
        assert!(!String::from_utf8_lossy(&bytes).contains("PRIVATE_BODY_12345"));
    }
}
