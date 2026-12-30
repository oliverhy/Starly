# Starly PC Bridge · Rust 第四阶段（2026-12-26）

**结果仅针对独立测试版。** 正式 Bridge 和手机 App 均未替换，未使用真实配对、网关、任务或队列。测试时正式 Bridge 的两个进程保持运行。程序位于 `pc/build-rust-history-20261226/release/`，双击主程序仍然是离线自检，不会接管任务。

## 改动

- [逆序读取](../offline_core/src/window.rs)：相邻行一次向前取最多 64 KiB，遇到稀疏偏移中断预读，超长行单独按原上限处理。用索引记住已经识别的轮次边界。找历史游标时只跳过已分类的区域，保留最新事件和离游标最近的轮次信息。文件重建清空窗口。
- [消息拼装](../offline_core/src/history.rs) 和 [任务读取](src/tasks.rs)：移动完整页面，避免反复复制。没有实时流和补发请求时，不再为同一页多开一次文件。保留文件标识、首尾变化、索引和最终内容校验。
- [中继](src/relay.rs)：仅对当前连接已经就绪的只读包合并配置落盘，最多 16 条，不增加定时等待。仍逐条认证、检查计数、应答，先落盘后确认。写请求和控制帧是分界线。上传、编辑、引导、取消等不采用这条批处理路径。
- [回归](check_desktop.py)：同一批中重复密文换转发序号不能再处理一次。先订阅再紧接着发指令，测试入队前中断和新增后失去回执，模拟服务实际新增次数分别为 0、1。

## 性能对照

对照为[上一阶段](STAGE3.md)的同名 EXE，SHA-256 以 `650CDE5D` 开头。Windows x64，低于正常优先级，两个文件均未接入真实 Codex。单位 ms。

### 双客户端 WS

[同一份测试历史](bench_node.py)含 5,500 轮，50,476,680 字节。新旧版每轮交替启动顺序。每次读取 15 条正文，命令另计。中位数如下：

| 项目 | 每版样本 | 第三阶段 | 第四阶段 |
|---|---:|---:|---:|
| 冷进程首读 | 10 | 46.23 | 45.87 |
| 重读最近页 | 120 | 1.81 | 1.40 |
| 普通历史翻页 | 120 | 2.76 | 1.94 |
| 首读时另一连接 ping | 10 | 0.58 | 0.59 |

首读和并发 ping 接近；普通历史翻页耗时下降约 30%。计时包括本机 WS，不含手机和公网，未清空操作系统文件缓存。

### 连续翻 120 页与读写

[逐页对照](check_history_io.py)使用另一份合成文件，每隔 159 轮插入 90 KB 命令输出，覆盖大行与跨块读取。两版都先读最新页，再对连续 120 页（1,800 条正文）的完整消息、详情、游标、轮次信息逐页比较，随后测试追加、半行、无效游标和原文件重写。均一致。

| 指标 | 第三阶段 | 第四阶段 |
|---|---:|---:|
| 120 页处理耗时中位数 | 3.85 ms | 1.29 ms |
| 最后 20 页处理耗时中位数 | 25.40 ms | 1.40 ms |
| 最慢一页 | 29.30 ms | 4.98 ms |
| 进程读取次数 | 39,709 | 375 |
| 进程读取字节数 | 324,158,888 | 12,164,574 |

这里是批处理内核计时，不含客户端。Windows GetProcessIoCounters 包含管道和文件系统缓存，不能解读为 SSD 的物理读取量。两版在窗口内各有 780 次进程写操作，含输出给测试器的管道。不能将读取量变化折算成硬盘寿命。

[配置写入测试](check_gateway_io.py)在独立 WSS 测试节点使用 Windows 目录变更通知统计实际原子替换，排除初始化及登录。每轮 4 批 × 12 条加密 ping，连续三轮都是 48 → 5 次。逐条检查回执、顺序和响应，退出再启动后确认恢复到序号 48。约减少 90% 的是本场景中的配置替换次数，不代表所有公网流量或整机写入。零散到达的请求不等待合批。

