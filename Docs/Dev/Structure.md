<div align="center">
<h1>项目结构</h1>
<p>
   <img alt="Python 3.14" src="https://img.shields.io/badge/Python-3.14-3776AB?style=for-the-badge&logo=python&logoColor=white&labelColor=212121">
   <img alt="PySide6" src="https://img.shields.io/badge/GUI-PySide6-41CD52?style=for-the-badge&logo=qt&logoColor=white&labelColor=212121">
</p>
<p><a href="../../README.md">← 返回项目首页</a> 丨 <a href="Build.md">EXE 构建</a> 丨 <a href="Versioning.md">版本规范</a> 丨 <a href="Contributing.md">开发与提交规范</a></p>
</div>

---

仓库按六个一级项目划分：Python 核心包 `NeoJiYuTrainer/`、原生宿主 `NeoJiYuTrainerHost/`、原生课堂防护 `NeoJiYuTrainerHooks/`、原生网络库 `NeoJiYuTrainerNet/`、可选内核驱动 `NeoJiYuTrainerDriver/`、PySide6 界面 `NeoJiYuTrainerUI/`；打包、测试与文档分别独立。核心包不依赖 Qt，界面只调用核心服务，原生项目各自独立构建；核心包唯一的 Qt 装配入口是 `NeoJiYuTrainer/Start/Gui.py`。

下面列出主要文件，常规包内的 `__init__.py` 省略。

