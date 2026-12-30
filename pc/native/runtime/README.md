# Starly PC Bridge · Windows x64 迁移版

这是面向**已经配对的原 Windows 用户**的 Bridge，不是 bridge_lab 的模拟服务。没有把真实配置转换为实验格式。不要让两版共用队列并行写入。

- 原始入口仍是 pc/starly_bridge.py。Rust 只从安装目录 starly_native 子目录加载，经 ABI 校验；无动态网络下载和用户目录 DLL 搜索。清单核对的是随包文件的一致性，并非发布者签名。
- 原 Windows 界面、DPAPI、文件策略、SQLite 检查点、TLS、压缩协议、Codex 和 DeepSeek 会话调度、发送权限、媒体解码保留在兼容宿主。Rust 接入增量历史读取、内存回放、未压缩 WebSocket 帧、密文封装、共享服务队列帧、状态归约、精确回执、只读 WebRTC 与提问助手。图片、资源授权与复杂行仍复用原展示策略。
- 保持原网关、设备身份和单写入者。仅在首次确认接管时生成恢复副本。每次启动均核对数据与端口；已确认过的同一版本允许按原规则恢复自己的队列。中断后绝不把丢失回执当成没有发送。兼容模式不会重新分发旧请求。
- 每次全新构建都有新交付标识；第一次需要手动启动。默认不切开机启动、不重新注册提问钩子。切换和回退步骤见 launchers/README.txt。不要把检查通过等同于线上切换成功。

## 重建（在仓库根目录的 PowerShell 中）

需 x64 Windows、带 Tk 的 Python 3.14 和 pc/requirements.txt、pc/requirements-webrtc.txt 依赖，测试还需本地隔离的 Chromium。Rust MSVC、已缓存锁文件依赖。每次选择空的输出目录，避免操作任何在用的二进制。下面每步非零时先停止；不要自动启动构建产物。

~~~powershell
$ErrorActionPreference = 'Stop'
$repo = (Get-Location).Path
$python = (Get-Command python).Source
$browser = '替换为已安装的 chrome-headless-shell.exe 绝对路径'
$out = Join-Path $repo ('pc\build-rust-' + [guid]::NewGuid().ToString("N"))
$null = New-Item -ItemType Directory -Path $out
$env:CARGO_TARGET_DIR = Join-Path $out 'cargo'
$env:CARGO_BUILD_JOBS = '1'
$env:PYTHONPATH = $repo
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $out 'pyi'
$bin = Join-Path $env:CARGO_TARGET_DIR 'release'
$scan = Join-Path $bin 'starly_rollout_index.dll'
$question = Join-Path $bin 'StarlyQuestion.exe'
foreach ($crate in 'rollout_index','runtime','data_channel') {
    cargo test --release --locked --offline --manifest-path "pc/native/$crate/Cargo.toml"
    if ($LASTEXITCODE) { throw "$crate tests" }
    cargo build --release --locked --offline --manifest-path "pc/native/$crate/Cargo.toml"
    if ($LASTEXITCODE) { throw "$crate build" }
}
cargo test --release --locked --offline --features indexed-page --manifest-path pc/native/offline_core/Cargo.toml
if ($LASTEXITCODE) { throw 'page tests' }
cargo build --release --locked --offline --bin StarlyQuestion --manifest-path pc/native/bridge_lab/Cargo.toml
if ($LASTEXITCODE) { throw 'assistant build' }
& $python pc/native/runtime/check_bridge.py --runtime $bin --scanner $scan --browser $browser
if ($LASTEXITCODE) { throw 'native tests' }
& $python pc/native/runtime/check_bridge.py --compat --scanner $scan --browser $browser
if ($LASTEXITCODE) { throw 'compatibility tests' }
& $python pc/native/runtime/check_channel.py $bin
if ($LASTEXITCODE) { throw 'RTC tests' }
& $python pc/native/bridge_lab/check_question.py $question
if ($LASTEXITCODE) { throw 'question tests' }
& $python pc/native/runtime/check_timeline.py $bin
if ($LASTEXITCODE) { throw 'timeline comparisons' }
& $python pc/native/runtime/check_history.py $bin --rounds 3
if ($LASTEXITCODE) { throw 'history comparisons' }
Push-Location $out
try {
    & $python "$repo\pc\build_exe.py" --migration $bin --installed-layout --rust-rollout-index $scan --question-helper $question
    if ($LASTEXITCODE) { throw 'packaging' }
} finally {
    Pop-Location
}
& $python pc/native/runtime/promote.py "$out\dist\StarlyBridge" ('StarlyBridge-Rust-' + (Get-Date -Format yyyyMMdd-HHmmss))
if ($LASTEXITCODE) { throw 'offline acceptance' }
~~~

兼容模式只有一项 Rust 专属封装测试应跳过。直连互通使用临时身份与本地网关，不需要修改现网。用 measure_bundle.py 比较两种布局时两个参数均为已知本项目版本的 StarlyBridge.exe；该脚本只在新的临时空配置中检查，退出码 3 为预期。启动 I/O 指进程树逻辑写入，不能直接换算为 SSD 寿命。
