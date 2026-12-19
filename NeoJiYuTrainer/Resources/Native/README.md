# 内置原生 DLL

- `GuardX64.dll` / `GuardX86.dll`：注入学生端的课堂防护 DLL，负责 Hook、远程命令确认与广播窗口右键菜单；窗口修复、假全屏与置顶由 `NeoJiYuTrainerHostX64.dll`/`X86.dll` 执行。也可按设置以助手模式注入 `MasterHelper.exe`/`ProcHelper64.exe`，只装关机、进程启动与输入钩子子集。源码与构建说明在 `NeoJiYuTrainerHooks/`（C/C++），改源码后必须重编并同步本目录。
- `NeoJiYuTrainerNetX64.dll` / `NeoJiYuTrainerNetX86.dll`：UDP 批量发送、ARP 主动扫描（发现主机即流式回调，UDP/ARP 缓存不可用时回退 SendARP）、临时脚本/文件/反弹终端服务，以及目标解析、扫描范围、本机地址探测与 ICMP 可达性（`JiyuNetPingHosts` 等），由 Rust 实现、依赖 `windows-sys`、`parking_lot` 与 `httparse` 的 `NeoJiYuTrainerNet/` 构建，保持旧 C ABI 并增加新辅助导出；缺少这两个文件时，发送与扫描会直接给出中文提示，不会静默降级。
- `NeoJiYuTrainerHostX64.dll` / `NeoJiYuTrainerHostX86.dll`：对应上游 `TrainerWorker.cpp` 的 Rust 宿主实现（定位与注入学生端、结束与重启、解锁密码、卸载网络过滤驱动），另带无界面宿主窗口与 `WM_COPYDATA` 通道，并承载系统适配接口（进程、端口、管理员特权、Guard 共享内存与远程注入/PE 解析、驱动服务/注册表/设备 IOCTL）；`NeoJiYuTrainerInject32.exe` 是宿主用于注入 32 位学生端的 32 位注入器，加载同目录的 `GuardX86.dll`。源码与构建说明在 `NeoJiYuTrainerHost/`，依赖 `windows-sys` 与 `parking_lot`，既有课堂助手导出保留旧 C ABI 与 x86 修饰名。驱动安装的服务控制、IOCTL 与内核强杀经 `NeoJiYuTrainer/System/Windows/Native.py` 调用 Rust 宿主完成，Python `DriverLoader.py` 只保留路径、编排与策略查询。所有配置写在桌面端的 `Data/NeoJiYuTrainer.ini`。
- `Driver/JiYuGuardDriver.sys`：可选的内核驱动，提供进程保护与内核级强杀；源码与协议在 `NeoJiYuTrainerDriver/`，安装副本位于 EXE 同级 `Data\Driver\`，签名与打包前校验由 `Pack/Driver/SignDriver.ps1`、`Pack/Driver/VerifyDriver.ps1` 和同目录的 `.sha256` 清单负责，前提与测试签名步骤见[构建说明](../../../Docs/Dev/Native.md#驱动签名与校验)。
- `LICENSE-JiYuTrainer.txt`：上游 JiYuTrainer 的 MIT 许可证原文。

所有原生产物（6 个 DLL、`NeoJiYuTrainerInject32.exe` 与 `JiYuGuardDriver.sys`）都由 `NeoJiYuTrainerHost/Build.ps1`、`NeoJiYuTrainerHooks/Build.ps1`、`NeoJiYuTrainerNet/Build.ps1`、`NeoJiYuTrainerDriver/Build.ps1` 在 Windows 容器里编译，由 `Pack/Packaging/NeoJiYuTrainer.spec` 打进 EXE。
