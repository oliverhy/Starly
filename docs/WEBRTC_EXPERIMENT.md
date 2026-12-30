# WebRTC 读取实验

这是一条默认关闭的实验通道，不替代现有局域网或加密 Gateway。手机设置中的开关仅在
当前 App 运行期间生效；电脑 Bridge 必须显式设置 `STARLY_EXPERIMENTAL_WEBRTC=1`。
只有双方已独立核验并固定设备公钥，才允许通过现有端到端加密 Gateway 交换 SDP。
WebRTC 的 DTLS 指纹由该已认证的 SDP 绑定。
当前默认不连接第三方 STUN；没有可用的 STUN/TURN 时，只能尝试直接可达的网络地址，
跨 NAT 或蜂窝网络很可能失败并回退 Gateway。

实验通道只允许读取任务和附件；发送任务、取消、审批等写操作仍使用原有通道。
读取超时或直连关闭时回退 Gateway，并忽略迟到的直连响应。单个 WebRTC 传输采用
有界分片；断线后不会自动重放不确定的写操作。

实验依赖单独安装，不影响标准 Bridge 构建：

```powershell
python -m pip install -r pc/requirements.txt -r pc/requirements-webrtc.txt
python pc/build_exe.py --webrtc
```

`gateway/starly_gateway.py` 可在显式配置 `STARLY_TURN_SECRET_FILE` 和
`STARLY_TURN_URLS` 时，向已认证、未撤销且具有公钥的设备签发短期 TURN 凭据；
密钥和凭据不应进入日志或仓库。`gateway/install_turn.py` 默认只做预检，`--apply`
会修改服务器服务并短暂重启 Gateway；实际部署前必须确认系统仍获安全更新、备份、
证书续期、云防火墙、限速与回滚。TURN 服务本身不是端到端身份验证的替代品。
安装目录必须同时包含 `install_turn.py`、`starly_gateway.py` 和 `backup.py`；
安装器从当前 Gateway 进程读取实际数据位置，并要求完整的 SQLite 与配对文件备份
通过校验后才继续。它不负责升级服务器系统，也尚未在全新受支持的服务器上完成验收。

局域网浏览器探针或本机自动测试成功，不能证明鸿蒙 App 的 WebView、公网 NAT 穿透、
TURN 端口、蜂窝网络、后台存活和断线切换均已验证。未验证前保持实验开关关闭。
