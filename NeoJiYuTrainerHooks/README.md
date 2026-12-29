# 课堂防护原生组件(NeoJiYuTrainerHooks)

本目录对应上游 JiYuTrainer 的 `JiYuTrainerHooks` 工程，包含课堂防护 DLL 和广播窗口菜单的 C++ 源码，可独立编译。第一方源码在 `Src/`，第三方源码保留在 `Mhook/` 和 `DisasmLib/`。

`GuardX64.dll` / `GuardX86.dll`（构建时先产出 `Hooks.dll` 再按位数改名）是课堂助手的可选进程内防护模块，提供以下功能（完整模式共 42 个钩子）：

- 阻止屏幕监视：伪造桌面窗口、桌面 DC 与显示 DC，拒绝 JPEG 编码、桌面切换与关闭桌面合成。
- 阻止远程控制：拦截低级鼠标、键盘、CBT 钩子与 `SendInput`/`mouse_event`，拒绝极域键鼠与网络过滤驱动句柄。CBT 只拒绝全局与跨线程钩子，保留调用线程自己的线程级钩子（MFC 创建窗口需要）。
- 禁止关闭窗口：拒绝其它进程发来的 `WM_CLOSE` / `WM_DESTROY`，并拦截关闭菜单与 `CS_NOCLOSE` 清除。
- 禁止结束进程：拒绝其它进程对本进程调用 `TerminateProcess`。
- 用户态自保护：启用 `UserSelfProtect` 时，在已注入的极域学生端/助手进程里拦截对本程序 PID 的 `OpenProcess`、`NtOpenProcess`、`TerminateProcess`、`NtTerminateProcess` 调用，拒绝带结束/写内存/创建线程/挂起权限的访问；宿主为自保护自动注入助手时会通过共享策略位 `reserved bit7` 只安装这 4 个自保护钩子，不启用助手的关机/进程启动/输入钩子子集。
- 监控远程命令：拦截 `CreateProcessW/A`、`WinExec`、`CreateProcessAsUserW` 与 `CreateProcessWithTokenW`，在被控进程内弹出确认窗口；同一时刻只显示一个对话框，30 秒无人处理会自动按拒绝收尾。判定顺序与上游一致（AllowAllRunOp 最先），每次允许/拒绝/等待确认都会写一行“远程命令（API）：路径 → 结果”，静默拒绝也能在 `Guard-<pid>.log` 里查到。`CreateProcessAsUserW` 等令牌启动路径是上游没有覆盖的补充，用于服务/跨会话启动。学生端自身程序的自重启（`CreateProcessW(自身, "Restart")`）始终放行，即使开启 BandAllRunOp 也不拦截，避免断线恢复被中断。
- 运行白名单：确认窗口的“允许全部运行”会写入主程序目录的 `JiYuKillerOpWhiteList.txt`；拿不到主程序路径时优先使用 INI 所在目录（`Data/` 的上一级），最后才退回 DLL 目录。
- 广播窗口右键菜单：在注入进程内子类化标题含“广播/演示/共享”的窗口，提供全屏、还原、置顶与关闭；窗口的枚举、修复、假全屏与置顶由主程序宿主（`NeoJiYuTrainerHost` 的 Rust `TrainerWorker.rs`）执行，与上游分工一致。

策略优先读取 `NeoJiYuTrainer.ini` 的 `[JTSettings]`（与上游 `VInitSettings` 同一组键），读不到时才使用命名共享内存 `Local\JiyuGuardPolicy_<pid>`；`Src/Status.h` 另外定义 `Local\JiyuGuardStatus_<pid>`，记录钩子安装位图与生效策略来源，Python 侧见 `NeoJiYuTrainer/System/Windows/Guard.py`。DLL 不安装驱动、不写注册表、不改系统设置。

`DllMain` 只做最小初始化（模块句柄、锁与模块身份共享内存），不在加载器锁内加载组件或安装钩子。调用方必须在 `LoadLibrary` 返回后显式调用 `JiyuGuardInstall`；本仓库的宿主和 Python 注入路径都按此顺序执行，自检拒绝由该调用返回 `-2`，拒绝通知在调用线程同步发出，不留下与模块卸载竞争的后台线程。

