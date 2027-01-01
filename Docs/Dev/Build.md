# 构建说明

[返回首页](../../README.md) 丨 [原生构建](Native.md) 丨 [兼容性](Compatibility.md) 丨 [开发与验证](Contributing.md) 丨 [版本规范](Versioning.md)

以下命令在仓库根目录执行。`Pack/Build.ps1` 用 PyInstaller 打包 Windows 单文件 EXE，默认生成完整版（GUI + CLI）和纯 CLI 版，各有正常版和调试版。

## 环境准备

```powershell
uv sync
```

首次安装或依赖变更后运行 `uv sync`。uv 按 `.python-version` 选用 Python 3.14.10，并创建或更新 `.venv`。

- [pyproject.toml](../../pyproject.toml) 声明运行依赖和 `dev` 工具组。[uv.lock](../../uv.lock) 锁定版本。严格按锁文件同步用 `uv sync --locked`，CI 另加 `--no-dev`。
- PySide6 的 Addons、PDF 和 WebEngine 依赖保留在锁文件中。应用只用 Widgets，打包时会裁剪未用组件。
- Fluent Widgets 只安装基础包。窗口材质由 `Gui/WindowEffect.py` 调用 qframelesswindow 实现，无需 `AcrylicBrush`。
- 打包时排除 `qfluentwidgets.common.image_utils`，省去 `[full]` 额外引入的 `scipy`、`numpy`、`Pillow` 和 `colorthief`。

原生项目需要 Windows 容器，详见[原生构建](Native.md)。

## 源码运行

| 方式 | 命令 |
| --- | --- |
| GUI | `uv run python -m NeoJiYuTrainer` 或 `powershell -ExecutionPolicy Bypass -File .\Scripts\RunGui.ps1` |
| CLI 帮助 | `uv run python -m NeoJiYuTrainer -h` |

