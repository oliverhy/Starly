//! Read-only system SQLite binding. No bundled Python/libsqlite and no
//! connection retained across await or across worker threads.
use crate::{json, valid_id, Result, V};
use std::{
    collections::HashSet,
    ffi::{c_char, c_int, c_void, CString},
    fs,
    path::{Path, PathBuf},
    ptr,
};
type Raw = *mut c_void;

#[link(name = "winsqlite3")]
extern "C" {
    fn sqlite3_open_v2(
        path: *const c_char,
        db: *mut Raw,
        flags: c_int,
        vfs: *const c_char,
    ) -> c_int;
    fn sqlite3_close(db: Raw) -> c_int;
    fn sqlite3_busy_timeout(db: Raw, ms: c_int) -> c_int;
    fn sqlite3_prepare_v2(
        db: Raw,
        sql: *const c_char,
        bytes: c_int,
        stmt: *mut Raw,
        tail: *mut *const c_char,
    ) -> c_int;
    fn sqlite3_bind_text(
        stmt: Raw,
        index: c_int,
        text: *const c_char,
        len: c_int,
        release: Option<unsafe extern "C" fn(Raw)>,
    ) -> c_int;
    fn sqlite3_step(stmt: Raw) -> c_int;
    fn sqlite3_finalize(stmt: Raw) -> c_int;
    fn sqlite3_column_text(stmt: Raw, n: c_int) -> *const u8;
    fn sqlite3_column_bytes(stmt: Raw, n: c_int) -> c_int;
    fn sqlite3_column_int64(stmt: Raw, n: c_int) -> i64;
}

struct Db(Raw);
impl Drop for Db {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: a single owner; statements cannot outlive query().
            unsafe {
                sqlite3_close(self.0);
            }
        }
    }
}
struct Row(Raw);
impl Drop for Row {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe {
                sqlite3_finalize(self.0);
            }
        }
    }
}
impl Row {
    fn text(&self, i: i32) -> String {
        // SAFETY: called during SQLITE_ROW only. Copy before next step or
        // conversion; null or zero-sized columns need no slice.
        unsafe {
            let bytes = sqlite3_column_text(self.0, i);
            if bytes.is_null() {
                return String::new();
            }
            let len = sqlite3_column_bytes(self.0, i);
            if len <= 0 || len > 4 * 1024 * 1024 {
                return String::new();
            }
            String::from_utf8_lossy(std::slice::from_raw_parts(bytes, len as usize)).into_owned()
        }
    }
    fn num(&self, i: i32) -> i64 {
        unsafe { sqlite3_column_int64(self.0, i) }
    }
}
impl Db {
    fn open(path: &Path, flags: i32) -> Result<Self> {
        let filename =
            CString::new(path.to_str().ok_or("数据库位置无效")?).map_err(|_| "数据库位置无效")?;
        let mut db = Self(ptr::null_mut());
        // SAFETY: path and output storage outlive both calls.
        unsafe {
            if sqlite3_open_v2(filename.as_ptr(), &mut db.0, flags, ptr::null()) != 0
                || db.0.is_null()
            {
                return Err("数据库不可用");
            }
            if sqlite3_busy_timeout(db.0, 200) != 0 {
                return Err("数据库忙");
            }
        }
        Ok(db)
    }
    fn read(path: &Path) -> Result<Self> {
        if !local_file(path) {
            return Err("未找到任务库");
        }
        let db = Self::open(path, 1)?; // SQLITE_OPEN_READONLY, no CREATE or URI flags
        db.query("PRAGMA query_only=ON", None, |_| {})?;
        db.query("PRAGMA trusted_schema=OFF", None, |_| {})?;
        Ok(db)
    }
    fn query(&self, query: &str, arg: Option<&str>, mut visit: impl FnMut(&Row)) -> Result<()> {
        let sql = CString::new(query).map_err(|_| "查询无效")?;
        let binding = arg.map(CString::new).transpose().map_err(|_| "编号无效")?;
        let mut stmt = Row(ptr::null_mut());
        // SAFETY: stmt drops before binding and self; SQLITE_STATIC is
        // therefore valid for the full lifetime of every bound string.
        unsafe {
            if sqlite3_prepare_v2(self.0, sql.as_ptr(), -1, &mut stmt.0, ptr::null_mut()) != 0
                || stmt.0.is_null()
            {
                return Err("任务库查询不可用");
            }
            if let Some(data) = binding.as_ref() {
                if sqlite3_bind_text(stmt.0, 1, data.as_ptr(), -1, None) != 0 {
                    return Err("编号无效");
                }
            }
            loop {
                match sqlite3_step(stmt.0) {
                    100 => visit(&stmt),
                    101 => break,
                    _ => return Err("读取任务库失败"),
                }
            }
        }
        Ok(())
    }
}

