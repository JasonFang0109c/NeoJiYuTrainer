# 开发与验证

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [提交规范](Commits.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

## 开发环境

Python 3.14.10；虚拟环境 `.venv` 与依赖由 uv 管理，命令行模式只依赖标准库，GUI 使用 PySide6，EXE 打包使用 PyInstaller。原生编译另需 Windows 容器，见[原生构建](Native.md)。

```powershell
uv sync
```

`.python-version` 固定解释器版本，`pyproject.toml` 声明运行时依赖与 `dev` 依赖组（本地开发工具目前是 ruff），`uv.lock` 锁定全部精确版本。`dev` 组不进 EXE；CI 构建使用 `uv sync --locked --no-dev`。源码运行入口为 `uv run python -m NeoJiYuTrainer` 或 `.venv\Scripts\python.exe -m NeoJiYuTrainer`（无参数 GUI，带参数 CLI），启动分流见[项目结构](Structure.md#入口与命令行)。

## 验证

验证跟着改动走：只做本次改动真正能打断的检查，不为“稳妥”跑无关全套流程。

| 改动内容 | 需要做 | 不需要做 |
| --- | --- | --- |
| 只改 Markdown、注释、Docstring | 通读并确认示例命令、路径与链接有效 | 测试、`compileall`、构建、截图 |
| 只改测试文件 | 运行被改测试文件 | 全量测试、`compileall`、构建 |
| 改 `NeoJiYuTrainer/Features/` 非界面业务、`Packets/`、`System/`、`Shared/` | 对应 `NeoJiYuTrainerTests/Unit`、`NeoJiYuTrainerTests/Integration`；跨模块或报文布局改动跑全量 | 截图、构建 |
| 改命令行启动或 `Features/*/Cli.py` | `NeoJiYuTrainerTests.Unit.TestCliParser` 及对应 `NeoJiYuTrainerTests.Integration.TestCliCommands`、`TestCliLifecycle`、`TestEntry` | 截图、构建 |
| 改 `NeoJiYuTrainerUI/Gui/`（含 `Application.py` 启动入口）或 `NeoJiYuTrainerUI/Features/*/` 逻辑（线程、任务、信号） | `NeoJiYuTrainerTests.Gui.TestWindow` 与对应界面/业务测试 | 截图（外观也变时除外） |
| 改 GUI 外观、布局、文案或交互 | `NeoJiYuTrainerTests.Gui.TestWindow` 与对应界面测试，并按需截图 | 全量测试 |
| 改 `Pack/`、`Scripts/`、依赖清单、构建配置 | 实际执行[构建](Build.md#构建-exe)并用产出 EXE 冒烟 | 全量测试（除非同时改 Python/界面/原生） |
| 改原生项目逻辑 | 容器内对应 `Build.ps1` 重建并同步 `Resources/Native/`，再构建 EXE 并冒烟 | 全量测试（除非同时改 Python/界面） |
| 只改 C/C++ 排版或 Doxygen 注释 | 容器内执行 `clang-format --dry-run --Werror <文件>` 等，完整命令见[格式化命令](Style.md#格式化命令)；纯排版不重建产物 | 全量测试、截图 |
| 只改 Rust 排版或文档注释 | 容器内执行 `cargo fmt --all -- --check`、`cargo clippy`（Host 带 `--lib --bin neojy_inject32`），完整命令见[格式化命令](Style.md#格式化命令)；纯排版不重建产物 | 全量测试、截图 |
| 同时涉及多类 | 取并集，每项只做一次 | — |

```powershell
# 单个测试文件
.\.venv\Scripts\python.exe -B -m unittest NeoJiYuTrainerTests.Unit.TestCliParser -v
# 全量
.\.venv\Scripts\python.exe -B -m unittest discover -s NeoJiYuTrainerTests -t . -v
```

- `NeoJiYuTrainerTests/Unit/` 覆盖报文、业务、配置与系统辅助；`NeoJiYuTrainerTests/Integration/` 覆盖入口、CLI 生命周期与跨模块协作；`NeoJiYuTrainerTests/Gui/` 覆盖窗口、页面与日志；`NeoJiYuTrainerTests/Pack/` 覆盖版本、工作流与打包配置。共用离线替身在 `NeoJiYuTrainerTests/Fixtures/Offline.py`。
- 截图命令：`.\.venv\Scripts\python.exe -B -m NeoJiYuTrainerTests.Gui.VerifyGui --page <页面> --screenshot <路径>`，深色主题加 `--theme dark`。验证数据固定在 `Build/VerifyGuiData`，测试临时目录在 `Build/TestData`，不碰 `Output/Data`；截图工具不启动原生宿主，不会向真实学生端注入防护；测试截图结束由 `Pack/CleanBuild.ps1` 清理。
- `compileall` 只在无法运行测试时使用（例如入口脚本或打包钩子）；测试能跑起来就不必单独执行。
- 测试不稳定时先确认是否与本次改动相关；无关失败如实报告，不反复重跑掩盖。

### 本机 IP 自测

没有第二台设备时，用本机 IPv4 验证真实 UDP 报文：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
```

脚本自动选择本机局域网地址，在系统分配的空闲端口依次验证文本消息、远程命令、重启、关机、注销与连续发送，无需安装学生端；可用 `--target 127.0.0.1`、`--repeat`、`--port` 调整。该脚本创建真实 UDP 套接字，不属于 `unittest` 离线套件（离线测试期间全局禁止真实网络访问）。

## 运行日志

仅在改动 GUI/CLI、业务、原生模块的日志行为或调用点时适用。所有文本日志采用统一格式“毫秒级本地时间、线程/进程标识、等级、模块与行号、功能分类、消息、可选详情”，多行与异常堆栈以缩进续行写入。等级语义：`DEBUG` 记录参数、进度、内部步骤、静默回退与已捕获异常堆栈；`INFO` 记录生命周期与成功节点；`WARNING` 记录可恢复问题、降级/回退与用户可见的失败；`ERROR` 记录操作失败与未捕获异常。发布版默认阈值 `WARNING`，因此所有失败分支至少写 `WARNING`/`ERROR`，debug 构建记录全部等级与 traceback。

- GUI 日志（`LogStore`）：正常版默认 `WARNING`，设置页可切到 `INFO`/`ERROR`；调试版固定从 `DEBUG` 起全量记录，下拉框禁用。写盘失败通过 `storageError` 信号提示并保留内存记录；关闭后不再重新打开文件，赋值新的 `log_path` 会重新启用。功能分类常量见 `Features/Logs/Data.py` 的 `LOG_CATEGORY_NAMES`，新增分类需同步日志页筛选与 [GUI 设置](../Usage/GuiSettings.md#运行日志)。
- 核心模块通过 `Shared/Logs/Runtime.py` 的 `debug/info/warning/error/exception` 写日志，不依赖 Qt；`exception` 自动附带异常类型与 traceback。界面启动后接到 `LogStore`，CLI 接到 `CliLog`；接收方决定阈值。被捕获的失败分支优先用 `Runtime.exception` 或 `traceback.format_exc()` 记录堆栈，静默回退（原生库缺失、旧导出、探测失败等）至少在 `DEBUG` 留痕一次。
- 未捕获异常：`NeoJiYuTrainerUI/Gui/Application.py` 包装 `sys.excepthook`、`threading.excepthook` 与 `sys.unraisablehook`，把异常类型、消息与完整堆栈写入运行日志；`Shared/Crash.py` 另写 `CrashInfo-<时间>.txt` 并在 `Runtime.log` 追加 ERROR 摘要，下次启动提示一次。`faulthandler` 硬崩溃只写 `Fatal.log`，需手动查看。`Application.py` 的单实例启动失败在日志库就绪前会缓存并在窗口创建后回放，无法回放时追加到 `Runtime.log` 并写 stderr。
- CLI 日志写 `Log/Cli.log`（`Shared/Logs/Cli.py` 的 `CliLog`，只依赖标准库）：正常版 `WARNING`/`ERROR`，调试版 `DEBUG` 起；`Start/Cli.py` 顶层异常用 `Runtime.exception` 写 traceback，设备备注解析失败、设置/调试/日志/课堂防护命令的失败分支均写 `WARNING`/`ERROR`。仅查看帮助或版本（`-h`/`--help`/`-V`/`--version`）不创建数据目录、不写日志；`main()` 用 `finally` 清理日志 sink。CLI 参数摘要不记录消息/命令正文；调试日志可能包含路径等元数据，分享前注意。
- 日志文件位于数据目录 `Log/`：`Runtime.log`、`Cli.log` 超过 5 MB 时轮转为 `-old1`～`-old5`（数字越大越旧）；`Runtime.log` 界面最多载入最近 2000 条。`Host.log`（原生宿主）采用 `[YYYY-MM-DD HH:MM:SS.mmm] [D|I|W|E]` 格式、全等级记录并按 5 MB 轮转五份；`Net.log`（原生网络库）格式相同、记录 `WSAStartup`/监听/发送/读取失败，UDP 批量与跟踪发送按目标聚合失败次数与错误码，由 `System/Net/Native.py` 设置路径；`Guard-<pid>.log`（注入防护 DLL）带 `[D|I|W|E]` 等级、4 MB 轮转五份，写入失败通过 `OutputDebugStringW` 输出诊断。原生日志打开/写入/轮转失败不得静默。
- 内核驱动使用 `DbgPrintEx(DPFLTR_IHVDRIVER_ID, ...)` 按 `[E]`/`[W]`/`[I]`/`[D]` 输出到内核调试器：默认配置只显示 Error 级，其余等级需用 DebugView 或 WinDbg 配置 Debug Print Filter 后查看（参考 [Reading and Filtering Debugging Messages](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/reading-and-filtering-debugging-messages)）。
- 日志字段约定：密码、令牌与消息/命令正文不写入日志（需要排查时只记录长度）；关键节点带目标、PID、端口、路径、文件数与耗时；轮询/心跳等高频失败用状态去重，首次记录 `WARNING`（含堆栈），持续失败降为 `DEBUG`，恢复时记录 `INFO`。改动日志筛选、导出、删除或展示行为时同步 [GUI 设置与数据](../Usage/GuiSettings.md#运行日志) 与 `NeoJiYuTrainerTests/Gui/TestWindow.py`、`TestLogPage.py`、`TestLogStore.py`、`NeoJiYuTrainerTests/Unit/TestLogRuntime.py`。
