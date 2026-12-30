# Starly

Starly 是一套自建的 HarmonyOS → Windows 远程输入与 Codex Remote 方案。它由三个独立组件组成：

| 组件 | 目录 | 作用 |
| --- | --- | --- |
| HarmonyOS 客户端 | `entry/` | 语音输入、Codex 任务、审批、设备和连接管理 |
| Windows PC Bridge | `pc/` | 接收手机请求、控制桌面输入框、连接本机 Codex |
| Starly Gateway | `gateway/` | 提供公网 WSS、设备配对、在线状态和密文转发 |

手机和 PC 可以在局域网内直连，也可以同时连接自建 Gateway。双通道模式会优先使用局域网，局域网不可用时自动回退到公网中继；家庭网络不需要开放入站端口。

> 仓库只包含源码和无敏感信息的示例配置，不包含 HAP、EXE、证书、签名口令、设备密钥、配对凭证、服务器数据库或本机 SDK 路径。

当前 App 源码版本为 **v2.1.45**。原生队列从输入框打开模型、思考强度和速度面板，修改的是同一任务后续轮次的设置，已有排队消息须另行确认。引导插队沿用当前轮次，不切换模型。Starly 后台队列中尚未开始的消息可单独改模型；不修改原始请求编号、权限或其他消息。更新日志可在 App 的「关于 Starly」查看。

原生队列回执：手机发送前按电脑单独保存待核对编号和时间（不保存可重发的正文或图片）。没有回执时先按任务、消息编号查询；旧 Bridge 回退到队列快照。累计在线 20 秒后做最后一次核对，离线、进入后台暂停计时，重连后查原编号。Bridge 已接收不代表 Codex 已入队，已入队也不代表开始执行。Bridge 只按对应的原始执行回执确认，网络中断、查无记录或超时均不自动重发；只有明确未提交的原生指令可重试。

新版 Bridge 在复用共享连接提交指令前先做只读检查，写入后若回执丢失，只核对原编号，不自动重新提交。历史同步不补发完成通知；实时通知按电脑、任务和轮次去重，正在查看的任务只更新页面。

自动模式下检测到移动数据时直接连接公网；回到前台先探测旧连接，复用正在进行的连接和认证，恢复后按进度补读对话。连接日志可区分建连和认证超时。

配合新版 Bridge，当前对话、图片、任务列表和统计分开调度，加快长任务首屏和实时同步。桌面独占时可在手机保存此任务的下一轮预选，不抢占桌面。待生效时先刷新核对并确认应用，或者选择「跟随电脑」清除预选，再手动发送。原生队列权限跟随电脑。

配套 PC Bridge 修复密集命令错序、流式回复重复和旧历史覆盖新正文，限制长任务索引内存。关闭附件预览可停止尚未发送的分块，原文件变化后提示刷新。App 与旧版 Bridge 仍可连接，跨端取消和原图版本核对需两端更新；无需更改网关协议或重新配对。

从 v2.1.30 起，电脑离线时保留图片草稿并暂停预上传；旧回执不再抢占新指令的提示。PC Bridge 遇到局域网推送失败时只断开受影响的连接；公网认证完成后再投递。撤销设备和重命名以网关确认的设备列表为准，原电脑移除后由用户手动选择下一台。

从 v2.1.29 起，PC Bridge 分别给任务列表和模型、额度信息标注更新顺序，避免迟到的旧结果覆盖新数据。归档读取遇到旧回复时，App 自动补读一次，不重发指令。自建网关升级后分批补发积压消息，不改变原有配对和消息格式。App 可单独升级；旧版 Bridge 提供的列表缺少整体序号，不能完整识别同一次连接里的乱序回复。

从 v2.1.28 起，App 切回局域网时不再等旧公网请求超时。取消排队、重试的 10 秒有效期需要配套 PC Bridge 校验；旧客户端仍可连接。自建公网网关需同步更新服务端，才能修复连接交接时误报离线、实时消息抢在历史回放之前到达的问题。

