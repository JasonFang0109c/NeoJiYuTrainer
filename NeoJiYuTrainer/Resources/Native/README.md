# 内置原生 DLL

- `GuardX64.dll` / `GuardX86.dll`：注入学生端的课堂防护 DLL，负责 Hook、远程命令确认、广播窗口右键菜单与课堂窗口修复（`JiyuWindow*` 导出）；源码与构建说明在 `JiYuTrainerHooks/`。
- `JiYuNetX64.dll` / `JiYuNetX86.dll`：UDP 批量发送与 ARP 主动扫描，对应上游的 `JyUdpAttack.cpp` 与 `NetUtils.cpp`；源码与构建说明在 `JiYuTrainerNet/`。缺少这两个文件时，发送与扫描会直接给出中文提示，不会静默降级。
- `JiYuTrainerX64.dll` / `JiYuTrainerX86.dll`：内核驱动层的用户态实现，上游 `DriverLoader.cpp` 与 `KernelUtils.cpp` 原样搬过来编译，提供载入/卸载驱动、自保护、内核强杀、内核关机重启，以及照搬上游 `TrainerWorker.cpp` 的课堂助手（定位与注入学生端、结束与重启、解锁密码、卸载网络过滤驱动），以及照搬上游 `SettingHlp` 的配置读写与 `SysHlp::HotKeyCtlToKeyCode`（桌面端把配置同步进 `JiYuTrainer.ini`，原生课堂助手从同一份 INI 读）；源码与构建说明在 `JiYuTrainer/`。
- `Driver/JiYuGuardDriver.sys`：可选的内核驱动，提供进程保护、内核级强杀与内核关机重启；源码与构建说明在 `JiYuTrainerDriver/`，默认不加载。当前文件由 `Pack/SignDriver.ps1` 用测试证书签名，测试签名需要本机开启 `Testsigning` 并关闭 Secure Boot。
- `LICENSE-JiYuTrainer.txt`：上游 JiYuTrainer 的 MIT 许可证原文。

所有 DLL 都由 `JiYuTrainer/Build.ps1`、`JiYuTrainerHooks/Build.ps1`、`JiYuTrainerNet/Build.ps1`、`JiYuTrainerDriver/Build.ps1` 在 Windows 容器里编译，由 `Pack/NeoJiYuTrainer.spec` 打进 EXE。
