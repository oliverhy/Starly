# Starly 对话内核

- `CodexModels.ets` 负责消息解析。此库仅接收已解析的投影、增量正文和游标，不含实验室里的消息解析器，不建立连接、不写存储、不发指令。
- `NativeHistory`：新旧页对齐、去重、回执和顺序。按位置传增量，按调用重建媒体与命令详情的编号表。切换会话清空版本；异常使用原有合并策略。
- `NativeMarkdownStream`：只更新未稳定的文本块；附件布局、静态富文本和绘制保留在 ArkUI。解析异常回退到原排版。
- `NativeLiveTextReducer`：按 UTF-16 长度验证增量基线、检查缺包/旧流、预检重放。失配走原有快照恢复，不重发消息。

## 构建及验证

DevEco Studio + Rust stable。先用 `rustup target add aarch64-unknown-linux-ohos x86_64-unknown-linux-ohos` 安装两种标准库，并在工程根目录执行 `ohpm install`。构建 entry HAP 时，CMake 自动调用 Cargo 并链接 `libstarly_core.so`。首次构建需要本地缓存或能下载 Cargo.lock 中的依赖。

Windows 宿主机检查需要 VS C++ x64、Node 和对应版本的 node-gyp headers。从工程根目录执行：

```powershell
pwsh -NoProfile -File entry/src/test/native-core-build.ps1
node entry/src/test/native-core-check.cjs
node entry/src/test/native-core-bench.cjs
$env:STARLY_TEST_NATIVE='1'
'chat','content-recovery','history-motion','task-isolation','turn-view','live-text','sync-gap' | ForEach-Object {
  node "entry/src/test/$_-regression.cjs"
  if ($LASTEXITCODE) { throw $_ }
}
```

宿主机走与 HAP 相同的 Rust 和 C++ 入口。基准用合成数据，2 轮预热后交替运行，取 9 轮中位数；包含投影、跨语言传输和结果转换，不是鸿蒙真机计时。纯算法对照见 [mobile-rust](../../../../lab/mobile-rust/README.md)。
