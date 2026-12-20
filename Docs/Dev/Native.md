# 原生构建与驱动

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [兼容性](Compatibility.md) 丨 [项目结构](Structure.md) 丨 [代码风格](Style.md#cc-原生代码)

四个原生项目（`NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/`）只在 Windows 容器 `jiyu-native` 内编译；宿主机不装 Rust、MSVC、Windows SDK 或 WDK。仓库已提交编译好的 DLL、注入器与驱动，只改 Python 与界面时无需执行本页命令；改动原生源码后按对应 `Build.ps1` 重建并同步到 `NeoJiYuTrainer/Resources/Native/`。

## 原生构建容器

| 文件 | 作用 |
| --- | --- |
| `Pack/Native/Dockerfile.native` | 编译器镜像 `jiyu/native-build:ltsc2022`（基于 `servercore:ltsc2022`）：VS Build Tools（MSVC 工具集跟随安装器版本，不固定小版本；Windows 11 SDK 10.0.26100）、固定版本 `clang-format` 18.1.8、WDK 10.0.26100（解压到 `C:\wdk`）、Rust 1.100.1（`C:\Rust`，含 x64/x86 MSVC 目标、rustfmt、clippy） |
| `compose.yaml` | 固定容器名 `jiyu-native`、Hyper-V 隔离、6 GB 内存、4 核，仓库根挂到 `C:\src` |
| `.dockerignore` | 只放行 `Pack/Native/Dockerfile.native`，不把 `.venv/`、`Output/`、`Build/` 传给 Docker |

前置条件：Docker Desktop 已安装并切到 Windows 容器模式（托盘右键可见 “Switch to Windows containers”），`docker info` 的 `OSType` 为 `windows`；Linux 容器跑不了该镜像。

首次使用或改动 Dockerfile 后重建镜像（约 15–20 分钟，主要是下载 VS Build Tools）：

```powershell
$env:DOCKER_BUILDKIT='0'
docker build --isolation hyperv -t jiyu/native-build:ltsc2022 -f Pack/Native/Dockerfile.native .
docker compose up -d
```

访问 Rust 官方分发源较慢时可加 `--build-arg RUSTUP_DIST_SERVER=https://rsproxy.cn`。两个 Rust 工程由 `Cargo.lock` 锁定 [windows-sys](https://crates.io/crates/windows-sys)（0.101.0）与 [parking_lot](https://crates.io/crates/parking_lot)（0.13.0），网络库另用 [httparse](https://crates.io/crates/httparse)（1.10.1）解析 HTTP 请求；各自 `.cargo/config.toml` 配置静态 CRT 与 rsproxy 稀疏镜像；如需官方 crates.io，删除其中的 `[source.crates-io]` 替换段即可，`--locked` 构建不变。

检查容器工具（应输出 `True` 或版本号）：

```powershell
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat'"
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\wdk\c\Include\10.0.26100.0\km\ntifs.h'"
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x86\signtool.exe'"
docker exec jiyu-native clang-format --version
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\rustc.exe' --version"
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\rustfmt.exe' --version"
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\cargo.exe' clippy --version"
```

镜像里没有 Python，Python 代码始终在宿主机运行。修改 Dockerfile 的两条注意事项：PowerShell 一律用单引号（Docker 拼接 `RUN` 会吃掉双引号，需要拼字符串写 `'…' + $var`）；不要给 VS 安装器加 `--log`（`setup.exe` 不认该参数，会以退出码 87 结束，引导日志在容器 `%TEMP%\dd_bootstrapper_*.log`）。

重建原生构建镜像后，只清理本项目产生的旧版镜像与 `<none>` 悬空中间镜像；删除前核对镜像来源与容器引用，不清理其他项目镜像或运行中容器占用的镜像。

## 原生项目构建

| 项目 | 重建命令（容器启动后） | 产物与同步位置 |
| --- | --- | --- |
| `NeoJiYuTrainerHooks/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHooks\Build.ps1` | `Build/Native/Hooks/GuardX64.dll`、`GuardX86.dll` → `Resources/Native/` |
| `NeoJiYuTrainerNet/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerNet\Build.ps1` | `Build/Native/Net/NeoJiYuTrainerNetX64.dll`、`X86.dll` → `Resources/Native/` |
| `NeoJiYuTrainerHost/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHost\Build.ps1` | `Build/Native/NeoJiYuTrainerHost/` 下 `NeoJiYuTrainerHostX64.dll`、`X86.dll`、`NeoJiYuTrainerInject32.exe` → `Resources/Native/` |
| `NeoJiYuTrainerDriver/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerDriver\Build.ps1`（加 `-SkipSign` 可只编译） | `Build/Native/Driver/JiYuGuardDriver.sys` 与 `Resources/Native/Driver/JiYuGuardDriver.sys`、`.sha256` |

批量重建可依次执行四个 `Build.ps1`；脚本都把源码拷进容器 `C:\work\<project>` 并调用各自 `Build.bat`，需要容器处于运行状态。模块职责与接口细节见[项目结构](Structure.md)和各项目 `README.md`。

### 各项目要点

- **课堂防护 `NeoJiYuTrainerHooks/`**：`Src/Hooks.cpp` 负责注入自检、策略、39 个钩子、状态窗、失联处理与远程命令确认；`Src/Menu.cpp` 负责广播窗口右键菜单与布局；`Src/Policy.h`、`Src/Status.h`、`Src/Remote.h` 定义共享内存协议。状态窗线程异步创建，安装/卸载由生命周期锁串行；模块身份共享内存记录活动副本基址，桌面端只认该基址对应的模块。`JiyuGuardInstall` 按映像名自检（`StudentMain.exe`/`StudentMain64.exe` 及可选 `MasterHelper.exe`/`ProcHelper64.exe`，同目录需有 `LibTDMaster.dll`，学生端还要求该模块已加载）。卸载正常不 `FreeLibrary`，状态共享内存以 `reserved` 高位标记部分卸载失败后的残留状态，并保留策略位与残留钩子位供重试；宿主只有确认状态区已失效、状态窗和窗口线程都已退出才判定清理完成，失败时保留状态并报告错误。
- **网络库 `NeoJiYuTrainerNet/`**：Rust 实现 UDP 批量发送、逐目标送达判定与 ARP 扫描（`Src/Network/JyUdpAttack.rs`；快速路径向目标发 UDP 触发 ARP 解析并轮询系统 ARP 缓存，发现主机即回调，超时约 1.2 秒；UDP/缓存不可用时回退并发 SendARP）、脚本/文件 HTTP 服务（`Src/Server/HttpServer.rs`，请求行/头由 `httparse` 解析）、反弹终端 TCP 会话（`Src/Server/ShellServer.rs`）、Winsock/IP Helper 封装（`Src/Network/NetUtils.rs`）、目标解析/扫描范围/本机地址/ICMP 可达性（`Src/Network/NetAux.rs`）与文件日志（`Src/Common/Logger.rs` → `Log/Net.log`，5 MB 轮转五份；UDP 批量与跟踪发送在结束时按目标聚合记录失败次数、末次 WSA 错误与状态，热路径不逐包写盘），`Src/JiYuNetApi.rs` 做 C ABI 导出（`JiyuNetVersion`、`JiyuNetSendBatch`、`JiyuNetSendTracked`、`JiyuNetScanARP`、`JiyuNetScanARPEx`、`JiyuNetSetLogPath`、`JiyuNetNormalizeListenIpv4`、`JiyuNetTargetCount`、`JiyuNetTargetEnumerate`、`JiyuNetExpandRange`、`JiyuNetDetectLocalIp`、`JiyuNetPingHosts` 与 `JiyuScriptServer*`、`JiyuFileServer*`、`JiyuShellServer*`）。Python 通过 `System/Net/Native.py` 调用；缺 DLL 时消息/文件/脚本/终端有纯 Python 回退，普通 `Udp.send` 与 ARP 扫描没有回退会直接报错。x86 新构建导出无修饰，旧 DLL 的 `_Name@N` 自动回退解析。
- **宿主 `NeoJiYuTrainerHost/`**：Rust 实现无界面宿主（`Src/App.rs`）、课堂助手状态机（`Src/TrainerWorker.rs`）、32 位注入/卸载/导出调用器（`Src/Inject32.rs`）、消息认证通道（`Src/MsgCenter.rs`）、导出解析（`Src/PeHelper.rs`）、分级文件日志（`Src/Logger.rs` → `Log/Host.log`，`[日期 时间] [D|I|W|E]`，5 MB 轮转五份）与 C ABI（`Src/JiYuApi.rs` 及新增 `Src/JiYuSystemApi.rs`）。新增系统导出承载：管理员检测与命名特权（`PrivilegeHlp.rs`）、进程枚举/路径/创建时间/结束与窗口关闭（`ProcessHlp.rs`）、IP Helper 端口表（`PortsHlp.rs`）、课堂防护策略/远程命令/心跳/状态/认证共享内存与模块身份（`GuardChannel.rs`）、防护状态窗口查找/发送方隐藏窗口/认证消息（`GuardMessage.rs`）、远程进程注入、导出解析与模块/线程枚举（`GuardRemote.rs`、`GuardPe.rs`）、驱动服务（直接调用 SCM API，不再派生 `sc.exe`）/注册表清理/设备 IOCTL（`DriverHlp.rs`）。宿主仍是课堂防护唯一注入方：64 位目标远程 `LoadLibraryW`，32 位交给 `Inject32.exe`；`JiyuClassroomInject` 手动注入，`JiyuClassroomUnloadVirus` 走 `hk:ckend` 卸载并保留模块映射，再次启用时远程调用 `JiyuGuardInstall`（`PeHelper` 解析 RVA / `Inject32 --call`）；`JiyuClassroomHostBye` 供一次性命令行解除托管。既有课堂助手 x86 导出保留 `_Name@N` 修饰名，新系统导出使用无修饰符号；上游 `JiyuDriver*` 内核控制接口与 `JiyuKernelKill` 仍不提供。缺少 Host DLL 或 `Inject32.exe` 时课堂助手、系统适配与 32 位防护注入不可用。Python 侧 `System/Windows/Native.py` 是唯一调用新增系统导出的薄绑定。
- **可选驱动 `NeoJiYuTrainerDriver/`**：旧式内核驱动（`Src/Driver.c`、`Src/Protect.c`、`Src/Monitor.c`、`Src/UnExp.c`、`Src/IoCtl.h`），日志通过 `DbgPrintEx(DPFLTR_IHVDRIVER_ID, ...)` 分 `[E]/[W]/[I]/[D]` 输出（默认只显示错误级，其余用 DebugView/WinDbg 配置 Debug Print Filter），只保留本项目 `0x800–0x804` 五个 IOCTL；保护表按“PID + 创建时间”匹配，只允许登记/移除自身进程；强杀先走最小权限句柄，被拒后逐线程终止，拒绝 PID 4 与关键系统进程。`Build.ps1` 编译后调用 `Pack/Driver/SignDriver.ps1` 签名并更新哈希清单；默认 `-SkipSign` 不更新清单。

### 驱动签名与校验

- 打包前 `Pack/Driver/VerifyDriver.ps1`（由 `Pack/Build.ps1` 自动调用）校验随包 SYS：PE 为 x64、Authenticode 状态为 `Valid`（构建机未信任测试证书时允许 `UnknownError` 且签名者为 `CN=JiYuGuard Test`）、SHA256 与同目录 `.sha256` 清单一致；任一项失败则终止打包，不重编驱动。
- 手动签名执行 `powershell -ExecutionPolicy Bypass -File .\Pack\Driver\SignDriver.ps1`：复用或新建 `Cert:\CurrentUser\My` 的 `CN=JiYuGuard Test` 代码签名证书，导出 `Build/Signing/JiYuGuardTest.pfx`/`.cer`，通过容器内 x86 `signtool.exe` 签名并写回 `.sha256` 清单。删除 `Build/` 只丢失导出的 pfx/cer，证书仍在证书库。
- 目标机器加载测试签名驱动需管理员将 `Build/Signing/JiYuGuardTest.cer` 导入 `LocalMachine\Root` 与 `LocalMachine\TrustedPublisher`，并执行 `bcdedit /set Testsigning on` 后重启；Secure Boot 必须关闭。
- 驱动为可选组件，加载失败或权限不足不影响课堂防护等用户态功能；Windows 11 26H2 策略、HVCI 与 Secure Boot 前提见[兼容性说明](Compatibility.md)。