已激活 `.venv` 时可省略 `uv run`。启动分流见[项目结构](Structure.md#入口与命令行)。

## 构建 EXE

构建前会自动[清理旧产物和日志](#清理脚本)。即使只构建一种形态，`Output/` 中其他形态的旧 EXE 也会删除。需要留存的文件请先备份。

```powershell
# 默认一次构建两种形态的正常版与调试版，共四个 EXE
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1
# 只构建两种形态的 debug 版
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Variant debug
# 只构建纯 CLI 版的正常版与调试版
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Edition cli
# 示例：指定基础版本，省略提交哈希（直接在 PowerShell 中调用脚本）
.\Pack\Build.ps1 -Version 0.1.1 -Commit ""
```

| 参数 | 默认值 | 用途 |
| --- | --- | --- |
| `-Python` | `.\.venv\Scripts\python.exe` | 指定解释器 |
| `-Edition` | `all` | `full` 只构建完整版，`cli` 只构建纯 CLI 版 |
| `-Variant` | `all` | `release` 只构建正常版，`debug` 只构建调试版。`both` 与 `all` 同义 |
| `-Version` | `Shared/Version.py` 的 `__version__` | 覆盖基础版本，格式见[版本规范](Versioning.md#版本号格式) |
| `-Commit` | `git rev-parse --short=7 HEAD` | 可传字母和数字。显式传空字符串或取不到哈希时省略后缀 |
| `-Clean` | 关闭 | 额外清理 PyInstaller 自身的缓存 |

脚本按自身路径定位仓库，可从其他目录用绝对路径调用。哈希取自已提交的 `HEAD`，本地未提交的代码也会参与构建。

`Pack/Packaging/NeoJiYuTrainer.spec` 用 `JY_BUILD_EDITION`、`JY_BUILD_VARIANT`、`JY_BUILD_NAME` 决定入口、依赖、控制台类型与文件名，用 `JY_BUILD_ASSET_DIR` 指定目标资源目录。各目标并发运行 PyInstaller；失败目标清理工作目录后重试一次，仍失败则汇总报错并以非零退出。日志写入 `Build/<目录名>.log`，重试日志为 `Build/<目录名>.retry.log`；`-Clean` 在并发前只清一次共享缓存。

`Build/Assets/` 存放共用的许可、构建时间和版本号；各目标子目录 `<目录名>/` 另存 `variant.txt`、`edition.txt`、`version_info.txt`，避免并发覆盖。spec 在分析前关闭 pefile 关闭文件触发的全量 GC（PyInstaller 后续也会关闭），仅缩短耗时。

- `version.txt` 保存不带 `v` 的显示版本，`version_info.txt` 用于 Windows 版本资源。
- `edition.txt` 标识 `full` 或 `cli`，`variant.txt` 标识 `release` 或 `debug`。同一形态的正常版和调试版共用代码，日志等级不同。
- `build_time.txt` 供“关于”页显示构建时间。直接运行源码时显示“源码运行”。
- `Pack/Packaging/PrepareLicenses.py` 按形态生成 `Licenses/full/` 和 `Licenses/cli/`。每个 EXE 只收集对应目录的内容，运行 `--licenses` 查看。

更新依赖时核对[许可快照和源码链接](../../Pack/Packaging/Licenses)。

## 输出、清理与数据

| 路径 | 内容 |
| --- | --- |
| `Output/NeoJiYuTrainer-v<显示版本>.exe` | 完整版（CLI+GUI），正常版默认 `INFO` 起记录 |
| `Output/NeoJiYuTrainer-v<显示版本>_debug.exe` | 完整版调试版，`DEBUG` 起全量记录 |
| `Output/NeoJiYuTrainer_Cli-v<显示版本>.exe` | 纯 CLI 版（不含 Qt/界面），正常版默认 `INFO` 起记录 |
| `Output/NeoJiYuTrainer_Cli-v<显示版本>_debug.exe` | 纯 CLI 版调试版，`DEBUG` 起全量记录 |
| `Build/` | 四个独立工作目录 `FullRelease/`、`FullDebug/`、`CliRelease/`、`CliDebug/` 及同名 `.log` 日志 |
| `Build/Assets/`、`Build/Native/` | 生成资源、原生重建产物 |
| `Build/TestData/`、`Build/VerifyGuiData/` | 测试和截图临时数据 |

### 清理脚本

`Pack/Build.ps1` 自动调用 `Pack/CleanBuild.ps1`。手动清理时可用 `-WhatIf` 预览，用 `-KeepExecutables` 保留 `Output/` 下已有的 EXE。`-KeepExecutables` 仍会清理日志，执行前请备份。

```powershell
powershell -ExecutionPolicy Bypass -File .\Pack\CleanBuild.ps1 -WhatIf
powershell -ExecutionPolicy Bypass -File .\Pack\CleanBuild.ps1 -KeepExecutables
```

- **EXE** 默认删除 `Output/NeoJiYuTrainer*.exe`。检测到其中有程序正在运行时，脚本会在删除前中止。`-KeepExecutables` 跳过这一步。
- **构建和日志** 删除整个 `Build/`、`Data/Log/` 和 `Output/Data/Log/`，一并移除清理后为空的数据目录。保留 `NeoJiYuTrainer.ini`、备注和其他用户数据。
- **工具缓存** 删除根目录的 `.ruff_cache/`、`.pytest_cache/`、`.mypy_cache/`、`.coverage` 和 `htmlcov/`。
- **字节码** 删除 `NeoJiYuTrainer/`、`NeoJiYuTrainerUI/`、`Pack/`、`Scripts/`、`NeoJiYuTrainerTests/` 和 `NeoJiYuTrainerUITests/` 下的 `__pycache__/`。

### 体积控制

`Pack/Packaging/NeoJiYuTrainer.spec` 在保持功能等价的前提下做了以下裁剪：

| 集合 / 开关 | 去掉的内容 | 原因 |
| --- | --- | --- |
| `QT_UNUSED_BINARIES` | `opengl32sw.dll`、QML/Quick、`Qt6Pdf`、`Qt6OpenGL`、虚拟键盘 | 只用 Widgets，不加载 QML/PDF，不需要软件渲染 |
| `QT_UNUSED_PLUGINS` | `qdirect2d`、`qminimal`、`qoffscreen`、触摸、虚拟键盘和 Qt TLS 后端 | 使用 `qwindows`。保留 `qmodernwindowsstyle.dll` 提供 Windows 11 样式。`QtNetwork` 的本地单实例通信无需 TLS |
| `QT_UNUSED_PLUGINS`（图像） | `qpdf`、`qtiff`、`qwebp`、`qicns`、`qtga`、`qgif`、`qjpeg`、`qwbmp` | 界面使用 `qico` 和 `qsvg` |
| `UNUSED_OPENSSL_BINARIES` | `libcrypto-3-x64.dll`、`libssl-3-x64.dll`、`libssl-3.dll` | 避免从构建机 PATH 误收 OpenSSL 副本。保留 Python 的 `libcrypto-3.dll` 供 `hashlib` 校验 |
| `UNUSED_PYTHON_EXTENSIONS` | `_ssl.pyd`、`pyexpat.pyd` | 没有 HTTPS/TLS 与 XML 解析需求；`http.client` 对 `ssl` 的导入在 `ImportError` 时自动跳过 |
| `excludes` | `ssl`、`urllib.request/error/response`、`http.cookiejar`、`ftplib`、`netrc` | 运行时不需要 HTTPS 和 FTP。保留 `email` 供 `http.server` 和 `http.client` 解析报文头 |
| `excludes`（rich 可选功能） | `pygments`、`rich.traceback`、`rich.syntax`、`rich.markdown`、`rich.logging` | CLI 只用 rich 的文字、表格、面板和进度条；语法高亮、Markdown、异常排版及其 pygments、markdown-it-py 子模块不再收集 |
| `excludes`（XML） | `xml`、`xml.parsers`、`xml.parsers.expat`、`xml.sax`、`xmlrpc`、`xmlrpc.client` | 未使用 XML 解析及 `multiprocessing.connection` 的 XML-RPC 分支 |
| `optimize=2` | 收集字节码中的 docstring 与 assert | 项目没有运行期断言或 `__doc__` 依赖，可减小 PYZ 体积 |
| `ICU_UNUSED` | PATH 混入的 ICU DLL | PySide6 使用 Windows 自带 ICU |

`_is_qt_translation` 从 `a.binaries` 和 `a.datas` 过滤 `PySide6/translations/*.qm`。界面使用组件库的中文资源。

纯 CLI 版还排除 `NeoJiYuTrainerUI`、PySide6、Shiboken 和界面组件库。可用 `pyi-archive_viewer -l <EXE 路径>` 核对模块与 OpenSSL/TLS 条目。

## 运行数据与控制台

- **数据目录** 四种 EXE 都使用程序同目录的 `Data/`，源码运行时使用仓库根目录的 `Data/`。设置和备注保存在 `NeoJiYuTrainer.ini`，JSONL 运行日志与硬崩溃堆栈保存在 `Log/`。详见[运行数据](../Usage/Gui.md#运行数据)。
- **原生缓存** 打包运行时把原生组件复制到 `Data/NativeCache-v<显示版本>/`；版本号不带提交哈希时（如正式版）再补内容短哈希。缓存只复制运行时需要的原生组件，`LICENSE-JiYuTrainer.txt` 仍随 EXE 内嵌供 `--licenses` 使用。启动和退出时都会清理不属于当前版本的旧缓存目录，被占用的目录跳过。
- **完整版** 双击打开 GUI。带命令行参数时，`Start/Console.py` 的 `_show_cli_console()` 先沿用重定向句柄，再尝试连接调用方控制台。若仍无可用输出流，程序继续执行，输出会丢失。
- **纯 CLI 版** 使用控制台子系统，无参数时显示帮助。需要等待完整版命令执行完毕时，见[终端用法](../Usage/Cli.md#运行环境与终端)。
- EXE 不强制请求管理员权限；启动学生端交给 `ShellExecute`，是否弹 UAC 由学生端程序清单决定。

## 构建后检查

按[验证范围](Contributing.md#验证)构建后，用新 EXE 冒烟。

- 完整版与纯 CLI 版：`--version`、`-h`、`remote device -h`、`classroom student --list`；纯 CLI 版额外确认无参数时显示帮助且不依赖 Qt，两种形态都应统一输出版本号。
- 完整版：使用隔离数据目录（`AutoGuard=FALSE` 避免操作真实学生端）打开一次，确认平台插件、图标与界面正常且不弹控制台；再确认无参数进入 GUI、带参数进入 CLI。

Windows 11 26H2 兼容性及 Qt 冒烟注意见[兼容性说明](Compatibility.md)。
