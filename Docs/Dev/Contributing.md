# 开发与验证

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [提交规范](Commits.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

在仓库根目录[准备开发环境](Build.md#环境准备)。CLI 使用 Rich，GUI 使用 PySide6，打包使用 PyInstaller。重建原生组件另需 [Windows 容器](Native.md#原生构建容器)。

## 验证

按改动选择检查项。涉及多类改动时合并检查，重复项只做一次。

| 改动内容 | 需要做 | 不需要做 |
| --- | --- | --- |
| 只改 Markdown、注释、Docstring | 核对示例命令、路径和链接。文档链接可用 `NeoJiYuTrainerTests.Integration.TestDocs` 检查 | 全量测试、`compileall`、构建、截图 |
| 只改测试文件 | 运行被改测试文件 | 全量测试、`compileall`、构建 |
| 改 `NeoJiYuTrainer/Features/` 非界面业务、`Packets/`、`System/`、`Shared/` | 对应 `NeoJiYuTrainerTests/Unit`、`NeoJiYuTrainerTests/Integration`；跨模块或报文布局改动跑全量 | 截图、构建 |
| 改命令行启动或 `Features/*/Cli.py` | `NeoJiYuTrainerTests.Unit.TestCliParser` 及对应 `NeoJiYuTrainerTests.Integration.TestCliCommands`、`TestCliLifecycle`、`TestEntry` | 截图、构建 |
| 改 `NeoJiYuTrainerUI/Gui/` 或 `NeoJiYuTrainerUI/Features/` 的启动、线程、任务、信号 | `NeoJiYuTrainerUITests.TestWindow` 与对应界面、业务测试 | 截图（外观也变时除外） |
| 改 GUI 外观、布局、文案或交互 | `NeoJiYuTrainerUITests.TestWindow` 与对应界面测试，并截图复核受影响页面 | 全量测试 |
| 改 `Pack/`、`Scripts/`、依赖清单、构建配置 | 实际执行[构建](Build.md#构建-exe)并用产出 EXE 冒烟 | 全量测试（除非同时改 Python/界面/原生） |
| 改原生项目逻辑 | 容器内对应 `Build.ps1` 重建并同步 `Resources/Native/`，再构建 EXE 并冒烟 | 全量测试（除非同时改 Python/界面） |
| 只改 C/C++ 排版或文档注释 | 容器内执行 `clang-format --dry-run --Werror <文件>` 等，完整命令见[格式化命令](Style.md#格式化命令)；纯排版不重建产物 | 全量测试、截图 |
| 只改 Rust 排版或文档注释 | 容器内执行 `cargo fmt --all -- --check`、`cargo clippy`（Host 带 `--lib --bin neojy_inject32`），完整命令见[格式化命令](Style.md#格式化命令)；纯排版不重建产物 | 全量测试、截图 |

```powershell
# 单个测试文件
.\.venv\Scripts\python.exe -B -m unittest NeoJiYuTrainerTests.Unit.TestCliParser -v
# 全量（MIT）
.\.venv\Scripts\python.exe -B -m unittest discover -s NeoJiYuTrainerTests -t . -v
# 全量（GPL 界面）
.\.venv\Scripts\python.exe -B -m unittest discover -s NeoJiYuTrainerUITests -t . -v
```

测试目录、覆盖范围和许可边界见[项目结构](Structure.md#打包与测试)。

截图时用 `--page` 选择页面，`--screenshot` 指定保存路径。深色主题加 `--theme dark`，填入示例数据加 `--sample`。

```powershell
.\.venv\Scripts\python.exe -B -m NeoJiYuTrainerUITests.VerifyGui --page <页面> --screenshot <路径>
```

截图数据在 `Build/VerifyGuiData/`，工具不启动原生宿主。窗口和集成测试等使用 `Build/TestData/`，与 `Output/Data/` 隔离。验证后运行[清理脚本](Build.md#清理脚本)。

`VerifyGui` 只创建源码窗口；退出码 `0` 仅表示 PNG 已保存，仍须读取检查画面。它不验证 EXE；发布程序检查见[构建后检查](Build.md#构建后检查)。

### 本机 IP 自测

没有第二台设备时，用本机 IPv4 验证真实 UDP 报文：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
```

脚本默认选择本机局域网 IPv4 和系统分配的空闲端口，验证文本、命令、设备操作及连续发送。可用 `--target 127.0.0.1`、`--repeat`、`--port` 调整。此脚本使用真实 UDP 套接字，与禁止真实网络访问的 `unittest` 离线套件分开运行。

## 运行日志

核心模块通过 `Shared/Logs/Runtime.py` 写日志。GUI 接到 `LogStore`，CLI 接到 `CliLog`，由接收方决定记录哪些等级。正常版默认记录 `WARNING` 及以上，调试版固定从 `DEBUG` 开始。

| 等级 | 记录内容 |
| --- | --- |
| `DEBUG` | 参数、进度、内部步骤、静默回退及已捕获异常的堆栈 |
| `INFO` | 启动、退出、操作成功、故障恢复 |
| `WARNING` | 可恢复问题、功能降级、用户可见的失败 |
| `ERROR` | 操作失败、未捕获异常 |

文本记录包含本地时间（毫秒）、线程或进程标识、等级、模块与行号、分类、消息及可选详情。多行详情和堆栈缩进续写。

- 失败至少记一条 `WARNING` 或 `ERROR`。捕获异常时用 `Runtime.exception()` 附上异常类型和堆栈，静默回退也要在 `DEBUG` 留痕。
- 轮询等高频操作按状态去重。首次失败记 `WARNING` 和堆栈，持续失败降为 `DEBUG`，恢复时记 `INFO`。
- 按需记录目标、PID、端口、路径、文件数和耗时。密码、令牌、消息和命令正文不得写入日志，排查正文问题时只记录长度。

### 日志文件与排查

日志位于 `Data/Log/`，文件大小和备份顺序见[轮转说明](../Usage/Gui.md#运行日志)。Python 的轮转逻辑在 `Shared/Logs/Rotation.py`。

| 场景 | 查看位置与处理方式 |
| --- | --- |
| GUI 写盘失败 | `NeoJiYuTrainerUI/Features/Logs/Data.py` 的 `LogStore` 发出 `storageError`，内存保留最近 2000 条记录。关闭后需重新指定非空 `log_path` 才恢复写入 |
| 主窗口尚未创建 | `Gui/Application.py` 暂存最多 50 条单实例日志，窗口就绪后补写。单实例服务启动失败时尝试写入标准错误和 `Runtime.log` |
| CLI 退出或出错 | `Start/Cli.py` 在 `finally` 中移除日志接收方，并向标准错误报告写盘失败。正常查看帮助、版本或 `--licenses` 会在初始化日志前退出 |
| 未捕获的 Python 异常 | `Gui/Application.py` 包装 `sys.excepthook`、`threading.excepthook` 和 `sys.unraisablehook`，把异常和堆栈写入运行日志 |
| 崩溃报告 | `Shared/Crash.py` 生成 `CrashInfo-<时间>.txt`，在 `Runtime.log` 追加摘要。下次 GUI 启动时按 `Pending.txt` 提示一次。严重崩溃可能只在 `Fatal.log` 留下堆栈 |
| 原生日志 | 宿主和网络库分别写 `Host.log`、`Net.log`，防护 DLL 按进程写日志。等级缩写为 `D`、`I`、`W`、`E`。打开、写入或轮转失败时须保留诊断信息 |

正常版 GUI 可在设置页改用 `INFO` 或 `ERROR`。新增分类时更新 `NeoJiYuTrainer/Features/Logs/Data.py` 的 `LOG_CATEGORY_NAMES`、页面筛选和[用户指南](../Usage/Gui.md#运行日志)。

日志回归测试分两组。

- 核心包 `NeoJiYuTrainerTests/Unit/` 下的 `TestLogRuntime.py`、`TestLogsCli.py` 和 `TestCrash.py`。
- 界面包 `NeoJiYuTrainerUITests/` 下的 `TestLogStore.py`、`TestLogPage.py` 和 `TestWindow.py`。
