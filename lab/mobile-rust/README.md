# Starly 手机端｜Rust 离线实验

离线工具和 App 共用[历史合并、增量 Markdown、流式还原源码](../../entry/src/main/rust/README.md)，实验性消息解析仍仅在本目录；App 用 ArkTS 解析消息。无设备连接、账号、网络收发、队列发送或生产配置读写。输入全部由 `fixtures.cjs` 合成。[原对比报告](REPORT.md) 是接入前的纯计算数据，不含跨语言耗时。

## 复现

环境：Windows x64，Rust stable + MSVC，Node.js，DevEco Studio 自带 TypeScript（路径与 App 的 turn-view-regression.cjs 一致）。从此文件所在目录用 PowerShell 执行：

```powershell
$env:Path = "$HOME/.cargo/bin;$env:Path"
cargo test --release --locked --offline
cargo build --release --locked --offline
node bench.cjs
```

- Cargo 离线模式要求已有锁定版本的本地依赖缓存。自定义 DevEco 路径设置 `DEVECO_STUDIO_HOME`，也可指定 `STARLY_TYPESCRIPT` 为 TypeScript 的 JS 入口。
- 只验证输出：编译后执行 `node bench.cjs --verify`。完整运行会更新 results.json（本地生成），其中保留原始批次样本、源文件及输入的 SHA-256、工具版本。临时转译文件和合成输入写入本目录的 `target/`，不加入版本控制。
- 若改了 Rust 源码，先重新 build；若改了 ArkTS，每次运行均会重新转译。Windows 以外未验证，非 Windows 版本的 Rust CPU / RSS 计数返回 0，不应解释为真实读数。

## 对比边界

| 模块 | App 源码（由 baseline.cjs 提取） | Rust 核心函数 |
| --- | --- | --- |
| 消息解析 | CodexModels.parseCodexThread + JSON.parse | src/parse.rs · parse |
| 历史合并 | Index.deduplicateCodexMessages、消息身份解析、CodexTimeline.reconcileCodexSnapshotOrder | App merge.rs · merge |
| 增量 Markdown | CodexMarkdownStream.render（纯文本视图） | App markdown.rs · Renderer::render |
| 流式还原 | RemoteInputClient.acceptSyncStream + LiveTextReducer.apply | App stream.rs · Reducer::step |

这是纯计算实验。为避免影响真实连接，移除了界面装饰器副作用、定时器和网络；缺包恢复只记调用次数，无在途发送和独立队列状态。输入假设为正常 Bridge 类型的 JSON（例如数值字段不是字符串；行号、索引等使用整数）。Rust 的类型校验比 JS 更严格，不涵盖旧协议所有隐式转换。Markdown 范围是文本块、表格、常见标记和流中代码，不含附件布局、语法高亮、ArkUI 绘制；流式不含网络补拉、消息列表重建和实际落盘。

Rust 的文本与 Markdown 结果可借用到下一次更新前，基准按立即消费计时。若接入 App，跨语言复制可能抵消收益。不可在生产层长期保存这些借用；应传递增量或显式拥有的结果，并保留现有路径作对照。