```text
NeoJiYuTrainer/
|-- .github/workflows/
|   |-- Build.yml                   # 可复用打包流程
|   |-- NightlyBuild.yml           # Nightly 构建与滚动预发布
|   `-- Release.yml                 # 正式版发布（仅手动触发）
|-- README.md                       # 项目介绍与文档导航
|-- AGENTS.md                       # 仓库协作索引：阅读范围与硬性约束
|-- .gitmessage                     # Conventional Commits 提交模板
|-- .clang-format                   # C/C++ 排版配置（clang-format，容器内执行）
|-- LICENSE                         # GNU General Public License v3.0
|-- requirements.txt                # GUI 与构建依赖
|-- requirements-dev.txt            # 本地开发工具
|-- pyproject.toml                  # ruff 配置
|-- compose.yaml                    # 原生构建容器编排，容器名固定为 jiyu-native
|-- .dockerignore                   # 只放行 Pack/Dockerfile.native，不把 .venv 与产物传给 Docker
|-- NeoJiYuTrainer/                 # Python 核心包：业务、报文、系统适配、公共基础
|   |-- __init__.py                 # 重新导出版本号
|   |-- __main__.py                 # python -m NeoJiYuTrainer 与 PyInstaller 入口
|   |-- Start/
|   |   |-- Service.py              # GUI / CLI 入口分流
|   |   |-- Parser.py               # 装配功能分组子命令
|   |   |-- Cli.py                  # CLI 分发与日志生命周期
|   |   `-- Console.py              # 接回调用方控制台与标准流
|   |-- Features/                   # 按用户功能组织，全部不依赖 Qt
|   |   |-- About/、Home/           # 无业务逻辑，页面在界面项目
|   |   |-- Classroom/              # Data.py、Native.py、Service.py、Cli.py、StartupHook.py
|   |   |-- Student/                # Data.py、Service.py、Cli.py
|   |   |-- Send/                   # Data.py、Service.py、Cli.py：发送公共参数与协调
|   |   |-- Message/、Command/      # 文本消息与远程命令
|   |   |-- Device/                 # 设备操作
|   |   |-- Files/                  # Service.py、Cli.py：文件传送
|   |   |-- Shell/                  # Service.py、Cli.py：反弹终端
|   |   |-- Scan/                   # Service.py、Cli.py：局域网扫描
|   |   |-- Names/                  # Data.py、Service.py、Cli.py：设备备注
|   |   |-- Logs/                   # Data.py、Cli.py：日志实体、等级与只读命令
|   |   |-- Debug/                  # Data.py、Service.py、Cli.py：调试命令与执行
|   |   `-- Settings/               # Data.py、Service.py、Cli.py：设置键与存储
|   |-- Packets/
|   |   |-- Constants.py            # 报文数组、命令表与容量常量
|   |   |-- Codec.py                # 报文构造、文本编码与消息分片
|   |   |-- BlueScreen.py           # 蓝屏脚本临时托管
|   |   `-- Elevated.py             # 提权执行命令的报文
|   |-- System/
|   |   |-- Net/
|   |   |   |-- Data.py             # 送达状态与结果数据
|   |   |   |-- Targets.py          # 目标地址解析与计数
|   |   |   |-- Local.py            # 本机地址选择与监听地址校验
|   |   |   |-- Reachability.py     # ICMP 与 ARP 探测
|   |   |   |-- Scanner.py          # 扫描地址展开与原生库转发
|   |   |   |-- Native.py           # NeoJiYuTrainerNet DLL 封装
|   |   |   `-- Udp.py              # UDP 发送与送达结果采集
|   |   `-- Windows/
|   |       |-- Command.py          # Windows 命令执行与输出解码
|   |       |-- Process.py          # 进程枚举、路径、存活校验与结束
|   |       |-- Ports.py            # iphlpapi 端口到进程映射
|   |       |-- Guard.py            # 课堂防护 DLL 注入、策略、状态与远程命令共享内存
|   |       |-- DriverLoader.py     # 可选内核驱动服务、IOCTL、驱动策略与固定安装副本
|   |       |-- Relaunch.py         # 仅处理崩溃后的 -r1 重新拉起（-r2/-r3 由注入端负责）
|   |       |-- Hotkey.py           # 热键文本解析与虚拟键表，注册/注销转发给宿主 DLL
|   |       `-- Privileges.py       # 管理员判定与启动时启用调试/关机/加载驱动特权
|   |-- Shared/
|   |   |-- HttpServer.py           # 临时 HTTP 服务的共用生命周期与脚本服务
|   |   |-- Crash.py                # 未捕获异常与硬崩溃的报告与待提示标记
|   |   |-- Settings.py             # NeoJiYuTrainer.ini 读写（[JTSettings] 键名映射）
|   |   |-- Paths.py                # 项目根目录、便携数据路径与旧日志迁移
|   |   |-- Resources.py            # resource_path 静态资源定位
|   |   |-- Version.py              # __version__ 唯一来源与显示版本
|   |   |-- BuildInfo.py            # 构建时间与版本文本
|   |   |-- BuildVariant.py         # 正常版与调试版标记
|   |   |-- NativeLoader.py         # 原生 DLL 的加载与缺失提示
|   |   `-- Logs/
|   |       |-- Cli.py              # 无 Qt 的命令行日志
|   |       |-- Levels.py           # 日志等级、规范名与构建变体阈值
|   |       |-- Rotation.py         # 日志文件 5 MB 轮转与五份备份（-old1～-old5）
|   |       `-- Runtime.py          # 核心模块的轻量日志出口
|   `-- Resources/
|       |-- Icons/App.svg           # 唯一静态图标源
|       `-- Native/                 # 随包 DLL、SYS 与上游许可证
|           |-- GuardX86.dll
|           |-- GuardX64.dll
|           |-- NeoJiYuTrainerHostX64.dll / X86.dll
|           |-- NeoJiYuTrainerNetX64.dll / X86.dll
|           |-- NeoJiYuTrainerInject32.exe
|           |-- LICENSE-JiYuTrainer.txt
|           |-- README.md
|           `-- Driver/JiYuGuardDriver.sys、JiYuGuardDriver.sys.sha256
|-- NeoJiYuTrainerHooks/            # 原生课堂防护与广播窗口菜单 DLL，独立构建
|   |-- Build.bat
|   |-- Build.ps1
|   |-- Hooks.cpp                   # 注入、策略与 Hook 主体
|   |-- NeoJiYuTrainerHooks.h       # 菜单与窗口钩子共用的内部接口
|   |-- Menu.cpp / Menu.h           # 广播窗口右键菜单、ESC 与 TDDesk 布局
|   |-- Policy.h                    # 防护位与共享内存约定
|   |-- Remote.h                    # 远程命令确认协议
|   |-- Status.h                    # 钩子位图、策略来源与模块身份共享内存
|   |-- README.md                   # 原生组件的注入目标、生命周期与构建说明
|   |-- DisasmLib/                  # 第三方反汇编库，按仓库规则统一排版
|   `-- Mhook/                      # 第三方 Hook 库，按仓库规则统一排版
|-- NeoJiYuTrainerHost/             # 原生宿主（Rust crate，沿用旧 C++ 模块名），独立构建
|   |-- Build.bat / Build.ps1
|   |-- Cargo.toml / Cargo.lock     # Rust crate、静态检查 lint 与锁定依赖（windows-sys、parking_lot）
|   |-- rustfmt.toml                # Rust 排版配置（88 列、4 空格、LF）
|   |-- .cargo/config.toml          # 静态 CRT 与 crates.io 稀疏镜像
|   |-- Src/App.rs                  # 无界面宿主、隐藏窗口、热键线程与消息循环
|   |-- Src/AppPublic.rs            # 宿主内部公共常量与回调接口
|   |-- Src/Inject32.rs             # 32 位学生端的注入/卸载/导出调用短进程
|   |-- Src/JiYuApi.rs              # C ABI 导出
|   |-- Src/PeHelper.rs             # 解析防护 DLL 导出 RVA，供远程调用 JiyuGuardInstall
|   |-- Src/TrainerWorker.rs        # 课堂助手、窗口修复、注入与密码
|   |-- Src/Logger.rs               # Host.log
|   |-- Src/MsgCenter.rs            # WM_COPYDATA 通道与目标进程令牌认证
|   `-- Src/NtHlp、RegHlp、SysHlp、PathHelper、SettingHlp、StringHlp、StringSplit.rs
|-- NeoJiYuTrainerNet/              # 原生网络库（Rust）：UDP 批量发送与 ARP 扫描等
|   |-- Build.bat / Build.ps1
|   |-- Cargo.toml / Cargo.lock     # Rust crate、静态检查 lint 与锁定依赖（windows-sys、parking_lot）
|   |-- rustfmt.toml                # Rust 排版配置（88 列、4 空格、LF）
|   |-- .cargo/config.toml          # 静态 CRT 与 crates.io 稀疏镜像
|   |-- Src/JiYuNetApi.rs           # C ABI 导出与结构体布局
|   |-- Src/JyUdpAttack.rs          # UDP 发送、送达判定与 ARP 扫描线程
|   |-- Src/HttpServer.rs           # 脚本/文件临时 HTTP 服务
|   |-- Src/ShellServer.rs          # 反弹终端 TCP 会话与收发缓冲
|   `-- Src/NetUtils.rs             # 基于 windows-sys 的 Winsock/IP Helper 调用与错误文本
|-- NeoJiYuTrainerDriver/           # 可选旧式（legacy）内核驱动，独立构建
|   |-- Build.bat / Build.ps1
|   |-- Driver.c                    # 驱动入口、IOCTL 分发与强杀编排
|   |-- Driver.h
|   |-- IoCtl.h                     # 设备名、IOCTL 功能码与请求结构
|   |-- Protect.c / Protect.h       # ObRegisterCallbacks 保护
|   |-- Monitor.c / Monitor.h       # 上游监视回调
|   `-- UnExp.c / UnExp.h           # 未导出例程定位与逐线程强杀
|-- NeoJiYuTrainerUI/               # PySide6 界面:只调用核心服务
|   |-- __init__.py
|   |-- Features/                   # 各功能的界面适配,与核心包功能目录同名
|   |   |-- About/Gui/Page.py
|   |   |-- Classroom/Gui/          # Page.py(三个标签页)、Service.py
|   |   |-- Command/Gui/Page.py
|   |   |-- Device/Gui/Page.py
|   |   |-- Debug/Gui/              # Page.py(调试控制台)、Service.py
|   |   |-- Files/Gui/              # Page.py、Service.py
|   |   |-- Home/Gui/Page.py
|   |   |-- Logs/Gui/               # Data.py(LogStore)、Page.py、Service.py
|   |   |-- Message/Gui/            # Page.py、Service.py
|   |   |-- Names/Gui/              # Data.py(DeviceAliasStore)、Page.py
|   |   |-- Scan/Gui/               # Page.py、Service.py
|   |   |-- Settings/Gui/Page.py
|   |   |-- Shell/Gui/Page.py
|   |   `-- Student/Gui/            # Page.py、Service.py
|   `-- Gui/                        # 窗口、导航、控件、后台任务与 Qt 适配
|       |-- __main__.py             # python -m NeoJiYuTrainerUI.Gui
|       |-- Data.py                 # 仅 ConnectionState
|       |-- Service.py              # 通用发送交互、提示与结果收尾
|       |-- Resources.py            # QIcon 适配
|       |-- Theme.py                # WinUI 视觉常量
|       |-- Splash.py               # 启动遮罩
|       |-- WindowEffect.py        # 窗口材质适配
|       |-- Hotkey.py               # 全局热键管理器与 Qt 原生事件过滤
|       |-- Widgets/
|       |   |-- Common.py           # 卡片、浮出层圆角与连接参数
|       |   `-- Page.py             # 页面基类、顶部导航容器、文件树与日志表格
|       |-- Menu/
|       |   |-- Sidebar.py          # 侧边栏绘制与宽度动画
|       |   `-- Service.py          # 一级导航、页面路由与返回按钮
|       |-- Workers/
|       |   |-- Tasks.py            # SendWorker / ProbeWorker / TaskWorker
|       |   `-- Service.py          # 任务队列、取消与线程生命周期
|       `-- Window/
|           |-- Data.py             # 窗口、导航与功能分类常量
|           |-- Main.py             # MainWindow 装配、信号与 Qt 槽
|           |-- Service.py          # 主题、材质、位置与窗口设置
|           `-- Tray.py             # 托盘菜单、关闭行为与退出
|-- Pack/
|   |-- Build.ps1                   # EXE 构建脚本
|   |-- Dockerfile.native           # 编译器镜像：MSVC、Windows SDK、WDK 与 signtool
|   |-- CleanBuild.ps1             # 构建产物清理
|   |-- GenVersionInfo.py         # EXE 版本资源生成器
|   |-- SignDriver.ps1             # 驱动签名辅助
|   |-- VerifyDriver.ps1           # 驱动签名与哈希校验
|   `-- NeoJiYuTrainer.spec         # PyInstaller 配置
|-- Scripts/
|   |-- RunGui.ps1                 # 使用虚拟环境启动 GUI
|   |-- TestDriver.py              # 测试签名环境下的真实内核驱动冒烟
|   `-- TestLocalIp.py            # 本机 IPv4 报文收发自测
|-- Tests/
|   |-- Fixtures/Offline.py         # 离线网络替身与共用 fixture
|   |-- Unit/                       # 报文、地址、业务与配置单元测试
|   |-- Integration/                # 入口、CLI 生命周期与跨模块协作
|   |   `-- TestLayout.py          # 依赖方向、显式导入与无 Qt 校验
|   |-- Gui/                        # 窗口、页面、日志与截图工具
|   `-- Pack/                       # 工作流与版本资源测试
`-- Docs/
    |-- Usage/
    |   |-- Cli.md
    |   `-- Gui.md
    `-- Dev/
        |-- Structure.md
        |-- Build.md
        |-- Style.md
        |-- Versioning.md
        `-- Contributing.md
