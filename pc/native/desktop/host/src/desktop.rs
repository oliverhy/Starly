//! Native Windows integration. Never compiled into the QA harness unless
//! explicitly testing both features; no Lab entry can construct a Live.
use super::*;
use starly_backend::{Backend, BackendEvent};
use starly_net::Migration;
use starly_shell::{Console, Feed};
use std::{
    ffi::{OsStr, OsString},
    path::PathBuf,
    sync::Mutex as Local,
};

mod control;
mod diagnostic;
#[cfg(test)]
mod smoke;
pub(super) struct Owner {
    console: Option<Console>,
    live: Live,
    _read_side: Arc<Backend>,
}
#[derive(Clone)]
pub(super) struct Live {
    pub backend: Backend,
    pub feed: Feed,
    pub harness: starly_harness::Service,
    hooks: Arc<Local<V>>,
}
impl Owner {
    pub async fn shutdown(&self) {
        self.live.harness.close().await;
        self.live.backend.shutdown().await;
        self.live
            .feed
            .event(json!({"type":"server","state":"stopped"}));
        self.live.feed.flush();
    }
}
impl Live {
    pub async fn set_peer(&self, id: &str, online: bool) {
        if !online {
            self.harness.disconnect(id);
        }
        self.backend.set_peer(id, online).await;
        self.feed
            .event(json!({"type":if online{"peer_connected"}else{"peer_disconnected"}}));
    }
    pub async fn direct(&self, id: &str, p: V) -> Option<V> {
        let ty = field(&p, "type");
        if starly_harness::handles(ty) {
            self.harness.handle(id, p).await;
            return None;
        }
        if matches!(
            ty,
            "input"
                | "enter"
                | "codex_create"
                | "codex_interrupt"
                | "codex_goal_update"
                | "codex_rename"
                | "codex_archive"
                | "codex_approval_decision"
                | "codex_user_input"
        ) {
            return self.backend.handle(id, p).await;
        }
        Some(error(&p, "不支持的请求"))
    }
    pub async fn decorate(&self, mut p: V, reader: &Reader) -> V {
        if p["type"] == "codex_queue_snapshot" {
            if let Some(map) = self.backend.snapshot().await.as_object() {
                for key in [
                    "approvalsAvailable",
                    "approvals",
                    "approvalEpoch",
                    "approvalRevision",
                ] {
                    if let Some(value) = map.get(key) {
                        p[key] = value.clone();
                    }
                }
            }
        } else if p["type"] == "codex_native_settings"
            && p["applied"] == true
            && p["operation"] == "codex_native_settings_apply"
            && field(&p, "error").is_empty()
        {
            reader.settings_applied(field(&p, "threadId"), p.clone());
        }
        p
    }
    fn quiesce(&self, engine: &Engine) -> bool {
        if !engine.try_quiesce() {
            return false;
        }
        if !self.backend.try_quiesce() {
            engine.resume();
            return false;
        }
        if !self.harness.try_quiesce() {
            self.backend.resume();
            engine.resume();
            return false;
        }
        true
    }
}

