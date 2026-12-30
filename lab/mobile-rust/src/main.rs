use serde::Deserialize;
use serde_json::{json, Value};
use starly_mobile_lab::{
    markdown::Renderer,
    merge::merge,
    parse::{parse, Message},
    stream::{Frame, Reducer},
};
use std::{env, fs, hint::black_box, time::Instant};

#[cfg(windows)]
fn counters() -> (f64, usize, usize) {
    use windows_sys::Win32::{
        Foundation::FILETIME,
        System::{
            ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS},
            Threading::{GetCurrentProcess, GetProcessTimes},
        },
    };
    let mut mem = PROCESS_MEMORY_COUNTERS::default();
    let mut times = [FILETIME::default(); 4];
    let [created, end, kernel, user] = &mut times;
    let n = std::mem::size_of_val(&mem) as u32;
    // Pseudo handle of this benchmark worker only; never touches a device or Bridge.
    unsafe {
        let me = GetCurrentProcess();
        assert_ne!(GetProcessTimes(me, created, end, kernel, user), 0);
        assert_ne!(K32GetProcessMemoryInfo(me, &mut mem, n), 0);
    }
    let ticks = |t: &FILETIME| ((t.dwHighDateTime as u64) << 32) | t.dwLowDateTime as u64;
    (
        (ticks(kernel) + ticks(user)) as f64 / 10_000.,
        mem.WorkingSetSize,
        mem.PeakWorkingSetSize,
    )
}

#[cfg(not(windows))]
fn counters() -> (f64, usize, usize) {
    (0., 0, 0)
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct Case {
    kind: String,
    wire: String,
    prior: Vec<Message>,
    page: Vec<Message>,
    texts: Vec<String>,
    frames: Vec<Frame>,
}

fn verify(c: &Case) -> Value {
    match c.kind.as_str() {
        "parse" => json!(parse(c.wire.as_bytes()).unwrap()),
        "merge" => json!(merge(&c.prior, &c.page)),
        "markdown" | "markdown-control" => {
            let mut md = Renderer::default();
            md.disable_code_cache = c.kind == "markdown-control";
            Value::Array(c.texts.iter().map(|s| json!(md.render(s))).collect())
        }
        "stream" => {
            let mut state = Reducer::default();
            Value::Array(c.frames.iter().map(|f| json!(state.step(f))).collect())
        }
        _ => panic!("unknown case"),
    }
}

fn run(c: &Case) {
    match c.kind.as_str() {
        "parse" => {
            black_box(parse(c.wire.as_bytes()).unwrap());
        }
        "merge" => {
            black_box(merge(&c.prior, &c.page));
        }
        "markdown" | "markdown-control" => {
            let mut md = Renderer::default();
            md.disable_code_cache = c.kind == "markdown-control";
            for s in &c.texts {
                black_box(md.render(s));
            }
        }
        "stream" => {
            let mut state = Reducer::default();
            for f in &c.frames {
                black_box(state.step(f));
            }
        }
        _ => panic!("unknown case"),
    }
}

fn main() {
    let args: Vec<_> = env::args().collect();
    let c: Case = serde_json::from_slice(&fs::read(&args[2]).unwrap()).unwrap();
    if args[1] == "verify" {
        println!("{}", verify(&c));
        return;
    }
    assert_eq!(args[1], "bench");
    let warm = Instant::now();
    let mut n = 0;
    while warm.elapsed().as_millis() < 90 || n < 4 {
        run(&c);
        n += 1;
    }
    let batch = (0.003 * n as f64 / warm.elapsed().as_secs_f64())
        .round()
        .clamp(1., 4096.) as usize;
    let (cpu, rss, _) = counters();
    let mut samples = vec![];
    let start = Instant::now();
    while (start.elapsed().as_millis() < 230 || samples.len() < 25) && samples.len() < 400 {
        let t = Instant::now();
        for _ in 0..batch {
            run(black_box(&c));
        }
        samples.push(t.elapsed().as_secs_f64() * 1000. / batch as f64);
    }
    let (end, _, peak) = counters();
    println!(
        "{}",
        json!({"samples":samples,"batch":batch,"cpuMs":end-cpu,"warmRss":rss,"peakRss":peak})
    );
}