pub(crate) fn local_file(path: &Path) -> bool {
    use std::os::windows::fs::MetadataExt;
    fs::symlink_metadata(path).is_ok_and(|m| m.is_file() && m.file_attributes() & 0x400 == 0)
}
pub(crate) fn state_path(home: &Path) -> Option<PathBuf> {
    if !crate::files::local_root(home) {
        return None;
    }
    fs::read_dir(home)
        .ok()?
        .filter_map(|entry| {
            let ent = entry.ok()?;
            let name = ent.file_name();
            let raw = name
                .to_str()?
                .strip_prefix("state_")?
                .strip_suffix(".sqlite")?;
            if !raw.bytes().all(|b| b.is_ascii_digit()) || !local_file(&ent.path()) {
                return None;
            }
            Some((raw.parse::<u32>().ok()?, ent.path()))
        })
        .max_by_key(|(version, _)| *version)
        .map(|(_, p)| p)
}

pub(crate) fn rows(home: &Path, include_archived: bool, only: Option<&str>) -> Result<Vec<V>> {
    query_rows(home, include_archived, only, 10000)
}
pub(crate) fn recent(home: &Path) -> Result<Vec<V>> {
    query_rows(home, false, None, 64)
}
fn query_rows(
    home: &Path,
    include_archived: bool,
    only: Option<&str>,
    limit: usize,
) -> Result<Vec<V>> {
    let db = Db::read(&state_path(home).ok_or("未找到任务库")?)?;
    let mut cols = HashSet::new();
    db.query("PRAGMA table_info(threads)", None, |r| {
        cols.insert(r.text(1));
    })?;
    if !["id", "cwd", "updated_at", "archived"]
        .iter()
        .all(|k| cols.contains(*k))
    {
        return Err("任务库版本不兼容");
    }
    let mut fields = vec!["id", "cwd", "updated_at", "archived"];
    for key in [
        "name",
        "title",
        "preview",
        "updated_at_ms",
        "source",
        "thread_source",
        "rollout_path",
    ] {
        fields.push(if cols.contains(key) { key } else { "NULL" });
    }
    let clause = if only.is_some() {
        "id = ?1"
    } else if include_archived {
        "archived IN (0,1)"
    } else {
        "archived=0"
    };
    let mut out = Vec::new();
    db.query(&format!("SELECT {} FROM threads WHERE {} ORDER BY archived,updated_at DESC,id DESC LIMIT {limit}",fields.join(","),clause),only,|r|{
        let id=r.text(0);
        if !valid_id(&id) || [8,9].iter().any(|i|{
            let source=r.text(*i).to_ascii_lowercase();
            source.contains("subagent")||source.contains("guardian_review")
        }) {return}
        let name=(4..=6).map(|i|r.text(i)).find(|v|!v.is_empty()).unwrap_or_default();
        let ms=r.num(7)/1000;
        out.push(json!({"id":id,"cwd":r.text(1),"updatedAt":if ms!=0{ms}else{r.num(2)},"archived":r.num(3)!=0,"name":name,"preview":r.text(6),"status":"notLoaded","path":r.text(10)}))
    })?;
    Ok(out)
}

pub(crate) fn usage(home: &Path, id: &str) -> Option<i64> {
    if !valid_id(id) {
        return None;
    }
    let db = Db::read(&state_path(home)?).ok()?;
    let mut total = None;
    db.query(
        "SELECT tokens_used FROM threads WHERE id=?1 LIMIT 1",
        Some(id),
        |r| {
            let n = r.num(0);
            total = (1..=9_007_199_254_740_991i64).contains(&n).then_some(n)
        },
    )
    .ok()?;
    total
}

pub(crate) fn goal(home: &Path, id: &str) -> V {
    let mut result = json!({});
    if valid_id(id) && crate::files::local_root(home) {
        if let Ok(db) = Db::read(&home.join("goals_1.sqlite")) {
            let _=db.query("SELECT goal_id, objective, status, token_budget, tokens_used, time_used_seconds, created_at_ms, updated_at_ms FROM thread_goals WHERE thread_id=?1 LIMIT 1",Some(id),|r|{
                result=json!({"goalId":r.text(0),"objective":r.text(1),"status":r.text(2),"tokenBudget":r.num(3),"tokensUsed":r.num(4),"timeUsedSeconds":r.num(5),"createdAt":r.num(6),"updatedAt":r.num(7)})
            });
        }
    }
    result
}

#[cfg(test)]
pub(crate) fn fixture(path: &Path, queries: &[&str]) {
    assert!(!path.exists());
    let db = Db::open(path, 6).unwrap();
    for sql in queries {
        db.query(sql, None, |_| {}).unwrap();
    }
}
#[test]
fn readonly_and_schema() {
    let root = tempfile::tempdir().unwrap();
    let db = root.path().join("state_11.sqlite");
    fixture(&db,&["create table threads(id TEXT, cwd TEXT, updated_at INTEGER, archived INTEGER, title TEXT)", "insert into threads values('11111111-1111-1111-1111-111111111111','C:/test',42,0,'中文')"]);
    assert_eq!(rows(root.path(), false, None).unwrap()[0]["name"], "中文");
    assert!(Db::read(&db)
        .unwrap()
        .query("DELETE FROM threads", None, |_| {})
        .is_err());
}
