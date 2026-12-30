//! Windows offline Starly lab. Neither the pairing store nor the Codex app
//! server is consulted. Only the parent can feed pre-sanitized events.
mod feed;
mod journal;
mod node;
mod pairing;
mod panel;
mod profile;
mod queue;
mod receipts;
mod relay;
mod rpc;
mod server;
mod tasks;
mod transport;
mod tray;
use serde_json::{json, Value as V};
use starly_offline_core::Engine;
use std::{
    env,
    io::{self, BufRead, Read, Write},
    path::Path,
    time::Instant,
};
const THREAD: &str = "00000000-0000-4000-8000-000000000001";
type Result<T> = std::result::Result<T, &'static str>;
const MAX_LINE: u64 = 1024 * 1024;
fn run(engine: &mut Engine, args: V) -> Result<V> {
    // No permissive fallback for rich text/commands awaiting Python policy.
    engine.run_lab(args, &mut |_, _| Err("needs Python policy"))
}

fn open(snapshot: &Path) -> Result<Engine> {
    let info = snapshot.symlink_metadata().map_err(|_| "missing fixture")?;
    if !info.is_file()
        || info.len() > 800 * 1024 * 1024
        || !snapshot.is_absolute()
        || snapshot.file_name().is_none_or(|x| x != "snapshot.jsonl")
    {
        return Err("expected absolute path to a test snapshot.jsonl");
    }
    let mut e = Engine::default();
    run(&mut e, json!({"op":"init","path":snapshot}))?;
    Ok(e)
}
fn read_packet(input: &mut impl BufRead) -> Result<Option<V>> {
    let mut buf = Vec::new();
    let n = input
        .take(MAX_LINE + 1)
        .read_until(b'\n', &mut buf)
        .map_err(|_| "stdin read")?;
    if n == 0 {
        return Ok(None);
    }
    if n as u64 > MAX_LINE || buf.last() != Some(&b'\n') {
        return Err("expected bounded NDJSON");
    }
    serde_json::from_slice(&buf)
        .map(Some)
        .map_err(|_| "invalid packet")
}
fn output(value: V) -> Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")
        .and_then(|_| out.flush())
        .map_err(|_| "stdout closed")
}

fn batch(mut engine: Engine) -> Result<()> {
    let mut input = io::stdin().lock();
    output(json!({"ready":true}))?;
    while let Some(args) = read_packet(&mut input)? {
        let op = args["op"].as_str().unwrap_or_default();
        if !matches!(
            op,
            "page" | "refresh" | "stream" | "stream_reset" | "merge" | "tokens"
        ) {
            output(json!({"error":"unavailable"}))?;
            continue;
        }
        let started = Instant::now();
        match run(&mut engine, args) {
            Ok(value) => output(json!({"us":started.elapsed().as_micros(),"result":value}))?,
            Err(reason) => output(json!({"error":reason}))?,
        }
    }
    Ok(())
}
fn start() -> Result<()> {
    let mut args = env::args_os().skip(1);
    let cmd = args.next().unwrap_or_else(|| "--window".into());
    if cmd == "--window" || cmd == "--self-test" {
        let mut e = Engine::default();
        let test = json!({"op":"tokens","event":{"method":"item/agentMessage/delta","params":
            {"threadId":THREAD,"turnId":"demo","itemId":"row","delta":""}},"parts":["流式","同步"]});
        let result = run(&mut e, test)?;
        if result["delta"]["messages"][0]["text"] != "流式同步" {
            return Err("stream self-test");
        }
        if cmd == "--window" {
            panel::show()?;
        } else {
            output(json!({"ok":true,"readOnly":true}))?;
        }
        return Ok(());
    }
    if cmd == "--tray-demo" {
        let smoke = match args.next() {
            None => false,
            Some(arg) if arg == "--smoke" && args.next().is_none() => true,
            _ => return Err("use --tray-demo [--smoke]"),
        };
        let root = env::temp_dir().join(format!("starly-node-{}", node::random()?));
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "runtime")?;
        std::fs::create_dir(&root).map_err(|_| "new tray sandbox")?;
        let result = rt.block_on(node::serve(&root, Some(smoke)));
        drop(rt);
        // Only our own known scratch files. Never recurse through this directory.
        for name in ["lab-desktop.dpapi", "lab-desktop.lock", "lab-queue.v1"] {
            let _ = std::fs::remove_file(root.join(name));
        }
        let cleared = std::fs::remove_dir(&root).is_ok();
        result?;
        return if smoke {
            if !cleared {
                return Err("tray demo cleanup");
            }
            output(json!({"tray":true,"emptyTasks":true,"cleaned":true}))
        } else {
            Ok(())
        };
    }
    if cmd == "--node" {
        let root = args.next().ok_or("expected disposable node directory")?;
        return tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "runtime")?
            .block_on(node::serve(Path::new(&root), None));
    }
    let path = args
        .next()
        .ok_or("use --serve or --batch with snapshot.jsonl")?;
    let engine = open(Path::new(&path))?;
    if cmd == "--batch" {
        batch(engine)
    } else if cmd == "--serve" || cmd == "--serve-usb" {
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "runtime")?
            .block_on(server::serve(engine, cmd == "--serve-usb"))
    } else {
        Err("unknown mode")
    }
}
fn main() {
    if let Err(reason) = start() {
        eprintln!("Starly lab: {reason}");
        std::process::exit(2);
    }
}
