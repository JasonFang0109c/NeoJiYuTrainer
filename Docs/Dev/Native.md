# 原生构建

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [兼容性](Compatibility.md) 丨 [项目结构](Structure.md) 丨 [代码风格](Style.md#cc-原生代码)

仓库已包含三个原生项目的预编译文件。修改原生源码后，才需要在 Windows 容器 `jiyu-native` 内重建对应项目。产物清单见[内置原生 DLL](../../NeoJiYuTrainer/Resources/Native/README.md)。

## 原生构建容器

| 文件 | 作用 |
| --- | --- |
| `Pack/Native/Dockerfile.native` | 基于 `servercore:ltsc2022` 的编译器镜像 `jiyu/native-build:ltsc2022` |
| `compose.yaml` | 固定容器名 `jiyu-native`、Hyper-V 隔离、6 GB 内存、4 核，仓库根挂到 `C:\src` |
| `.dockerignore` | 只放行 `Pack/Native/Dockerfile.native`，不把 `.venv/`、`Output/`、`Build/` 传给 Docker |

用 `docker info` 确认 `OSType` 为 `windows`。若当前为 Linux 模式，在 Docker Desktop 托盘菜单选择 “Switch to Windows containers”。

镜像包含 VS Build Tools（MSVC 小版本随安装器）、Windows 11 SDK 10.0.26100、clang-format 18.1.8 和 Rust 1.100.1。Rust 安装在 `C:\Rust`，包含 x64、x86 MSVC 目标及 rustfmt、clippy。

首次使用或改动 Dockerfile 后重建镜像（约 15–20 分钟，主要是下载 VS Build Tools）：

```powershell
$env:DOCKER_BUILDKIT='0'
docker build --isolation hyperv -t jiyu/native-build:ltsc2022 -f Pack/Native/Dockerfile.native .
docker compose up -d
```

- Rust 官方分发源较慢时，可在镜像构建参数中加 `--build-arg RUSTUP_DIST_SERVER=https://rsproxy.cn`。
- 两个 Rust 工程的 `Cargo.lock` 都锁定 [windows](https://crates.io/crates/windows) 0.101.0 和 [parking_lot](https://crates.io/crates/parking_lot) 0.13.0。网络库还使用 [httparse](https://crates.io/crates/httparse) 1.10.1 解析 HTTP 请求。
- 各项目的 `.cargo/config.toml` 配置静态 CRT 和 rsproxy 稀疏镜像。改回 crates.io 时，移除 `[source.crates-io]` 替换段，构建仍用 `--locked`。
- 首次编译 `windows` 绑定较慢。两个 Rust 项目的 Cargo 中间产物持久缓存于容器内 `C:\work\cache\<项目>\target`；每次构建由 `Pack/Native/BuildCommon.ps1` 复制源码到 `C:\work`（排除宿主机 `target/`，避免挂载目录残留不完整编译产物），仅重编改动过的代码。容器重建（改 `Dockerfile.native` 或 `compose.yaml`、`docker compose down` 等）会清空缓存并全量重编一次，也可手动删除该目录。

检查容器工具（应输出 `True` 或版本号）：

```powershell
docker exec jiyu-native powershell -NoProfile -Command "Test-Path 'C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat'"
docker exec jiyu-native clang-format --version
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\rustc.exe' --version"
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\rustfmt.exe' --version"
docker exec jiyu-native powershell -NoProfile -Command "& 'C:\Rust\cargo\bin\cargo.exe' clippy --version"
```

Python 和入口脚本在宿主机运行。修改 Dockerfile 时注意两点。

- `RUN` 拼接命令时可能丢失双引号。PowerShell 字符串用单引号，拼接时写成 `'…' + $var`。
- VS 安装器 `setup.exe` 不接受 `--log`，传入会返回退出码 87。引导日志位于容器内的 `%TEMP%\dd_bootstrapper_*.log`。

## 原生项目构建

| 项目 | 重建命令（容器启动后） | 产物与同步位置 |
| --- | --- | --- |
| `NeoJiYuTrainerHooks/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHooks\Build.ps1` | `Build/Native/Hooks/GuardX64.dll`、`GuardX86.dll` → `Resources/Native/` |
| `NeoJiYuTrainerNet/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerNet\Build.ps1` | `Build/Native/Net/NeoJiYuTrainerNetX64.dll`、`X86.dll` → `Resources/Native/` |
| `NeoJiYuTrainerHost/` | `powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHost\Build.ps1` | `Build/Native/NeoJiYuTrainerHost/` 下 `NeoJiYuTrainerHostX64.dll`、`X86.dll`、`NeoJiYuTrainerInject32.exe` → `Resources/Native/` |

容器运行后，可依次执行三个项目的 `Build.ps1`。`Pack/Native/BuildCommon.ps1` 统一检查容器、复制源码、执行双架构构建并同步产物。表中的 `Resources/Native/` 位于 `NeoJiYuTrainer/` 下。

### 各项目要点

- **课堂防护 `NeoJiYuTrainerHooks/`**：`Src/Hooks.cpp` 负责注入自检、策略、42 个钩子、状态窗、失联处理与远程命令确认；`Src/Menu.cpp` 负责广播窗口右键菜单与布局；`Src/Policy.h`、`Src/Status.h`、`Src/Remote.h` 定义共享内存协议。`DllMain` 只做最小初始化，不在加载器锁内加载组件或安装钩子；宿主与 Python 在 `LoadLibrary` 返回后显式调用 `JiyuGuardInstall`，外部调用方也需按此顺序调用。状态窗线程异步创建，安装/卸载由生命周期锁串行；模块身份共享内存记录活动副本基址，桌面端只认该基址对应的模块。`JiyuGuardInstall` 按映像名自检（`StudentMain.exe`/`StudentMain64.exe` 及可选 `MasterHelper.exe`/`ProcHelper64.exe`，同目录需有 `LibTDMaster.dll`，学生端还要求该模块已加载）。自检拒绝时同步向宿主发送 `hkb:wtf`，不留下后台通知线程。卸载正常不 `FreeLibrary`，状态共享内存以 `reserved` 高位标记部分卸载失败后的残留状态，并保留策略位与残留钩子位供重试；宿主只有确认状态区已失效、状态窗和窗口线程都已退出才判定清理完成，失败时保留状态并报告错误。
- 防护日志由 `Hooks.cpp` 写入 `Data/Log/Guard-<pid>.jsonl`，独占同名 `.lock` 侧车文件锁后再写和轮转；发布版默认从 `INFO` 起，并读取共享 `[JTSettings] LogLevel`。官方 `_debug.exe` 主程序运行时防护记录启用 `DEBUG`。状态窗口原有纯文本显示与 JSONL 磁盘记录分开。
- **网络库 `NeoJiYuTrainerNet/`**：Rust 实现 UDP 批量发送、逐目标送达判定与 ARP 扫描（`Src/Network/JyUdpAttack.rs`；快速路径向目标发 UDP 触发 ARP 解析并轮询系统 ARP 缓存，发现主机即回调，超时约 1.2 秒；UDP/缓存不可用时回退并发 SendARP）、脚本/文件 HTTP 服务（`Src/Server/HttpServer.rs`，请求行/头由 `httparse` 解析）、反弹终端 TCP 会话（`Src/Server/ShellServer.rs`）、Winsock/IP Helper 封装（`Src/Network/NetUtils.rs`）、目标解析/扫描范围/本机地址/ICMP 可达性（`Src/Network/NetAux.rs`）与 JSONL 文件日志（`Src/Common/Logger.rs` → `Log/Net-<pid>.jsonl`，5 MiB 轮转五份；UDP 批量与跟踪发送在结束时按目标聚合记录失败次数、末次 WSA 错误与状态，热路径不逐包写盘），`Src/JiYuNetApi.rs` 做 C ABI 导出（`JiyuNetVersion`、`JiyuNetSendBatch`、`JiyuNetSendTracked`、`JiyuNetScanARP`、`JiyuNetScanARPEx`、`JiyuNetLogFormatVersion`、`JiyuNetSetLogLevel`、`JiyuNetSetLogPath`、`JiyuNetNormalizeListenIpv4`、`JiyuNetTargetCount`、`JiyuNetTargetEnumerate`、`JiyuNetExpandRange`、`JiyuNetDetectLocalIp`、`JiyuNetPingHosts` 与 `JiyuScriptServer*`、`JiyuFileServer*`、`JiyuShellServer*`）。Python 通过 `System/Net/Native.py` 调用；缺 DLL 时消息/命令/设备的送达探测发送与脚本/文件/终端托管服务有纯 Python 回退，文件传送的 UDP 下发仍走普通 `Udp.send`，与 ARP 扫描一样缺少原生库时直接报错。x86 新构建导出无修饰，旧 DLL 的 `_Name@N` 自动回退解析。
- **宿主 `NeoJiYuTrainerHost/`**：Rust 实现无界面宿主（`Src/App.rs`）、课堂助手状态机（`Src/TrainerWorker.rs`）、32 位注入/卸载/导出调用器（`Src/Inject32.rs`）、消息认证通道（`Src/MsgCenter.rs`）、导出解析（`Src/GuardPe.rs`）、JSONL 文件日志（`Src/Logger.rs` → `Log/Host-<pid>.jsonl`，5 MiB 轮转五份；使用 `DEBUG`/`INFO`/`WARNING`/`ERROR`，等级由共享日志设置决定；宿主未收到显式数据目录时默认使用主程序所在目录下的 `Data/`）与 C ABI（`Src/JiYuApi.rs` 及新增 `Src/JiYuSystemApi.rs`）。新增系统导出承载：管理员检测与命名特权（`PrivilegeHlp.rs`）、进程枚举/路径/创建时间/结束与窗口关闭（`ProcessHlp.rs`）、IP Helper 端口表（`PortsHlp.rs`）、课堂防护策略/远程命令/心跳/状态/认证共享内存与模块身份（`GuardChannel.rs`）、防护状态窗口查找/发送方隐藏窗口/认证消息（`GuardMessage.rs`）、远程进程注入、导出解析与模块/线程枚举（`GuardRemote.rs`、`GuardPe.rs`）、注册表清理（`RegHlp.rs`）；常用 Win32 调用（句柄关闭、等待、进程与模块查询、窗口查询等）集中由 `WinHlp.rs` 做安全封装。宿主仍是课堂防护唯一注入方：64 位目标远程 `LoadLibraryW`，32 位交给 `Inject32.exe`，加载后均远程调用 `JiyuGuardInstall` 完成安装；`JiyuClassroomInject` 手动注入，`JiyuClassroomUnloadVirus` 走 `hk:ckend` 卸载并保留模块映射（状态窗拒绝消息时改用直接远程调用 `JiyuGuardUninstall` 兜底），再次启用时再次远程调用 `JiyuGuardInstall`（`GuardPe` 解析 RVA / `Inject32 --call`）；`JiyuClassroomHostBye` 供一次性命令行解除托管。用户态自保护启用时宿主还会按设置向助手进程注入只含自保护钩子的防护副本，权限不足打不开的助手进程会跳过并记录一次警告；`JiyuProcessIsCritical` 查询 `ProcessBreakOnTermination` 并在查询失败时按关键进程名单兜底，`JiyuProcessTerminateInjected` 通过远程线程/NtCreateThreadEx/APC 调用 `RtlExitUserProcess` 作为结束失败兜底（32 位由 `Inject32 --exit` 处理）。既有课堂助手 x86 导出保留 `_Name@N` 修饰名，新系统导出使用无修饰符号。缺少 Host DLL 或 `Inject32.exe` 时课堂助手、系统适配与 32 位防护注入不可用。Python 侧 `System/Windows/Native.py` 是唯一调用新增系统导出的薄绑定。
