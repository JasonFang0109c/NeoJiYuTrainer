# 构建说明

[返回首页](../../README.md) 丨 [原生构建](Native.md) 丨 [兼容性](Compatibility.md) 丨 [开发与验证](Contributing.md) 丨 [版本规范](Versioning.md)

以下命令以项目根目录为工作目录。构建脚本在 `Pack/`，用 PyInstaller 生成完整版（GUI+CLI）与纯 CLI 版各自正常/调试共四个 Windows 单文件程序。纯 GUI 版与完整版的归档文件几乎相同（只少约 90 KB 命令行模块），已取消。

## 环境准备

```powershell
uv sync
```

项目使用本机 uv 管理 Python 与 `.venv`：`.python-version` 固定 Python 3.14.10，[pyproject.toml](../../pyproject.toml) 声明运行时依赖与 `dev` 依赖组（当前 `ruff==0.17.8`），[uv.lock](../../uv.lock) 锁定全部精确版本。首次或依赖变化后执行 `uv sync`（`uv sync --locked` 只按锁文件同步；CI 使用 `uv sync --locked --no-dev`），uv 会自动创建或更新仓库根目录的 `.venv`，不需要手动执行 `python -m venv` 或 `pip install`。PySide6 元包强制安装的 Addons/PDF/WebEngine 目前不会被界面导入或打包，保留精确 pin 用于锁定与确定性构建。除 PySide6 及其组件（Addons、Essentials、Pdf、WebEngine）、`PySideSix-Frameless-Window`、`pywin32` 与打包工具外，Fluent Widgets 只装 `PySide6-Fluent-Widgets` 基础包：窗口云母/亚克力由 `Gui/WindowEffect.py` 调用 `qframelesswindow` 的 `setMicaEffect`/`setAcrylicEffect` 实现，界面未使用 `AcrylicBrush`，因此不装 `[full]` 附带的 `scipy`、`numpy`、`Pillow`、`colorthief`；`Pack/Packaging/NeoJiYuTrainer.spec` 排除 `qfluentwidgets.common.image_utils` 避免 PyInstaller 追踪这些模块。

只改 Python 与界面时只需 Python 环境；编原生项目才需要 Docker。原生容器、四个项目构建与驱动签名见[原生构建](Native.md)。

## 源码运行

| 方式 | 命令 |
| --- | --- |
| GUI | `python -m NeoJiYuTrainer` 或 `powershell -ExecutionPolicy Bypass -File .\Scripts\RunGui.ps1` |
| CLI 帮助 | `python -m NeoJiYuTrainer -h` |

`NeoJiYuTrainer/__main__.py` 由 `Start/Service.py` 分流：无参数延迟导入 `NeoJiYuTrainerUI/Gui/Application.py` 打开 GUI，带参数进 `Start/Cli.py`（CLI 不导入 Qt 或界面项目）；模块划分见[项目结构](Structure.md)。EXE 本身不加要求管理员权限，需要权限的操作由用户以管理员身份运行。

## 构建 EXE

EXE 文件名带构建时 `HEAD` 的短哈希，版本前统一加 `v` 前缀、调试版在版本后追加 `_debug` 后缀；顺序应为：改完 → 跑测试 → 提交 → 构建 → 冒烟；构建或冒烟发现问题则补提交后重建。

```powershell
# 默认一次构建两种形态的正常版与调试版，共四个 EXE
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1
# 只构建两种形态的 debug 版
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Variant debug
# 只构建纯 CLI 版的正常版与调试版
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Edition cli
powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Version 0.1.1 -Commit ""
```

