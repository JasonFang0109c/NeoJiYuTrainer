# 项目结构

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [原生构建](Native.md) 丨 [版本规范](Versioning.md) 丨 [代码风格](Style.md) 丨 [界面规范](Interface.md)

仓库按六个一级项目划分：Python 核心包 `NeoJiYuTrainer/`、原生宿主 `NeoJiYuTrainerHost/`、原生课堂防护 `NeoJiYuTrainerHooks/`、原生网络库 `NeoJiYuTrainerNet/`、可选内核驱动 `NeoJiYuTrainerDriver/`、PySide6 界面 `NeoJiYuTrainerUI/`；打包、测试与文档分别独立。核心包不导入 Qt，界面只调用核心服务；无参数启动时由 `Start/Service.py` 延迟导入 `NeoJiYuTrainerUI/Gui/Application.py`，Qt 装配集中在界面项目。`NeoJiYuTrainerUI/` 与整体图形界面 EXE 按 GPL-3.0-or-later 分发，其余代码模块目录内带各自 MIT `LICENSE`，完整说明见首页[许可证](../../README.md#许可证)。原生项目各自独立构建，详见[原生构建](Native.md)。

## 目录与主要文件

常规包内的 `__init__.py` 省略。

```text
NeoJiYuTrainer/
|-- .github/workflows/{Build,NightlyBuild,Release}.yml   # 构建与发布，见 Workflows.md
|-- README.md / AGENTS.md / LICENSE / .gitmessage
|-- pyproject.toml / uv.lock / .python-version
|-- compose.yaml / .dockerignore / .clang-format
|-- NeoJiYuTrainer/                    # Python 核心包：业务、报文、系统适配、公共基础
|   |-- __main__.py                    # python -m NeoJiYuTrainer 与 PyInstaller 入口
|   |-- Start/{Service,CliEntry,StartupNotice,Parser,Cli,Console}.py   # 完整/纯 CLI 入口、启动提示、解析器与命令分发、终端接管
|   |-- Features/                      # 按功能划分，不依赖 Qt，每个功能按需含 Data/Service/Cli/Native
|   |   |-- Classroom/                 # 窗口修复、课堂防护、密码（Native.py 调宿主）
|   |   |-- Student/                   # 本机学生端查找与启停
|   |   |-- Send/                      # 发送公共参数、校验、报文准备与协调
|   |   |-- Message/、Command/、Device/、Files/、Shell/、Scan/、Names/
|   |   |-- Logs/                      # 日志实体、等级与只读命令
|   |   |-- Debug/                     # 调试命令定义与执行
|   |   `-- Settings/                  # 设置键、默认值与存储
|   |-- Packets/{Constants,Codec,BlueScreen,Elevated}.py  # 报文常量、编解码与分片、远程执行载荷
|   |-- System/
|   |   |-- Net/{Data,Targets,Local,Reachability,Scanner,Native,Udp}.py  # 目标解析、出口地址、探测与 UDP；算法在 Net Rust 库，脚本仅薄包装
|   |   `-- Windows/
|   |       |-- {Guard,DriverLoader,Ports,Hotkey,Native}.py  # 原生操作经 Native 转发给 Host Rust 库
|   |       `-- Process/{Command,Process,Privileges,Relaunch}.py  # 进程、权限、启动与命令适配
|   |-- Shared/
|   |   |-- {HttpServer,Crash,Settings,Paths,Resources,Version,BuildInfo,BuildVariant,NativeLoader}.py
|   |   `-- Logs/{Cli,Levels,Rotation,Runtime}.py   # 无 Qt 命令行日志、等级、5 MiB 轮转与运行日志出口
|   `-- Resources/
|       |-- Icons/App.ico、App-{16,20,24,32,40,48,64,96,128,256,512,1024}.png
|       `-- Native/                    # 随包 DLL、注入器、SYS、许可证与 README.md；Driver/ 放驱动与 .sha256
|-- NeoJiYuTrainerHooks/               # 课堂防护与广播窗口菜单 DLL（C++，独立构建）
|   |-- Src/{Hooks,Menu}.cpp / {Menu,NeoJiYuTrainerHooks,Policy,Remote,Status}.h
|   `-- Mhook/、DisasmLib/             # 第三方源码保持原目录名
|-- NeoJiYuTrainerHost/                # 无界面宿主（Rust crate，产物 NeoJiYuTrainerHostX64/X86.dll、NeoJiYuTrainerInject32.exe）
|   |-- Src/{App,AppPublic,Inject32,JiYuApi,JiYuSystemApi,PeHelper,TrainerWorker,Logger,MsgCenter}.rs
|   |-- Src/{DriverHlp,GuardChannel,GuardMessage,GuardPe,GuardRemote,PortsHlp,PrivilegeHlp,ProcessHlp,SystemHlp}.rs
|   `-- Src/{NtHlp,RegHlp,SysHlp,PathHelper,SettingHlp,StringHlp,StringSplit}.rs
|-- NeoJiYuTrainerNet/                 # 原生网络库（Rust crate，x64/x86 静态 CRT）
|   `-- Src/
|       |-- JiYuNetApi.rs
|       |-- Network/{NetUtils,NetAux,JyUdpAttack}.rs
|       |-- Server/{HttpServer,ShellServer}.rs
|       `-- Common/Logger.rs
|-- NeoJiYuTrainerDriver/              # 可选旧式内核驱动（C，独立构建）
|   `-- Src/{Driver,Protect,Monitor,UnExp}.{c,h} / Src/IoCtl.h
|-- NeoJiYuTrainerUI/                  # PySide6 界面：只调用核心服务
|   |-- Features/<功能>/                 # Page.py，按需含 Service.py / Data.py；目录与核心包功能同名
|   `-- Gui/
|       |-- {__main__,Application,Data,Service,Resources,Theme,Splash,WindowEffect,Hotkey}.py
|       |-- Widgets/{Common,Page}.py    # 卡片、表单控件、页面基类、文件树与日志表格
|       |-- Menu/{Sidebar,Service}.py   # 导航绘制、页面路由
|       |-- Workers/{Tasks,Service}.py  # 后台线程、任务队列与取消
|       `-- Window/{Data,Main,Service,Tray}.py  # 主窗口装配、主题/位置、托盘与退出
|-- Pack/                              # 入口脚本 Build.ps1、CleanBuild.ps1 留在根层
|   |-- Packaging/{NeoJiYuTrainer.spec,GenVersionInfo.py}
|   |-- Driver/{SignDriver.ps1,VerifyDriver.ps1}
|   `-- Native/Dockerfile.native       # 原生构建镜像
|-- Scripts/{RunGui.ps1,TestDriver.py,TestLocalIp.py}   # 启动与人工冒烟脚本
|-- NeoJiYuTrainerTests/{Fixtures,Unit,Integration,Gui,Pack}/  # 离线单元/集成/界面/打包测试
`-- Docs/
    |-- Dev/{Build,Native,Compatibility,Workflows,Versioning,Structure,Style,Interface,Contributing,Commits}.md
    `-- Usage/{Gui,GuiSettings,Cli,CliExamples}.md
```

## 模块关系

### 入口与命令行

- `__main__.py` 交给 `Start/Service.py` 分流：无参数延迟导入 `NeoJiYuTrainerUI/Gui/Application.py` 打开 GUI；带参数进入 `Start/Cli.py`，命令行路径不导入 Qt 或界面项目。纯 CLI 构建直接以 `Start/CliEntry.py` 为入口（不引用界面）；`NeoJiYuTrainerUI/Gui/__main__.py` 供 `python -m NeoJiYuTrainerUI.Gui` 直接启动图形界面；共享的启动提示解析在 `Start/StartupNotice.py`。`Start/Console.py` 把完整版 CLI 的标准流接回调用方终端或重定向目标，不新建控制台窗口。
- `NeoJiYuTrainerUI/Gui/Application.py` 负责 QApplication、单实例、使用须知、主题与窗口材质、启动遮罩、异常日志与事件循环；主窗口与页面从 `NeoJiYuTrainerUI/` 其他模块取。核心包全部模块不导入 Qt，也不反向依赖界面项目；唯一例外是 `Start/Service.py` 在无参数启动时延迟导入上述界面入口，由 `NeoJiYuTrainerTests/Integration/TestLayout.py` 断言。
- `Start/Parser.py` 装配解析器与分组子命令，显式调用各功能 `Features/*/Cli.py` 的 `register()`；`Start/Cli.py` 管理解析、日志生命周期和分发。业务逻辑放 `Service.py`，不放进参数解析器。

### 业务与基础模块

| 模块 | 职责与边界 |
| --- | --- |
| `Features/<功能>/Service.py`、`Data.py` | 与界面无关的流程、数据约定、设置键与默认值；不导入 Qt。界面侧信号适配放界面项目对应目录。 |
| `Features/Send/` | 发送公共参数与 `SendOptions`、参数校验、报文准备和发送协调；消息、命令、设备操作与 CLI 复用，`Service.py` 与 `Cli.py` 对范围目标复用 `Features/Scan` 的 ARP 预扫描筛选在线主机后再发送。 |
| `Features/Settings/` | 设置键、默认值与读写；`settings show/set` 面向受支持的 `core` 键，外观、快捷键、日志等级由子命令开放。 |
| `Features/Classroom/` | 窗口枚举与修复由常驻宿主 `NeoJiYuTrainerHost` 完成，Python 侧没有窗口共享内存或 DLL 本地回退。`Classroom/Service.py` 负责防护启动/停止/状态、假全屏、宿主通知、破解密码与 `TDNetFilter` 卸载；`StartupHook.py` 安装/恢复 `LibTDAjust.dll` 替换桩并做哈希校验。课堂防护唯一注入方是宿主 `TrainerWorker.rs`：64 位目标远程线程加载，32 位目标交给 `Inject32.exe`；卸载走 `hk:ckend` 保留模块映射，再次启用时远程调用 `JiyuGuardInstall`。`System/Windows/Guard.py` 负责生命周期编排与协议常量，共享内存、远程进程、PE 解析与发送方窗口经 `System/Windows/Native.py` 交给 Host Rust 实现；`Student/Cli.py` 注册 `classroom student`，`Classroom/Cli.py` 注册 `classroom guard`、`classroom window` 与 `classroom password`。 |
| `Features/{Files,Scan,Shell,Student,Names,Logs,Debug}/` | 分别承载文件传送、ARP 扫描、反弹终端、本机学生端管理、设备备注、日志查看/导出/删除/清空与调试命令/执行；`Cli.py` 只做终端输入输出。文件传送与反弹终端托管服优先走原生库；文件传送对范围目标先做 ARP 预扫描过滤在线主机，再按目标并发执行（默认最多 64 个，每个目标独立临时服务）；扫描范围展开、本机地址与 ARP 并发也在 Rust 网络库，GUI 通过流式回调逐台显示发现的主机；普通 `Udp.send` 与 ARP 扫描缺原生库直接报错，消息/文件/脚本/终端在缺导出时回退纯 Python。 |
| `Packets/` | 报文常量、命令表与容量上限；构造、编码与分片；蓝屏与提权载荷脚本。版本号不放在这里。 |
| `System/Net/` | 目标地址解析与计数、扫描范围展开、本机出口地址选择、ICMP/ARP 探测、UDP 发送与送达结果采集均由 `NeoJiYuTrainerNet` 的 Rust 实现 `Network/NetAux.rs`/`Network/JyUdpAttack.rs` 提供；`Native.py` 封装 `NeoJiYuTrainerNetX64.dll`（旧 DLL 缺导出时按可回退范围处理，x86 修饰名自动解析），`Targets.py`、`Local.py`、`Scanner.py`、`Reachability.py` 仅做中文错误映射与调用转发。 |
| `System/Windows/` | `Process/` 放进程、权限与启动适配：`Command.py`（Windows 命令执行）、`Process.py`（进程枚举/路径/存活与结束）、`Privileges.py`（管理员判定与启动特权）、`Relaunch.py`（崩溃后 `-r1` 拉起）；根层放 `Ports.py`（`iphlpapi` 端口映射）、`Guard.py`（课堂防护监控侧）、`DriverLoader.py`（驱动服务与策略查询）、`Hotkey.py`（热键解析与注册转发）。进程、端口、管理员特权、Guard 共享内存/远程注入/PE 解析及驱动服务（SCM API）/注册表清理/设备 IOCTL 均由 Host Rust 实现并经 `System/Windows/Native.py` 调用；Python 保留路径、任务编排与中文提示。驱动安装把 SYS 复制到 EXE 同级 `Data\Driver\`，卸载清理服务与 `Enum\Root\LEGACY_*`；内核强杀走 JiyuGuard 设备。 |
| `Shared/` | 配置 `NeoJiYuTrainer.ini`（UTF-16 BOM，`[JTSettings]` 上游键名 + `[JTArgeement]`/`[Gui]`/`[DeviceAliases]` 扩展段，跨进程锁内重读合并）、路径与资源定位、版本与构建信息、HTTP 临时服务、崩溃报告与日志基础（`Logs/Runtime.py` 为无 Qt 日志出口，`Rotation.py` 做 5 MiB 轮转与五份备份）。 |
| `Resources/` | 静态资源：`Icons/` 放 Windows 多帧 `App.ico`（16–256px，作为四个 EXE 的图标）与界面按尺寸加载的 `App-16.png`–`App-512.png`（`App-1024.png` 只供 README，不随 EXE 打包）；`Native/` 放预编译 DLL、`NeoJiYuTrainerInject32.exe`、可选驱动 `Driver/JiYuGuardDriver.sys` 与 `.sha256`、上游许可证及说明。 |
| `NeoJiYuTrainerHooks/` | C++ 独立项目，第一方源码在 `Src/`：注入自检、39 个钩子、策略与远程命令确认、状态窗、失联处理、广播窗口右键菜单与假全屏。`WM_COPYDATA` 用目标进程专属令牌与发送方窗口/进程/路径校验来源；策略优先读 INI、共享内存作注入参数与兜底。`GuardX86/X64.dll` 由 `Build.ps1` 在容器内构建后同步到 `Resources/Native/`；第三方 `DisasmLib/`、`Mhook/` 保留并统一排版。 |
| `NeoJiYuTrainerHost/` | Rust crate：无界面宿主、热键线程与消息循环（`App.rs`）、课堂助手状态机与窗口修复（`TrainerWorker.rs`）、32 位注入/卸载/远程调用器（`Inject32.rs`）、导出 RVA 解析（`PeHelper.rs`）、`WM_COPYDATA` 认证通道（`MsgCenter.rs`）与旧课堂助手 C ABI（`JiYuApi.rs`）。新增系统导出（`JiYuSystemApi.rs`）承载进程、端口、管理员特权、Guard 策略/远程命令/心跳/状态共享内存、远程进程注入与导出解析、发送方隐藏窗口和驱动服务/注册表/设备 IOCTL；宿主是课堂防护唯一注入方，并在设置重读时重写策略共享内存，`JiyuClassroomHostBye` 供一次性 CLI 注入解除托管。既有 x86 导出保留 `_Name@N` 修饰名，新系统导出使用无修饰符号。 |
| `NeoJiYuTrainerNet/` | Rust crate：UDP 批量发送与逐目标送达判定、ARP 扫描（`Network/JyUdpAttack.rs`：UDP 触发 ARP 后轮询系统 ARP 缓存并流式回调发现的主机，UDP 不可用时回退 SendARP）、脚本/文件临时 HTTP 服务（`Server/HttpServer.rs`）、反弹终端 TCP 会话（`Server/ShellServer.rs`）、Winsock/IP Helper 封装（`Network/NetUtils.rs`）、目标解析/扫描范围/本机地址/ICMP 可达性（`Network/NetAux.rs`）与 C ABI（`JiYuNetApi.rs`：`JiyuNetSendBatch`、`JiyuNetSendTracked`、`JiyuNetScanARP`、`JiyuNetScanARPEx`、`JiyuNetVersion`、`JiyuNetNormalizeListenIpv4`、`JiyuNetTargetCount`、`JiyuNetTargetEnumerate`、`JiyuNetExpandRange`、`JiyuNetDetectLocalIp`、`JiyuNetPingHosts` 与脚本/文件/终端服务导出）。外部依赖 `windows-sys`、`parking_lot`、`httparse` 由 `Cargo.lock` 锁定。 |
| `NeoJiYuTrainerDriver/` | C 可选内核驱动：保护表按“PID + 创建时间”匹配并只允许调用者登记/移除自身；剥掉进程/线程回调里的危险权限；强杀先走最小权限句柄，被拒后逐线程终止并拒绝 PID 4 与关键系统进程。只保留本项目 `0x800–0x804` 五个 IOCTL；构建后由 `Pack/Driver/SignDriver.ps1` 签名，`Pack/Driver/VerifyDriver.ps1` 校验 x64、签名者与哈希。 |

### GUI 装配与功能适配

- `NeoJiYuTrainerUI/Gui/Window/Main.py` 的 `MainWindow` 显式创建页面和服务、连接信号并保留 Qt 槽与事件入口；交互协调交给 `Gui/Service.py`、`Gui/Menu/Service.py`、`Gui/Workers/Service.py`、`Gui/Window/Service.py`、`Gui/Window/Tray.py` 与页面目录的 `Service.py`。
- 页面位于 `Features/<功能>/Page.py`；同目录 `Service.py` 协调页面交互，`Data.py` 做 Qt 信号适配。界面只调用核心服务与公开数据约定，不导入核心包私有实现，也不把 Qt 对象传回核心包。
- 导航常量在 `Gui/Window/Data.py`；`Gui/Menu/Sidebar.py` 绘制侧边栏与宽度动画，`Gui/Menu/Service.py` 注册一级入口、路由与返回按钮；组内页面由 `TabbedPage` 内嵌 `Pivot` 承载。视觉常量集中在 `Gui/Theme.py` 与 `Gui/Window/Data.py`，规则见[界面规范](Interface.md)。
- `Gui/Widgets/Common.py` 提供 `FluentCard`、`FluentDialog`、`FluentComboBox`、浮出层圆角与页面/卡片标题辅助；`Gui/Widgets/Page.py` 提供页面基类、文件树与日志表格。`Gui/Workers/Tasks.py` 定义后台线程，`Gui/Workers/Service.py` 管理排队、取消与线程收尾。
- 跨页面共用数据只有 `Gui/Data.py` 的 `ConnectionState`；备注数据约定在 `Features/Names/`，`Features/Logs/Data.py` 的 `LogStore` 负责线程通知与持久化，设置页在 `Features/Settings/Page.py`。

### 打包与测试

- `Pack/` 只放构建脚本、PyInstaller 配置、版本资源生成器、签名与驱动校验脚本，入口脚本留在根层，其余按 `Packaging/`、`Driver/`、`Native/` 分类；构建细节见[构建说明](Build.md)，原生构建与容器见[原生构建](Native.md)，工作流见[工作流说明](Workflows.md)。
- `NeoJiYuTrainerTests/Unit/` 覆盖报文、业务与配置；`NeoJiYuTrainerTests/Integration/` 覆盖入口、CLI 生命周期与跨模块协作，`TestLayout.py` 检查依赖方向、显式导入、核心包无 Qt 与界面导入；`NeoJiYuTrainerTests/Gui/` 覆盖窗口、页面与日志；`NeoJiYuTrainerTests/Pack/` 覆盖版本、工作流与打包配置。公共离线替身在 `NeoJiYuTrainerTests/Fixtures/Offline.py`，离线测试不发起真实发送或修改系统配置。验证范围与命令见[开发与验证](Contributing.md#验证)。

## 新增功能

1. 在 `NeoJiYuTrainer/Features/<功能>/` 建立职责独立的功能包；参数与数据约定按需放 `Data.py`，可复用流程放不依赖 Qt 的 `Service.py`；通用编解码、网络/系统接口和配置复用既有模块。
2. 需要 CLI 时，在功能 `Cli.py` 定义 `register()` 并在 `Start/Parser.py` 对应分组显式调用；执行分发接入 `Start/Cli.py`。
3. 需要界面时，在 `NeoJiYuTrainerUI/Features/<功能>/` 建 `Page.py`，同目录按需放 `Service.py`、`Data.py`；在 `Gui/Window/Main.py` 显式导入并装配，更新 `Gui/Window/Data.py` 导航描述。耗时任务交给 `Gui/Workers/`，通用控件复用 `Gui/Widgets/`；界面不被核心包反向导入。
4. 涉及原生行为时，改 `NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/` 或 `NeoJiYuTrainerDriver/` 的源码，按各自 `Build.ps1` 在 `jiyu-native` 容器内重建并把产物同步到 `NeoJiYuTrainer/Resources/Native/`，确认 `Pack/Packaging/NeoJiYuTrainer.spec` 收集规则。
5. 补对应测试（`NeoJiYuTrainerTests/Unit`、`NeoJiYuTrainerTests/Integration`、`NeoJiYuTrainerTests/Gui`、`NeoJiYuTrainerTests/Pack`），并同步更新 [CLI 文档](../Usage/Cli.md)、[GUI 文档](../Usage/Gui.md)、[GUI 设置](../Usage/GuiSettings.md) 等受影响文档；新增依赖写入依赖清单并说明打包影响。提交类型与作用域见[提交规范](Commits.md#项目作用域)。

## 本地生成目录

| 路径 | 用途 | 处理方式 |
| --- | --- | --- |
| `.venv/` | 由 uv 管理的 Python 虚拟环境 | 保留供开发与构建使用，由 `uv sync` 创建与更新 |
| `Build/` | 构建、测试、截图与签名临时产物 | 整目录可删，构建脚本按需重建 |
| `Output/` | 最终 EXE | 保留需要运行或分发的产物 |
| `Data/` | 源码运行的数据目录（设置、备注、日志、崩溃报告） | 保留设置与备注；清理脚本会清掉 `Log/` |

EXE 运行的 `Output/Data/` 与 `Data/` 规则相同；以上目录与 `__pycache__/`、工具缓存均由 `.gitignore` 排除。清理细节见[清理脚本](Build.md#清理脚本)。
