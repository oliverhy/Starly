# Starly 原生电脑端验收

这里是**测试工程**，不是安装目录。Windows 客户端只发放 host/build.ps1 产生的文件。Python 对照程序、Node 协议清单、Rust 探针都不进发布包。旧版源文件是本地参考实现，本流程不会卸载它或改变开机启动项。

## 安全边界

- 只允许新建的临时测试目录、合成的任务库和本机对端。探针要求工作目录为带 .qa-only 的 starly-qa-*，并核对 APPDATA。不要把正式配置、原 Codex 历史、真实配对或账号复制给测试。
- 单元测试调用临时 Windows DPAPI、离屏窗口与本机回环；不会用生产配置启动 Bridge 或 Codex。模拟后台进程为同一个测试二进制的固定子命令。为匹配主程序的名称约束，在独立临时目录以 codex.exe 文件名新建探针副本并核对摘要，结束后清理；不搜索 PATH 或调用现有服务。禁止将真实 codex.exe、StarlyBridge.exe 作为探针参数。
- 包测试仅对本次核对过的 Rust 版执行。主程序只调用明确的 --self-test / --check-migration 诊断模式，临时配置下仅检查已有实例、合成队列和目录，不进入服务启动路径；另启动 StarlyQuestion.exe 和 starly_channel.exe，交给它们合成问题和本机生成的 RTC offer。ICE 列表为空。不连接公网、设置/替换 Hook 或连接真实手机。
- 比较脚本依赖旧 pc/ 中的代码与 pc/native/offline_core/bench.py。保留同一工作树即可。不要在后台专用生产账号里运行任何构建脚本。

## 重跑方法

在 Starly 仓库根目录的独立 Windows PowerShell，使用已有的 Rust MSVC 工具链、Windows SDK、Node、Python 3.11+（推荐已经能跑旧电脑端测试的环境），以及本地 Cargo 缓存。Python 需能导入旧 Bridge 的依赖、websockets（支持 asyncio、proxy=None）、cryptography 和 aiortc；扫码对照另需有 cv2 与 numpy 的 Python，可用 STARLY_QA_SCANNER 指定其 python.exe。可选 ffmpeg 仅为测试生成纯色 MP4，不是客户端运行依赖。

    node pc/native/desktop/qa/inventory.cjs --release
    python pc/native/desktop/qa/verify.py --release --units --repeat 3 --folder "<已解压的原生版目录>" --archive "<同一次打包的ZIP>"

这里的 python 指相应的解释器；--target 可指定独立的临时 Cargo 输出目录。--units 检查八个模块，--release 使用优化版联合探针，--repeat 控制长历史和网络重放轮次。两种客户端报文至少各测一次。安装包尚未生成时可同时省略 --folder 和 --archive，此时不验二进制助手或 ZIP。--core-only 不是交付验收。所有 Rust 构建锁定依赖、禁止在线解析新依赖。旧版的开发和基准代码不需要打入新包。

若需额外测真实时钟等待（耗时两分钟以上）：

    python pc/native/desktop/qa/test_questions.py "<target>/release/starly-acceptance.exe" "<原生版目录>/StarlyQuestion.exe" --check-deadlines

## 证据范围

| 检查 | 能证明什么 |
| --- | --- |
| inventory.cjs | 旧电脑端请求名称在手机源码和 Rust 源码中存在；不是逐项行为证明 |
| test_legacy | 临时旧配置和加密队列双向兼容、损坏/重复字段拒绝、压缩防重记录保留 |
| test_compare / test_reader | 与原显示结果逐字段比较、分页游标、执行详情、长任务历史去重和读取量 |
| test_proxy | 合成子进程跨进程请求、丢回执、无盲目重试；不代表真实订阅可用性 |
| test_wire | 两个 WebSocket 模拟手机，按 ArkTS 字段初始化；鉴权、订阅、断线、取消、附件和多端并发；旧版写入前 384 KiB，Rust 续传，旧版回读核对 |
| test_harness | 本机 HTTP / WebSocket 模拟 DeepSeek，协议和重复请求对照；不调用模型 |
| test_questions / test_channel | 真实助手与本机合成对端，单次回答与超时、分片重组与只读拦截 |
| check_bundle | x64 PE、GUI 子系统、导入表、禁止的旧解释器标记、文件清单和包内外逐字节核对 |
| test_diagnostics | 交付 EXE 的只读入口、未结束队列拦截、缺包拒绝、报告拒绝覆盖、临时目录配置前后指纹一致 |

任务日志中的扫描量是解析器计数，不是整机物理磁盘流量。离线计时不含手机、远程模型和真实网络延迟。已运行的正式 Bridge、实际桌面窗口控件、网关和实机切换需要在用户明确选择切换后单独验收，按 host/README.md 操作。