- `Build.ps1` 参数：`-Python` 指定解释器（默认 `.\.venv\Scripts\python.exe`）；`-Variant` 取 `all`/`both`/`release`/`debug`（默认 `all`，`both` 与 `all` 同义）；`-Edition` 取 `all`/`full`/`cli`（默认 `all`）；`-Version` 覆盖版本号（默认读 `Shared/Version.py` 的 `__version__`，须符合 SemVer）；`-Commit` 覆盖提交哈希（省略时自动取当前 `HEAD` 前 7 位，空字符串表示不追加哈希，正式版发布用）；`-Clean` 让 PyInstaller 额外清自身缓存。
- 默认产物共四个，按“形态-v<显示版本>[_debug]”命名：
  - 完整版：`NeoJiYuTrainer-v<显示版本>.exe`、`NeoJiYuTrainer-v<显示版本>_debug.exe`，同时包含 CLI 与 GUI；无参数启动 GUI，带参数进入 CLI；窗口化子系统。
  - 纯 CLI 版：`NeoJiYuTrainer_Cli-v<显示版本>.exe`、`NeoJiYuTrainer_Cli-v<显示版本>_debug.exe`，只包含命令行与核心模块，不打包 Qt/界面，使用控制台子系统；无参数运行显示帮助。
  - 每种形态的 debug 版本代码与正常版相同，只把默认日志等级固定为 `DEBUG`；文件名在显示版本后追加 `_debug`。四个目标使用独立 PyInstaller `--workpath`（`Build/{Full,Cli}{Release,Debug}`）；显示版本为“基础版本号-7 位提交哈希”。
- 构建前自动运行 `CleanBuild.ps1` 清理旧产物（包括旧的四个 EXE）；`Output/` 只保留最近一轮所选形态与版本的 EXE。脚本按自身路径定位项目根目录，可从任意目录用绝对路径调用。
- 构建读取 `Pack/Packaging/NeoJiYuTrainer.spec`，根据 `JY_BUILD_VARIANT`、`JY_BUILD_EDITION` 与 `JY_BUILD_NAME` 选择入口、依赖与 `console` 子系统；版本号写入 `Build/Assets/version.txt`（不带 `v` 前缀的显示版本），形态与日志变体写入 `edition.txt`、`variant.txt`；“关于”页显示构建时间，源码运行时显示“源码运行”。

## 输出、清理与数据

| 路径 | 内容 |
| --- | --- |
| `Output/NeoJiYuTrainer-v<显示版本>.exe` | 完整版（CLI+GUI），正常版默认 `WARNING` 起记录 |
| `Output/NeoJiYuTrainer-v<显示版本>_debug.exe` | 完整版调试版，`DEBUG` 起全量记录 |
| `Output/NeoJiYuTrainer_Cli-v<显示版本>.exe` | 纯 CLI 版（不含 Qt/界面），正常版默认 `WARNING` 起记录 |
| `Output/NeoJiYuTrainer_Cli-v<显示版本>_debug.exe` | 纯 CLI 版调试版，`DEBUG` 起全量记录 |
| `Build/` | 全部生成物：四个 PyInstaller 工作目录（`FullRelease/`、`FullDebug/`、`CliRelease/`、`CliDebug/`）与生成资源（`Assets/`）、原生重建产物（`Native/`）、测试/截图临时目录（`TestData/`、`VerifyGuiData/`、`TestDriver/`）与驱动签名材料（`Signing/`） |

### 清理脚本

`Pack/CleanBuild.ps1` 由 `Pack/Build.ps1` 自动调用，也可手动执行；`-WhatIf` 仅预览，`-KeepExecutables` 保留 `Output/` 最近一轮 EXE：

```powershell
powershell -ExecutionPolicy Bypass -File .\Pack\CleanBuild.ps1 -WhatIf
powershell -ExecutionPolicy Bypass -File .\Pack\CleanBuild.ps1 -KeepExecutables
```

清理固定目标：`Output/NeoJiYuTrainer*.exe`（覆盖四种产物；不带 `-KeepExecutables` 时，运行中会报错中止）、整个 `Build/`、`Data/Log/` 与 `Output/Data/Log/`、`.ruff_cache/`、`.pytest_cache/`、`.mypy_cache/`、`.coverage`、`htmlcov/`，以及 `NeoJiYuTrainer/`、`Pack/`、`Scripts/`、`NeoJiYuTrainerTests/` 下的 `__pycache__/`。脚本不递归清理 `Output/` 其他内容，保留 `NeoJiYuTrainer.ini` 与备注；若需保留 `Data/Log` 用户日志，应在运行清理前自行备份。`Build/Signing/` 中的证书导出文件可删除，证书仍在证书库。

### 体积控制

`Pack/Packaging/NeoJiYuTrainer.spec` 在保持功能等价的前提下做了以下裁剪：

