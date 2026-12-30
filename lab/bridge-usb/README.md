# Starly USB Lab

这是一套显式启动的真机测试，不是另一个日常客户端。仅对已授权的 USB 设备运行。
使用和正式版相同的聊天页、历史分页、Markdown 与原生库，单独的入口、包名、沙箱和调试签名；启动参数缺失时是离线说明页。

## 准备

- 在 Starly 工程根目录运行 `node lab/bridge-usb/stage.cjs`。脚本生成 `pc/build-rust-usbapp-20261226/StarlyUsbLab`，不修改 entry 源码。没有签名材料时，可先用 `--signing-only` 生成临时签名入口；签名后需再次执行常规 stage 才能测试。
- 普通构建直接沿用正式阅读器的增量开关。对照组使用 `node lab/bridge-usb/stage.cjs --full-list` 仅在副本关闭增量。构建前运行 `node lab/bridge-usb/check-reader.cjs --staged`（对照组也加 `--full-list`），检查两组差异、独立包名和实际阅读器代码；不带 `--staged` 可离线检查两组转换。
- **仅在生成目录**准备工程依赖、调试签名和打包。使用已确认的 DevEco Studio 工具链与对应设备调试授权；不要把凭证、调试配置和构建缓存提交到仓库。不要用正式工程的安装命令。
- 仅选 `hdc list targets -v` 中 USB Connected 的指定序列号。安装前从签名 HAP 的 module.json 和调试 profile 核对包名都是 `com.yinhe.starly.usblab`、权限仅 INTERNET、包含 arm64 的 libstarly_core.so 和正确的设备授权。只安装该包。不要清理原 App、重启 Bridge 或修改现有调试路由。
- PC 侧使用 [独立 Rust 测试程序](../../pc/native/bridge_lab)，只接受固定名称的合成历史文件。默认模式不接受浏览器 Origin；显式 `--serve-usb` 仅接受一个 http://127.0.0.1 Origin 并且仍验证随机令牌。无真实任务和队列写入口。

## 复跑

从 Starly 根目录使用已设置 DEVECO_HOME 的 PowerShell 环境。Python 需能导入项目现有的基准工具与 websockets（新版 asyncio API，支持 proxy=None）。先在指定设备保持 Starly 或启动器在前台。每组输出目录必须是新目录。

~~~powershell
$env:PYTHONPATH = "$PWD;$env:PYTHONPATH"
$env:CARGO_TARGET_DIR = "$PWD/pc/build-rust-handset-20261226"
$env:CARGO_BUILD_JOBS = '1'
$lab = "$env:CARGO_TARGET_DIR/release/StarlyBridgeLab.exe"
cargo build --manifest-path pc/native/bridge_lab/Cargo.toml --release --offline --locked --bin StarlyBridgeLab
python -B -X utf8 pc/native/bridge_lab/check_sync.py "$lab" --usb
$dir = "pc/build-rust-usbapp-20261226/run-$(Get-Date -Format yyyyMMddHHmmss)"
python -B -X utf8 lab/bridge-usb/exercise.py "<USB序列号>" "$lab" --direct --pages 12 --rounds 4 --out "$dir"
python -B -X utf8 lab/bridge-usb/report.py "$dir"
~~~

- 不翻页直接输出：`--pages 0`；连续深翻：`--pages 120`；只测打开与分页：`--short`。可加 `--shots` 采集首轮测试包截图；截屏轮不并入基准。每轮重开测试包和测试进程，不清系统文件缓存。
- 需要对比两个旧程序时传入两个 StarlyBridgeLab.exe 的路径，去掉 `--direct`。顺序按轮次反转，两个程序都走相同的本机 WS 转接层，不能直接与直连数据算百分比。
- 脚本通过临时 HDC 反向转发将手机的 127.0.0.1 连接到 PC 的随机回环端口。控制和数据连接分离。普通结束或异常时停止测试包、关闭子进程、撤销本次两条映射并删除临时历史文件。若外部强制中断，先核对指定设备的 `fport ls`，不要执行全局清理。
- 原始 JSON 记录手机单调时钟、页码、合成消息 ID 和长度，不保存连接密钥。统计脚本按页码匹配，单独计算后台刷新，数值为毫秒（另有数量和阅读位置 vp）。每轮都核对正文 ID、顺序、最终全文、归位和完成状态。
- 计时口径、样本与实测结论见 [第五阶段报告](../../pc/native/bridge_lab/STAGE5.md)。
