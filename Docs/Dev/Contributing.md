# 开发与验证

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [提交规范](Commits.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

在仓库根目录[准备开发环境](Build.md#环境准备)。CLI 使用 Rich，GUI 使用 PySide6，打包使用 PyInstaller。重建原生组件另需 [Windows 容器](Native.md#原生构建容器)。

## 验证

按改动路径取首个匹配项，目录含子目录，混合改动只检查一次。

| 改动路径 | 检查范围 | EXE 构建与冒烟 |
| --- | --- | --- |
| `NeoJiYuTrainer/`、`NeoJiYuTrainerUI/`、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`Pack/`、`Scripts/`、`.github/workflows/`、`pyproject.toml`、`uv.lock` 或 `.python-version` | 全量核心测试、界面测试和 `compileall` | [构建四个 EXE](Build.md#构建-exe)并[冒烟](Build.md#构建后检查) |
| `NeoJiYuTrainerTests/` 或 `NeoJiYuTrainerUITests/`，且未命中上行路径 | 全量核心测试、界面测试和 `compileall` | 跳过 |
| 其他路径，如 `Docs/`、根目录 Markdown 和 `.gitmessage` | 跳过测试与编译 | 跳过 |

文档改动须核对命令、路径和链接。代码格式检查见[格式化命令](Style.md#格式化命令)。改动原生逻辑或原生构建配置时，先[重建受影响的原生组件](Native.md#原生项目构建)并同步产物。改动 GUI 外观、布局、文案或交互时，截图复核受影响页面。

全量检查依次运行以下命令，失败即停。离屏模式只设在当前 PowerShell 进程中，用于界面测试。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s NeoJiYuTrainerTests -t . -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$previousQtPlatform = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = "offscreen"
    .\.venv\Scripts\python.exe -B -m unittest discover -s NeoJiYuTrainerUITests -t . -v
    $uiExitCode = $LASTEXITCODE
} finally {
    if ($null -eq $previousQtPlatform) {
        Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    } else {
        $env:QT_QPA_PLATFORM = $previousQtPlatform
    }
}
if ($uiExitCode -ne 0) { exit $uiExitCode }
.\.venv\Scripts\python.exe -X utf8 -m compileall -q NeoJiYuTrainer NeoJiYuTrainerUI NeoJiYuTrainerTests NeoJiYuTrainerUITests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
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

核心模块通过 `Shared/Logs/Runtime.py` 写日志。GUI、CLI、Host、Net、Guard
使用同一份结构化 JSONL 契约，各进程独占自己的 `Data/Log/<主名>-<PID>.jsonl`。
正常版共享 `core/app/log_level` 设置，默认 `INFO`；调试版固定记录 `DEBUG` 及以上。

| 等级 | 记录内容 |
| --- | --- |
| `DEBUG` | 参数、进度、内部步骤、静默回退及已捕获异常的堆栈 |
| `INFO` | 启动、退出、操作成功、故障恢复 |
| `WARNING` | 可恢复问题、功能降级、用户可见的失败 |
| `ERROR` | 操作失败、未捕获异常 |

每行一条 UTF-8 无 BOM、LF 结尾的 JSON 对象，含 schema 版本、UTC 毫秒时间、
等级、来源、PID、运行标识、进程内序号和消息。分类、稳定事件名、线程、
代码位置、耗时、错误码、异常类型与堆栈等按需作为字段附加。详情中的换行
按 JSON 字符串转义；单条限制为 64 KiB，过长时应在记录中标明截断。

- 失败至少记一条 `WARNING` 或 `ERROR`。普通未捕获异常写入所属进程 JSONL 一次，并携带异常类型和堆栈；硬崩溃的 `faulthandler` 原文仍写 `Fatal-<PID>.log`，不得在崩溃路径调用 JSON 编码器。
- 轮询等高频操作按状态去重。首次失败记 `WARNING` 和堆栈，持续失败降为 `DEBUG`，恢复时记 `INFO`。
- 按需记录目标、PID、端口、路径、文件数和耗时。密码、令牌、消息和命令正文不得写入日志，排查正文问题时只记录长度。

### 日志文件与排查

新日志位于 `Data/Log/`，格式、文件名、轮转和读取方式见[用户指南](../Usage/Gui.md#运行日志)。
GUI/CLI 共用 Python JSONL 写入和读取工具，原生 Host、Net、Guard 实现相同字段契约。
每个进程日志 5 MiB 轮转并保留 5 份；普通 JSONL 总量软上限 160 MiB，回收只针对已确认不活动的文件。

| 场景 | 查看位置与处理方式 |
| --- | --- |
| GUI 写盘失败 | `NeoJiYuTrainerUI/Features/Logs/Data.py` 的 `LogStore` 发出 `storageError`，内存保留最近 2000 条记录；日志系统不得中断原业务 |
| 主窗口尚未创建 | `Gui/Application.py` 暂存最多 50 条单实例日志，窗口就绪后补写。使用须知同意前的失败仅尝试写标准错误，不创建日志数据 |
| CLI 退出或出错 | `Start/Cli.py` 在 `finally` 中移除日志接收方，并向标准错误报告写盘失败。正常查看帮助、版本或 `--licenses` 会在初始化日志前退出 |
| 未捕获的 Python 异常 | `Shared/Crash.py` 包装 `sys.excepthook`、`threading.excepthook` 和 `sys.unraisablehook`，单次写入异常事件；GUI 主线程异常仍保留自动重启行为 |
| 硬崩溃 | `Shared/Crash.py` 使用 `faulthandler` 尽力写入 `Fatal-<PID>.log`；日志读取器把实际故障堆栈作为只读记录显示，忽略只有启动标记的文件 |
| 原生日志 | Host、Net、Guard 各自以 PID 文件写 UTF-8 JSONL；`D/I/W/E` 在落盘前归一为全称等级。多个进程不得轮转或删除其他进程仍持有写入锁的文件 |

正常版 GUI 可在设置页选择 `INFO`、`WARNING` 或 `ERROR`，变更只影响之后写入；调试版锁定 `DEBUG`。新增分类时更新 `NeoJiYuTrainer/Features/Logs/Data.py` 的 `LOG_CATEGORY_NAMES`、页面筛选和[用户指南](../Usage/Gui.md#运行日志)。

日志回归测试分两组。

- 核心包 `NeoJiYuTrainerTests/Unit/` 下的 `TestLogRuntime.py`、`TestLogsCli.py` 和 `TestCrash.py`。
- 界面包 `NeoJiYuTrainerUITests/` 下的 `TestLogStore.py`、`TestLogPage.py` 和 `TestWindow.py`。