| 集合 / 开关 | 去掉的内容 | 原因 |
| --- | --- | --- |
| `QT_UNUSED_BINARIES` | `opengl32sw.dll`、QML/Quick、`Qt6Pdf`、`Qt6OpenGL`、虚拟键盘 | 只用 Widgets，不加载 QML/PDF，不需要软件渲染 |
| `QT_UNUSED_PLUGINS` | `qdirect2d`、`qminimal`、`qoffscreen`、`qpdf`、`qtiff`、`qwebp`、`qicns`、`qtga`、`qgif`、触摸与虚拟键盘插件、`qjpeg`/`qwbmp`、Qt TLS 三个后端 | 使用 `qwindows` 与 `qico`/`qsvg`；界面资源没有 JPEG/WBMP；QtNetwork 只用于 `QLocalServer` 单实例，不使用 TLS/HTTPS。`qmodernwindowsstyle.dll` 提供 Windows 11 默认样式，去掉会退回旧样式，因此保留 |
| `UNUSED_OPENSSL_BINARIES` | `libcrypto-3-x64.dll`、`libssl-3-x64.dll`、`libssl-3.dll` | 项目只用 `hashlib` 的 SHA 校验，保留一份 Python 自带的 `libcrypto-3.dll`；x64 副本是 PyInstaller QtNetwork hook 从构建机 PATH 误收集的 MSYS/Anaconda OpenSSL，不应进入产物 |
| `UNUSED_PYTHON_EXTENSIONS` | `_ssl.pyd`、`pyexpat.pyd` | 没有 HTTPS/TLS 与 XML 解析需求；`http.client` 对 `ssl` 的导入在 `ImportError` 时自动跳过 |
| `excludes` | `ssl`、`urllib.request/error/response`、`http.cookiejar`、`ftplib`、`netrc`、`xml`/`xml.sax`/`xml.parsers`、`xmlrpc`/`xmlrpc.client` | 这些模块仅由 `pathlib.from_uri`、`multiprocessing.connection` 的 XML-RPC 分支、`urllib.request` 等惰性路径引用；`email` 通过 `http.server → http.client` 解析报文头仍需保留 |
| `optimize=2` | 收集字节码中的 docstring 与 assert | 项目没有运行期断言或 `__doc__` 依赖，可减小 PYZ 体积 |
| `ICU_UNUSED` | PATH 混入的 ICU DLL | PySide6 使用 Windows 自带 ICU |

`_is_qt_translation` 同时过滤 `a.binaries` 与 `a.datas` 里的 `PySide6/translations/*.qm`（界面使用组件库中文资源，不加载 Qt 翻译）。纯 CLI 版在 spec 中额外排除 `NeoJiYuTrainerUI`、PySide6 等界面依赖。可用 `pyi-archive_viewer -l` 核对模块与 OpenSSL/TLS 条目。

## 运行数据与控制台

- 便携数据目录为 EXE 所在目录的 `Data/`（源码运行时为项目根目录），保存 `NeoJiYuTrainer.ini` 与 `Log/`（`Runtime.log`、`Cli.log`、`Host.log`、`Net.log`、崩溃报告等）；正常版默认 `WARNING`，调试版固定 `DEBUG`，四个产物共用同一套数据格式。完整格式与界面说明见 [GUI 设置与数据](../Usage/GuiSettings.md#运行数据)。
- 完整版以窗口化子系统打包，双击不弹控制台；完整版带参数时由 `Start/Console.py` 的 `_show_cli_console()` 把标准流接回调用方终端或重定向目标，不新建控制台窗口。纯 CLI 版使用控制台子系统，直接在终端输出；双击会打开控制台并显示帮助。拿不到终端时丢弃输出，命令照常执行；完整版需要等待 CLI 结束时用 `start /wait`。
- EXE 不强制请求管理员权限；启动学生端交给 `ShellExecute`，是否弹 UAC 由学生端程序清单决定。

## 构建后检查

按[验证](Contributing.md#验证)执行改动能打断的离线检查；改动原生项目或打包相关文件后必须用产出 EXE 冒烟：

- 完整版与纯 CLI 版：`--version`、`-h`、`remote device -h`、`classroom student --list`；纯 CLI 版额外确认无参数时显示帮助且不依赖 Qt，两种形态都应统一输出版本号。
- 完整版：使用隔离数据目录（`AutoGuard=FALSE` 避免操作真实学生端）打开一次，确认平台插件、图标与界面正常且不弹控制台；再确认无参数进入 GUI、带参数进入 CLI。

Windows 11 26H2 兼容性、驱动策略及 Qt/内核冒烟注意见[兼容性说明](Compatibility.md)。