fn absolute(path: Option<OsString>) -> Option<PathBuf> {
    let p = PathBuf::from(path?);
    // No current directory, network share, device or package shim.
    let prefix = p.components().next()?;
    if !matches!(prefix,std::path::Component::Prefix(v) if matches!(v.kind(),std::path::Prefix::Disk(_)))
        || !p.is_absolute()
    {
        return None;
    }
    if p.components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return None;
    }
    Some(p)
}
fn native(path: PathBuf) -> Option<PathBuf> {
    if absolute(Some(path.clone().into_os_string())).is_some()
        && path
            .file_name()?
            .eq_ignore_ascii_case(OsStr::new("codex.exe"))
        && path.is_file()
    {
        Some(path)
    } else {
        None
    }
}
fn discover(
    override_path: Option<OsString>,
    local: Option<OsString>,
    home: &Path,
) -> Option<PathBuf> {
    if let Some(path) = override_path.filter(|p| !p.is_empty()) {
        return native(PathBuf::from(path));
    }
    let current = absolute(local).and_then(|base| {
        let folder = base.join("OpenAI/Codex/bin");
        let mut found: Vec<PathBuf> = std::fs::read_dir(&folder)
            .ok()?
            .take(512)
            .flatten()
            .filter(|d| d.file_type().is_ok_and(|t| t.is_dir()))
            .filter_map(|d| native(d.path().join("codex.exe")))
            .collect();
        if let Some(path) = native(folder.join("codex.exe")) {
            found.push(path);
        }
        found
            .into_iter()
            .max_by_key(|p| p.metadata().ok().and_then(|m| m.modified().ok()))
    });
    current.or_else(|| native(home.join("packages/app-server-daemon/current/bin/codex.exe")))
}
fn helper() -> Result<PathBuf, String> {
    let binary = std::env::current_exe().map_err(|_| "无法读取程序位置")?;
    Ok(binary
        .parent()
        .ok_or("找不到提问扩展路径")?
        .join("StarlyQuestion.exe"))
}
fn hook_status(home: &Path) -> V {
    helper()
        .and_then(|tool| starly_engine::inspect_question_hook(home, &tool))
        .unwrap_or_else(|_| json!({"unavailable":true}))
}
fn bind_reader(reader: &Reader, engine: &Engine, backend: &Backend) -> Arc<Backend> {
    let b = Arc::new(backend.clone());
    let weak = Arc::downgrade(&b);
    let rpc = engine.weak_rpc();
    reader.set_rpc(Arc::new(move |method, p| {
        let backend = weak.upgrade();
        let rpc = rpc.clone();
        Box::pin(async move {
            match rpc(method.clone(), p.clone()).await {
                Ok(data) => Ok(data),
                Err(_) if backend.is_some() => backend.ok_or("已断开")?.rpc(&method, p).await,
                Err(e) => Err(e),
            }
        })
    }));
    let weak = Arc::downgrade(&b);
    reader.set_settings_probe(Arc::new(move |thread| {
        let b = weak.upgrade();
        Box::pin(async move { b?.read_settings(&thread).await.ok() })
    }));
    let weak = Arc::downgrade(&b);
    reader.set_desktop_probe(Arc::new(move |thread| {
        let b = weak.upgrade();
        Box::pin(async move { b?.read_stream(&thread).await.ok() })
    }));
    let service = reader.clone();
    backend.set_roots(Arc::new(move || {
        let r = service.clone();
        Box::pin(async move { r.workspace_roots().await })
    }));
    let service = reader.clone();
    backend.set_summary(Arc::new(move |id| {
        let r = service.clone();
        Box::pin(async move { r.summary(&id).await })
    }));
    let service = reader.clone();
    backend.set_goal(Arc::new(move |id| {
        let r = service.clone();
        Box::pin(async move { r.goal(&id).await })
    }));
    backend.set_read_rpc(engine.weak_rpc());
    engine.set_backend_ready(backend.preflight());
    engine.set_question_owner(backend.question_owner());
    b
}
#[allow(clippy::too_many_arguments)]
pub(super) fn attach(
    home: &Path,
    profile: &Profile,
    engine: &Engine,
    network: &Network,
    reader: &Reader,
    output: mpsc::Sender<Addressed>,
    jobs: &mut JoinSet<()>,
    done: watch::Receiver<bool>,
) -> (Owner, Live) {
    let codex_home = home.to_owned();
    let find = Arc::new(move || {
        discover(
            std::env::var_os("STARLY_CODEX_PATH"),
            std::env::var_os("LOCALAPPDATA"),
            &codex_home,
        )
    });
    // Hook IPC is per-machine. It deliberately does not share the roaming
    // profile directory used by config.json and the encrypted delivery ledger.
    let local_hook = absolute(std::env::var_os("LOCALAPPDATA"))
        .is_some_and(|v| engine.set_question_root(v.join("StarlyBridge")).is_ok());
    let (backend, events) = Backend::new(home, find());
    backend.set_program_resolver(find);
    let side = bind_reader(reader, engine, &backend);
    assemble(
        home,
        profile,
        engine,
        network,
        reader,
        output,
        jobs,
        done,
        local_hook,
        backend,
        events,
        side,
        starly_shell::channels,
    )
}

