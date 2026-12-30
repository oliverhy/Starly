# DeepSeek Harness 接入

Starly 的「电脑任务」可以在 Codex 和 DeepSeek Harness 间切换。两边的会话、历史和发送状态独立，DeepSeek 不使用 Codex 的 App Server 或原生队列。

1. 在 Windows 上保留已运行的 `dsh web`。本版按官方 `dsh 0.2.2-rc.5` 的 Web 会话接口适配。
2. 在支持本功能的 PC Bridge 点「DeepSeek 接入…」，粘贴当前 `dsh web` 启动终端打印的本机完整链接。链接只在本机用来建立独立 API 会话，不保存、不发给手机。重启 Harness 或 Bridge 后需重新授权；输入「断开」即可停用。
3. 在 Starly 打开「电脑任务 → DeepSeek Harness」，选择任一普通现有会话。默认显示最近 15 条正文，支持更早历史和流式增量。授权设备可继续发送文本；模型、设置、工具和权限仍由 Harness 管理。

输入框下方显示 Harness 为当前会话记录的模型；如果电脑选了新模型但还没有发出对应请求，分别显示「下次使用」和「上次使用」。没有会话记录的模型时显示未读取，旧版 Bridge 不影响聊天。模型目前仍在电脑端切换：此版本的官方选模型接口会同时保存新会话的默认模型，Starly 不调用该写入接口。

适配器只连接指定的回环 HTTP 地址，不自动启动 Harness，不改授权或沙箱，不接收权限弹窗。公网沿用 Starly 已验证的端到端加密配对，不需要开放 Harness 端口或改变 Gateway。每次发消息绑定选中会话、观看编号、唯一提交编号和过期时间；断线后核对原编号，不以新编号自动重试。`已接收` 是 Harness 入队回执，不代表已经执行。

调试版可以通过 `pc.deepseek_lab` 验证 App 多端同步。实验实例没有 Codex、设备发现、真实配对文件或公网连接，只使用原先已选定的测试会话和一次固定测试消息，测试通道在两端都只绑定回环。它和正式 Bridge 使用同一套 DeepSeek 协议实现。

参考：[当前适配的 Harness 会话协议](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.5/packages/api/session-controller/README.md)、[API Peer 授权](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.5/packages/client/connection/README.md#browser-authentication-and-request-trust)。
