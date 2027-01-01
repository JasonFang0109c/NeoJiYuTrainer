# 项目结构

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [原生构建](Native.md) 丨 [版本规范](Versioning.md) 丨 [代码风格](Style.md) 丨 [界面规范](Interface.md)

`NeoJiYuTrainer/` 提供核心业务和命令行，`NeoJiYuTrainerUI/` 提供 PySide6 界面。两个入口复用核心服务。原生组件分为宿主、课堂防护和网络库，分别独立构建。各模块许可见[许可证](../../README.md#许可证)。

## 目录与主要文件

省略常规包中的 `__init__.py`。

```text
NeoJiYuTrainer/
|-- .github/workflows/{Checks,Build,CanaryBuild,Release}.yml   # 检查、构建、发布（Workflows.md）
|-- README.md / AGENTS.md / TODO.md / LICENSE / .gitmessage
|-- pyproject.toml / uv.lock / .python-version
|-- compose.yaml / .dockerignore / .clang-format
|-- NeoJiYuTrainer/                    # Python 核心包：业务、报文、系统适配、公共基础
|   |-- __main__.py                    # python -m NeoJiYuTrainer 与 PyInstaller 入口
|   |-- Start/{Service,CliEntry,StartupNotice,Watchdog}.py  # 入口分流与启动提示
|   |-- Start/{Parser,Cli,Console,Licenses}.py              # 命令解析、分发、终端与许可输出
|   |-- Features/                      # 按功能划分，不依赖 Qt，每个功能按需含 Data/Service/Cli/Native
|   |   |-- Classroom/                 # 窗口修复、课堂防护、密码（Native.py 调宿主）
|   |   |-- Student/                   # 本机学生端查找、启停与动态上报物理网卡 MAC
|   |   |-- Send/                      # 发送公共参数、校验、报文准备与协调
|   |   |-- Message/、Command/、Device/、Files/、Shell/、Scan/、Names/
|   |   |-- Logs/                      # 日志分类、查看、导出、删除与清空
|   |   |-- Debug/                     # 调试命令定义与执行
|   |   `-- Settings/                  # 设置键、默认值与存储
|   |-- Packets/{Constants,Codec,BlueScreen,Elevated}.py  # 报文常量、编解码与分片、远程执行载荷
|   |-- System/
|   |   |-- Net/{Data,Targets,Local,Reachability,Scanner,Native,Udp}.py  # 目标解析、出口地址、探测与 UDP；算法在 Net Rust 库，脚本仅薄包装
|   |   `-- Windows/
|   |       |-- {Guard,Ports,Hotkey,Native}.py  # 原生操作经 Native 转发给 Host Rust 库
|   |       `-- Process/{Command,Process,Privileges,Relaunch}.py  # 进程、权限、启动与命令适配
|   |-- Shared/
|   |   |-- {HttpServer,Crash,Settings,Paths,Resources,Version,BuildInfo,BuildVariant,NativeLoader,CliUi}.py
|   |   `-- Logs/{Cli,Events,Files,Levels,Reader,Runtime}.py  # 无 Qt JSONL 契约、按 PID 写入、读取与兼容
|   `-- Resources/
|       |-- Icons/App.ico、App-{16,20,24,30,32,36,40,48,60,64,72,80,96,128,256,512,1024}.png
|       `-- Native/                    # 随包 DLL、注入器、许可证与 README.md
|-- NeoJiYuTrainerHooks/               # 课堂防护与广播窗口菜单 DLL（C++，独立构建）
|   |-- Src/{Hooks,Menu}.cpp / {Menu,NeoJiYuTrainerHooks,Policy,Remote,Status}.h
|   `-- Mhook/、DisasmLib/             # 第三方源码保持原目录名
|-- NeoJiYuTrainerHost/                # 无界面宿主（Rust crate，产物 NeoJiYuTrainerHostX64/X86.dll、NeoJiYuTrainerInject32.exe）
|   |-- Src/{App,AppPublic,Inject32,JiYuApi,JiYuSystemApi,TrainerWorker,Logger,MsgCenter}.rs
|   |-- Src/{GuardChannel,GuardMessage,GuardPe,GuardRemote,PortsHlp,PrivilegeHlp,ProcessHlp,SystemHlp}.rs
|   `-- Src/{NtHlp,RegHlp,SysHlp,PathHelper,SettingHlp,StringHlp,StringSplit,ErrorHlp,WinHlp}.rs
|-- NeoJiYuTrainerNet/                 # 原生网络库（Rust crate，x64/x86 静态 CRT）
|   `-- Src/
|       |-- JiYuNetApi.rs
|       |-- Network/{NetUtils,NetAux,JyUdpAttack}.rs
|       |-- Server/{HttpServer,ShellServer}.rs
|       `-- Common/Logger.rs
|-- NeoJiYuTrainerUI/                  # PySide6 界面：只调用核心服务
|   |-- Features/<功能>/                # Page.py，按需含 Service.py / Data.py；Home、About 仅在界面包中
|   `-- Gui/
|       |-- {__main__,Application,Data,Service,Resources,Theme,Splash,WindowEffect,Hotkey}.py
|       |-- Widgets/{Common,Page}.py    # 卡片、表单控件、页面基类、文件树与日志表格
|       |-- Menu/{Sidebar,Service}.py   # 导航绘制、页面路由
|       |-- Workers/{Tasks,Service}.py  # 后台线程、任务队列与取消
|       `-- Window/{Data,Main,Service,Tray}.py  # 主窗口装配、主题/位置、托盘与退出
|-- Pack/                              # 入口脚本 Build.ps1、CleanBuild.ps1 留在根层
|   |-- Packaging/{NeoJiYuTrainer.spec,GenVersionInfo.py,PrepareLicenses.py}
|   |-- Packaging/Licenses/            # 许可快照、运行库说明与源码清单
|   `-- Native/{Dockerfile.native,BuildCommon.ps1}  # 原生构建镜像与三个原生 Build.ps1 的公共流程
|-- Scripts/{RunGui.ps1,TestLocalIp.py}   # 启动与人工冒烟脚本
|-- NeoJiYuTrainerTests/{Fixtures,Unit,Integration,Pack}/  # 离线单元/集成/打包测试（MIT）
|-- NeoJiYuTrainerUITests/  # 离线界面测试与截图工具（GPLv3）
`-- Docs/
    |-- Dev/{Build,Native,Compatibility,Workflows,Versioning,Structure,Style,Interface,Contributing,Commits}.md
    `-- Usage/{Gui,Cli}.md
```

## 模块关系

### 入口与命令行

- **完整版和源码** 由 `__main__.py` 进入 `Start/Service.py`。先处理内部启动参数，普通启动时无参数打开 GUI，有命令行参数则进入 `Start/Cli.py`。`Start/Console.py` 负责接回终端或重定向目标。
- **纯 CLI 版** 从 `Start/CliEntry.py` 启动，无参数时打印帮助。命令行路径不加载 Qt。`Start/Licenses.py` 处理 `--licenses`。
- **GUI** 由 `Start/Service.py` 延迟导入 `NeoJiYuTrainerUI/Gui/Application.py`，也可用 `uv run python -m NeoJiYuTrainerUI.Gui` 直接启动。
- `Application.py` 管理 `QApplication`、单实例、使用须知、主题、启动遮罩、异常日志和事件循环。
- **命令注册** `Start/Parser.py` 显式调用各功能 `Features/*/Cli.py` 的 `register()`。`Start/Cli.py` 负责参数解析、日志生命周期和命令分发，业务流程放在对应的 `Service.py`。
- **辅助入口** `Start/StartupNotice.py` 解析启动提示，`Start/Watchdog.py` 提供独立看门狗入口。

### 业务与基础模块

| 模块 | 职责与边界 |
| --- | --- |
| `Features/<功能>/Service.py`、`Data.py` | 与界面无关的流程、数据约定、设置键与默认值；不导入 Qt。界面侧信号适配放界面项目对应目录。 |
| `Features/Send/` | 发送公共参数与 `SendOptions`、参数校验、报文准备和发送协调；消息、命令、设备操作与 CLI 复用，`Service.py` 与 `Cli.py` 对范围目标复用 `Features/Scan` 的 ARP 预扫描筛选在线主机后再发送。 |
| `Features/Settings/` | 设置键、默认值与读写；`settings show/set` 面向受支持的 `core` 键，外观、快捷键、日志等级由子命令开放。 |
| `Features/Classroom/`、`Features/Student/` | 课堂助手和本机学生端管理（含动态上报物理网卡 MAC）。窗口枚举与修复由原生宿主负责。两个功能各自注册 `classroom` 下的子命令 |
| `Features/Files/`、`Scan/`、`Shell/` | 文件传送、局域网扫描和终端会话。原生组件的职责见[各项目要点](Native.md#各项目要点) |
| `Features/Names/`、`Logs/`、`Debug/` | 设备备注、日志管理和调试命令。`Cli.py` 处理终端输入输出 |
| `Packets/` | 报文常量、命令表与容量上限；构造、编码与分片；蓝屏与提权载荷脚本。版本号不放在这里。 |
| `System/Net/` | `Native.py` 封装原生网络库。`Targets.py`、`Local.py`、`Scanner.py`、`Reachability.py` 转发调用并提供中文错误提示 |
| `System/Windows/` | `Native.py` 连接原生宿主。`Ports.py` 筛选端口表，`Hotkey.py` 处理热键，`Guard.py` 协调防护状态 |
| `System/Windows/Process/` | `Command.py` 运行本机命令，`Process.py` 查询和管理进程，`Privileges.py` 处理权限，`Relaunch.py` 处理崩溃后的重启 |
| `Shared/Settings.py` | 跨进程加锁后重读、合并并保存 UTF-16 BOM 格式的 `NeoJiYuTrainer.ini`。沿用 `[JTSettings]`、`[JTArgeement]` 的拼写，另有 `[Gui]`、`[DeviceAliases]` |
| `Shared/` 其他模块 | 路径、资源、版本、构建信息、临时 HTTP 服务和硬崩溃原始堆栈兜底。`CliUi.py` 用 Rich 绘制帮助和表格，`Logs/` 统一[运行日志](Contributing.md#运行日志) |
| `Resources/Icons/` | 四个 EXE 共用多帧 `App.ico`（16–256 px）。界面按尺寸加载 16–512 px 的 PNG，`App-1024.png` 仅用于首页文档 |
| `Resources/Native/` | 三个原生项目的预编译文件和上游许可。详见[文件清单](../../NeoJiYuTrainer/Resources/Native/README.md)和[原生构建](Native.md) |

### GUI 装配与功能适配

以下路径相对于 `NeoJiYuTrainerUI/`。

- `Gui/Window/Main.py` 的 `MainWindow` 创建页面和服务，连接信号。窗口显示、状态变化和关闭分别从 `showEvent`、`changeEvent`、`closeEvent` 进入。
- `Gui/Service.py` 协调通用交互。`Gui/Window/Service.py` 管理外观和位置，`Gui/Window/Tray.py` 处理托盘操作。
- `Gui/Window/Data.py` 定义导航项。`Gui/Menu/Sidebar.py` 绘制侧边栏，`Gui/Menu/Service.py` 处理路由和返回。组内导航由 `TabbedPage` 和 `Pivot` 承载。
- `Gui/Widgets/Common.py` 提供 `FluentCard`、`FluentDialog`、`FluentComboBox`、滚动页脚手架、卡片绘制与标题控件。`Gui/Widgets/Page.py` 定义页面基类和表格等控件。视觉常量见[界面规范](Interface.md)。
- `Gui/Workers/Tasks.py` 定义后台线程。`Gui/Workers/Service.py` 管理排队、取消与线程收尾。
- `Gui/Data.py` 的 `ConnectionState` 共享连接参数。设备备注见 `Features/Names/`，日志存储见 `Features/Logs/Data.py` 的 `LogStore`，设置页见 `Features/Settings/Page.py`。

各功能的 `Page.py` 负责展示，`Service.py` 协调交互，`Data.py` 按需适配 Qt 信号。界面只调用核心包公开接口，传入核心包的数据应与 Qt 无关。

### 打包与测试

`Pack/` 根目录放入口脚本。`Packaging/` 负责 PyInstaller 配置、版本资源和许可文件，`Native/` 放原生构建配置。详见[构建说明](Build.md)和[工作流说明](Workflows.md)。

| 测试目录 | 覆盖范围 |
| --- | --- |
| `NeoJiYuTrainerTests/Unit/` | 业务、报文、配置与系统辅助 |
| `NeoJiYuTrainerTests/Integration/` | 入口、CLI 生命周期和跨模块协作。`TestLayout.py` 检查导入方向、Qt 隔离和测试许可边界，`TestDocs.py` 检查文档链接 |
| `NeoJiYuTrainerTests/Pack/` | 版本、工作流、许可文件与打包配置 |
| `NeoJiYuTrainerUITests/` | 窗口、页面、日志和截图工具 |

公共离线替身位于 `NeoJiYuTrainerTests/Fixtures/Offline.py`。离线测试隔离真实网络和系统配置，命令见[开发与验证](Contributing.md#验证)。

## 新增功能

1. 在 `NeoJiYuTrainer/Features/<功能>/` 建立功能包。参数与数据约定放 `Data.py`，可复用流程放 `Service.py`。编解码、网络、系统接口和配置优先复用公共模块。
2. 需要 CLI 时，在功能 `Cli.py` 定义 `register()`，由 `Start/Parser.py` 显式注册，再到 `Start/Cli.py` 接入分发。
3. 需要 GUI 时，在 `NeoJiYuTrainerUI/Features/<功能>/` 建 `Page.py`，按需添加服务和数据模块。在 `Gui/Window/Main.py` 装配页面，在 `Gui/Window/Data.py` 更新导航。耗时任务交给 `Gui/Workers/`，控件复用 `Gui/Widgets/`。
4. 涉及原生改动时，按[原生构建](Native.md#原生项目构建)同步产物，核对 `Pack/Packaging/NeoJiYuTrainer.spec` 的收集规则。
5. 按上表补测试，更新受影响的 [CLI](../Usage/Cli.md) 和 [GUI](../Usage/Gui.md) 文档。新增依赖要更新清单并说明打包影响。提交时选择[对应作用域](Commits.md#项目作用域)。

## 本地生成目录

| 路径 | 用途 | 处理方式 |
| --- | --- | --- |
| `.venv/` | 由 uv 管理的 Python 虚拟环境 | 保留供开发与构建使用，由 `uv sync` 创建与更新 |
| `Build/` | 构建、测试与截图临时产物 | 整目录可删，构建脚本按需重建 |
| `Output/` | 最终 EXE | 保留需要运行或分发的产物 |
| `Data/` | 源码运行的数据目录（设置、备注、JSONL 日志、硬崩溃原始堆栈与旧版数据） | 保留设置与备注；清理脚本会清掉 `Log/` |

EXE 的 `Output/Data/` 与源码的 `Data/` 清理规则相同。以上目录、字节码和工具缓存均由 `.gitignore` 排除。详见[清理脚本](Build.md#清理脚本)。