```

## 模块关系

### 入口与命令行

- `NeoJiYuTrainer/__main__.py` 保留 `python -m NeoJiYuTrainer` 与 PyInstaller 入口,交给 `NeoJiYuTrainer/Start/Service.py` 分流。无参数时延迟导入 `NeoJiYuTrainer/Start/Gui.py`;带参数时进入 `NeoJiYuTrainer/Start/Cli.py`,CLI 路径不导入 Qt。
- `NeoJiYuTrainer/Start/Gui.py` 是核心包唯一的 Qt 装配入口:负责 QApplication、单实例、使用须知、主题与窗口材质、启动遮罩、异常日志和事件循环,主窗口与页面从 `NeoJiYuTrainerUI/` 取。这一层之外的核心包模块导入时不加载 Qt 与界面项目,由 `Tests/Integration/TestLayout.py` 断言。
- `NeoJiYuTrainer/Start/Console.py` 的 `_show_cli_console()` 在 CLI 模式下把标准流接回调用方终端或重定向目标，不新建控制台。
- `NeoJiYuTrainer/Start/Parser.py` 负责装配解析器，显式调用各功能 `Features/*/Cli.py` 的 `register()`，由功能模块注册自己的参数；`build_group_parser()` 提供与页面对应的分组子命令。
- `NeoJiYuTrainer/Start/Cli.py` 管理解析器选择、日志生命周期和调用分发；功能 CLI 负责终端输入输出并调用自身业务服务或共用发送服务。可复用的业务逻辑不放进参数解析器。

### 业务与基础模块

| 模块 | 职责与依赖边界 |
| --- | --- |
| `NeoJiYuTrainer/Features/<功能>/Service.py` | 与界面无关的业务流程；按需调用报文、系统适配与公共基础，不导入 Qt。并非每个功能都需要单独服务，命令和设备功能共用发送服务。 |
| `NeoJiYuTrainer/Features/<功能>/Data.py` | 功能数据、设置键、默认值与规范化。界面侧的信号适配放在界面项目的对应页面目录，不回流到核心包。 |
| `Features/Send/` | 发送公共参数、`SendOptions`、参数校验、报文准备和发送协调；供文本消息、远程命令、设备操作与 CLI 复用。 |
| `Features/Settings/` | 设置键、默认值、读写与高级选项；界面外观键也在这里定义，CLI 的 `settings show/set` 面向 `core/app` 与 `core/classroom`，外观、快捷键与日志等级分别由 `settings appearance`、`settings hotkey`、`settings log-level` 开放。 |
| `Features/Classroom/` | 课堂助手：窗口枚举与修复由常驻的 `NeoJiYuTrainerHost` 完成（对应上游 `TrainerWorker.cpp` 的 Rust 实现 `Src/TrainerWorker.rs`），Python 侧不再有窗口共享内存或 DLL 本地回退；`Service.py` 负责课堂防护、假全屏与宿主通知，破解密码由 `Native.py` 调宿主的 `ReadTopDomanPassword` 读取并解密。课堂防护的唯一注入方是常驻宿主的 `TrainerWorker`；`System/Windows/Guard.py` 在 GUI 中只 `attach` 已注入模块，读取状态、心跳与远程命令共享内存，支持四个防护位与上游的 BandAllRunOp/AllowAllRunOp；注入端优先读 INI，共享内存作为注入参数与兜底，状态共享内存提供钩子安装位图与策略来源。远程命令确认优先在目标进程内弹窗，窗口起不来时才写命名共享内存由界面轮询；学生端重启或心跳停止时由宿主负责重试/重新注入，界面只断开本地监控句柄。`StartupHook.py` 实现上游的 LibTDAjust 替换桩：把 `GuardX86.dll` 安装到极域目录、备份原组件并写侧车 INI，关闭时按哈希校验恢复；侧车记录安装时的哈希，程序升级后能识别并替换自己写入的旧桩，不会误报“被其他程序修改”。`Classroom/Service.py` 还提供卸载极域网络过滤驱动 `TDNetFilter` 的入口，走宿主 `Src/TrainerWorker.rs` 里的 `UnLoadNetFilterDriver`。`Student/Cli.py` 注册 `classroom student`，`Classroom/Cli.py` 注册 `classroom guard` 与 `classroom password`；课堂窗口没有命令行入口。 |
| `Features/{files,scan,student,shell,names,logs}/` | 分别承载文件传送、局域网扫描、学生端进程、终端、设备备注与日志查看/导出/删除/清空命令；平台命令、地址解析和套接字操作复用 `System/`。扫描的地址展开在 `System/Net/Scanner.py`，ARP 并发在原生库；`Scan/Service.py` 只负责默认范围与转发，`Scan/Cli.py` 只负责终端输出。学生端的常量与设置键在 `Student/Data.py`，进程识别、定位与启停在 `Student/Service.py`；定位直接读取卸载信息与服务的注册表键，并扫描各固定磁盘 `Mythware` 下的版本子目录，结束前把运行中真身的完整路径写回设置。 |
| `Features/Debug/` | 调试命令定义与执行：`Data.py` 保存名称、用法、说明与危险标记，`Service.py` 实现上游调试控制台命令（`ssss`/`sssr` 除外），`Cli.py` 注册 `debug` 分组。GUI 与 CLI 共用同一套实现，图形界面相关命令通过 `DebugContext` 回调查找页面、防护会话与驱动状态。 |
| `Packets/` | `Constants.py` 保存报文数组和命令表，`Codec.py` 负责构造、编码与分片；`BlueScreen.py` 临时托管蓝屏脚本；不负责界面。 |
| `System/Net/` | 目标解析、本机地址、UDP 发送、ICMP/ARP 探测与送达结果；结果数据在 `Data.py`。`Native.py` 是 `NeoJiYuTrainerNet` 编译出的 `NeoJiYuTrainerNetX64.dll` 的封装：UDP 的“地址 × 报文”内层循环与 ARP 并发都在 Rust 原生库里，Python 只负责轮次、间隔、进度与取消；`Scanner.py` 只做地址展开与转发，`Udp.py` 的循环轮次仍由 `_iter_rounds` 控制。`Udp.send_tracked` 优先调用原生 `JiyuNetSendTracked`，旧 DLL 缺导出时才回退到 Python socket；`Reachability.py` 用 `IcmpSendEcho` 与 `GetIpNetTable` 做单点探测。普通 `Udp.send` 与 ARP 扫描没有 Python 回退，缺少原生库时直接报错；消息、文件托管、脚本与反弹终端服务仍有回退。 |
| `System/Windows/` | Windows 命令、进程枚举与结束、端口表、启动特权、热键解析与可选内核驱动接口。进程与端口直接走 `kernel32` 与 `iphlpapi`，不依赖 `tasklist` / `netstat` 的文本输出。`Guard.py` 负责课堂防护监控侧（`attach` 已有模块、策略/状态/心跳与远程命令共享内存，底层 `start` 仅供协议测试与独立命令行调试），并通过注入端在目标进程内生成的认证令牌共享内存、发送方窗口与进程路径校验消息来源，扩展位（`GUARD_EXT_*`）承载失联强杀、隐藏状态窗、禁用看门狗、AllowAllRunOp 与 BandAllRunOp 五类开关（自动强杀位已保留不再读取），心跳与状态共享内存供界面判断失联、查看钩子安装位图与策略来源；安装/卸载用 DLL 内生命周期锁串行，正常停止只撤钩子、保留模块映射，身份共享内存记录本项目 DLL 的实际基址，桌面端只按该基址复用模块，远程导出优先读取目标模块自己的导出表；GUI 的注入固定由宿主完成（64 位远程线程、32 位 `NeoJiYuTrainerInject32.exe`）；Python 的注入模式选项只影响命令行 `attach` 后调用导出的远程投递方式，线程 APC 那条路因为没有线程句柄可等，改为轮询模块表确认 DLL 是否真的加载；生命周期调用最长等 30 秒。`DriverLoader.py` 封装 `sc.exe`、IOCTL 与 Windows Driver Policy 查询，不在导入时加载驱动，安装时把 SYS 复制到 EXE 同级 `Data\Driver\` 再创建服务，卸载时清理 `Services` 与 `Enum\Root\LEGACY_*` 注册表键，内核强杀只走 JiyuGuard 设备；`Relaunch.py` 只负责崩溃后的 `-r1` 重新拉起（`-r2`/`-r3` 由注入端启动）；`Hotkey.py` 负责热键文本解析与虚拟键表，并把注册/注销转发给宿主 DLL；不创建自己的窗口或消息循环。 |
| `Shared/` | `NeoJiYuTrainer.ini` 设置存储（`[JTSettings]` 上游键名 + `[JTArgeement]`/`[Gui]`/`[DeviceAliases]` 扩展段）、数据路径、构建信息、版本与日志基础；不依赖界面功能。`HttpServer.py` 提供蓝屏、提权、反弹终端与文件传送共用的临时 HTTP 服务生命周期，`Logs/Runtime.py` 是核心模块的日志出口，界面启动时接到 `LogStore`，命令行接到 `CliLog`，核心代码不必依赖 Qt 或命令行日志对象；`Logs/Rotation.py` 在日志超过 5 MB 时把当前文件改名为 `-old1.log`，旧备份依次后移，最多保留五份（`-old1`～`-old5`，数字越大越旧）。 |
| `Resources/` | 仅放静态资源。图标源为 `Icons/App.svg`；`Native/` 放课堂防护、宿主与网络库的 x86/x64 DLL、`NeoJiYuTrainerInject32.exe`、可选内核驱动 `Driver/JiYuGuardDriver.sys` 及其哈希清单、上游许可证与说明文件。运行时通过 `Shared/Resources.py` 的 `resource_path()` 统一定位源码与解包目录，Qt 图标由界面项目的 `Resources.py` 适配。 |
| `NeoJiYuTrainerHooks/` | 独立原生项目：防护 Hook、输入拦截、远程命令与广播窗口菜单。宿主与注入端之间的所有 `WM_COPYDATA` 都要求目标进程专属令牌，并校验发送方窗口类、标题、所属进程与可执行文件路径；注入目标可以是 `StudentMain.exe`/`StudentMain64.exe`，也可以是可选的 `MasterHelper.exe`/`ProcHelper64.exe`；四者都要求同目录存在 `LibTDMaster.dll`，学生端还要求该模块已加载（与上游 DllMain 一致）。DLL 按宿主映像名进入学生端或助手模式：助手只装关机、进程启动与输入钩子子集，不启动状态窗、菜单、看门狗和伪桌面。学生端模式还负责右键菜单、显示时窗口化、ESC 退出假全屏、TDDesk/版本布局、状态窗日志与备用杀死、最小化到任务栏、`ukt` 手动解锁键鼠、失联三选一（7 秒倒计时自动重启），以及 BandAllRunOp 静默拒绝。学生端模式安装 39 个钩子（含 `CreateProcessAsUserW` / `CreateProcessWithTokenW`）；安装与卸载在 DLL 内用生命周期锁串行，状态窗线程异步创建，卸载后模块保留到学生端退出。远程启动判定覆盖 `CreateProcessW/A`、`WinExec`、`CreateProcessAsUserW` 与 `CreateProcessWithTokenW`，日志带 API 名；`CreateProcessAsUserW`/`WithToken` 是上游未覆盖的补充。策略优先读 `[JTSettings]`（与上游一致），读不到时才用命名共享内存；`Status.h` 定义状态共享内存，记录钩子安装位图、生效策略与模块身份基址。DLL 被命名为 `LibTDAjust.dll` 时会加载同目录的 `LibTDAjust.dll.bak.dll` 并转发 `TDAjustCreateInstance`，对应上游的启动期替换桩。`Hooks.cpp` 管注入、策略、消息来源校验与防护钩子；`Menu.cpp` 管广播窗口子类化与菜单，窗口的枚举、修复、假全屏和置顶全部由主程序宿主执行，与上游分工一致。由 `Build.bat` 单独构建，产物由 `Pack/` 收集进 `Resources/Native/`；Python 侧只通过 `Guard.py` 连接已注入模块、读取状态与发送控制指令。`disasm-lib`、`mhook` 是第三方裸源码，已按仓库统一的 clang-format 规则排版，升级时需用同一配置重新格式化。编译器不打在宿主机上，装在 `Pack/Dockerfile.native` 建出来的 `jiyu-native` 容器里。 |
| `NeoJiYuTrainerNet/` | 独立原生项目（Rust crate）：重放攻击的原生执行层，保持与旧 C++ 版本一致的 C ABI。`Src/JyUdpAttack.rs` 负责 UDP 批量发送、逐目标送达判定（ICMP 端口不可达、ICMP 回显、ARP 缓存）与 ARP 扫描；`Src/HttpServer.rs` 负责脚本托管（蓝屏/提权/反弹终端，可校验随机路径）与文件托管（`/b/<token>` 脚本、`/f/<token>/<index>` 流式文件）；`Src/ShellServer.rs` 负责反弹终端 TCP 会话、环形输出缓冲与连接替换；`Src/NetUtils.rs` 通过 `windows-sys` 封装 Winsock/IP Helper 与错误文本，`Src/JiYuNetApi.rs` 导出 `JiyuNetSendBatch`/`JiyuNetSendTracked`/`JiyuNetScanARP`/`JiyuNetVersion` 与 `JiyuScriptServer*`、`JiyuFileServer*`、`JiyuShellServer*`。发送与 HTTP/终端服务用 `parking_lot::Mutex` 管理共享状态。使用固定版本 Rust 1.100.1 在 `jiyu-native` 容器内分别构建 x64/x86 静态 CRT 的 `NeoJiYuTrainerNetX64.dll`/`X86.dll`，外部依赖 `windows-sys` 与 `parking_lot` 由 `Cargo.lock` 锁定；`rustfmt.toml` 固定 88 列、4 空格与 LF 排版，`Cargo.toml` 的 `[lints]` 拒绝通配符导入、缺失 `# Safety` 文档与无 `// SAFETY:` 说明的 `unsafe` 块。Python 侧只通过 `System/Net/Native.py` 调用：消息、文件托管、脚本与反弹终端缺导出时回退到纯 Python 实现；扫描与普通 `Udp.send` 没有回退，缺库直接报错；旧版 DLL 的 x86 修饰名会自动解析。 |
| `NeoJiYuTrainerHost/` | 独立原生项目（Rust crate）：对应旧 C++ 宿主与上游课堂助手的用户态模块，编成 `NeoJiYuTrainerHostX64.dll`/`NeoJiYuTrainerHostX86.dll`。内核强杀统一由 `DriverLoader.py` 操作 JiyuGuard 设备。`Src/TrainerWorker.rs` 实现课堂助手（定位学生端、按 `CKInterval` 定时 `RunCk` 修窗口、假全屏、破解密码），并在设置重读时重写策略共享内存；自动注入成功/失败通过 `OnSimpleMessageCallback` 通知 Python 界面。`Src/App.rs` 提供宿主状态、`Log/Host.log` 与隐藏宿主窗口（`WM_COPYDATA` 收发上游 `hk:`/`hkb:`/`hs:`/`hw:` 文本，并按令牌、注入端窗口与发送方进程校验来源），导出给 `Features/Classroom/Native.py` 调用。程序启动时用 `JiyuClassroomWatch` 启动窗口扫描，宿主是课堂防护的唯一注入方：自动或 `JiyuClassroomInject` 手动请求时，64 位目标由同位数进程远程线程加载、32 位目标由 `Src/Inject32.rs` 编出的注入器加载 `GuardX86.dll`，并校验状态共享内存确认安装成功，刚启动未加载 `LibTDMaster.dll` 的自检拒绝会自动重试；停止由 `JiyuClassroomUnloadVirus` 走 `hk:ckend` 卸载钩子并保留模块映射；再次启用时在已加载模块内远程调用 `JiyuGuardInstall`（`Src/PeHelper.rs` 解析导出 RVA，x86 交给 `Inject32 --call`）。正常卸载不 `FreeLibrary`；只有被自检拒绝的模块才释放：32 位目标交给同一注入器卸载，64 位目标由宿主远程线程调用 `FreeLibrary`。`Src/App.rs` 另有 `JiyuClassroomHostBye` 供一次性命令行注入后解除托管。宿主通过进程定位到学生端时会把完整路径写回 `[JTSettings]` 的 `StudentMainPath`，学生端被结束后桌面端仍能按这个路径重新拉起。宿主读取 `AutoGuard`：关闭时仍扫描修复窗口，但跳过自动注入；运行期重新打开会对当前学生端补注入。底层 Win32/WDK 调用通过 `windows-sys`，跨线程状态用 `parking_lot::Mutex`，依赖由 `Cargo.lock` 锁定；x86 导出保留旧 C++ 的 `_Name@N` 修饰名。 |
| `NeoJiYuTrainerDriver/` | 独立原生项目：旧式内核驱动、自保护、进程强杀与 IOCTL。保护表按“PID + 进程创建时间”匹配，只允许调用者登记/移除自己的进程，PID 复用后不会误保护；进程回调剥掉结束/读写内存/远程线程/挂起恢复权限，线程回调剥掉结束/挂起/改上下文权限。强杀先走最小权限的进程句柄，被拒绝后再逐线程同步终止（不把指向驱动映像的 APC 排到目标线程），请求携带创建时间并拒绝 PID 4 与关键系统进程。只保留本项目自己的 `0x800–0x804` 五个功能码；驱动 IOCTL 成功只代表请求已发出，进程是否消失由 Python 侧复核。由 `Build.ps1` 在 `jiyu-native` 容器内构建并签名，产物与 `JiYuGuardDriver.sys.sha256` 清单一起随包分发，`Pack/VerifyDriver.ps1` 在打包前校验 x64、签名者与哈希。Python 侧只通过 `DriverLoader.py` 调用，GUI 启动时按高级配置自动安装并保护本进程，安装副本固定在 EXE 同级 `Data\Driver\`，SYS 内容变化时会重启服务加载新驱动。容器参数写在根目录 `compose.yaml`。 |

版本号唯一来源是 `Shared/Version.py` 的 `__version__`；核心包 `__init__.py` 只重新导出，`Shared/BuildInfo.py` 转调版本读取接口并提供构建时间。`Packets/Constants.py` 只维护报文相关常量，不能把版本号放回该文件。

### GUI 装配与功能适配

- `NeoJiYuTrainerUI/Gui/Window/Main.py` 的 `MainWindow` 显式创建页面和服务、连接信号并保留 Qt 槽与事件入口；具体交互交给 `Gui/Service.py`、`Gui/Menu/Service.py`、`Gui/Workers/Service.py`、`Gui/Window/Service.py`、`Gui/Window/Tray.py` 和各页面目录的 `Service.py`。
- 页面位于 `NeoJiYuTrainerUI/Features/<功能>/Gui/Page.py`,与核心包同名功能目录一一对应;同目录的 `Service.py` 负责页面内交互协调,需要 Qt 信号适配时放同目录的 `Data.py`。界面只调用核心包的服务与数据约定,不导入核心包内部的私有实现,也不把 Qt 对象传回核心包。
- 导航常量位于 `Gui/Window/Data.py`，`Gui/Menu/Service.py` 注册一级入口、页面路由与返回按钮；`Gui/Menu/Sidebar.py` 处理侧边栏绘制、宽度动画与顶部工具按钮排列。侧边栏只有一级入口，组内页面由 `TabbedPage` 用 `Pivot` 承载。
- `Gui/Widgets/Common.py` 提供 `FluentCard`、`FluentDialog`、`FluentComboBox`、浮出层圆角的覆盖函数，页面与卡片的标题行（`page_heading`、`card_heading`）与标题旁的解释按钮（`info_button`），连接参数与任务栏；`Gui/Widgets/Page.py` 提供页面基类、文件树和日志表格；`Gui/Theme.py` 集中保存视觉数值。
- `Gui/Workers/Tasks.py` 定义后台线程与结果信号，`Gui/Workers/Service.py` 管理排队、取消和线程收尾。失败信号携带异常消息与堆栈，由 GUI 主线程恢复界面状态。
- 只有 `Gui/Data.py` 的 `ConnectionState` 属于跨页面共用数据；设备备注的数据约定与业务在 `Features/Names/Data.py`、`Service.py`，`Features/Names/Gui/Data.py` 的 `DeviceAliasStore` 只做 Qt 信号适配；日志实体在 `Features/Logs/Data.py`，带线程通知与持久化的 `LogStore` 位于 `Features/Logs/Gui/Data.py`；设置键与存储在 `Features/Settings/Data.py`、`Service.py`，页面在 `Features/Settings/Gui/Page.py`。
- 配置统一存 `Data/NeoJiYuTrainer.ini`：`[JTSettings]` 使用上游键名，`[JTArgeement]`、`[Gui]`、`[DeviceAliases]` 是本项目扩展段；文件由 `Shared/Settings.py` 读写（UTF-16 带 BOM，兼容 Win32 Profile API），代码里仍用 `core/...`、`gui/...` 路径键，映射表在 `Shared/Settings.py` 的 `KEY_SPECS`。

### 打包与测试

- `Pack/` 只放构建脚本、PyInstaller 配置、版本资源生成器、签名与驱动校验脚本；运行时入口为 `NeoJiYuTrainer/__main__.py`，静态图标按 `NeoJiYuTrainer/Resources/Icons/App.svg` 收集。
- `.github/workflows/Build.yml` 为可复用打包流程；`NightlyBuild.yml` 在推送 `main` 且涉及核心包、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/`、界面项目、`Pack/`、`Scripts/`、`requirements.txt` 或工作流文件时构建；`Release.yml` 仍仅手动触发，详见[版本规范](Versioning.md)。
- `Tests/Unit/` 检查报文、业务与配置单元;`Tests/Integration/` 检查入口和跨模块协作,其中 `TestLayout.py` 检查底层依赖方向、显式导入、核心包除 `Start/` 外不出现 Qt 与界面项目导入,并确认业务模块能在没有 Qt 的环境里导入;`Tests/Gui/` 检查窗口与页面,`Tests/Pack/` 检查版本、工作流与打包布局。公共离线替身集中在 `Tests/Fixtures/Offline.py`,测试不执行真实目标发送或网络配置变更。
- 全量发现使用 `python -B -m unittest discover -s Tests -t .`，保证按 `Tests` 包导入；单个模块使用完整包名，例如 `python -B -m unittest Tests.Gui.TestWindow -v`。截图工具为 `python -B -m Tests.Gui.VerifyGui --screenshot <截图路径>`。
- `Scripts/` 保留虚拟环境启动与本机自测入口；`TestLocalIp.py` 是真实本机报文收发自测，`TestDriver.py` 是测试签名隔离机上的真实内核驱动冒烟，二者都与离线测试套件分开。

## 新增功能

1. 在 `NeoJiYuTrainer/Features/<功能>/` 建立有独立职责的功能包；业务参数与数据约定按需放入 `Data.py`，可复用流程放入不依赖 Qt 的 `Service.py`。通用编解码、网络/系统接口和配置继续复用各自基础模块。
2. 需要 CLI 时，在功能的 `Cli.py` 定义 `register()` 并注册本功能参数，在 `Start/Parser.py` 的对应分组显式调用；在 `Start/Cli.py` 接入执行分发。
3. 需要界面时,在 `NeoJiYuTrainerUI/Features/<功能>/Gui/` 下定义 `Page.py`,交互协调按需放入同目录的 `Service.py`,Qt 数据通知适配按需放入 `Data.py`。在 `Gui/Window/Main.py` 显式导入、创建页面和服务、连接信号与槽,并更新 `Gui/Window/Data.py` 的导航描述及相关菜单装配;仅有内部服务的功能不必创建页面。
4. 耗时任务交给 `NeoJiYuTrainerUI/Gui/Workers/` 的线程与任务服务；通用控件复用 `Gui/Widgets/`。核心服务保持独立于窗口和 Qt 对象，界面不得反向被核心包导入。
5. 涉及原生行为时，修改 `NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/` 或 `NeoJiYuTrainerDriver/` 的源码，按各自 `Build.ps1` 重建并把产物同步到 `NeoJiYuTrainer/Resources/Native/`，再在 `Pack/NeoJiYuTrainer.spec` 里确认收集规则。
6. 业务、报文与参数单元测试放入 `Tests/Unit/`，CLI/跨模块流程放入 `Tests/Integration/`，界面与线程行为放入 `Tests/Gui/`，打包或版本变化补 `Tests/Pack/`，共用替身复用 `Tests/Fixtures/Offline.py`。按影响范围更新 [CLI 文档](../Usage/Cli.md)、[GUI 文档](../Usage/Gui.md) 与本结构说明；新增依赖写入依赖清单并说明打包影响。提交类型与作用域按[项目作用域](Contributing.md#项目作用域)选择。

## 本地生成目录

| 路径 | 用途 | 清理方式 |
| --- | --- | --- |
| `.venv/` | Python 虚拟环境 | 保留供开发和构建使用 |
| `Build/` | 全部生成物：PyInstaller 中间文件、构建资源、测试与截图临时目录、驱动签名临时材料 | 整目录可删，构建脚本按需重建；构建前清理会自动删除 |
| `Output/` | 最终 EXE | 保留需要运行或分发的产物 |
| `Data/` | 便携数据目录：EXE 同级生成，源码运行时位于项目根目录；保存设备备注与关闭窗口行为；日志与崩溃报告都在 `Log/` 里（`Runtime.log` 界面日志、`Cli.log` 命令行日志、`Host.log` 原生宿主日志、`CrashInfo-*.txt` 未捕获异常、`Fatal.log` 硬崩溃） | 需要保留配置时随 EXE 一起移动，删除后恢复默认；也可在 GUI“设置”页底部清除；脚本与文档都不删除它 |

以上目录及 `__pycache__/`、工具缓存均由 `.gitignore` 排除（其中用户数据按 `/Data/` 规则排除），不提交 Git。根目录不保留重复的旧入口文件或遗留截图。

## 相关文档

- [CLI 模式使用说明](../Usage/Cli.md)
- [GUI 模式使用说明](../Usage/Gui.md)
- [EXE 构建说明](Build.md)
- [开发与提交规范](Contributing.md)
