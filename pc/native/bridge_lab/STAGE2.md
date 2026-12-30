# Starly PC Bridge · Rust 第二阶段（2026-12-26）

**隔离测试版，不可替换正式 Bridge。** 本轮在 Windows x64 的 `pc/build-rust-sync-queue-20261226/release/` 生成独立程序。没有改线上端口、注册、配对、开机启动、真实队列、正在运行的 EXE 及第一阶段候选包。编译和测试进程均为低于正常优先级，Cargo 最多同时跑两个编译任务。

- 主程序 StarlyBridgeLab.exe：1,766,400 字节，SHA-256 `30359D350DBAE017222EB3F0F7B74F25EFBA41F1C89AB6325AC0E38EDFD0C8EB`。
- StarlyQuestion.exe 1,461,248 字节，StarlyPreview.exe 172,544 字节。三者合计 3,400,192 字节。这是现有实验模块的文件大小，不可与完整托盘程序等功能比较。
- 原有 `--serve` 仍是单连接只读模式，未开放写入。新 `--node` 必须由测试器传入临时目录和独立测试配置，没有真实端点、密钥或目录的默认值。双击只显示实验窗口。

## 本轮迁移及保护边界

1. [任务同步](src/tasks.rs) 与 [事件输入](src/feed.rs)。每个任务单独处理索引、分页和流式事件；默认最近 15 条，按文字翻页使用 `historyMode=text`。有客户端时每 750 毫秒检查测试文件元数据，文件有变化才排入刷新。任务按独立序列保存最近 64 批、最多 512 KiB 的增量；序列断档、来源重连、文件重建或会话失效时，重新取完整页面。文字增量最多等 80 毫秒或 128 条，最终正文等候相邻的轮次完成事件最多 12 毫秒；如果完成事件更晚，仍会发送同编号的状态更新，不能按新消息追加。
2. [本机通信](src/node.rs) 和 [中继](src/relay.rs)。最多 8 条已接入本机连接、16 个白名单任务；按设备区分订阅，未关注的任务只推摘要。中继按现有 v2 约定、固定测试设备公钥与 Python 双向互通。断线丢弃过时快照，未确认的指令响应保留原密文和编号。网关 ACK 不代表 Codex 接收。测试身份每次启动重建，跨重连沿用计数器；没有读取真实网关的凭据。
3. [原生队列](src/queue.rs)、[RPC](src/rpc.rs)、[回执](src/receipts.rs)、[日志](src/journal.rs)。串行处理文本、内联多图、原地改字、取消、继续、引导和明确放回；按原始内容校验重复的请求 ID，实际执行需对应任务的 UserMessage.client_id 和 turn_id。写前记录意图，未确认时只核对，不重发。独立加密追加日志保留初始图片，单写者锁、文件破损或密钥错误均阻止启用；上限 96 MiB、1024 条记录、64 个未结束项，未实现生产压缩清理。快速启动仅在测试配置 fastStart=true 时，对刚确认的原队首核对空闲状态、最近轮次、未完成目标和内容，尝试一次。不会自动调用 thread/resume，不会接管桌面。

## 实测

[集成测试](check_node.py) 最终版连续三轮通过以下七组场景。初测暴露过过期快照重播、最终回复紧邻结束事件时重复传正文、测试服务把重连的队列连接错认成监听连接；均已修正并复测。Windows 上独占写锁也会拒绝测试器读日志，因此检查明文残留安排在测试进程退出后。

- 身份检查、两端不同任务、最近 15 条正文、无重叠翻页、追加通知、断点补发和会话失效。
- 丢失新增、编辑响应；双端并发相同编号仅入队一次；同文不同编号不误删；过期、冲突、半行回执及其他轮次结束。
- 引导期间切换轮次、手动放回、多图顺序、编辑与取消。
- 连发 96 段中文及表情，本次本机突发流合为 1 次文字更新及 1 次最终回复；重连后最终正文只有一条。慢速流不保证相同的合批数量。
- 快速启动和丢回执、任务繁忙、未完成目标、旧队列恢复不自动再次启动。
- Python GatewayCrypto 与 Rust 加密互通，身份不符、版本降级、认证失败、重复投递和跨通道去重。
- 排他锁、重启、密钥不匹配、损坏日志拒载。

其他回归：Rust 单元 4 项、原有只读同步、提问助手 14 项、PNG/JPEG 和 H.264 MP4 封面及拼图对照通过。原离线内核回归通过：22 项时间线、95 次增量、137 次流式快照、500 组合并、6 项草稿、4 组附件变化。格式、release 全目标检查通过。

[本机往返测试](bench_node.py)：50,476,680 字节合成记录、5,500 轮，5 次独立进程，每轮首次读取最近 15 条正文、12 次热读、12 次历史分页。计时从测试客户端发起请求到收到并解析 JSON。没有清空 Windows 文件缓存。

| 指标 | 次数 | 中位数 | 最大值 |
|---|---:|---:|---:|
| 首次读取 | 5 | 43.35 ms | 47.18 ms |
| 再读最近页 | 60 | 2.01 ms | 5.04 ms |
| 历史翻页 | 60 | 3.18 ms | 6.52 ms |
| 发起首读 5 ms 后另一连接 ping | 5 | 0.58 ms | 0.63 ms |

不含手机、真实网络、获取手机授权、Codex 生成及正式富文本转换。与第一阶段内核计时口径不同，不能推算线上加速比例。

## 复跑及下一步

在本目录使用第一阶段相同的 Windows Rust 和 Python 环境，确保独立输出目录，保留断言。测试器只在系统临时目录中创建和清理自己生成的数据。不要将实际配置、凭据或历史文件传给测试程序。

```powershell
$env:CARGO_TARGET_DIR = [IO.Path]::GetFullPath("$PWD/../../build-rust-sync-queue-20261226")
$env:CARGO_BUILD_JOBS = "2"
$rel = "$env:CARGO_TARGET_DIR/release"
cargo fmt --check
cargo check --release --offline --locked --all-targets
cargo build --release --offline --locked
cargo test --release --offline --locked
python -X utf8 -B check_node.py "$rel/StarlyBridgeLab.exe"
python -X utf8 -B bench_node.py "$rel/StarlyBridgeLab.exe"
python -X utf8 -B check_sync.py "$rel/StarlyBridgeLab.exe"
python -X utf8 -B check_question.py "$rel/StarlyQuestion.exe"
python -X utf8 -B check_media.py "$rel/StarlyPreview.exe"
python -X utf8 -B ../offline_core/regression.py --dll "$rel/deps/starly_offline_core.dll"
```

尚未接入正式托盘、真实配置与队列迁移、已配对手机、WSS/TLS、真实 Codex 共享服务、预上传附件和设置修改。模拟的 RPC 及中继只有回环地址，写操作需提供测试会话编号，RPC 还有测试专用握手；不能直接让线上手机或 Codex 连入。建议先导入脱敏录制的协议样本做只读对照，再单独验证测试设备配对、共享服务以及队列切换；正式迁移时仅允许一个队列写入者。
