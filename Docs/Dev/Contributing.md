# 开发与验证

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [提交规范](Commits.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

## 开发环境

Python 3.14，虚拟环境目录 `.venv`；命令行模式只依赖标准库，GUI 使用 PySide6，EXE 打包使用 PyInstaller。原生编译另需 Windows 容器，见[原生构建](Native.md)。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
```

`requirements-dev.txt` 只装本地开发工具（目前是 ruff），不进 EXE。源码运行入口为 `python -m NeoJiYuTrainer`（无参数 GUI，带参数 CLI），启动分流见[项目结构](Structure.md#入口与命令行)。

## 验证

验证跟着改动走：只做本次改动真正能打断的检查，不为“稳妥”跑无关全套流程。

| 改动内容 | 需要做 | 不需要做 |
| --- | --- | --- |
| 只改 Markdown、注释、Docstring | 通读并确认示例命令、路径与链接有效 | 测试、`compileall`、构建、截图 |
| 只改测试文件 | 运行被改测试文件 | 全量测试、`compileall`、构建 |
| 改 `NeoJiYuTrainer/Features/` 非界面业务、`Packets/`、`System/`、`Shared/` | 对应 `Tests/Unit`、`Tests/Integration`；跨模块或报文布局改动跑全量 | 截图、构建 |
| 改命令行启动或 `Features/*/Cli.py` | `Tests.Unit.TestCliParser` 及对应 `Tests.Integration.TestCliCommands`、`TestCliLifecycle`、`TestEntry` | 截图、构建 |
| 改 `NeoJiYuTrainerUI/Gui/`、`Start/Gui.py` 或 `Features/*/Gui/` 逻辑（线程、任务、信号） | `Tests.Gui.TestWindow` 与对应界面/业务测试 | 截图（外观也变时除外） |
| 改 GUI 外观、布局、文案或交互 | `Tests.Gui.TestWindow` 与对应界面测试，并按需截图 | 全量测试 |
| 改 `Pack/`、`Scripts/`、依赖清单、构建配置 | 实际执行[构建](Build.md#构建-exe)并用产出 EXE 冒烟 | 全量测试（除非同时改 Python/界面/原生） |
| 改原生项目逻辑 | 容器内对应 `Build.ps1` 重建并同步 `Resources/Native/`，再构建 EXE 并冒烟 | 全量测试（除非同时改 Python/界面） |
| 只改 C/C++ 排版或 Doxygen 注释 | 容器内执行 `clang-format --dry-run --Werror <文件>` 等，完整命令见[格式化命令](Style.md#格式化命令)；纯排版不重建产物 | 全量测试、截图 |
| 只改 Rust 排版或文档注释 | 容器内执行 `cargo fmt --all -- --check`、`cargo clippy`（Host 带 `--lib --bin neojy_inject32`），完整命令见[格式化命令](Style.md#格式化命令)；纯排版不重建产物 | 全量测试、截图 |
| 同时涉及多类 | 取并集，每项只做一次 | — |

```powershell
# 单个测试文件
.\.venv\Scripts\python.exe -B -m unittest Tests.Unit.TestCliParser -v
# 全量
.\.venv\Scripts\python.exe -B -m unittest discover -s Tests -t . -v
```

- `Tests/Unit/` 覆盖报文、业务、配置与系统辅助；`Tests/Integration/` 覆盖入口、CLI 生命周期与跨模块协作；`Tests/Gui/` 覆盖窗口、页面与日志；`Tests/Pack/` 覆盖版本、工作流与打包配置。共用离线替身在 `Tests/Fixtures/Offline.py`。
- 截图命令：`.\.venv\Scripts\python.exe -B -m Tests.Gui.VerifyGui --page <页面> --screenshot <路径>`，深色主题加 `--theme dark`。验证数据固定在 `Build/VerifyGuiData`，测试临时目录在 `Build/TestData`，不碰 `Output/Data`；测试截图结束由 `Pack/CleanBuild.ps1` 清理。
- `compileall` 只在无法运行测试时使用（例如入口脚本或打包钩子）；测试能跑起来就不必单独执行。
- 测试不稳定时先确认是否与本次改动相关；无关失败如实报告，不反复重跑掩盖。

### 本机 IP 自测

没有第二台设备时，用本机 IPv4 验证真实 UDP 报文：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
```

脚本自动选择本机局域网地址，在系统分配的空闲端口依次验证文本消息、远程命令、重启、关机、注销与连续发送，无需安装学生端；可用 `--target 127.0.0.1`、`--repeat`、`--port` 调整。该脚本创建真实 UDP 套接字，不属于 `unittest` 离线套件（离线测试期间全局禁止真实网络访问）。

## 运行日志

仅在改动 GUI/CLI 日志行为、调用点时适用；日志格式统一为规范文本（毫秒级本地时间、线程 ID、线程名、级别、模块与行号、功能分类、消息、可选详情）。GUI 运行日志遵循 [日志规范](https://itliwei.github.io/technology/engineer/develop/logger.html)，等级为 `DEBUG`/`INFO`/`WARNING`/`ERROR`（`warn` 写作 `warning`）。

- 正常版默认 `WARNING`，设置页可切到 `INFO`/`ERROR`；调试版固定从 `DEBUG` 起全量记录，下拉框禁用。阈值只决定是否写入列表与 `Log/Runtime.log`。
- 新增 GUI 日志优先调用 `LogStore.debug/info/warning/error`，关键节点带目标、端口、文件名、耗时等定位信息，异常附带堆栈；不记录密码、令牌等敏感信息。日志页功能/等级筛选、多选导出与删除的行为变更需同步 [GUI 设置与数据](../Usage/GuiSettings.md#运行日志) 与 `Tests/Gui/TestWindow.py`、`TestLogPage.py`、`TestLogStore.py`。
- 日志文件超过 5 MB 时当前文件改名为 `-old1.log`，旧备份依次后移，最多保留五份（`-old1`～`-old5`，数字越大越旧）；内存与列表最多保留最近 2000 条。
- 核心模块（UDP 发送与送达判定、本机出口地址、文件服务下载与重试、反弹终端连回/断开、扫描进度、课堂防护注入/卸载、驱动 `sc.exe` 返回码等）通过 `Shared/Logs/Runtime.py` 写同一份日志，不依赖 Qt 或由界面逐条转发；界面启动时接到 `LogStore`，CLI 接到 `CliLog`。
- CLI 日志写 `Log/Cli.log`，规则在 `Shared/Paths.py` 与 `Shared/Logs/Cli.py` 的 `CliLog`（只依赖标准库，不允许导入 Qt/`LogStore`）：正常版 `WARNING`/`ERROR`，调试版 `DEBUG`；无等级开关。CLI 参数摘要不记录消息/命令正文；调试日志可能包含路径等元数据，分享前注意。
- 仅查看帮助或版本（`-h`/`--help`/`-V`/`--version`，含子命令帮助）不创建数据目录、不写日志；`Start/Cli.py` 的 `main()` 用 `finally` 关闭日志句柄。
- 驱动防护 DLL 日志在数据目录 `Log/Guard-<pid>.log`，4 MB 轮转，同样保留五份备份；格式附带 PID。
