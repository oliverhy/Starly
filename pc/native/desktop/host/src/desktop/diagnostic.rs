//! Local diagnostics never enter the service-startup path. No configurable
//! probes or external host/port, and no overwrite mode for report files.
use super::*;
use std::{
    fs::OpenOptions,
    io::Write,
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
    },
};
use windows_sys::Win32::{
    Foundation::INVALID_HANDLE_VALUE,
    Storage::FileSystem::{
        GetDriveTypeW, GetFileType, FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_OPEN_REPARSE_POINT,
        FILE_TYPE_UNKNOWN,
    },
    System::Console::{GetStdHandle, STD_OUTPUT_HANDLE},
};

#[derive(Debug, Clone, Copy, PartialEq)]
enum Action {
    SelfTest,
    Migration,
}
fn is_reserved(v: &str) -> bool {
    let stem = v
        .split('.')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_uppercase();
    matches!(
        stem.as_str(),
        "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$"
    ) || ["LPT", "COM"].iter().any(|prefix| {
        stem.strip_prefix(prefix).is_some_and(|n| {
            n.len() == 1 && n.as_bytes()[0].is_ascii_digit() || matches!(n, "¹" | "²" | "³")
        })
    })
}
fn destination(raw: &str) -> Option<PathBuf> {
    let p = absolute(Some(raw.into()))?;
    if !p.extension()?.eq_ignore_ascii_case(OsStr::new("json")) {
        return None;
    }
    let name = p.file_name()?.to_str()?.to_ascii_lowercase();
    if matches!(
        name.as_str(),
        "config.json" | "hooks.json" | "auth.json" | "codex_queue.json" | "rust-started-v1.json"
    ) {
        return None;
    }
    for part in p.components() {
        if let std::path::Component::Normal(s) = part {
            let value = s.to_str()?;
            if value.contains(':')
                || value.ends_with([' ', '.'])
                || is_reserved(value)
                || matches!(
                    value.to_ascii_lowercase().as_str(),
                    "starlybridge" | ".codex" | "migration-backups"
                )
            {
                return None;
            }
        }
    }
    let root = p.ancestors().last()?;
    let volume: Vec<u16> = root.as_os_str().encode_wide().chain(Some(0)).collect();
    // SAFETY: NUL-terminated absolute drive root. A mapped network drive is
    // not an explicit local report path even if represented by a letter.
    if !matches!(unsafe { GetDriveTypeW(volume.as_ptr()) }, 2 | 3 | 6) {
        return None;
    }
    for directory in p.parent()?.ancestors() {
        let attr = directory.symlink_metadata().ok()?;
        if !attr.is_dir() || attr.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return None;
        }
    }
    if !matches!(p.symlink_metadata(),Err(e) if e.kind()==std::io::ErrorKind::NotFound) {
        return None;
    }
    Some(p)
}
fn options(args: &[OsString]) -> Option<(Action, Option<PathBuf>)> {
    let mut action = None;
    let mut target = None;
    for arg in args {
        match arg.to_str()? {
            "--self-test" if action.is_none() => action = Some(Action::SelfTest),
            "--check-migration" if action.is_none() => action = Some(Action::Migration),
            text if target.is_none() && text.starts_with("--report=") => {
                target = Some(destination(&text[9..])?)
            }
            _ => return None,
        }
    }
    Some((action?, target))
}

