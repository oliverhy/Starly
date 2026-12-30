# Starly PC Bridge · Rust 第三阶段（2026-12-26）

**隔离验证通过，不是正式替换包。** 没有切换启动项、修改正式配置、重启 Bridge、连接线上网关或访问正在运行的 Codex 会话。对照程序为上次的 [Rust 第二阶段](STAGE2.md)。

## 如何查看

Windows x64 程序位于 `pc/build-rust-desktop-20261226/release`。在这个目录打开 PowerShell：

```powershell
.\StarlyBridgeLab.exe --tray-demo
```

右下角图标名为 **Starly · Rust 隔离测试 · 仅本机**。双击查看状态，右键可以查看或更换测试配对码，最后选择 **退出 Rust 测试版**。配对码只用于本机实验，手机无法连入。演示使用全新临时目录、空任务列表和随机回环端口；正常退出仅清理自己创建的文件。双击 EXE 仍是原来的自检窗口。

| 文件 | 字节 |
|---|---:|
| StarlyBridgeLab.exe | 3,154,944 |
| StarlyQuestion.exe | 1,461,248 |
| StarlyPreview.exe | 172,544 |
| 合计 | 4,788,736 |

主程序 SHA-256：`650CDE5D9C223A40542C3F9819977CE86CDFA0D30D21798A02DCBCE976571ED5`。只统计三个 EXE，不含编译中间件。尚未与正式版等功能，不能据此推算正式包的最终体积。

## 已迁移内容

- [设备配对](src/pairing.rs)：仅在本机回环 UDP 上发现、配对。六位码最多 120 秒，成功后轮换；60 秒内 5 次失败后限流。相同来源及参数可在 30 秒内重取丢失的配对回包。设备各自持有凭据，首次验证后绑定设备编号。手动名称优先于设备上报名称。删除设备时撤销该设备的连接，不影响其他设备。
- [配置](src/profile.rs)：Windows 用户级 DPAPI 单独保护实验身份、设备、网关凭据、计数及队列密钥。独占锁、同目录临时文件、替换前核对原文件，损坏或并发修改拒绝覆盖。与正式配置不互通。自动化中的重启测试复用测试目录，演示模式每次新建。
- [WSS](src/transport.rs) 和 [中继](src/relay.rs)：TLS 校验、设备公钥匹配、现有 v2 消息加密、会话续期、重连续传、计数预留与重放过滤。仅明确的 4001 拒绝且有设备凭据时才清除旧会话。单个预先指定的模拟手机；地址只接受 127.0.0.1 的高端口及 /ws 路由。临时 CA 只装入测试连接，不写系统证书库。
- [托盘](src/tray.rs)：独立 Win32 消息线程，图标、状态、配对码、删除确认、退出、Explorer 重建图标处理。管理命令仅本机上级进程及托盘可用；重命名目前走父进程控制接口。自动化验证了图标注册、修改、关闭和清理，未人工逐项点击菜单，未重启 Explorer。

## 检查结果

[桌面集成](check_desktop.py) 用一次性身份、测试证书、模拟设备和独立 SQLite 跑了两套服务：故障注入端测试证书不信任、异常身份、1012 重连、4001 换凭据、设备撤销、重启、重复密文与损坏配置；再用仓库自带的 [StarlyGateway](../../../gateway/starly_gateway.py) 执行 WSS 验证、加密收发、读取历史正文、重复投递和往返检查。首次测试凭据由夹具在本机预置。两套测试中模拟 Codex 的 RPC 调用均为 0。

Rust 格式、release 全目标检查、编译及 5 项单元通过。[节点回归](check_node.py) 七组通过，包括丢回执不重发、跨通道去重、编辑、取消、引导和多图；另跑了只读同步、14 项提问助手、PNG/JPEG 与 H.264 样本。离线内核的 22 项时间线、95 次增量、137 次流式快照、500 组合并、6 项草稿及 4 组附件检查通过。

