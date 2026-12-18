<div align="center">
<h1>EXE 构建说明</h1>
<p>
   <img alt="Python 3.14" src="https://img.shields.io/badge/Python-3.14-blue.svg?logo=python&logoColor=white">
   <img alt="PyInstaller" src="https://img.shields.io/badge/打包-PyInstaller-yellow.svg">
   <img alt="Platform" src="https://img.shields.io/badge/平台-Windows-0078D4.svg?logo=windows&logoColor=white">
</p>
<p><a href="../../README.md">返回项目首页</a> 丨 <a href="Structure.md">项目结构</a> 丨 <a href="Contributing.md">开发与提交规范</a> 丨 <a href="Versioning.md">版本规范</a></p>
</div>

---

以下命令均以项目根目录为工作目录。构建脚本位于 `Pack/`，使用 PyInstaller 生成同时包含 GUI 与 CLI 的 Windows 单文件程序。

## 准备环境

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

已有虚拟环境时无需重新创建，GUI 和打包依赖的版本以根目录 [requirements.txt](../../requirements.txt) 为准。若虚拟环境早于 Fluent 组件库引入，重新执行一次安装命令即可。

`requirements.txt` 只装 `PySide6-Fluent-Widgets` 基础包。窗口的云母/亚克力由 `NeoJiYuTrainerUI/Gui/WindowEffect.py` 调用 Fluent Widgets 依赖的 `qframelesswindow` 的 windowEffect 实现（云母 `setMicaEffect`，亚克力 `setAcrylicEffect` 配合玻璃区域）；界面没有使用组件库的 `AcrylicBrush`，因此不需要 `[full]` 附带的 `scipy`、`numpy`、`Pillow` 与 `colorthief`。缺这些包时组件库把 `isAcrylicAvailable` 置为假，只影响没有被使用的组件库亚克力控件。打包脚本在 `Pack/NeoJiYuTrainer.spec` 里排除 `qfluentwidgets.common.image_utils`，避免 PyInstaller 继续追踪这几个模块；Qt 的裁剪见下面的[体积控制](#体积控制)。

开发和编译一共两套环境，按要动的东西装：

| 环境 | 用途 | 不装的后果 |
| --- | --- | --- |
| Python 3.14 + `.venv` | 跑界面、命令行、测试、打包 EXE | 无法开发和构建 |
| Docker Desktop（Windows 容器模式） | 编译 `NeoJiYuTrainerHost/` 与 `NeoJiYuTrainerNet/` 里的 Rust 源码，以及 `NeoJiYuTrainerHooks/`、`NeoJiYuTrainerDriver/` 里的 C/C++ 源码 | 只改 Python 与界面时不受影响；仓库里已有预编译的 DLL 与 SYS，普通打包不需要它 |

Docker 装好后执行 `docker compose up -d` 启动编译容器，准备方式见下一节。

## 原生构建容器

原生宿主与网络库是 Rust 代码，课堂防护 DLL 与内核驱动是 C/C++ 代码；编译分别需要 Rust 工具链、MSVC、Windows SDK 与 WDK。它们不装在宿主机上，全部放在一个 Windows 容器里；仓库只提交源码、`Pack/Dockerfile.native` 与 `compose.yaml`。

| 文件 | 作用 |
| --- | --- |
| `Pack/Dockerfile.native` | 编译器镜像 `jiyu/native-build:ltsc2022`：基于 `servercore:ltsc2022`，装 VS Build Tools（MSVC 14.44 与 Windows 11 SDK 10.0.26100）、固定版本的 `clang-format` 18.1.8（PyPI wheel，只用于排版）、WDK 10.0.26100（NuGet 包解压到 `C:\wdk`）以及固定版本 Rust 工具链（`1.100.1`，位于 `C:\Rust`，带 x64/x86 MSVC 目标与 `rustfmt`、`clippy` 组件） |
| `compose.yaml` | 固定容器名 `jiyu-native`、Hyper-V 隔离、6 GB 内存与 4 核，把仓库根挂到 `C:\src` |
| `.dockerignore` | 只放行 `Pack/Dockerfile.native`，避免把 `.venv/`、`Output/`、`Build/` 传给 Docker |

前置条件：Docker Desktop 已安装并切到 Windows 容器模式（托盘图标右键可见 “Switch to Windows containers”），`docker info` 的 `OSType` 为 `windows`。Linux 容器模式跑不了这个镜像。

第一次使用或改过 Dockerfile 之后重建镜像，大约 15–20 分钟，绝大部分时间花在下载 4 GB 左右的 VS Build Tools：

```powershell
$env:DOCKER_BUILDKIT='0'
docker build --isolation hyperv -t jiyu/native-build:ltsc2022 -f Pack/Dockerfile.native .
```

访问 Rust 官方分发源较慢时，可在构建命令追加 `--build-arg RUSTUP_DIST_SERVER=https://rsproxy.cn` 改用镜像源；工具链版本仍由 `RUST_VERSION` 固定，下载内容由 rustup 校验。

`NeoJiYuTrainerHost/` 与 `NeoJiYuTrainerNet/` 两个 Rust 工程都通过 `Cargo.lock` 锁定外部 crate（`windows-sys` 提供 Win32/WDK 与 Winsock/IpHelper 接口，`parking_lot` 提供互斥锁），构建使用 `--locked`。两个工程各自的 `.cargo/config.toml` 配置了静态 CRT 与 rsproxy 稀疏镜像；如需官方 crates.io，可删除文件里的 `[source.crates-io]` 替换段后沿用同一份 `Cargo.lock`。

之后启动容器。构建脚本按名字 `jiyu-native` 找它，所以用 compose 启动而不是手写 `docker run`：

```powershell
docker compose up -d
```

确认工具都在，七条都输出 `True` 或版本号才可用：

```powershell
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat'"
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\wdk\c\Include\10.0.26100.0\km\ntifs.h'"
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x86\signtool.exe'"
docker exec jiyu-native clang-format --version
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\rustc.exe' --version"
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\rustfmt.exe' --version"
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\cargo.exe' clippy --version"
```

`clang-format` 用于 C/C++ 排版，配置与使用规则见[代码风格规范](Style.md#cc-原生代码)。它单独装在一层里，只改排版工具时重建镜像不会重装整个 VS Build Tools；版本固定为 `18.1.8`，避免不同机器上的换行结果不一致，实际版本以 `clang-format --version` 为准。

镜像里没有 Python，它只负责编译，Python 侧代码始终在宿主机跑。改 Dockerfile 时注意两条，都是实际踩过的：

- PowerShell 一律用单引号。Docker 拼接 `RUN` 命令行会吃掉双引号，`"…$env:FOO…"` 会变成裸字符串让整条命令失败；需要拼字符串就写 `'…' + $var`。
- 不要给 VS 安装器加 `--log`。引导程序会把它原样转给 `setup.exe`，而 `setup.exe` 不认这个参数，直接以退出码 87 结束，表现是“装了十几分钟毫无动静”。真正的日志在容器内 `%TEMP%\dd_bootstrapper_*.log`。

## 源码运行

| 运行方式 | 命令 |
| --- | --- |
| 图形界面（无参数） | `python -m NeoJiYuTrainer` |
| 命令行帮助 | `python -m NeoJiYuTrainer -h` |
| 虚拟环境启动脚本 | `powershell -ExecutionPolicy Bypass -File .\Scripts\RunGui.ps1` |

`NeoJiYuTrainer/__main__.py` 保留统一入口，并交给 `NeoJiYuTrainer/Start/Service.py` 分流：无参数时调用 `NeoJiYuTrainer/Start/Gui.py`，带参数时调用 `NeoJiYuTrainer/Start/Cli.py`。运行时代码集中在 `NeoJiYuTrainer/`：`Features/` 按功能组织业务与 CLI/GUI 适配，`Packets/` 负责报文编解码，`System/` 负责网络和 Windows 适配，`Shared/` 保存配置、日志与版本等公共基础。界面代码在 `NeoJiYuTrainerUI/`，`Gui/` 提供通用界面组件与装配，`Features/` 放各页面。EXE 以普通用户权限启动，避免在终端运行 CLI 时另开提升窗口；需要管理员权限的操作由用户以管理员身份运行本程序。

## 构建 EXE

构建要放在提交之后。产物名里的短哈希取自构建那一刻的 `HEAD`，提交前构建只会得到上一轮提交的版本号，从文件名看不出这次改了什么。推荐顺序是“改完 → 跑测试 → `git commit` → 构建 → 冒烟”；构建或冒烟发现问题，修好后补一个提交再重新构建，不要靠改文件名或手写 `-Version` 掩盖。

```powershell
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Clean
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Variant debug
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Version 0.1.1
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Python "C:\Python314\python.exe"
```

- `Build.ps1` 会在实际打包前自动调用 `Pack/CleanBuild.ps1`；单独执行清理脚本可提前预清理，使用 `-WhatIf` 仅预览将删除的项目。
- 清理脚本删除旧版 NeoJiYuTrainer EXE、PyInstaller 的 `Build/Release`、`Build/Debug`、`Build/Assets`、工具缓存，以及源码运行目录和 `Output/Data/` 下的 `Log` 目录（`Log/Runtime.log`、`Log/Cli.log` 与崩溃报告）。只删除日志目录，`NeoJiYuTrainer.ini`、备注和其他用户数据保留；若旧 EXE 正在运行，清理会报错并停止构建。
- 无参数时执行清理后构建；`-Clean` 额外要求 PyInstaller 清理其自身缓存，`-Python` 指定其他解释器。
- `-Variant` 取 `both`、`release` 或 `debug`，默认 `both`：一次产出 `NeoJiYuTrainer-<显示版本>.exe` 与 `NeoJiYuTrainer_Debug-<显示版本>.exe`，两份代码完全相同，只有构建变体标记不同。`-Variant debug` 只重建调试版本，调试时不必等两份都打包完。
- 两个变体使用独立的 `--workpath`（`Build/Release` 与 `Build/Debug`），避免 PyInstaller 复用另一份变体的分析缓存。
- `-Version` 覆盖版本号；省略时读取 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__`。版本号须符合语义化版本格式，规则见[版本规范](Versioning.md)。
- 产物名直接带显示版本，例如 `Output/NeoJiYuTrainer-0.1.0-e1f9608.exe` 与 `Output/NeoJiYuTrainer_Debug-0.1.0-e1f9608.exe`；显示版本是版本号加提交哈希，因此从文件名就能看出对应哪次提交。本地构建不再产出 `NeoJiYuTrainer.exe` 这类不带版本号的固定名，旧版 EXE 会在构建前由清理脚本删除。
- `Output/` 只留最近一次构建所选变体的 EXE：重新构建前删除旧版本产物，避免与当前构建混淆，不保留历史版本。
- 提交哈希省略 `-Commit` 时自动取 `git rev-parse --short=7 HEAD`；显式传 `-Commit ""` 表示不要哈希（正式版发布用它），此时产物名就是 `Output/NeoJiYuTrainer-0.1.0.exe`；不在 Git 仓库内构建时同样只带版本号。
- 脚本根据自身路径定位项目根目录，也可从其他目录通过绝对路径调用，默认使用项目虚拟环境。
- 读取 [Pack/NeoJiYuTrainer.spec](../../Pack/NeoJiYuTrainer.spec)，并收集 Fluent Widgets 的运行时资源与包元数据。
- 每次构建都把当前本地时间打包进 EXE，“关于”页据此显示构建时间；源码运行时显示“源码运行”。
- 版本号同时写入 `Build/Assets/version.txt`（供“关于”页显示）与 `Build/Assets/version_info.txt`（PyInstaller 的 Windows 版本资源，EXE 属性中可见）。

### 课堂防护原生组件

- 源码在 `NeoJiYuTrainerHooks/`（对应上游 JiYuTrainer 的 `NeoJiYuTrainerHooks`）：`Hooks.cpp` 为窄接口 Hook DLL，负责注入、策略、防护钩子、状态窗日志、失联处理与远程命令确认；策略优先读 `[JTSettings]`，读不到时才用命名共享内存，`Status.h` 定义钩子位图与策略来源的状态共享内存。安装与卸载在 DLL 内用生命周期锁串行；状态窗线程异步创建，安装不等待窗口就绪；模块身份共享内存记录活动副本的实际基址，桌面端只认该基址对应的模块，避免把极域原版 `LibTDAjust.dll` 当成启动桩。`JiyuGuardInstall` 按宿主映像名自检，接受 `StudentMain.exe`/`StudentMain64.exe` 与可选的 `MasterHelper.exe`/`ProcHelper64.exe`，四者都要求同目录存在 `LibTDMaster.dll`；学生端还要求该模块已加载，否则返回 -2。远程启动钩子覆盖 `CreateProcessW/A`、`WinExec`、`CreateProcessAsUserW` 与 `CreateProcessWithTokenW`，后两项在 advapi32 已加载时安装。DLL 以 `LibTDAjust.dll` 命名加载时会转发 `LibTDAjust.dll.bak.dll` 的真实 `TDAjustCreateInstance`，配合 `Features/Classroom/StartupHook.py` 实现学生端启动期自动加载；该功能默认关闭，会写入极域安装目录并保留可恢复的备份。学生端装完整防护；助手模式只装上游 `VirusModeMaster` 对应的关机、进程启动与输入钩子子集，不启动状态窗、菜单、看门狗和伪桌面。状态窗支持最小化到任务栏、隐藏、备用杀死与 `ukt` 手动解锁键鼠；日志同时追加到数据目录的 `Log\Guard-<pid>.log`（4 MB 轮转为 `Guard-<pid>-old1.log`～`-old5.log`，数字越大越旧），学生端没有桌面时也能事后排查；`Menu.cpp` 负责广播窗口右键菜单、显示时窗口化、ESC 退出假全屏和 TDDesk/版本布局，窗口的枚举、修复与假全屏由主程序宿主 `TrainerWorker.rs` 执行，控制指令走 `WM_COPYDATA` 的 `hk:`/`hkb:`/`hs:`/`hw:` 文本。`Mhook/` 与 `DisasmLib/` 来自 JiYuTrainer 的第三方源码（MIT 与原作者版权，见目录内说明）。
- 仓库提交 `NeoJiYuTrainer/Resources/Native/GuardX86.dll`、`GuardX64.dll` 的预编译产物，普通 EXE 构建不需要编译器；PyInstaller 通过 `Pack/NeoJiYuTrainer.spec` 一并收集。
- 只有修改 `NeoJiYuTrainerHooks/` 下参与编译的源码或头文件（`Hooks.cpp`、`Menu.cpp`、`Policy.h`、`Status.h`、`Remote.h` 等）或升级 Mhook/DisasmLib 时才需要重新编译课堂防护 DLL：先按[原生构建容器](#原生构建容器)启动 `jiyu-native`，再执行 `NeoJiYuTrainerHooks/Build.ps1`，脚本用 `Build.bat` 分别编译 x86/x64，产物落在 `Build/Native/Hooks/`，脚本会自动同步到 `NeoJiYuTrainer/Resources/Native/`。宿主机不安装编译器与 SDK。需要一次重建全部原生项目时，依次执行 `NeoJiYuTrainerHost/Build.ps1`、`NeoJiYuTrainerHooks/Build.ps1`、`NeoJiYuTrainerNet/Build.ps1` 与 `NeoJiYuTrainerDriver/Build.ps1`。

### 原生网络库

- 源码在 `NeoJiYuTrainerNet/`（Rust crate，对应上游 JiYuTrainer 的 `JyUdpAttack` 工程）：`Src/NetUtils.rs` 用 `windows-sys` 封装 Winsock、IP Helper 与错误文本；`Src/JyUdpAttack.rs` 负责 UDP 批量发送、逐目标送达判定与 ARP 并发扫描；`Src/HttpServer.rs` 负责蓝屏/提权/反弹终端的脚本服务和文件传送的原生文件服务；`Src/ShellServer.rs` 负责反弹终端 TCP 会话与收发缓冲；`Src/JiYuNetApi.rs` 只做 C ABI 导出。三个服务与发送模块用 `parking_lot::Mutex` 保存共享状态，不再保留 std 锁毒化回退。模块职责见[项目结构](Structure.md)。
- 导出接口：`JiyuNetVersion`、`JiyuNetSendBatch`、`JiyuNetSendTracked`、`JiyuNetScanARP`，以及 `JiyuScriptServer*`（脚本托管）、`JiyuFileServer*`（文件托管）与 `JiyuShellServer*`（反弹终端 TCP 会话）三组。`SendTracked` 在 Rust 内完成“多目标 × 多报文 × 轮次”的发送、ICMP 端口不可达收集、ICMP 回显与 ARP 缓存检查；扫描按每 2 个地址一组、最多 128 线程并发 `SendARP`。当前 Rust 构建的 x86 导出名无修饰；`Native.py` 先按无修饰名查找，旧版 DLL 的 `_Name@N` 修饰名走回退。
- 重新编译：容器起来后执行 `NeoJiYuTrainerNet/Build.ps1`，`Build.bat` 设置 `C:\Rust` 工具链后分别执行 `cargo build --locked --release --target x86_64-pc-windows-msvc` 与 `i686-pc-windows-msvc`（静态 CRT，外部依赖由 `Cargo.lock` 锁定为 `windows-sys` 与 `parking_lot`），产物落在 `Build/Native/Net/` 并自动同步到 `NeoJiYuTrainer/Resources/Native/`。Rust 工具链版本固定为 `1.100.1`，`Cargo.lock` 随源码提交，不依赖宿主机安装 Rust。
- 排版与静态检查：镜像安装 `rustfmt` 与 `clippy` 组件；`rustfmt.toml` 固定 88 列、4 空格与 LF，`Cargo.toml` 的 `[lints]` 拒绝通配符导入、缺失 `# Safety` 文档与无 `// SAFETY:` 说明的 `unsafe` 块。改动 Rust 源码后先格式化并跑一次 `clippy`，规则见[代码风格规范](Style.md#rust-原生代码)。
- 缺少 `NeoJiYuTrainerNetX64.dll`/`NeoJiYuTrainerNetX86.dll` 时，局域网扫描与文本消息发送会提示缺少原生网络库，不会静默降级；改动原生网络代码后必须同步产物。

### 原生主程序层

- 源码在 `NeoJiYuTrainerHost/`（Rust crate，模块名与迁移前 C++ 文件对应）：`Src/TrainerWorker.rs`、`Src/Logger.rs`、`Src/NtHlp.rs`、`Src/RegHlp.rs`、`Src/SysHlp.rs`、`Src/PathHelper.rs`、`Src/StringHlp.rs`、`Src/StringSplit.rs`、`Src/MsgCenter.rs`、`Src/SettingHlp.rs`、`Src/AppPublic.rs` 从旧 C++ 移植并收敛到本项目接口，`Src/PeHelper.rs` 为再次启用时远程调用 `JiyuGuardInstall` 解析防护 DLL 的导出 RVA；上游的 `DriverLoader.cpp`、`KernelUtils.cpp`（旧设备名 `JKRK`、只支持 32 位）已删除，内核强杀统一由 `System/Windows/DriverLoader.py` 操作 JiyuGuard 设备。`Src/App.rs` 是无界面宿主（建一个 0×0 的隐藏顶层窗口承载 `WM_COPYDATA`，另有一个 message-only 热键窗口），`Src/JiYuApi.rs` 只把课堂助手函数导出成 C 接口。底层 Win32/WDK 调用统一使用 `windows-sys`，跨线程状态用 `parking_lot::Mutex`。
- 导出的 C 接口：`JiyuTrainerVersion`、`JiyuTrainerInit`、`JiyuTrainerSetHookerPath`，课堂助手的 `JiyuClassroomInit/Start/Watch/Stop/Running/StudentPid/Controlled/Kill/Rerun/FakeFull/SetInterval/SetNotifyCallback/StudentPath/UnloadVirus/UnloadNetFilter/Password/Close`、`JiyuClassroomAttach/Detach/Announce/ReloadSettings`，以及 `JiyuHotkeyToKeyCode`、`JiyuHotkeyRegister`、`JiyuHotkeyUnregister`、`JiyuHotkeyTake` 四个热键导出。x64 导出无修饰名，x86 保留旧 C++ 的 `_Name@N` 修饰名（`LibraryProxy` 两种都能解析）。不再导出任何 `JiyuDriver*` / `JiyuKernelKill`。
- 32 位学生端由 `Src/Inject32.rs` 编出的 `NeoJiYuTrainerInject32.exe` 注入：宿主是 x64，不能直接把 32 位 `LoadLibraryW` 地址用于 32 位目标，因此宿主启动这个 32 位短进程加载 `GuardX86.dll`。它另有 `--call <pid> <dll> <模块名> <导出名>` 模式，用于在已加载模块的目标里远程调用 `JiyuGuardInstall`（再次启用复用同一模块）。正常停止防护只调用 DLL 的卸载导出撤掉钩子，不再 `FreeLibrary` 释放模块映射（避免卸载时仍在执行的钩子回调落到已释放代码）；只有被目标自检拒绝（返回 `-2`、从未安装钩子）的模块才由注入器按“目标 kernel32 基址 + 导出 RVA”解析 `FreeLibrary` 并卸载。它与两个 Host DLL 一起同步到 `Resources/Native/`。
- 窗口修复与上游一致：`Src/TrainerWorker.rs` 的 `Start()` 按 `CKInterval` 建 `TIMER_CK` 定时器，定时器回调到点调 `RunCk()`；程序启动时 Python 用 `JiyuClassroomWatch` 启动这套扫描，宿主是课堂防护的唯一注入方：64 位学生端直接开远程线程调用 `LoadLibraryW`，32 位学生端启动 `NeoJiYuTrainerInject32.exe` 加载 `GuardX86.dll`，并以防护状态共享内存出现作为注入成功判据；刚启动尚未加载 `LibTDMaster.dll` 被自检拒绝时自动重试最多 6 次。`JiyuClassroomInject` 供手动启用与命令行调用；`JiyuClassroomUnloadVirus` 走 `hk:ckend` 卸载钩子并保留模块映射；再次启用时宿主在模块已加载的情况下远程调用导出的 `JiyuGuardInstall`（x64 用 PE 导出解析 + 远程线程，x86 交给 `Inject32 --call`）。Python 侧只 `attach` 已有模块读取状态、心跳和远程命令，不再加载或卸载 DLL。窗口修复不依赖课堂防护页是否启用。宿主通过进程定位到学生端时会把完整路径写回 `[JTSettings]` 的 `StudentMainPath`，供“结束再启动”直接复用。注入的 Hook DLL 继续负责防回弹与右键菜单。
- 重新编译：执行 `NeoJiYuTrainerHost/Build.ps1`，脚本会把 `NeoJiYuTrainerHost/` 拷进容器，由 `Build.bat` 分别执行 `cargo build --locked --release --target x86_64-pc-windows-msvc --lib` 与 `i686-pc-windows-msvc --lib --bin neojy_inject32`（静态 CRT，外部依赖由 `Cargo.lock` 锁定为 `windows-sys` 与 `parking_lot`），产物落在 `Build/Native/NeoJiYuTrainerHost/`，脚本会自动同步到 `NeoJiYuTrainer/Resources/Native/`。
- 缺少 Host DLL 或 `NeoJiYuTrainerInject32.exe` 时，课堂助手与 32 位防护注入不可用，界面会提示用 `NeoJiYuTrainerHost/Build.ps1` 重新构建。
- `Build/Native/Hooks/` 里只有 `GuardX64.dll` 与 `GuardX86.dll` 两个产物，构建脚本不再生成任何自测程序。

### 内核驱动（可选）

- 源码在 `NeoJiYuTrainerDriver/`（对应上游 JiYuTrainer 的 `JiYuTrainerDriver`）：`Driver.c` 是旧式（legacy）内核驱动入口，`Protect.c` 用 `ObRegisterCallbacks` 阻止其它进程结束/挂起/改上下文受保护进程，`UnExp.c` 定位 `PspTerminateThreadByPointer`；强杀先走最小权限的进程句柄，被拒绝后再逐线程同步终止（不把指向驱动映像的 APC 排到目标线程）。`IoCtl.h` 定义设备名与请求结构（协议版本 2，强杀请求携带进程创建时间）；只保留本项目自己的 `0x800–0x804` 五个功能码，不再提供上游兼容 IOCTL。保护表按“PID + 创建时间”匹配，且只允许调用者登记/移除自己的进程；强杀会拒绝 PID 4 与 `ProcessBreakOnTermination` 关键系统进程。驱动 IOCTL 成功只代表强杀请求已发出，进程是否真的消失由 Python 侧复核。
- 在同一个 `jiyu-native` 容器内执行 `NeoJiYuTrainerDriver/Build.ps1`，产物为 `Build/Native/Driver/JiYuGuardDriver.sys`，复制到 `NeoJiYuTrainer/Resources/Native/Driver/` 后由 PyInstaller 收集；签名成功后同一目录会写入 `JiYuGuardDriver.sys.sha256` 哈希清单。
- 驱动是可选组件，GUI 启动时按高级配置自动安装并保护本进程（`disable_driver=false`、`self_protect=true`，默认如此），可在设置页关闭。安装时先把 SYS 复制到 EXE 同级 `Data\Driver\JiYuGuardDriver.sys`（源码运行时为仓库根目录下的 `Data\Driver`），再调用 `sc.exe` 创建服务，ImagePath 带引号指向这个固定文件；不要指向 PyInstaller 的临时解包目录，进程退出后会被清理，服务下次就起不来。卸载时同时清理 `Services\JiyuGuardDriver` 与 `Enum\Root\LEGACY_JIYUGUARDDRIVER` 残留。EXE 必须放在可写目录，否则 Data 下的驱动副本无法创建。测试时必须使用可丢弃的隔离虚拟机或启用了测试签名的环境，宿主机不要加载未通过微软正式签名的驱动。
- 打包前校验：CI 与普通打包都不重编驱动，`Pack/Build.ps1` 会先调用 `Pack/VerifyDriver.ps1`，确认随包 SYS 是 x64、Authenticode 签名状态为 Valid；构建机未导入测试证书时状态为 `UnknownError`，此时要求签名者为 `CN=JiYuGuard Test` 并按测试签名放行；哈希不匹配等损坏仍会失败，并与 `JiYuGuardDriver.sys.sha256` 清单一致；任一项不通过就终止打包，避免发出旧产物或与源码漂移的驱动。
- 测试签名用 `Pack/SignDriver.ps1`：脚本优先复用当前用户证书库里已有的 `CN=JiYuGuard Test` 代码签名证书（没有时才新建），导出到 `Build/Signing/`，再调用容器内的 x86 `signtool.exe` 给 `NeoJiYuTrainer/Resources/Native/Driver/JiYuGuardDriver.sys` 签名并写入哈希清单；签名后重新执行 `Pack/Build.ps1` 打包。删除整个 `Build/` 只会删掉导出的 pfx/cer，证书仍在证书库，重新签名会复用同一张证书（指纹不变）；只有手动删除 `Cert:\CurrentUser\My` 里的该证书才会换新，这时目标机器才需要重新导入 cer。目标机器需要管理员导入 `Build/Signing/JiYuGuardTest.cer` 到 `LocalMachine\Root` 与 `LocalMachine\TrustedPublisher`，并以管理员执行 `bcdedit /set Testsigning on` 后重启，Secure Boot 必须关闭。
- 驱动加载失败、系统未开启测试签名或权限不足时，课堂防护与其它纯用户态功能不受影响。

## 输出与生成内容

| 路径 | 内容 | 是否保留 |
| --- | --- | --- |
| `Output/NeoJiYuTrainer-<显示版本>.exe` | 单文件程序，GUI 与 CLI 共用；默认只写 `WARNING` 及以上，GUI 可在设置页切到 `INFO` 或 `ERROR` | 保留用于运行和分发，旧版本号的删除 |
| `Output/NeoJiYuTrainer_Debug-<显示版本>.exe` | 同上，但日志从 `DEBUG` 起记录 | 保留，供排查问题使用，旧版本号的删除 |
| `Build/` | 全部生成物：两个变体的 PyInstaller 中间文件（`Release/`、`Debug/`）、打包资源（`Assets/`）、测试与截图临时目录（`TestData/`、`VerifyGuiData/`），以及驱动签名临时材料（`Signing/`） | 下次构建前整目录删除 |

整个 `Build/` 都是生成物：删除不影响已生成的 EXE，构建会按需重建；其中 `Assets/` 由 `Pack/Build.ps1` 生成，`Signing/` 由 `Pack/SignDriver.ps1` 重新签发测试证书并导出。`Build/`、`Output/` 与 `.venv/` 均由 `.gitignore` 排除，不提交 Git。构建前请关闭正在运行的同名程序。项目生成的是未签名 EXE，首次启动需数秒解压资源；EXE 只允许同时运行一个实例，再次启动会唤醒已有窗口。

### 构建前清理

`Pack/Build.ps1` 在正式构建前会自动运行 `Pack/CleanBuild.ps1`；需要单独预清理时运行：

```powershell
powershell -ExecutionPolicy Bypass -File ./Pack/CleanBuild.ps1

# 只预览清理目标，不删除文件
powershell -ExecutionPolicy Bypass -File ./Pack/CleanBuild.ps1 -WhatIf
```

清理脚本只接受包含 `Pack/Build.ps1` 与 `NeoJiYuTrainer/` 的项目根目录，并按下表删除固定目标。构建前请关闭正在运行的 EXE；若检测到项目旧 EXE 仍在运行，脚本会报错并中止构建。

| 清理目标 | 说明 |
| --- | --- |
| `Output/NeoJiYuTrainer*.exe` | 删除旧版与上一轮 EXE，构建完成后仅留下本轮选中变体的产物 |
| `Build/`（整个目录） | 一次性清除 PyInstaller 中间文件、生成资源、测试与截图临时目录、驱动签名临时材料；下次构建全部重建 |
| `Output/Data/Log/`（整个目录） | 清理 EXE 数据目录中的运行日志与崩溃报告 |
| `Data/Log/`（整个目录） | 清理源码运行目录中的运行日志与崩溃报告 |
| `.ruff_cache/`、`.pytest_cache/`、`.mypy_cache/`、`.coverage`、`htmlcov/` | 清除工具缓存与覆盖率结果 |
| `NeoJiYuTrainer/`、`Pack/`、`Scripts/`、`Tests/` 下的 `__pycache__/` | 清除源码字节码缓存，不遍历 `.venv/` |

**明确保留 `NeoJiYuTrainer.ini`、备注和其他运行数据**：脚本只删除上表列出的 `Log` 目录；`Data/` 里只有日志时连空目录一起删，否则保留数据目录，也不会递归清理 `Output/`。由于脚本会删除旧 EXE，不要在构建完成后再次运行；验证产生的截图、脚本与数据目录按下一节处理。需要干净的验证环境时改用临时数据目录（截图验证用 `Build/VerifyGuiData`）。

### 残留清理

测试、构建与截图验证结束后，把这次产生的临时东西清掉再提交。`Build/` 与 `Output/` 都由 `.gitignore` 排除，不留 Git 痕迹，但目录会越积越大——一次原生冒烟、一次界面截图、一次 EXE 试跑各留一份，很快就是几百兆。

| 清理对象 | 处理方式 |
| --- | --- |
| 一次性脚本（探针、批量替换、截图、临时校验） | 用完立即删除，不留到下一次改动 |
| `Build/` 整个目录 | 收尾时执行 `Pack/CleanBuild.ps1 -KeepExecutables`；目录里的一切都可由构建脚本重建，`-WhatIf` 可先预览 |
| `Data/` 与 `Output/Data/` | 同一个脚本只删其中的 `Log/`；目录里没有别的东西时连空目录一起删，免得项目根看起来像还有运行残留 |
| 工具缓存与字节码：`.ruff_cache/`、`.pytest_cache/`、`.coverage`、`__pycache__/` | 同上，由清理脚本统一删除 |

`Pack/Build.ps1` 在每次构建前会自动调用同一个脚本（不带 `-KeepExecutables`），把上一轮的 EXE 也一并删掉，避免两个版本的产物混在 `Output/`；收尾清理要保留最近一轮 EXE 用于冒烟，所以手动执行时加上 `-KeepExecutables`。

**保留**：`Output/Data/`（用户备注、设置与日志，任何时候都不删）。构建产物 `Output/*.exe` 保留最近一轮用于冒烟，下一轮构建前由清理脚本删除。`Build/Signing/` 里是导出的测试签名证书与 `signtool` 批处理，删掉后由 `Pack/SignDriver.ps1` 重新导出；证书本身在 `Cert:\CurrentUser\My`，不会被删除，指纹保持不变。

清理完毕用 `git status` 确认工作区只剩本次该提交的改动；被忽略的目录不会出现在里面，需要时用 `ls Build` 看一眼是否还有本次的临时文件。

## 体积控制

单文件程序把 Qt、Python 与依赖一起打包，任何一份多余的 DLL 都会直接进入分发包。`Pack/NeoJiYuTrainer.spec` 在 `a.binaries` 上做了一次过滤，规则集中在三个集合里：

| 集合 | 去掉的内容 | 为什么可以去掉 |
| --- | --- | --- |
| `QT_UNUSED_BINARIES` | 软件 OpenGL 渲染器 `opengl32sw.dll`、QML/Quick 运行时、`Qt6Pdf`、`Qt6OpenGL`、虚拟键盘 | 界面只用 Widgets，运行期不加载 QML、不显示 PDF，也不需要软件渲染兜底 |
| `QT_UNUSED_PLUGINS` | `qdirect2d`、`qminimal`、`qoffscreen`、`qpdf`、`qtiff`、`qwebp`、`qicns`、`qtga`、`qgif`、触摸与虚拟键盘插件 | 只用 `qwindows` 平台插件，图标与位图走 `qico`、`qsvg`、`qjpeg` |
| `ICU_UNUSED` | 构建机 PATH 上混进来的 ICU DLL | PySide6 使用 Windows 系统自带 ICU |

`_is_qt_translation` 另外滤掉 `PySide6/translations` 下的 `.qm`：Qt 自带翻译只有显式 `QTranslator` 加载才生效，界面用的是组件库自带的中文资源。过滤按文件名比对，Qt 翻译文件按所在目录判断。

改动这份清单前先确认运行期确实不加载：`pyi-archive_viewer -l Output/NeoJiYuTrainer-<显示版本>.exe` 看打进包里的文件，`pyi-archive_viewer -r -b` 看 Python 模块清单。裁剪后必须启动一次打包版界面，并跑 `-h`、`remote device -h`、`classroom student --list`，确认平台插件、图标与命令行都没坏。按当前清单，release 版约 38 MB。

## 运行数据

EXE 在其所在目录创建 `Data` 子文件夹，目录内容与不可写时的表现见[运行数据](../Usage/Gui.md#运行数据)。与构建相关的差异只有日志等级：正常版本默认从 `WARNING` 起记录，GUI 可在设置页选择 `INFO`、`WARNING` 或 `ERROR`，CLI 始终采用默认阈值；调试版本固定从 `DEBUG` 起记录。两个 EXE 放在同一目录时共用这个文件夹，调试版本产生的记录与正常版本写进同一份日志。该目录由 `.gitignore` 排除，源码运行时位于项目根目录。

- 日志包含毫秒时间、规范级别、线程、输出位置、功能分类、消息与异常详情，便于从用户环境回传排查。
- 只移动 EXE 而不移动该文件夹时，新位置按默认配置启动。
- 第一次关闭主窗口时会询问是否最小化到 Windows 系统托盘并保存选择，之后可在“设置”页修改，也可在“设置”页底部清除整个数据目录。
- EXE 所在目录不可写时，备注与日志保存失败并在界面提示，请改放到可写目录运行。

## Windows 11 26H2 兼容性

26H2（内部版本 26300）收紧了内核驱动与提权相关的默认策略。构建、分发与冒烟时按下面几条核对；程序不会自动改系统策略，失败时把原因写进日志与界面提示。

### Windows Driver Policy

- 26H2 内置 Windows Driver Policy。审核模式只记录事件，满足 250 小时累计使用与 3 次重启后自动转强制模式；强制模式下只放行 WHCP 认证签名驱动与微软允许列表里的旧驱动，自签名测试驱动会被拒绝加载。
- 查询当前状态（管理员 PowerShell，依据 Microsoft Support《The Windows Driver Policy》）：

```powershell
$eval = (citool -lp -json | ConvertFrom-Json).Policies | Where-Object { $_.PolicyID -eq "784c4414-79f4-4c32-a6a5-f0fb42a51d0d" }
$enforced = (citool -lp -json | ConvertFrom-Json).Policies | Where-Object { $_.PolicyID -eq "8F9CB695-5D48-48D6-A329-7202B44607E3" }
if ($enforced.IsEnforced -and $enforced.IsAuthorized) { "enforced" } elseif ($eval.IsEnforced -and $eval.IsAuthorized) { "audit" } else { "absent" }
```

- 被拦截时事件日志 `Microsoft-Windows-CodeIntegrity/Operational` 记录 3076（审核）或 3077（阻止），事件里的 Policy ID 对应上面两个 GUID。程序在驱动启动失败时会调用同一命令，把策略状态附在错误提示后。
- 测试环境需要临时关闭强制策略时，管理员执行 `CiTool.exe --remove-policy "{8F9CB695-5D48-48D6-A329-7202B44607E3}"` 后重启；没有 2026 年 7 月及以后更新的旧系统要先关闭 Secure Boot，从 EFI 分区删除同名 `.cip` 再恢复。关闭会降低系统安全性，只在可丢弃的测试机操作。
- 正式分发必须走 WHCP：EV 证书 + HLK 测试 + 硬件开发中心提交，由微软签名；测试签名只用于隔离环境。

### Memory Integrity（HVCI）

- HVCI 要求内核驱动只从不可执行池分配内存。驱动当前不做内核内存分配；后续新增分配必须使用 `NonPagedPoolNx` 或 `ExAllocatePool2(POOL_FLAG_NON_PAGED, ...)`。
- 冒烟：在开启“内存完整性”的 26H2 上加载驱动并执行一次内核强杀；驱动加载失败时先看设备管理器与 CodeIntegrity 事件，确认不是池类型或签名问题。

### Smart App Control 与 Administrator Protection

- Smart App Control 会拦截未签名应用及 PyInstaller 释放的 DLL/PYD。开启 SAC 的系统上双击 EXE 可能没有反应，事件查看器里能看到应用控制拦截；解决方式是给 EXE 与随包 PE 全量签名，或在测试机确认 SAC 状态后再决定是否关闭（关闭后通常需要重置系统才能重新开启）。
- Administrator Protection 用独立的管理员账户（SMAA）执行提权，标准用户与提权进程不再共享 `%TEMP%` 与用户目录。当前产品流程不包含隐藏提权助手，需要管理员权限的操作应直接以管理员身份运行；首次提权可能需要 Windows Hello/PIN。
- 单实例键按登录会话 ID（`ProcessIdToSessionId`）生成，同一交互会话里的 SMAA 提权实例与标准用户实例共用一个键；本地套接字使用 `OtherAccessOption`，让另一个账户也能唤醒已有窗口，跨会话仍按会话 ID 隔离。

### Qt 与界面

- 项目使用 PySide6 6.x 与 PySide6-Fluent-Widgets 1.11.3；26H2 尚未进入 Qt 官方 CI 矩阵，发布前在 26H2 实机冒烟：启动、切换全部页面、三种窗口材质、深浅主题、最大化/还原、多显示器与 150% 缩放。
- 亚克力由 `WindowEffect.py` 调用 qframelesswindow 的 `setAcrylicEffect`（`SetWindowCompositionAttribute` / `ACCENT_ENABLE_ACRYLICBLURBEHIND`）实现，配合玻璃区域；系统版本不满足时按设置回退纯色。运行期应用材质失败时函数返回 `False`，由调用方决定是否保持纯色，不额外写日志。

### 内核特征码

- 未导出例程定位只验证了 19041–26100 的 `ntoskrnl` 形态；26H2 是 26300，若序言变化，`PspTerminateThreadByPointer` 解析会失败。强杀仍先走进程句柄，只有句柄被拒绝时才依赖线程路径；线程路径不可用或漏扫时以失败结束，Python 侧 `kernel_kill` 得到失败结果。排查时用 DebugView 或 WinDbg 查看 `JiyuGuard:` 开头的输出。
- 新增系统版本时先在虚拟机确认特征码解析成功，再更新 `UnExp.c` 的注释与测试矩阵。



## 工作流

工作流分为三层，版本号规则见[版本规范](Versioning.md)：

| 文件 | 名称 | 触发 | 用途 |
| --- | --- | --- | --- |
| `Build.yml` | `Build` | 被下面两个工作流调用 | 复用打包流程：解析版本号、跑验证检查、构建并上传资产 |
| `NightlyBuild.yml` | `Nightly Build` | 推送到 `main` 且改动影响产物，或手动运行 | 构建 nightly 并滚动更新 `nightly` 预发布 |
| `Release.yml` | `Release` | 仅在 Actions 页面手动运行 | 构建正式版并创建 `vX.Y.Z` 正式发布 |

`Build.yml` 通过 `channel` 输入决定版本号：`stable` 使用源码版本，`nightly` 追加 `-nightly.YYYYMMDD`（UTC 日期）；版本号只来自 `NeoJiYuTrainer/Shared/Version.py`，没有覆盖输入。nightly 另有一个显示版本，由基础版本号加 7 位提交哈希拼成（例如 `0.1.0-1a8ede3`），产物文件名、EXE 版本资源与界面都用它；发布说明的标题与 `Version:` 行使用带日期的版本号，nightly 标签固定为 `nightly`，正式版标签为 `vX.Y.Z`。`Pack/Build.ps1` 收到的 `-Commit` 由工作流传入；本地手工构建不传时脚本自己取当前提交的前 7 位，产物名因此也带哈希；正式版工作流传 `-Commit ""` 表示不要哈希。

nightly 会在本次推送范围内回查，取最新一条改动构建路径的提交并 `git checkout` 作为构建提交；产物、显示版本哈希、nightly 标签与 `Commits` 都指向它，推送 tip 上的纯文档提交不会进入本次构建。各通道的标签、资产命名与发布规则以[版本规范](Versioning.md#发布通道)为准，本节只说明构建与工作流机制。

### Nightly Build

- 推送到 `main` 时按改动路径决定是否运行：只有 `NeoJiYuTrainer/`、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/`、`NeoJiYuTrainerUI/`、`Pack/`、`Scripts/`、`requirements.txt` 或工作流文件本身发生变化才会触发，纯文档与测试改动不会重新编译 EXE。
- 也可在 Actions 页面选择该工作流并点击 `Run workflow` 手动运行，手动运行需选择 `main` 分支才会发布；手动运行不受路径过滤限制。
- 工作流文件首次进入默认分支后，Actions 页面才会显示手动运行入口。
- 在 `windows-latest` 上使用 Python 3.14 安装依赖、执行离线检查（见[验证](Contributing.md#验证)）并运行 `Pack/Build.ps1 -Clean`；构建脚本直接产出 `Output/NeoJiYuTrainer-<显示版本>.exe` 与对应的调试版本，工作流再据此准备 `dist/` 下的资产。
- 构建成功后更新标签为 `nightly`、标题为 `Nightly Build <版本>` 的预发布版本，资产只有两个：`NeoJiYuTrainer-<显示版本>.exe` 与 `NeoJiYuTrainer_Debug-<显示版本>.exe`，显示版本是基础版本号加提交哈希（如 `0.1.0-1a8ede3`）。不再发布固定名副本，避免每次推送都在发布页额外保留两个文件（GUI 与 CLI 共用同一个 EXE，调试版只差日志等级）。
- 发布说明包含版本号、构建时间、工作流运行记录、两个资产的 SHA256，`Commits` 章节只列出本次构建对应的那条提交。
- 路径过滤按整个推送的 `before..head` 判定，因此把文档提交与代码提交一起推送时仍会构建；实际构建内容以回查选出的构建提交为准。
- 同一天内重复构建不新建发布：先比对现有 `nightly` 预发布的标题是否含本次的日期后缀，相同就原地更新资产与说明，标签名 `nightly` 与下载地址 `https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly` 保持不变；标签会移到本次构建提交，保证资产与标签一致。
- 只有日期变了（例如旧的是 `-nightly.20261103`、新的是 `-nightly.20261104`）才删除旧预发布与 `nightly` 标签再重新创建，保证每天最多一次新的发布通知，不让关注者的动态被每次推送刷屏。
- 日期由 `Build.yml` 解析版本时按 UTC 生成，只用于发布标题、说明与同日判断；产物内版本只有基础版本号加提交哈希，构建时间另记在 `build_time.txt`（构建机本地时间）。
- 资产名带提交哈希，每次构建都是新名字；复用当天的预发布时先以 `overwrite_files: true` 发布本次两个文件，再由 Prune 步骤删除不属于本次构建的旧资产；跨天则先删除旧预发布与 `nightly` 标签再重建。资产始终是两个文件。
- 使用 `nightly-build` 并发组，新的运行会取消尚未完成的旧运行。

### Release

- 只支持手动触发，不随推送自动运行；不会自动递增版本号，需先修改 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__` 并提交。
- 发布前校验版本号与源码一致、正式版不带预发布后缀、标签 `vX.Y.Z` 尚不存在，任一不满足即失败。
- 资产为固定名 `NeoJiYuTrainer.exe` 与 `NeoJiYuTrainer_Debug.exe`，另附版本号副本 `NeoJiYuTrainer-X.Y.Z.exe` 与 `NeoJiYuTrainer_Debug-X.Y.Z.exe`；同一文件同时提供 GUI 与 CLI。固定名与版本号副本由工作流从构建脚本产出的带版本号文件复制而来，本地 `Output/` 里只有带版本号的那一份。正式版的产物体内不带提交哈希，工作流以 `-Commit ""` 显式关闭，nightly 则传当前提交哈希。
- 发布说明的 `Changes` 章节列出上一个 `v*` 标签以来的提交标题；`make_latest: true` 使正式版成为最新版本，nightly 不受影响。
- 可选择以草稿（`draft`）创建，确认后再在 Releases 页面发布；`overwrite_files: false` 保证不会覆盖已发布资产。
- 使用 `release` 并发组且不取消进行中的运行，避免两次发布互相干扰。

两个发布工作流都使用 `GITHUB_TOKEN`，仓库需允许 Actions 写入内容；发布步骤返回 403 时，在 `Settings > Actions > General > Workflow permissions` 中允许读写权限。

## 验证

验证按改动范围选择，完整规则、命令与残留清理见[开发与提交规范](Contributing.md#验证)。与构建相关的硬要求：改动 `NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/`、`Pack/`、`Scripts/` 或依赖清单后必须实际构建，并用产出的 EXE 冒烟——`Output\NeoJiYuTrainer-<显示版本>.exe --version`、`-h`，再打开一次图形界面确认平台插件、图标与命令行都没坏。

没有第二台测试设备时，可另外运行本机 IP 自测：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
```

驱动真实内核冒烟只在开启测试签名、关闭 Secure Boot 的隔离 Windows 机器上以管理员运行：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestDriver.py
```

脚本会安装驱动、验证自保护与内核强杀（含创建时间校验）后卸载；Secure Boot 开启或未开启测试签名时脚本直接拒绝运行，不会改系统设置。

生成的 EXE 无参数时打开图形界面，带参数时运行命令行模式；两种模式都无需安装 Python。EXE 打包为窗口化子系统（`console=False`），双击启动不会出现控制台窗口；带参数运行时由 `NeoJiYuTrainer/Start/Service.py` 调用 `NeoJiYuTrainer/Start/Console.py` 的 `_show_cli_console()` 把标准流接回调用方的终端：先尝试挂到父进程的控制台并重开 `CONOUT$`/`CONIN$`，仍拿不到标准流时再沿用调用方传入的句柄（命令提示符的控制台句柄、Windows Terminal 的伪控制台管道、重定向到的文件），任何情况下都不新建控制台窗口；确实拿不到终端时丢弃输出，命令本身照常执行。因此从终端启动不会阻塞提示符，需要等待命令结束时用 `start /wait`。EXE 不强制请求管理员权限；启动学生端交给 `ShellExecute`，是否弹 UAC 由学生端自身的程序清单决定；结束学生端等需要管理员权限的操作不再自动拉起隐藏助手，普通权限失败时提示以管理员身份重试。