// Keep platform discovery and external RPC providers outside the control plane
// so that the actual host, admin and router can be verified in isolation.
#[allow(clippy::too_many_arguments)]
fn assemble(
    home: &Path,
    profile: &Profile,
    engine: &Engine,
    network: &Network,
    reader: &Reader,
    output: mpsc::Sender<Addressed>,
    jobs: &mut JoinSet<()>,
    done: watch::Receiver<bool>,
    local_hook: bool,
    backend: Backend,
    events: mpsc::Receiver<BackendEvent>,
    side: Arc<Backend>,
    channels: impl FnOnce(&Path, Arc<dyn Fn() -> V + Send + Sync>) -> (Console, Feed, mpsc::Receiver<V>),
) -> (Owner, Live) {
    let harness = starly_harness::Service::new(output.clone());
    let hooks = Arc::new(Local::new(hook_status(home)));
    let (console, feed, commands) = {
        let hooks = hooks.clone();
        let bridge = network.clone();
        let engine = engine.clone();
        let dsh = harness.clone();
        channels(
            profile.root(),
            Arc::new(move || {
                let mut status = bridge.snapshot();
                let mut label = engine.question_status();
                if !local_hook {
                    label.push_str("（无法访问本机目录，手机优先提问已停用）");
                }
                status["questionStatus"] = label.into();
                status["questionRootAvailable"] = local_hook.into();
                status["questionHook"] = hooks.lock().unwrap_or_else(|p| p.into_inner()).clone();
                status["dshReady"] = dsh.ready().into();
                status
            }),
        )
    };
    feed.event(json!({"type":"server","state":"online"}));
    let live = Live {
        backend,
        harness,
        feed,
        hooks,
    };
    jobs.spawn(dispatch_events(
        engine.clone(),
        reader.clone(),
        output,
        events,
        done.clone(),
    ));
    let local = control::Admin {
        live: live.clone(),
        home: home.into(),
        engine: engine.clone(),
        reader: reader.clone(),
        profile: profile.clone(),
        bridge: network.clone(),
    };
    jobs.spawn(local.run(commands, done));
    let owner = Owner {
        console: Some(console),
        live: live.clone(),
        _read_side: side,
    };
    (owner, live)
}
async fn dispatch_events(
    engine: Engine,
    reader: Reader,
    output: mpsc::Sender<Addressed>,
    mut source: mpsc::Receiver<BackendEvent>,
    mut done: watch::Receiver<bool>,
) {
    loop {
        let packet = tokio::select! {
            _=done.changed()=>break,
            event=source.recv()=>match event{
                Some(BackendEvent::Broadcast(value))=>(String::new(),value),
                Some(BackendEvent::Reply(id,value))if !id.is_empty()=>(id,value),
                Some(BackendEvent::Native(method,p))=>{reader.native_event(&method,p);continue;}
                Some(BackendEvent::Terminal{thread,turn,status})=>{
                    engine.terminal(&thread,&turn,&status).await;
                    continue;
                }
                Some(_)=>continue,
                None=>break,
            }
        };
        if output.send(packet).await.is_err() {
            break;
        }
    }
}
fn flags(args: impl Iterator<Item = OsString>) -> Result<bool, String> {
    let mut args = args;
    match (args.next(), args.next()) {
        (Some(arg), None) if arg == "--background" => Ok(true),
        (None, None) => Ok(false),
        _ => Err("不支持此启动参数。请直接双击启动 Starly 电脑端。".into()),
    }
}
fn config_dir() -> Result<PathBuf, String> {
    Ok(absolute(std::env::var_os("APPDATA"))
        .ok_or("无法确定当前 Windows 账户目录")?
        .join("StarlyBridge"))
}
pub fn entry() -> u8 {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if let Some(code) = diagnostic::command(&args) {
        return code;
    }
    let Ok(background) = flags(args.into_iter()) else {
        return 5;
    };
    if background && Migration::busy() {
        return 0;
    }
    match run_desktop(background) {
        Ok(()) => 0,
        Err(message) => {
            if !background {
                starly_shell::report_failure(&message);
            }
            3
        }
    }
}
fn run_desktop(background: bool) -> Result<(), String> {
    diagnostic::package()?;
    let config = config_dir()?;
    let home = match std::env::var_os("CODEX_HOME") {
        Some(value) => absolute(Some(value)),
        None => absolute(std::env::var_os("USERPROFILE")).map(|v| v.join(".codex")),
    }
    .ok_or("无法确定本地 Codex 目录")?;
    let check = starly_engine::inspect_queue;
    let confirm = |report: &V| !background && starly_shell::confirm_migration(report);
    let migration = if config
        .join("config.json")
        .try_exists()
        .map_err(|_| "无法检查原有配置，请检查本机账户权限")?
    {
        Migration::confirm(&config, check, confirm)?
    } else {
        Migration::fresh(&config, check, confirm)?
    };
    migration.verify()?;
    let rt = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .worker_threads(
            std::thread::available_parallelism()
                .map(usize::from)
                .unwrap_or(2)
                .clamp(2, 6),
        )
        .max_blocking_threads(24)
        .thread_name("starly-bridge")
        .build()
        .map_err(|_| "无法启动运行环境")?;
    let mut app = rt.block_on(Runtime::start(
        migration.profile(),
        &home,
        Mode::Production,
        Some(&migration),
    ))?;
    let result = if let (Some(console), Some(permit)) = (
        app.desktop.as_mut().and_then(|d| d.console.take()),
        app.activate.take(),
    ) {
        starly_shell::run_when_ready(console, background, move || {
            permit.send(()).map_err(|_| "请求路由启动失败".to_string())
        })
    } else {
        Err("未初始化本机控制台".into())
    };
    rt.block_on(app.shutdown());
    drop(app);
    rt.shutdown_timeout(Duration::from_secs(6));
    let sealed = migration.mark_stopped();
    drop(migration);
    result.and(sealed)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_debug_arguments_file_overrides_or_paths() {
        assert!(!flags(std::iter::empty()).unwrap());
        assert!(flags(["--background".into()].into_iter()).unwrap());
        for flag in [
            "--profile",
            "--background=true",
            "--compat",
            "--test",
            "--lab",
            "--help",
        ] {
            assert!(flags([flag.into()].into_iter()).is_err());
        }
        assert!(flags(["--background".into(), "--lab".into()].into_iter()).is_err());
        for path in [
            "codex.exe",
            "C:relative",
            "\\\\host\\shared\\file",
            "\\\\.\\pipe\\codex",
            "C:\\root\\..\\fallback",
        ] {
            assert!(absolute(Some(path.into())).is_none());
        }
    }
    #[test]
    fn resolves_only_local_native_binaries_not_path() {
        let tmp = tempfile::tempdir().unwrap();
        let v = tmp.path().join("OpenAI/Codex/bin/1.2.3");
        std::fs::create_dir_all(&v).unwrap();
        let file = v.join("codex.exe");
        std::fs::write(&file, b"fixture: never executed").unwrap();
        assert_eq!(
            discover(None, Some(tmp.path().as_os_str().into()), tmp.path()),
            Some(file)
        );
        assert!(discover(
            Some("codex.cmd".into()),
            Some(tmp.path().as_os_str().into()),
            tmp.path()
        )
        .is_none());
    }
}