卸载时 `JiyuGuardUninstall` 逐位调用 `Mhook_Unhook`，只有确认撤掉的位才从安装位图清除；全部钩子撤掉、状态窗与确认线程退出、输入钩子撤掉后才关闭共享内存/设备等资源、发送卸载完成事件并返回 `1`。任何一项不完整都会清掉已安装标记让残留回调立即旁路，同时保留策略位、实例锁与共享资源，避免残留线程访问已释放映射，下一次安装会先重试卸载。正常卸载**不调用 `FreeLibrary`**：钩子/窗口回调可能仍在学生端其它线程的栈上，释放映射会让返回地址落到已解除的代码；模块留到学生端进程退出时随进程回收，再次启用时 `JiyuGuardInstall` 复用同一实例。只有目标自检失败（返回 `-2`、从未安装钩子）的模块由宿主释放；一次性命令行注入退出前可发送 `hk:hostbye` 解除托管，保留钩子但不再触发宿主失联处理。

同一进程可能加载多个本项目防护副本。DLL 用命名互斥量 `Local\JiyuGuardInstance_<pid>` 选出唯一活动实例，后来的副本保持惰性、不装第二套钩子；身份共享内存 `Local\JiyuGuardModule_<pid>` 记录第一个活动副本的实际加载基址，桌面端只认这个基址对应的模块，避免把其它模块误当成本项目防护并按 Guard 导出地址调用。

宿主窗口消失后，看门狗进入失联处理：`forceKill` 位打开时尝试用 `-r2` 拉起主程序后退出注入端，否则显示“重启主程序 / 结束学生端 / 暂不处理”三选一。选择重启或 7 秒倒计时归零时会先确认主程序文件存在（排除源码运行的 `python.exe`/`pythonw.exe`），只有 `ShellExecuteW` 成功发起才复位失联处理标记；主程序已不存在、源码运行或启动失败时保留标记，同一失联周期不再反复弹窗，手动启动主程序后由新宿主重新接管并复位。

## 注入目标与模式

- 允许的宿主映像名：`StudentMain.exe`、`StudentMain64.exe`、`MasterHelper.exe`、`ProcHelper64.exe`。四者都要求可执行文件同目录存在 `LibTDMaster.dll`；学生端还要求该模块已经加载（与上游 DllMain 的判定一致），否则 `JiyuGuardInstall` 返回 `-2`，宿主会延后卸载被拒绝目标里的 DLL。
- 学生端模式安装完整防护、状态窗、右键菜单、看门狗与窗口扫描；助手模式只安装上游 `VirusModeMaster` 对应的关机、进程启动与输入钩子子集，不创建状态窗、菜单、看门狗或伪桌面。状态窗提供最小化（任务栏恢复）、隐藏、备用杀死与 `ukt` 手动解锁键鼠。
- 助手模式卸载时不发送 `hkb:quit`，`JiyuGuardBoom` 返回 0，避免杀掉教师的 `MasterHelper.exe`/`ProcHelper64.exe`。
- 修改本目录源码后必须重新编译 x86/x64 并同步到 `NeoJiYuTrainer/Resources/Native/`；只改 Python 不会让助手模式生效。

## 构建

构建环境为 Windows x64、MSVC 和 Windows SDK。工具链安装在 `jiyu-native` 容器内，PowerShell 入口脚本在宿主机运行。

```powershell
powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHooks\Build.ps1
```

容器的镜像、启动命令和工具检查见[原生构建容器](../Docs/Dev/Native.md#原生构建容器)。镜像定义在 `Pack/Native/Dockerfile.native`，容器参数见仓库根目录的 `compose.yaml`。

脚本只生成 x64 和 x86 两个 DLL，输出和同步位置见[原生项目构建](../Docs/Dev/Native.md#原生项目构建)。

## 第三方代码

- `Mhook/`：Copyright 2007-2008 Marton Anka，MIT 许可证。
- `DisasmLib/`：Copyright 2004 Matt Conover，随 JiYuTrainer 以 MIT 许可证分发。
- 上游项目：JiYuTrainer，Copyright 2019 Mengyu，MIT 许可证，见[许可证原文](../NeoJiYuTrainer/Resources/Native/LICENSE-JiYuTrainer.txt)。