pub(super) fn package() -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|_| "无法读取程序位置")?;
    if !exe
        .file_name()
        .is_some_and(|n| n.eq_ignore_ascii_case(OsStr::new("StarlyBridge.exe")))
    {
        return Err("请保留 StarlyBridge.exe 原文件名和完整分发目录。".into());
    }
    starly_net::check_bundle(exe.parent().ok_or("找不到程序目录")?)
}
fn summary(mut result: V) -> V {
    result["release"] = env!("CARGO_PKG_VERSION").into();
    // Zero means no dynamic ABI, exactly as the old report uses when absent.
    // The executable is statically linked, not dependent on an ABI DLL.
    result["coreAbi"] = 0.into();
    result["coreLinked"] = true.into();
    result
}
fn self_test() -> V {
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_time()
        .build();
    let mut checks = vec!["package"];
    let mut issues = vec![];
    if let Ok(rt) = rt {
        match rt
            .block_on(async { timeout(Duration::from_secs(8), starly_net::offline_checks()).await })
        {
            Ok(Ok(probes)) => checks.extend(probes),
            _ => issues.push("transport"),
        }
    } else {
        issues.push("runtime");
    }
    if starly_shell::check_pairing_qr() {
        checks.push("pairing-qr");
    } else {
        issues.push("qr");
    }
    let cfg = capabilities(&json!({"gatewayDeviceId":"synthetic"}), Mode::Production);
    if cfg["syncProtocol"] == 2
        && cfg["imagePreupload"] == true
        && cfg["nativeSettings"] == 1
        && cfg["dshProtocol"] == 1
    {
        checks.push("phone-capabilities");
    } else {
        issues.push("protocol");
    }
    summary(
        json!({"checks":checks,"issues":issues,"ready":issues.is_empty(),
        "scope":"package-and-offline-smoke","notRun":["mp4-poster","mp4-sampling","handoff","queue","dedup",
        "rollback-format","desktop-window","no-autostart-write","loopback-login","pairing-rejection","queue-snapshot",
        "stream-resume","history","live-model","public-gateway","device"]}),
    )
}
fn describe(r: &V) -> String {
    if r["ready"] == true && r["checks"].is_array() {
        return "程序包与离线基础自检通过。未启动桥接，未检查现有配对、收发、界面或视频预览。更多检查范围见 JSON 报告。".into();
    }
    let mut parts = Vec::new();
    for issue in r["issues"].as_array().into_iter().flatten() {
        parts.push(
            match issue.as_str().unwrap_or("") {
                "occupied" => "已有 Starly Bridge 正在运行。",
                "pending" => "仍有指令未结束或待确认，请核对后再切换，不要重发。",
                "port" => "原局域网端口被占用。",
                "override" => "检测到其他网关配置来源，请核对本机设置。",
                "profile" => "当前账户找不到原有配置。",
                "config" => "原配对配置、计数或身份校验失败。",
                "queue" => "队列或防重发记录校验未通过。",
                "attachments" => "附件或备份目录异常。",
                "changing" => "检查期间数据有变化，请稍后再试。",
                "package" => "安装目录不完整或版本不一致，请重新解压完整发布包。",
                _ => "未通过离线自检，请保留旧版。",
            }
            .to_owned(),
        );
    }
    if r["ready"] == true {
        parts.push("可接手，尚未切换。".into());
    }
    if r["profileValid"] == true {
        parts.push(format!(
            "端口 {} · 已核验 {} 台设备\n未结束 {} 条，待确认 {} 条，防重发记录 {} 条",
            r["port"], r["verifiedPins"], r["pending"], r["unconfirmed"], r["dedup"]
        ));
    }
    parts.join("\n")
}
fn return_code(r: &V) -> u8 {
    if r["ready"] == true {
        0
    } else if r["profileValid"] == true {
        2
    } else {
        3
    }
}
fn create(path: &Path, data: &[u8]) -> std::io::Result<()> {
    let mut f = OpenOptions::new()
        .write(true)
        .create_new(true)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)?;
    f.write_all(data)?;
    f.sync_all()
}
fn report(r: V, target: Option<&Path>) -> u8 {
    let data = serde_json::to_vec_pretty(&r).unwrap_or_default();
    if data.is_empty() {
        return 5;
    }
    if let Some(path) = target {
        if destination(path.to_str().unwrap_or("")).as_deref() != Some(path)
            || create(path, &data).is_err()
        {
            return 5;
        }
    } else {
        // SAFETY: inspecting the process's inherited stdout handle only.
        let output = unsafe { GetStdHandle(STD_OUTPUT_HANDLE) };
        if !output.is_null()
            && output != INVALID_HANDLE_VALUE
            && unsafe { GetFileType(output) } != FILE_TYPE_UNKNOWN
        {
            if std::io::stdout().write_all(&data).is_err() {
                return 5;
            }
        } else {
            starly_shell::report_info(&describe(&r));
        }
    }
    return_code(&r)
}
pub(super) fn command(args: &[OsString]) -> Option<u8> {
    if args.is_empty() || args.len() == 1 && args[0] == "--background" {
        return None;
    }
    if args.len() == 1 && args[0] == "--compat" {
        starly_shell::report_info("--compat 只适用于旧版 Python 组件。纯 Rust 版不带该组件，也不会绕过检查。本次未启动；如需退回，请单独使用原来的完整版本。");
        return Some(5);
    }
    let Some((action, target)) = options(args) else {
        return Some(5);
    };
    let result = if package().is_err() {
        summary(json!({"ready":false,"issues":["package"]}))
    } else if action == Action::SelfTest {
        self_test()
    } else if let Ok(root) = config_dir() {
        let mut state = Migration::inspect(&root, starly_engine::inspect_queue);
        state["format"] = "starly-handoff-v1".into();
        summary(state)
    } else {
        summary(
            json!({"format":"starly-handoff-v1","ready":false,"profileValid":false,"issues":["profile"]}),
        )
    };
    Some(report(result, target.as_deref()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    #[test]
    fn explicit_new_local_reports_only() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("切换检查.json");
        let flag: OsString = format!("--report={}", path.display()).into();
        assert_eq!(
            options(&[flag.clone(), "--check-migration".into()]),
            Some((Action::Migration, Some(path.clone())))
        );
        assert!(options(&[flag.clone(), "--self-test".into(), flag]).is_none());
        for bad in [
            "--report=relative.json",
            "--report=\\\\other\\share\\input.json",
            "--report=C:\\data\\x.txt:a.json",
            "--report=C:\\x\\codex_queue.json",
            "--report=C:\\NUL.json",
            "--background",
            "--check-migration",
        ] {
            assert!(options(&["--self-test".into(), bad.into()]).is_none());
        }
        assert!(command(&[]).is_none());
        assert!(command(&["--background".into()]).is_none());
        assert_eq!(command(&["--check".into()]), Some(5));
        assert_eq!(command(&["--report=x.json".into()]), Some(5));
        let value = self_test();
        assert_eq!(value["ready"], true, "{value}");
        assert_eq!(value["coreAbi"], 0);
        assert!(value["notRun"].is_array());
        assert_eq!(report(value.clone(), Some(&path)), 0);
        let bytes = fs::read(&path).unwrap();
        assert_eq!(serde_json::from_slice::<V>(&bytes).unwrap(), value);
        assert_eq!(report(json!({}), Some(&path)), 5);
        assert!(create(&path, b"must not overwrite").is_err());
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(return_code(&json!({"ready":false,"profileValid":true})), 2);
        assert_eq!(return_code(&json!({"ready":false})), 3);
    }
}