[桌面提问监听](docs/codex-question-card.md)默认开启，可在 PC Bridge 主窗口顶部取消勾选，重启后保留设置。App 可区分电脑未开启监听、等待共享服务和监听就绪；新版 Bridge 分页检查已加载的任务。

Codex 任务和新建任务的项目分别暂存文字、图片草稿，仅保存在当前 App 会话的内存中，切换电脑时清空。创建任务回执超时会保留草稿并提示核对任务列表，不会自动重发。对话同步出现缺口时，手机会有限次重试补读。

Codex 项目列表可一键收起，保留最近任务、聊天入口和搜索；DeepSeek 会话可显示电脑记录的模型（需配套 PC Bridge，切换仍在电脑端），见 [DeepSeek Harness 接入说明](docs/deepseek-harness.md)。

PC Bridge 可在长任务首次建立历史索引时使用 Rust 加速，扫描失败自动回退到 Python，已有索引和手机通信协议不变，见 [Rust 索引说明](pc/native/rollout_index/README.md)。电脑资源与任务 Token 统计需要配套更新 App 与 PC Bridge，见[任务统计说明](docs/codex-task-metrics.md)。

已发布的测试 Release 为 [v2.1.1](https://github.com/oliverhy/Starly/releases/tag/v2.1.1)，可下载 [HarmonyOS HAP](https://github.com/oliverhy/Starly/releases/download/v2.1.1/Starly.hap)、[Windows Bridge](https://github.com/oliverhy/Starly/releases/download/v2.1.1/StarlyBridge.exe) 和 [使用说明](https://github.com/oliverhy/Starly/releases/download/v2.1.1/Starly-README.md)。该版本用于真机调试，不代表 AppGallery 正式发布版本。

## 主要功能

### HarmonyOS 客户端

- ArkTS / ArkUI 原生应用，支持手机、平板和 2in1 设备。
- Core Speech Kit 中文语音识别，支持按住说话、松手保留、滑动发送和滑动编辑。
- Codex 输入框的「＋」可从相册混选图片和视频，或从文件选择器追加 PDF、Word、Excel、ZIP 和代码等。每条共 9 项。相册图片压缩后单张 ≤ 6 MB、合计 ≤ 12 MB；视频及普通文件单项局域网 ≤ 1 GB、公网 ≤ 200 MB。视频在发送前点封面播放，预览取决于本机解码支持。
- 选择后即向已配对电脑预上传。手机草稿仅在当前 App 进程保留；同一台电脑断线重连可续传，进度异常可点单项重试。全部校验成功后手动发送，电脑确认后才清草稿。旧版 Bridge 不开放视频和文件入口。
- Bridge 把文件按设备隔离在配置目录的 phone_attachments 下，将本机路径附在指令中，不自动打开文档或解压。带 PyAV 和 Pillow 的版本会给可解码视频附一张最多四帧的预览图路径，失败时保留原件；实际读取受 Codex 权限限制。暂存不是长期存储：后续上传时清理超期分块（1 天）和成品（7 天），保留有未结队列引用的文件。
  - 支持发图的模式下，选图压缩完成即预上传至当前配对电脑，最多两张并行。每张图单独显示电脑确认的进度，失败或过期可点「重新上传」。全部就绪后，点发送才按选图顺序提交一次。没有预上传能力的旧 Bridge 仍在发送时传图。
  - 系统相册 → 分享 → Starly → 选择 Codex 任务 →「添加到此任务」。确认前只在本机显示分享提示，可忽略；添加不等于发送。分享地址不写入草稿存储。
  - 预上传暂存在 Bridge 内存中，按连接隔离，主动移除会请求释放，完成后最长有效期 10 分钟，客户端在第 9 分钟提前提示重传。连接切换后旧引用不可复用。已提交的指令仍走原有持久队列。
- Remote 首页显示电脑在线状态、项目、最近任务、执行状态和相对更新时间。
- 项目按最近活动时间排序，可一键收起并记住展开状态，连接状态明确区分局域网直连和公网中继。
- 查看 Codex 对话、任务活动、模型、推理强度、速度、权限和账户额度。
- 任务发送队列：同一任务按顺序执行，不同任务可并行；显示排队位置、运行状态、失败原因并支持取消排队。
- 在 Codex 和 DeepSeek 聊天中长按文字，点「复制」可复制整条消息；点「选择性复制」后，长按选词并拖动两端跨段选择，再点「复制所选」。流式输出按长按时的内容选取，文本仅写入本机剪贴板。
- 显示 Codex 目标条：同步目标正文、目标状态和累计耗时，点击可展开完整目标内容。
- 查看 Codex 工具读取的图片和生成图片；PC 会先生成适合公网传输的缩略图。
- 在聊天正文、执行记录或附件栏点文件，会在当前任务中预览；只有点「另存」才写入你选择的位置。
  支持图片放大、Markdown、静态 HTML 报告、CSV/TSV、日志和代码、PDF 翻页、DOCX 图文、
  PPTX 逐页、XLSX 按工作表、ZIP/7z 目录，以及按需播放音视频。网页可在任务内打开，也可转到系统浏览器。
  [附件预览：格式、限制与验证办法](docs/attachment-reader.md)
- 新建任务、继续任务、停止任务、搜索、置顶、未读、重命名、归档和恢复。
- 将 Codex 命令、文件修改和权限审批转发到手机，高风险操作要求二次确认。
- 任务完成、失败和等待审批通知。
- 任务列表和最近对话按电脑缓存，冷启动先展示缓存，再在后台校准。
- HarmonyOS HUKS 保护公网设备身份和长期凭证。

### Windows PC Bridge

- 托盘运行、开机启动、局域网自动发现、二维码和配对码。
- 公网安全配对：一次性短码、双方核对码和 PC 明确允许。
- 公网配对后可在同一网络精确识别对应电脑，引导补充局域网配对；双通道完成后自动局域网优先、公网兜底。
- 可自定义 Gateway 地址、Pairing ID 和首次接入 Token。
- 普通输入模式通过 Windows `SendInput` 向当前焦点输入框发送文字。
- Codex 支持四种发送方式：
  - 后台任务模式：通过 Bridge 管理的单一本机 Codex App Server
    发送任务；原生 Turn/Item 事件实时推送，任务记录仅用于断线补偿。
  - Codex 原生队列：通过本机 Codex CLI 管理的后台服务向已有任务提交文字、纯图片或图文，
    不使用桌面输入框。默认跟随电脑，可单独确认修改此任务后续轮次的模型、思考等级和速度，权限始终跟随电脑。
  - 桌面输入框模式：定位 Codex 桌面端的输入框，按选图顺序通过 Windows 剪贴板逐张粘贴，再输入文字并只按一次 Enter 或 Ctrl+Enter。请保持目标任务在前台，发送期间不要操作剪贴板。已有文字草稿、焦点切换或无法核实整组送达时会暂停，请核对电脑后再决定是否重试。后台模式（含新建任务）和 CDP 模式也支持多图。
  - CDP 桌面模式（实验）：只操作电脑当前已打开的任务；不自动切换任务，遇到草稿、
    附件或设置不一致时暂停，避免覆盖和误发。
- 监听 Codex 本地任务事件，主动推送开始、回复、审批和完成状态；完整快照仅用于校准。
- Windows DPAPI 保护局域网密钥、公网凭证、会话令牌和设备私钥。
- 持久化 Codex 发送队列，Bridge 重启后恢复排队状态，避免同一请求重复执行。
- PC 运行日志可在界面中直接打开所在目录。
- 新版 Starly 连接新版 Windows Bridge 后，「已配对手机」会自动显示手机名称；系统不开放自定义名称时使用设备型号。手动备注优先，清空即可恢复自动名称。名称按设备编号保存在电脑本机，同一设备在局域网和公网共用，不需要重新配对。

### Starly Gateway

- 独立于 RustDesk `hbbs` / `hbbr`，可以部署在同一台 VPS，但应使用独立进程、端口和域名。
- 手机和 PC 均只建立出站 WSS 连接。
- 设备注册、一次性公网配对、在线状态、消息序号、确认、去重和断线补发。
- 短期离线密文缓存和多电脑路由。
- Gateway 只转发端到端密文，不能读取任务、图片、审批正文或 Codex 回复。
- 提供 Ubuntu、Debian、CentOS/RHEL 系的一键安装脚本。
- 支持域名证书和公网 IPv4 证书，并安装自动续期任务。

## 架构

```text
局域网优先：

HarmonyOS ── WebSocket + 局域网配对密钥 ──▶ PC Bridge

公网兜底：

HarmonyOS ── WSS + 端到端密文 ──▶ Starly Gateway ──▶ PC Bridge
                                                │
                                                └─ 只保存路由元数据和短期密文

PC 本地：

PC Bridge ── stdio JSONL ──▶ Codex App Server
         ├─ 本机控制通道 ─▶ Codex 原生队列
         └─ UI Automation ─▶ Codex 桌面输入框
         └─ 本机 CDP ──────▶ 当前 Codex 桌面输入框（实验）
```

公网模式使用 X25519 设备密钥协商和 AES-256-GCM 消息加密。Gateway 无法解密业务正文。局域网兼容模式仍使用普通 WebSocket，因此只应在可信家庭或办公网络中使用。

## 当前开发版的同步优化

- 首页先读取任务列表，模型和订阅额度独立更新；模型缓存 5 分钟，额度缓存 1 分钟。
- 任务列表按更新时间分页读取；支持时使用 `useStateDbOnly`，旧版本自动回退。
- Bridge 自己运行的任务直接合并文本和可读思考摘要事件，每 80 ms 合并推送；桌面任务通过文件监听同步，每 220 ms 合并变化。
- 历史读取使用最多 3 个并发读取和 32 条等待队列，发送、停止和审批不等待这条读取队列。同类操作仍保持发送间隔，避免连续指令被限速拒绝。公网只读请求在入队后确认接收；任务指令仍在持久化入队后确认，保留原有幂等执行机制。
- `syncProtocol: 2` 客户端通过 `codex_watch` 选择正文订阅；其余任务只推送标题、状态和更新时间。旧客户端仍接收兼容的完整增量。
- Bridge 会话标识和任务版本号用于过滤过期响应；完成通知按任务轮次去重。
- 手机在应用私有文件中原子保存最近 6 个任务的消息缓存，兼容迁移旧 Preferences 数据并避开其 8192 字符限制，缓存有容量和过期限制；PC 缓存图片缩略图，历史偏移索引按任务存入 SQLite。旧 JSON 索引保留并在首次读取时兼容导入。
- 新版 Codex 支持时使用 `thread/turns/list` 读取最近轮次，旧版回退到原有读取路径；向上翻历史优先使用本地增量索引。
- 网络变化会立即安排连接恢复或局域网探测；应用回到前台时复用健康连接。
- PC 日志中的“同步耗时”和手机调试日志中的 `[StarlySync]` 记录排队、读取、发送及响应耗时，不包含聊天正文或凭证。
- 手机在「连接电脑 → 连接通道 → 连接日志」可开启详细连接日志（默认关闭），查看、复制或导出 TXT。记录包含网络类型、切换原因、认证阶段、错误码、重试耗时和列表响应来源，只保存在手机上，可查看最近 7 天内的最多 400 条，不记录服务器地址、设备标识、凭证或聊天内容。关闭记录不会清除已有日志。
- 开启日志并重现问题后，已授权有线/无线调试的设备也可通过 HDC 读取 JSON，无需导出或开网络日志接口。下面是用户 ID 为 100 的 Debug 版示例；替换 `<调试目标>` 为 `hdc list targets` 列出的目标。

  ```text
  hdc -t <调试目标> shell -b com.yinhe.starly "cat /data/app/el2/100/base/com.yinhe.starly/haps/entry/files/starly-connection-diagnostics.json"
  ```

这些开发改动尚未进行真机速度验收，与已发布的 v2.1.1 Release 分开验证。

## 项目结构

```text
Starly/
├─ AppScope/                       # HarmonyOS 应用级配置和图标
├─ entry/                          # HarmonyOS 主 HAP 模块
│  └─ src/main/ets/
│     ├─ entryability/             # Stage 模型入口
│     ├─ model/                    # Codex 与配对数据模型
│     ├─ pages/                    # ArkUI 页面
│     └─ service/                  # 通信、加密、缓存、语音和通知
├─ pc/
│  ├─ starly_bridge.py             # Windows Bridge 主程序
│  ├─ codex_client.py              # Codex App Server 与任务记录适配
│  ├─ gateway_client.py            # Gateway 长连接
│  ├─ gateway_crypto.py            # PC 端端到端加密
│  ├─ secret_store.py              # Windows DPAPI 存储
│  ├─ build.ps1                    # Windows EXE 构建脚本
│  └─ test_*.py                    # PC、协议和安全测试
├─ gateway/
│  ├─ starly_gateway.py            # WSS 中继服务
│  ├─ install.sh                   # 通用一键安装器
│  ├─ install-domain.sh            # 域名证书入口
│  ├─ install-ip.sh                # 公网 IP 证书入口
│  ├─ Dockerfile                   # 容器镜像
│  └─ test_gateway.py              # Gateway 测试
├─ build-profile.example.json5     # 无签名信息的 HarmonyOS 配置示例
├─ build_all.ps1                   # 手机端与 PC 端本地构建
└─ PLAN.md                         # 功能交付状态
```

## 环境要求

### 手机端

- HarmonyOS 6.1（API 23）或兼容版本。
- DevEco Studio 和对应 HarmonyOS SDK。
- 真机需要启用开发者模式和 USB 调试。

### PC Bridge

- Windows 10 或 Windows 11。
- Python 3.11 或更高版本（推荐使用项目当前开发版本）。
- 使用 Codex Remote 功能时，需要安装并登录 Codex 桌面端。

### Gateway

- Ubuntu 22.04+、Debian 12+、CentOS Stream 9 或兼容 RHEL/Rocky/AlmaLinux。
- 公网 IPv4，TCP 80 和 443 可访问。
- 域名模式需要提前把 A 记录指向服务器。

## 构建 HarmonyOS 客户端

真实的 `build-profile.json5` 可能包含本机证书路径和签名口令，因此不会提交。首次克隆后先复制示例：

```powershell
Copy-Item .\build-profile.example.json5 .\build-profile.json5
```

随后使用 DevEco Studio 配置自动签名。先按[对话内核构建说明](entry/src/main/rust/README.md)安装 Rust 和 HarmonyOS 目标，执行 `ohpm install`，再选择 `entry` 模块构建 HAP。

Windows 端另有 [Rust Bridge 构建与回退说明](pc/native/desktop/README.md)。下文保留 Python Bridge 的构建方式。离线测试代码、合成样本生成器及测试摘要随源码提供，原始测量记录和本机构建产物不入库。

也可以使用项目脚本同时构建 HAP 和 Windows Bridge：

```powershell
.\build_all.ps1 -DevEcoRoot "你的 DevEco Studio 安装目录"
```

构建产物只保存在本地 `release/`，不会进入 Git。

## 运行和构建 PC Bridge

源码运行：

```powershell
python -m pip install -r .\pc\requirements.txt
python -m pc.starly_bridge
```

构建单文件 EXE：

```powershell
powershell -ExecutionPolicy Bypass -File .\pc\build.ps1
```

生成文件位于 `pc/dist/StarlyBridge.exe`。Windows 防火墙首次询问时，只建议允许专用网络。

## 配对与连接

### 局域网配对

1. 启动 PC Bridge。
2. 手机打开 Starly 的配对页。
3. 使用自动发现选择电脑，或扫描 PC 二维码。
4. 手机和 PC 确认配对码。

局域网模式不经过 Gateway，适合可信网络内的低延迟使用。新版 Starly（包括鸿蒙 PC）、
PC Bridge 和 Gateway 均升级后，用六位码完成局域网配对时会自动打开同一台电脑的公网配对邀请，
不必另扫公网二维码或输入公网短码。首次仍需两端核对指纹并确认；完成后默认局域网优先、公网兜底。
如果 Gateway 未配置、离线或公网验证未完成，局域网配对仍然有效。

### 公网安全配对

1. 在 PC Bridge 中配置 Gateway URL、Pairing ID 和服务器首次接入 Token。
2. PC 成功登记后生成一次性公网二维码或 8 位短码。
3. 手机扫码或输入短码。
4. 手机和 PC 核对相同的 6 位验证码。
5. 仅在 PC 点击“允许”后，Gateway 才签发该手机的设备凭证。

短码只能使用一次并会过期，二维码不包含长期服务器 Token。

## 一键部署 Gateway

完整说明见 [gateway/INSTALL.md](gateway/INSTALL.md)。

域名证书版：

```bash
cd gateway
sudo bash install-domain.sh starly.example.com admin@example.com
```

公网 IPv4 证书版：

```bash
cd gateway
sudo bash install-ip.sh 203.0.113.10 admin@example.com
```

安装器会配置：

- `starly-gateway.service`
- Nginx WSS 反向代理
- TLS 证书及自动续期定时器
- `/var/lib/starly-gateway` 持久化数据库
- root 专用的首次 Pairing ID 和 Token 文件

公网只应开放 80/443；Gateway 应只在 `127.0.0.1:8780` 监听，不要把明文 WebSocket 端口直接暴露到互联网。

## Codex Remote 使用说明

- Remote 首页任务按最近更新时间排序，置顶任务除外。
- “正在执行”与完成状态优先来自 PC App Server 原生任务事件；手机断线后使用
  完整快照和增量任务记录修正漏失状态。同一轮已经收到完成事件后，不会被稍晚
  写入的旧 `task_started` 记录改回“正在执行”。
- 新连接会先收到完整任务和队列快照，再加入实时广播，避免冷启动被旧任务增量
  插队；冷启动只主动核对最近任务，较早历史在打开时按需恢复。
- 手机显示的模型、推理强度、速度和额度来自当前 PC 的 Codex 接口，不是手机内置固定列表。
- 桌面输入框模式依赖可见的 Codex 窗口和 Windows UI Automation。
- CDP 桌面模式只连接 `127.0.0.1`，要求手机和电脑已选择同一任务，且桌面输入框
  没有草稿或附件；模型、推理强度、权限等需要与桌面当前设置一致。锁屏时暂停，
  发送结果不明确时需要先核对桌面，再手动确认重试。该模式不支持新建任务。
- 在用户自行保存草稿、完成任务并退出 Codex 后，可运行
  `powershell -ExecutionPolicy Bypass -File .\pc\start_codex_cdp.ps1` 启用本机调试通道。
  脚本不会关闭已有的 Codex；它使用独立的桌面配置目录，首次可能需要重新登录或配置。
  非默认端口需在启动 Bridge 前设置 `STARLY_CODEX_CDP_PORT`。绝不能开放或转发 CDP 端口。
- CDP 模式借鉴 [mCodex](https://github.com/svipm/mCodex) 的当前桌面实时输出展示；
  它只是临时预览，不写入历史记录，桌面页面不可识别时自动回退到原有同步。
  第三方许可证见 `docs/THIRD_PARTY_MCODEX_LICENSE.txt`。
- 后台任务模式不要求 Codex 输入框获得焦点。
- Codex 原生队列需要已安装支持队列协议的 Codex CLI 共享后台服务。Bridge 通过本机
  `app-server proxy` 连接；只有新指令或明确的手动重试在提交前连接失败，才会执行
  `codex app-server daemon version` 检查。确认控制套接字不存在或拒绝连接时才执行一次
  `codex app-server daemon start`，各任务共享 60 秒启动冷却。复查可用后只重连一次，
  失败则暂停，可在手机上重试或取消。读取历史、状态轮询和重复请求不触发自动启动。
  不重启、不更新服务，不开放控制端口，也不把指令写进进程命令行。
  原生队列发图需同时更新 App 和 Bridge。每条最多 9 张，按选图顺序合并为一条 `thread/queue/add`，不操作桌面、剪贴板或切换会话。新建任务仍使用默认模式。
  重试沿用同一消息编号；核对排队项时同时匹配文字、图片内容和顺序。回执丢失只查询，不自动重发或降级。带图消息等待当前轮结束，可取消；「引导插队」仍仅用于纯文字。
  发送消息不会附带手机偏好。点「原生队列」旁的设置行可单独修改电脑任务后续轮次的模型、思考等级和速度。
  共享服务未加载时，只对确认空闲、无人占用、队列为空且没有未完成目标的任务提供手动「临时连接并修改」。
  桌面独占时只读，需在电脑修改。详见[任务设置和用量](docs/codex-task-metrics.md)。
- 可选：手机「连接电脑 → Codex 发送方式 → 原生队列 → 智能预测下一条消息」，每台设备默认关闭。
  需同时更新 App 和 Bridge。任务完成且输入框为空、没有待处理指令或问题时，在当前任务尝试预测。
  打开任务（含从完成通知进入）、开启预测、重连或回到前台时，核对电脑同步的最后一轮回复。
  仅对最近 30 分钟内的最终回复补查；同一轮已有结果时，反复打开不会重复请求。
  仅恢复本地缓存、翻阅历史或处理待回答问题时不触发预测。
  Bridge 通过已运行的共享服务核对轮次、队列和目标。优先用原生临时预测分支；任务已卸载时，
  仅取最后一轮用户文字和最终回复，在独立临时会话生成建议，不恢复原任务。临时失败最多补试一次。
  这会使用会话上下文，可能额外消耗模型额度，并非读取桌面的输入框或草稿，措辞可能不同。
  服务不支持、结果过期或没有合适建议时保持普通输入框。灰字点「采用」后可以编辑，
  仍须手动发送。点「×」或直接输入即可忽略；未采用的建议不写入聊天记录和发送队列。
- 原生队列采用持久请求编号、原生队列及本地历史核对，支持排队位置、取消和断线恢复。
  对刚入队且仍在队首的 Starly 指令，只有共享后台已加载任务、任务空闲且没有未结束的目标时，
  Bridge 才会按原生编号请求启动同一项一次。未加载时不会主动加载，也不会改用其他发送模式。
  如果上一轮已完成但后台未加载，可在任务输入框上方展开「待发送队列」，点「继续执行」。
  Bridge 仅在能核对这一条原指令、没有其他原生排队项且桌面未占用会话时，才恢复同一会话；
  如果原指令已被 Codex 取走，则只同步执行记录。不会重新入队、切换桌面或重发。
  手机与 PC Bridge 都需更新；断线后过期的继续请求不会执行。
  只能取消可确认属于本次请求且仍在原生队列的条目；如果结果不确定或历史版本缺少
  可核对的编号，界面会提示到电脑检查，不会自动重复发送。请求去重记录有保留期限，
  不承诺所有故障下永久恰好执行一次。原生协议随 Codex 版本变化，需同时更新 Bridge 和 App。
- 后台模式遇到桌面正在持有的写入锁时会暂停并提示，不再自动切换桌面任务；
  可取消该条排队指令，再由用户选择合适的桌面发送模式。
- 新建任务页面不会被后台快照或其它任务详情自动选中覆盖；创建回执按请求编号关联，
  不额外插入一份本地预览消息。
- Codex 的 `thread/unsubscribe` 有延迟卸载期，不等于立即释放会话写入锁。Bridge
  在自己持有的任务全部空闲、没有活动目标和待审批请求时，关闭空闲 App Server
  子进程以释放写入锁；下次接口请求按需启动。Bridge 和手机长连接保持，桌面 Codex
  不重启。不删除锁文件，也不打断正在运行的后台任务；忙时桌面发送会提示等待后重试。
- 桌面发送操作全局串行；模型、推理强度和权限与任务当前值一致时不重复打开菜单，
  显式修改仍需设置成功才发送，失败不自动改走另一种发送方式。
- Starly 不提供任意远程 Shell。Codex 发起的命令或高权限操作仍需经过 Codex 权限体系和手机审批。
- 手机与 Codex 桌面端同时操作同一任务时，以 PC 的最新任务事件和持久化记录为准。

## 测试

PC 与 Gateway 完整回归测试：

```powershell
python -m unittest discover -s pc -p "test_*.py"
python -m unittest discover -s gateway -p "test_*.py"
```

语法检查：

```powershell
python -m py_compile .\pc\starly_bridge.py .\pc\codex_client.py .\gateway\starly_gateway.py
```

HarmonyOS 客户端可以在 DevEco Studio 中构建，并使用 `hdc install -r` 安装签名后的 Debug HAP 到真机。

## 手机目标控制（开发版）

任务输入框上方的目标卡片展开后，可暂停、继续，或编辑目标文字和 Token 预算（留空不限）。
操作通过 Codex 官方 `thread/goal/get` / `thread/goal/set` 接口提交，并等待电脑确认；不直接修改 Codex 数据库，也不通过桌面输入框模拟发送目标命令。
暂停目标仅停止后续自动推进，当前执行轮次需要用停止按钮中断。修改目标文字会重置用量统计；修改已完成的目标会保存为暂停的新目标，由用户再次点击继续。
手机与 PC Bridge 均需更新至包含此功能的开发版本。已完成隔离 App Server 接口验证和自动化回归；不代表已在真实桌面运行任务上验证暂停/继续行为。

## 安全边界

- PC Bridge 将 AES-GCM 校验失败的公网密文隔离至本机
  `%APPDATA%/StarlyBridge/gateway_quarantine.sqlite3`，不执行、不返回业务成功。
  密文证据持久化后才确认该条中继投递，使后续正常消息不被重放循环阻塞；
  不推进该发送设备的加密防重放计数器。隔离库限 128 条、32 MiB 密文有效载荷，
  普通日志只记录序号和错误类型，不记录正文、令牌或密钥。此文件同样不可上传仓库。
- 公网只允许 `wss://`；只有回环地址可以在本地测试时使用 `ws://`。
- 公网任务、回复、图片和审批正文进入 Gateway 前已经端到端加密。
- Gateway 日志不应记录 Token、任务正文或 Codex 回复。
- PC 使用 DPAPI，HarmonyOS 使用 HUKS 保护长期秘密。
- 设备凭证绑定设备 ID、角色和公钥；被撤销设备不能重新使用旧凭证。
- 每个方向都使用持久化计数器和认证元数据防止重复、篡改和重放。
- 连接、配对和消息发送均有限速。
- Codex App Server 只在 PC 本机通过标准输入输出通信，不直接开放到局域网或公网。
- 普通权限 Bridge 无法向以管理员身份运行的窗口模拟输入，两者需要处于相同权限级别。

## 禁止提交的内容

- 真实 `build-profile.json5`、HarmonyOS 证书和签名口令。
- `%APPDATA%/StarlyBridge/config.json`。
- Gateway 的 `data/`、SQLite 数据库、Pairing ID、Token 和设备凭证。
- `.cer`、`.p7b`、`.p12`、`.pem`、`.key` 等证书或私钥。
- HAP、APP、EXE、构建缓存、运行日志、调试截图和本机生成文件。

如果任何真实密钥曾进入 Git 历史，应立即撤销并轮换；仅删除当前文件不足以消除泄露风险。

## 当前状态

手机端、PC Bridge 和 Gateway 源码均位于本仓库。项目已完成局域网和公网真机联调，并发布了用于测试的 v2.1.1 Release；当前仍处于开发测试阶段，尚未发布 AppGallery 正式版本。
