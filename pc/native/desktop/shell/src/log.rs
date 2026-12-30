//! Redacted bounded in-memory and rotating on-disk journal.
//! No caller-provided payload or message string is recorded.
use super::*;
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Seek, SeekFrom, Write},
    os::windows::{
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
};
use windows_sys::Win32::{
    Foundation::SYSTEMTIME, Storage::FileSystem::*, System::SystemInformation::GetLocalTime,
};
const SIZE: u64 = 8 * 1024 * 1024;
const PREFIX: &str = "Starly | ";
pub(super) struct Journal {
    root: PathBuf,
    lines: Mutex<Lines>,
    writer: Mutex<()>,
}
#[derive(Default)]
struct Lines {
    tail: VecDeque<String>,
    pending: VecDeque<String>,
    generation: u64,
}
fn record_name(v: &V) -> Option<&'static str> {
    Some(match field(v, "type") {
        "starting" => "正在准备本机服务",
        "server" => "服务状态更新",
        "ready" => "本机服务已启动",
        "stopping" => "服务正在安全退出",
        "gateway_connected" => "公网网关已连接",
        "gateway_disconnected" => "公网网关已断开",
        "peer_connected" => "设备已连接",
        "peer_disconnected" => "设备已断开",
        "gateway_pairing_request" => "等待本机核对设备指纹",
        "gateway_pairing_created" => "已生成一次性配对码",
        "gateway_pairing_approved" => "已确认设备身份",
        "devices_changed" => "设备信息已更新",
        "pairing_code_changed" => "局域网配对信息已更新",
        "local_success" => "已应用本机设置",
        "error" | "local_error" => "本机服务或操作异常，请查看当前状态",
        "queue_accepted" => "指令已保存至队列",
        "queue_recovered" => "已核对原始指令，未重复入队",
        "queue_rejected" => "未确认入队，未重新提交",
        "queue_cancelled" => "已处理取消请求",
        "question_updated" => "提问状态已更新",
        "catalog_read" => "已处理列表请求",
        "history_read" => "已处理对话请求",
        "resource_read" => "已处理预览请求",
        _ => return None,
    })
}
impl Journal {
    pub fn new(root: &Path) -> Self {
        let mut lines = Lines::default();
        if let Ok(mut file) = open(root, false) {
            let tail = file
                .metadata()
                .map(|v| v.len().saturating_sub(256 * 1024))
                .unwrap_or(0);
            let mut buf = vec![];
            if file
                .seek(SeekFrom::Start(tail))
                .and_then(|_| file.take(256 * 1024).read_to_end(&mut buf))
                .is_ok()
            {
                for line in String::from_utf8_lossy(&buf)
                    .lines()
                    .filter(|s| s.starts_with(PREFIX) && s.len() <= 170)
                {
                    if lines.tail.len() >= 150 {
                        lines.tail.pop_front();
                    }
                    lines.tail.push_back(line.to_owned());
                }
                lines.generation = 1;
            }
        }
        Self {
            root: root.into(),
            lines: Mutex::new(lines),
            writer: Mutex::new(()),
        }
    }
    pub fn record(&self, event: &V) {
        let Some(label) = record_name(event) else {
            return;
        };
        let mut t = SYSTEMTIME::default();
        // SAFETY: GetLocalTime initializes all fields.
        unsafe { GetLocalTime(&mut t) };
        let msg = format!(
            "{PREFIX}{:04}-{:02}-{:02} {:02}:{:02}:{:02}   {}",
            t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, label
        );
        let mut lines = self.lines.lock().unwrap_or_else(|e| e.into_inner());
        if lines.tail.len() >= 300 {
            lines.tail.pop_front();
        }
        if lines.pending.len() >= 300 {
            lines.pending.pop_front();
        }
        lines.tail.push_back(msg.clone());
        lines.pending.push_back(msg);
        lines.generation = lines.generation.wrapping_add(1);
    }
    pub fn read(&self, generation: &mut u64) -> Option<String> {
        let lines = self.lines.lock().ok()?;
        if lines.generation == *generation {
            return None;
        }
        *generation = lines.generation;
        Some(
            lines
                .tail
                .iter()
                .map(String::as_str)
                .collect::<Vec<_>>()
                .join("\r\n"),
        )
    }
    pub fn flush(&self) {
        let Ok(_guard) = self.writer.try_lock() else {
            return;
        };
        let Ok(mut lines) = self.lines.lock() else {
            return;
        };
        if lines.pending.is_empty() {
            return;
        }
        let messages = std::mem::take(&mut lines.pending);
        drop(lines);
        let bytes = messages
            .into_iter()
            .map(|line| line + "\r\n")
            .collect::<String>();
        let _ = append(&self.root, bytes.as_bytes());
    }
}
fn deny() -> std::io::Error {
    std::io::ErrorKind::PermissionDenied.into()
}
fn open(root: &Path, append: bool) -> std::io::Result<File> {
    let meta = root.symlink_metadata()?;
    if !meta.is_dir() || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(deny());
    }
    let file = OpenOptions::new()
        .read(true)
        .append(append)
        .create(append)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(root.join("bridge.log"))?;
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: checks the exact open handle, not the path of a different file.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle().cast(), &mut info) } == 0
        || info.nNumberOfLinks != 1
        || info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY) != 0
    {
        return Err(deny());
    }
    Ok(file)
}
fn append(root: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let mut f = open(root, true)?;
    if f.metadata()?.len().saturating_add(bytes.len() as u64) > SIZE {
        drop(f);
        let base = root.join("bridge.log");
        let old = root.join("bridge.log.1");
        let tail = root.join("bridge.log.2");
        for p in [&base, &old, &tail] {
            if let Ok(s) = p.symlink_metadata() {
                if !s.is_file() || s.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                    return Err(deny());
                }
            }
        }
        if old.exists() {
            fs::rename(&old, tail)?;
        }
        fs::rename(base, old)?;
        f = open(root, true)?;
    }
    f.write_all(bytes)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_secrets_and_bounded_rotation() {
        let temp = tempfile::tempdir().unwrap();
        let j = Journal::new(temp.path());
        for _ in 0..340 {
            j.record(&json!({"type":"gateway_pairing_created","message":"secret-value","pairingUri":"secret-value"}));
        }
        j.flush();
        let data = fs::read_to_string(temp.path().join("bridge.log")).unwrap();
        assert_eq!(data.lines().count(), 300);
        assert!(!data.contains("secret-value"));
        let f = open(temp.path(), true).unwrap();
        drop(f);
        OpenOptions::new()
            .write(true)
            .open(temp.path().join("bridge.log"))
            .unwrap()
            .set_len(SIZE)
            .unwrap();
        j.record(&json!({"type":"ready"}));
        j.flush();
        assert_eq!(
            temp.path().join("bridge.log.1").metadata().unwrap().len(),
            SIZE
        );
        assert!(fs::read_to_string(temp.path().join("bridge.log"))
            .unwrap()
            .contains("已启动"));
    }
}