另做两组 WSS 中断测试：模拟原生队列停在查询时关闭测试节点，重启后拒绝上一会话的写入，原编号查询为 unknown，新增调用为 0；模拟已成功新增但回复丢失时关闭节点，重启后查到原编号，新增调用总计 1 次。新指令在队列处理返回后才持久化收件位置，写调用仍有独立意图日志。旧会话无法自动重发，unknown 不是已取消或未执行的通用证明。引导、编辑等控制操作仍优先防止重复执行。不是对断电或所有 I/O 故障的完整保证。

流式回归复跑时出现过一次 KeyError: thread。测试端曾假定本次订阅收到的每一帧都是正文，实际同一条连接也可收到另一任务的队列更新。已新增主动交错的测试，逐条核对任务、队列编号、编辑版本与流式最终内容，未知帧仍会导致失败。

### 长任务对照

[同一份文件轮换对照](bench_node.py)：5,500 轮、50,476,680 字节。对同一份合成样本每轮轮换先后顺序，每版本运行 10 个新进程。下表为最后一次单独运行基准（修复中断恢复后的 EXE），单位 ms。修正交错测试后，七组节点回归连续三轮通过。

| 指标 | 每版次数 | 第二阶段中位 | 第三阶段中位 | 第三阶段最大 |
|---|---:|---:|---:|---:|
| 首读最近 15 条正文 | 10 | 46.11 | 47.18 | 109.05 |
| 重读最近页 | 120 | 2.08 | 2.17 | 11.23 |
| 读前一页 | 120 | 3.26 | 3.76 | 27.43 |
| 首读期间另一客户端 ping | 10 | 0.72 | 0.73 | 3.44 |

测试为本机 WS 任务通道，不包括启动、设备配对、WSS、真实网络、手机渲染或模型生成；未清空磁盘缓存。翻页中位数本轮多 0.50 ms，最大值由 10.89 增至 27.43 ms。首读接近，翻页尾延迟仍需优化。不能据此判断真机提速，或将波动直接归因于 TLS。

其余采样留档：修复中断前第三阶段单跑 5 轮首读中位 53.20、翻页 3.59，交替对照首读 46.80 → 42.51、翻页 2.79 → 3.10；最终版与桌面集成测试并行时首读 73.96 → 66.32、翻页 4.21 → 4.63。不同负载间不作直接比较。

## 复跑

在本目录使用项目 Python 依赖和已缓存的 Windows Rust 工具链。必须使用独立的构建目录。最后一个参数为原第二阶段 EXE，可省略以便单版本测试。

```powershell
$env:CARGO_TARGET_DIR = [IO.Path]::GetFullPath("$PWD/../../build-rust-desktop-20261226")
$env:CARGO_BUILD_JOBS = "2"
$rel = "$env:CARGO_TARGET_DIR/release"
$exe = "$rel/StarlyBridgeLab.exe"
cargo fmt --check
cargo check --release --offline --locked --all-targets
cargo build --release --offline --locked
cargo test --release --offline --locked
python -X utf8 -B check_desktop.py "$exe" --tray
python -X utf8 -B check_node.py "$exe"
python -X utf8 -B check_sync.py "$exe"
python -X utf8 -B check_question.py "$rel/StarlyQuestion.exe"
python -X utf8 -B check_media.py "$rel/StarlyPreview.exe"
python -X utf8 -B ../offline_core/regression.py --dll "$rel/deps/starly_offline_core.dll"
python -X utf8 -B bench_node.py "$exe" "../../build-rust-sync-queue-20261226/release/StarlyBridgeLab.exe"
```

## 尚不能切换的原因

没有迁移线上配对、自动邀请、多设备公网路由或真实队列，也没有接管 Codex、DeepSeek、附件上传或设置。下一步要降低只读消息的配置写入频率，补全独立设备接入，再在单独测试配置上做真机只读对照。不要直接改正式开机启动，或让两个写入者操作同一队列。
