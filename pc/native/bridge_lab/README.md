# Starly · Windows Rust 迁移第一阶段（2026-12-26）

当前 PC 交付包、实测数据、切换和回退步骤见[第八阶段：Rust 核心迁移交付](STAGE8.md)。下列早期实验包仅用于对照，请勿用来接管正式服务。

后续进度：[第二阶段：任务同步、通信和原生队列隔离迁移](STAGE2.md) · [第三阶段：配对、WSS、配置和 Windows 托盘](STAGE3.md) · [第四阶段：历史读取、写盘优化及 USB 真机校验](STAGE4.md) · [第五阶段：独立 App 真机首屏、流式与深翻](STAGE5.md)。本页保留第一阶段原始数据。

本次没有热替换正在运行的 Bridge，也没有启动另一个正式 Bridge。未访问真实 Codex 队列、修改桌面提问注册、配对、开机启动或手机。新目录 pc/build-rust-lab-20261226 下有两套不同用途的产物：

- **candidate/**：原 2.1.45 queue-edit 版 StarlyBridge.exe 原样复制，仅将同目录的 StarlyQuestion.exe 改为 Rust。合计 63,857,879 字节，原版 72,325,247 字节，省 8,467,368 字节（11.71%）。仅是待验证候选包。当前运行的 desktop-20261223 不是这个对照包。
- **release/**：StarlyBridgeLab.exe（1,171,456 字节）、StarlyQuestion.exe（1,461,248）、StarlyPreview.exe（172,544）。三个独立实验程序共 2,805,248 字节，无需分发编译目录里的 rlib、测试 DLL 或其他构建中间文件。不是完整功能版，不能替代托盘程序。

## 五轮交替离线对照

Windows x64，同一台电脑，低优先级，五次独立进程交替顺序取中位数。新的读写逻辑只处理独立构造的数据。单位 MB 为十进制；峰值提交内存是 Windows Job 计数，包含子进程，并非常驻工作集。程序大小、内存、发起请求耗时不可混用。

| 指标 | 原有实现 | Rust |
| --- | ---: | ---: |
| 桌面提问助手体积 | 9.93 MB | 1.46 MB |
| 启动至收到有效的本机提问请求 | 859.50 ms | 115.07 ms |
| 启动至收到模拟回答结果 | 860.31 ms | 116.72 ms |
| 提问助手 CPU 时间 | 609.38 ms | 62.50 ms |
| 提问助手峰值提交内存 | 15.57 MB | 1.84 MB |
| 首次读取最近 15 条正文 | 224.52 ms | 52.70 ms |
| 同一页再次读取 | 2.43 ms | 0.83 ms |
| 历史翻页 | 7.58 ms | 1.89 ms |
| 103 批流式合并总耗时 | 21.45 ms | 3.35 ms |
| 读取和合并工作阶段 CPU 时间 | 359.38 ms | 93.75 ms |
| 两个离线读取进程峰值提交内存 | 43.61 MB | 4.09 MB |

提问助手对比运行两个独立 EXE，使用临时环境和本机测试端点，立即返回模拟回答。历史测试对比当前 Python 读取逻辑（含正式 Rust 索引 DLL）与独立 Rust 内核，不是两个托盘程序。50,476,680 字节、5500 轮的合成快照，每轮带一条命令及其 8 KiB 输出。每次对照 29 个页面（首读、16 次热读、12 次翻页）及 103 批流式事件，每轮 132 个比较点均一致。页面比对消息数组、游标、是否有更早记录和翻页模式；流式比对修订号、状态、消息 ID 和文本。计时不含网络、手机渲染、模型生成以及测试器的进程间传输；没有清空系统文件缓存。现有读取器保留自身元数据和索引持久化，Rust 读取器仅在内存工作，不包含富文本策略、资源授权、持久化等全部开销。所以这些速度收益只属于实验范围，并不表示候选包或手机已经提速。

## 功能与边界

- StarlyQuestion：沿用手机优先策略，普通题展示后由原 Bridge 等待 120 秒；握手、回执和桌面继续执行由原逻辑确认。助手只连接本机回环，使用原始题目摘要、一次性请求标识及现行回执校验。不能自动授权；敏感题、审批、错题、无效回执或断线返回桌面。14 项隔离测试通过，未让真实手机或 Codex 接收题目。
- StarlyBridgeLab：Win32 自检弹窗和命令行；在 --serve 下只接收本机随机端口的一条已鉴权测试连接，不广播或使用真实配置。只接受测试快照和父进程送入的干净事件，不允许 WS 传路径或执行命令。已验证握手拒绝、只读限制、文字分页、追加读取、增量合并、最终替换、迟到事件和断线重连。不能用作公网或局域网服务器。遇到需要 Python 内容策略的记录主动报错；原有离线适配器仍提供 Python 回调。另外通过原有 22 项时间线测试、95 次增量检查、137 次流式快照、500 组合并案例、6 个草稿检查和 4 组附件变化。
- StarlyPreview：WIC 处理 PNG/JPEG，Media Foundation 处理 H.264 MP4，标准输入只收字节，输出 JPEG。960×540 测试视频对照原 PyAV：已修正解码填充高度，封面 560×315、抽帧拼图 1280×720，逐通道平均绝对误差分别为 1.32 和 1.61（0–255）。不保证其他编码、带旋转信息的视频、超限文件或其他 Windows 设备。限制是整个输入样本 3 MiB 封面、48 MiB 抽帧、16 MiB 图片，和正式版随机访问大文件的读取预算不同。仅用于受控测试，未接入正式媒体通道。

## 如何复跑

在本目录使用已包含项目 Python 依赖（websockets、Pillow、PyAV 等）的环境、Windows MSVC Rust 工具链和可从 PATH 找到的 ffmpeg。ffmpeg 只用于生成测试视频，不随程序交付。下列路径相对本目录，输出目录须未被其他测试或部署使用。第一次缺少 Cargo 缓存时先按锁文件拉取依赖。

```powershell
$env:PATH = "$HOME/.cargo/bin;$env:PATH"
$env:CARGO_BUILD_JOBS = "2"
$env:CARGO_TARGET_DIR = [IO.Path]::GetFullPath("$PWD/../../build-rust-lab-20261226")
$rel = "$env:CARGO_TARGET_DIR/release"
$prev = "../../build-starly-2.1.45-queue-edit-20261226/dist"
cargo build --release --locked --offline
cargo test --release --locked --offline
cargo fmt --check
cargo check --release --locked --offline --all-targets
& "$rel/StarlyBridgeLab.exe" --self-test
python -X utf8 -B check_question.py "$rel/StarlyQuestion.exe"
python -X utf8 -B check_sync.py "$rel/StarlyBridgeLab.exe"
python -X utf8 -B check_media.py "$rel/StarlyPreview.exe"
python -X utf8 -B ../offline_core/regression.py --dll "$rel/deps/starly_offline_core.dll"
python -X utf8 -B compare.py --release "$rel" --previous "$prev" --trials 5
python -X utf8 -B stage.py --release "$rel" --previous "$prev" --output "$env:CARGO_TARGET_DIR/new-candidate"
```

不要使用 Python -O，测试依赖断言。stage.py 只接受新输出目录，校验两个文件的 SHA-256，不启动主程序。既有 Codex 提问注册按绝对路径指向原助手，仅在测试目录有新版 EXE 不会切换注册。后续如正式切换，须先核对空闲队列、保存原程序和注册，在 Bridge 设置中由用户重新选择手机优先，并按 Codex 界面审核注册。不要直接覆盖已信任的助手。暂不更改配对、登录或启动项。

下一阶段：先在正式 Python 主程序旁并行核对真实脱敏历史样本，补齐富文本、附件、检查点与失败回退后再启用 Rust 热路径。保留原媒体实现，直至完成大文件、格式兼容和失败降级测试。完整托盘、队列、PDF、配对、DeepSeek、WebRTC 和公网中继尚未在 Rust 测试桥中实现，15 MB 是目标，不是本次测试结论。
