# Starly PC：离线 Rust 对照工程

此目录不是正式 Bridge 的依赖，产物名为 `starly_offline_core.dll`，与首次建索引的正式 DLL 不同。不要把它改名替换正式 DLL。运行测试不需要打开手机、桌面 Codex 或 Bridge。

## 模块边界

| 组件 | 负责内容 |
| --- | --- |
| `src/incremental.rs` | 三类字节偏移、分块扫描、完整末行、文件身份与重写检查、追加读取 |
| `src/row.rs`、`window.rs`、`history.rs`、`budget.rs` | 历史解析、倒序游标、按正文计数、UTF-16 附件范围、工具调用与回执配对、页内缺口、设置、有限缓存 |
| `src/merge.rs` | 以落盘顺序为基准合并原生会话，按 ID / 别名 / 同轮次唯一旧版候选判断。保留正式状态、插入锚点、失败状态 |
| `src/stream.rs` | 每个会话独立状态，按消息追加文本，最终内容覆盖临时文本，按变化行输出，限制 100 行 |
| `src/lib.rs`、`adapter.py` | 私有进程内测试接口、同版本 SQLite 检查点、富文本和敏感信息过滤回调。组合模式在 Rust 内合并历史页和实时视图后才返回 |
| `verify.py`、`regression.py`、`replay.py`、`bench.py` | 正式代码对照、回归、事件重放和各进程独立计时 |

这不是整套 Bridge 移植。富文本、路径与附件策略、结构化活动标题和脱敏、图片渲染、活动详情缓存、任务在线判定、SQLite 持久化仍由 Python 负责。离线实验只向临时 SQLite 写检查点，尚未接入正式数据库的跨进程恢复。调度器、队列、网络、重连、配对和手机端没有改动。

## 在 Windows 复跑

在本目录用 PowerShell 运行。依赖项目已有 Python 环境和本机已缓存的 Rust 依赖；使用新的低优先级 PowerShell 窗口，不在正在运行的 Bridge 进程内加载代码。

```powershell
$env:PATH = "$HOME/.cargo/bin;$env:PATH"
$env:CARGO_NET_OFFLINE = "true"
$env:CARGO_BUILD_JOBS = "1"
$env:CARGO_TARGET_DIR = "$env:TEMP/starly-core-offline-20261221"
[System.Diagnostics.Process]::GetCurrentProcess().PriorityClass = 'BelowNormal'
cargo build --release --offline --locked
cargo test --release --offline --locked
$dll = "$env:CARGO_TARGET_DIR/release/starly_offline_core.dll"
python -B regression.py --dll $dll
python -B fixtures.py
```

当前版基线还要求 `../rollout_index/target/release/starly_rollout_index.dll` 已存在。测试器找不到时会报错，不会默默改用纯 Python。只给脚本指定自己构建的可信 DLL。最后一个命令枚举两小时以上未变、最近一轮为完成、12–800 MiB 的本地会话，只打印字节数和 SHA-256 前缀。选取摘要与字节数，例如：

```powershell
$sample = "142ad4fa9455:660761954"
python -B verify.py --fixture $sample --pages 25 --dll $dll
python -B bench.py --fixture $sample --dll $dll --trials 8 --warm 5 --python-trials 2 --cache-trials 4 --report rerun
```

- 快照只放临时目录。命令结束时清理；若强制终止，临时目录可能残留，切勿分享。报告不包含原始会话、附件、密钥或本地路径。
- 每个计时子进程在导入 PC 逻辑前隔离配置、索引和临时目录，禁止 Python 连接套接字、启动程序、向目录外写入。该保护不是通用的本机安全沙箱。Rust 只读指定的 `snapshot.jsonl`，不包含客户端、服务器或控制 Codex 的逻辑。
- 同一快照仅在电脑本地读取。两组都不跟随正文中出现的本地文件路径、不下载链接。可验证图片偏移、摘要、引用和内嵌数据，但不等同于真机点击预览。
- 真实样本比较页面和侧栏数据；合并输入、流式批次、尾部写入为可重复的离线构造。分组使用相同逻辑时间，不包含 80 ms 调度等待、模型生成、加密、网络或 UI 绘制。
- `profile_pages.py` 是可选诊断器，用法为 `python -B profile_pages.py $sample $dll`。仅输出有限类别、计数、耗时和字节数。运行该诊断器时不要同时计时。
