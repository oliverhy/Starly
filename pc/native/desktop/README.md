# Starly PC Bridge · Rust / Windows x64

交付入口是 [host](host/README.md)。原 Python 源与对照工具留在仓库供验证和回退，不进入 Rust 发布目录。手机应用、远端网关和本机的 Codex、DeepSeek Harness 客户端独立维护。

## 运行和构建

拿到完整包的用户请先看 [接管与回退](host/README.md)。不要单独拷出主程序或双击构建缓存里的二进制。不要把试验探针当成日常服务。

开发者需要 Windows x64、Rust MSVC 工具链、MSVC 链接器、Windows SDK（含 rc.exe）、PowerShell 与已缓存的锁定依赖。在仓库根目录用独立的本机构建终端执行：

```powershell
& .\pc\native\desktop\host\build.ps1 -CheckNotices
& .\pc\native\desktop\host\build.ps1
```

构建使用锁定的离线依赖、静态 C 运行库、单编译任务。只在 pc 目录下创建新的 dist-rust-* 目录及同名 ZIP；不切换正在运行的 Bridge。发布包三个程序和文档须保留原名与相对位置。包内摘要校验不是发布者签名。

## 审查入口

- [验收报告](ACCEPTANCE.md) · [复测方法](qa/README.md) · [组装和隔离约定](ASSEMBLY.md)
- [宿主](host/API.md) · [本机界面](shell/API.md) · [配置与网络](network/API.md)
- [任务读取与推送](sync/API.md) · [预览和上传](media/API.md)
- [队列与提问](engine/API.md) · [后台与桌面](backend/API.md) · [DeepSeek](harness/API.md)

验收严格使用独立临时目录、模拟的任务与账户。不要把正式 profile、CLI、共享服务端口或真实任务历史传入测试。
