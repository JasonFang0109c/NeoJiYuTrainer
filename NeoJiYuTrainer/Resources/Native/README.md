# 内置原生 DLL

- `GuardX64.dll` / `GuardX86.dll`：注入学生端的课堂防护 DLL，负责 Hook、远程命令确认与广播窗口右键菜单；窗口修复、假全屏与置顶由 `NeoJiYuTrainerHostX64.dll`/`X86.dll` 执行。也可按设置以助手模式注入 `MasterHelper.exe`/`ProcHelper64.exe`，只装关机、进程启动与输入钩子子集。源码与构建说明在 `NeoJiYuTrainerHooks/`，改源码后必须重编并同步本目录。
- `NeoJiYuTrainerNetX64.dll` / `NeoJiYuTrainerNetX86.dll`：UDP 批量发送与 ARP 主动扫描，对应上游的 `JyUdpAttack.cpp` 与 `NetUtils.cpp`；源码与构建说明在 `NeoJiYuTrainerNet/`。缺少这两个文件时，发送与扫描会直接给出中文提示，不会静默降级。
- `NeoJiYuTrainerHostX64.dll` / `NeoJiYuTrainerHostX86.dll`：照搬上游 `TrainerWorker.cpp` 的课堂助手（定位与注入学生端、结束与重启、解锁密码、卸载网络过滤驱动），另带无界面宿主窗口与 `WM_COPYDATA` 通道；`NeoJiYuTrainerInject32.exe` 是宿主用于注入 32 位学生端的 32 位注入器，加载同目录的 `GuardX86.dll`。源码与构建说明在 `NeoJiYuTrainerHost/`。驱动安装、IOCTL 与内核强杀由 Python 的 `NeoJiYuTrainer/System/Windows/DriverLoader.py` 负责，Host 里不再有上游的 `DriverLoader.cpp` / `KernelUtils.cpp`。所有配置写在桌面端的 `Data/NeoJiYuTrainer.ini`。
- `Driver/JiYuGuardDriver.sys`：可选的内核驱动，提供进程保护（进程/线程权限过滤）与内核级强杀；源码与构建说明在 `NeoJiYuTrainerDriver/`。驱动协议版本 2，强杀请求携带进程创建时间，保护表只允许调用者登记/移除自己的进程，并拒绝 PID 4 与关键系统进程。GUI 启动时按高级配置自动安装并保护本进程，安装时把随包 SYS 复制到 EXE 同级 `Data\Driver\`，服务 ImagePath 指向该副本；`JiYuGuardDriver.sys.sha256` 是签名后记录的哈希清单，`Pack/Build.ps1` 打包前用 `Pack/VerifyDriver.ps1` 校验 x64、签名者与哈希（构建机未信任测试证书时按 `UnknownError` 放行）。当前文件由 `Pack/SignDriver.ps1` 用测试证书签名，测试签名需要本机开启 `Testsigning` 并关闭 Secure Boot。
- `LICENSE-JiYuTrainer.txt`：上游 JiYuTrainer 的 MIT 许可证原文。

所有 DLL 都由 `NeoJiYuTrainerHost/Build.ps1`、`NeoJiYuTrainerHooks/Build.ps1`、`NeoJiYuTrainerNet/Build.ps1`、`NeoJiYuTrainerDriver/Build.ps1` 在 Windows 容器里编译，由 `Pack/NeoJiYuTrainer.spec` 打进 EXE。