## USB 真机

设备 ALN-AL00。最初传入的独立 ARM64 程序通过文件校验，但系统拒绝执行，已删掉该测试文件，不更改设备安全设置。最终用[内置 OpenSSL 方案](check_usb_tls.py)执行，**未安装 App 或证书，未切换正式配对**。第一次本机转发把 HTTP 升级请求与第一个 WS 数据帧一起发出时连接被重置。已改为收到 101 和只读欢迎消息后再送数据帧；新旧版都实际通过。

- 手机从临时文件发出预先构造的 WebSocket 读请求，经 USB 反向端口进入 127.0.0.1 的临时 TLS 端点。端点只转发完全匹配的一次性测试报文，在电脑内存里附加测试凭据，连接实验程序 `--serve` 的只读入口。TLS 客户端对测试 CA 和 IP 进行校验。
- 各版本都收到 25 页、每页 15 条，共 375 条正文；另有执行记录。电脑解析帧并逐页核对正文编号和游标、32 段中文与表情增量、最终回复和空闲状态。重连后最终回复只有一条。
- 首次 138,681 字节、重连 5,294 字节，手机使用系统工具对实收的解密字节流计算 SHA-256，均与电脑端逐连接匹配。手机临时请求、临时 CA 和端口映射均已清理。
- **这是 USB 收发校验**，不等于正式手机 App 解析、界面动效、Wi-Fi 或运营商公网实测。没有使用真实手机资料或 Codex 会话。

## 程序与复跑

主程序 StarlyBridgeLab.exe 3,172,352 字节，SHA-256 为 `C375F44146FDF731CE98601D35D5177B2A2CCA18D987EE58273C9E0E69D81995`。加提问和媒体助手共 4,806,144 字节。Bridge 5 项及离线内核 8 项 Rust 单测通过；节点、桌面、同步、提问、媒体及消息内核回归通过，范围均限测试夹具。

在本目录使用已缓存的 Windows Rust 工具链和项目 Python 环境。第三阶段 EXE 保留用于对照，不覆盖。手机测试需要另行授权、HDC 和手机内置 OpenSSL，默认不运行。

~~~powershell
$env:CARGO_TARGET_DIR = [IO.Path]::GetFullPath("$PWD/../../build-rust-history-20261226")
$env:CARGO_BUILD_JOBS = "2"
$env:PYTHONPATH = [IO.Path]::GetFullPath("$PWD/../../..") + ";" + $env:PYTHONPATH
$rel = "$env:CARGO_TARGET_DIR/release"
$exe = "$rel/StarlyBridgeLab.exe"
$old = "../../build-rust-desktop-20261226/release/StarlyBridgeLab.exe"
cargo fmt --check
cargo check --release --offline --locked --all-targets
cargo build --release --offline --locked
cargo test --release --offline --locked
cargo test --manifest-path ../offline_core/Cargo.toml --release --offline --locked --lib
python -X utf8 -B check_node.py "$exe"
python -X utf8 -B check_desktop.py "$exe"
python -X utf8 -B check_sync.py "$exe"
python -X utf8 -B check_question.py "$rel/StarlyQuestion.exe"
python -X utf8 -B check_media.py "$rel/StarlyPreview.exe"
python -X utf8 -B ../offline_core/regression.py --dll "$rel/deps/starly_offline_core.dll"
python -X utf8 -B bench_node.py "$exe" "$old"
python -X utf8 -B check_history_io.py "$exe" "$old"
python -X utf8 -B check_gateway_io.py "$exe" "$old"
# 仅限已授权的 USB 设备，先用 hdc list targets -v 确认设备和连接方式
# python -X utf8 -B check_usb_tls.py "$exe" "<USB序列号>" "$old"
~~~

## 切换边界

这版还不能直接替换正式 Bridge。下一步可用不同包名、隔离配置和测试配对验证真实 App 从打开对话到首屏显示的耗时、流式渲染及重连恢复；不要让两个程序操作同一份正式队列。
