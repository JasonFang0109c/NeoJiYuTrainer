<div align="center">
<h1>NeoJiYuTrainer</h1>
<img src="NeoJiYuTrainer/Resources/Icons/App-1024.png" width="150" height="150" alt="NeoJiYuTrainer">
<p>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer"><img alt="GitHub stars" src="https://img.shields.io/github/stars/JasonFang0109c/NeoJiYuTrainer?style=flat&color=orange"></a>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer/releases"><img alt="GitHub release" src="https://img.shields.io/github/v/release/JasonFang0109c/NeoJiYuTrainer?style=flat&color=green&include_prereleases"></a>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly"><img alt="Nightly Build" src="https://img.shields.io/badge/Nightly-Build-purple?style=flat"></a>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer/issues"><img alt="GitHub issues" src="https://img.shields.io/github/issues/JasonFang0109c/NeoJiYuTrainer?style=flat&color=red"></a>
</p>
<p>极域电子教室辅助工具：自动将全屏广播切换为窗口，处理黑屏并支持课堂防护</p>
<p>提供学生端管理、消息与文件传送等功能，完整版 Windows EXE 同时支持图形界面与命令行</p>
<p>图形界面采用 PySide6-Fluent-Widgets</p>
</div>

---

> [!WARNING]
> 本项目仅用于**已获授权的教学环境测试与安全研究**。
>
> - 使用前须取得目标设备与网络的管理或测试授权。
> - 禁止恶意使用或干扰他人正常使用；作者不对恶意使用负责。
> - 使用后果由使用者承担。
>
> 首次启动图形界面时，按[快速开始](Docs/Usage/Gui.md#快速开始)确认使用须知。

## 功能

- **课堂助手**：广播窗口化、黑屏处理、假全屏（默认 `Ctrl+Alt+F`）、广播窗口右键菜单、读取或解密极域密码、启停本机学生端与管理 4705 端口。
- **课堂防护**：按策略放行或拦截教师端监视、控制及关闭窗口、结束进程等操作；可选用户态自保护与独立看门狗。
- **重放攻击**：文本消息、远程命令、文件传送、设备操作与局域网扫描。
- **反弹终端**：交互式命令行会话。
- **设备备注、运行日志、设置与调试**：为 IPv4 地址命名，筛选、导出或删除日志，设置外观与快捷键，并提供调试与维护工具。
- **四种构建产物**：完整版和纯 CLI 版各有正常版与调试版。

## 操作模式

| 模式 | 启动方式 | 说明 |
| --- | --- | --- |
| GUI | 双击完整版 EXE | 首次启动须确认使用须知 |
| CLI | 在终端运行任一版 EXE，后接 `-h` 或 `<分组> <子命令> ...` | 纯 CLI 版无参数时显示帮助 |

- PowerShell 在当前目录运行程序时，文件名前加 `.\`，例如 `.\NeoJiYuTrainer.exe --help`。cmd 可直接写文件名。
- 完整版把输出写回原终端，提示符可能提前返回。需要等待时，在 cmd 中用 `start /wait NeoJiYuTrainer.exe --help`，或使用纯 CLI 版。
- 源码启动见[开发快速开始](#开发快速开始)。命令分组、参数和示例见 [CLI 使用说明](Docs/Usage/Cli.md)。

## 下载

需要图形界面时下载完整版。只用命令行时可选文件名带 `_Cli` 的版本。排查问题时可用带 `_debug` 的调试版记录详细日志。

| 通道 | 触发 | 资产与版本 | 下载 |
| --- | --- | --- | --- |
| nightly | 推送到 `main` 且命中构建路径，或手动运行 | 4 个带版本号的 EXE，显示版本为 `X.Y.Z-<7位提交哈希>` | [Nightly Build](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly) |
| 正式版 | 在 Actions 手动运行 `Release` | 4 个固定文件名的 EXE，各附一份带 `vX.Y.Z` 的副本 | [最新正式版](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/latest)（发布后可下载） |

正式版固定文件名和 nightly 命名规则见[版本规范](Docs/Dev/Versioning.md#发布通道)。构建路径和发布条件见[工作流说明](Docs/Dev/Workflows.md)。

## 文档

### 使用文档

| 文档 | 内容 |
| --- | --- |
| [GUI 使用说明](Docs/Usage/Gui.md) | 启动、页面、设置、调试、日志、托盘与退出 |
| [CLI 使用说明](Docs/Usage/Cli.md) | 命令格式、常用操作、示例与问题排查 |

### 开发文档

| 文档 | 内容 |
| --- | --- |
| [开发与验证](Docs/Dev/Contributing.md) | 环境、测试、截图、日志与本机 IP 自测 |
| [项目结构](Docs/Dev/Structure.md) | 模块分工与功能接入 |
| [构建说明](Docs/Dev/Build.md) | 源码运行、打包、清理与运行数据 |
| [原生构建](Docs/Dev/Native.md) | 构建容器、原生组件与产物同步 |
| [兼容性说明](Docs/Dev/Compatibility.md) | Windows 11 26H2 安全功能与 Qt 兼容性 |
| [工作流说明](Docs/Dev/Workflows.md) | GitHub Actions 构建与发布 |
| [版本规范](Docs/Dev/Versioning.md) | 版本编号与发布通道 |
| [代码风格规范](Docs/Dev/Style.md) | Python、C/C++、Rust 的排版、命名与注释 |
| [界面规范](Docs/Dev/Interface.md) | 组件库、圆角、布局与颜色 |
| [提交规范](Docs/Dev/Commits.md) | 提交格式、作用域与 Git 配置 |

## 开发快速开始

| 依赖 | 版本 / 形态 | 用途 | 何时需要 |
| --- | --- | --- | --- |
| Python + uv | Python 3.14.10（`.python-version`）；uv 按 `pyproject.toml` 与 `uv.lock` 同步 `.venv` | 源码运行、测试、EXE 构建 | 开发与构建时 |
| Docker Desktop | Windows 容器模式，使用 `jiyu-native` 容器 | 编译 `NeoJiYuTrainerHost`、`NeoJiYuTrainerHooks`、`NeoJiYuTrainerNet` | 仅[重建原生组件](Docs/Dev/Native.md)时 |

在仓库根目录运行以下命令。`uv sync` 会创建或更新 `.venv`。启动命令后加 `-h` 可查看命令行帮助。

```powershell
uv sync
uv run python -m NeoJiYuTrainer
```

完整环境、构建与验证命令见[构建说明](Docs/Dev/Build.md)与[开发与验证](Docs/Dev/Contributing.md)；修改前请阅读 [AGENTS.md](AGENTS.md)。

## 项目来源和第三方仓库

### 项目来源

- [imengyu/JiYuTrainer](https://github.com/imengyu/JiYuTrainer)（MIT）：主要上游，提供课堂助手与防护的功能参考及 Mhook、DisasmLib 源码。本项目重新实现用户态功能，不含自动更新或远程上报。
- [Jiyu_udp_attack](https://github.com/ht0Ruial/Jiyu_udp_attack)：UDP 报文结构参考。

### 第三方仓库

- [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6)（GPLv3）：Fluent 风格界面组件。上游另提供商业许可。
- [curl](https://github.com/curl/curl)：文件传送使用目标端自带的 `curl.exe`。
- [Rich](https://github.com/Textualize/rich)（MIT）：命令行帮助、表格、进度与配色。间接依赖：[markdown-it-py](https://github.com/executablebooks/markdown-it-py)（MIT）、[mdurl](https://github.com/executablebooks/mdurl)（MIT）、[Pygments](https://pygments.org/)（BSD-2-Clause）。
- [mhook](https://github.com/martona/mhook)：课堂防护使用的钩子库，源码在 `NeoJiYuTrainerHooks/`。
- [DisasmLib](https://github.com/martona/mhook/tree/master/disasm-lib)：随 mhook 引入的反汇编库（Copyright 2004 Matt Conover），源码在 `NeoJiYuTrainerHooks/DisasmLib/`。
- Rust 原生依赖：[windows](https://crates.io/crates/windows)（0.101.0）、[parking_lot](https://crates.io/crates/parking_lot)（0.13.0）、[httparse](https://crates.io/crates/httparse)（1.10.1），用于宿主与网络库。

## 贡献者

- [JasonFang0109c](https://github.com/JasonFang0109c)
- [Leogyx](https://github.com/Leogyx)
- [仙道领域绝巅](https://github.com/suiyuanlixin)

## 许可证

| 模块 | 协议 | 说明 |
| --- | --- | --- |
| `NeoJiYuTrainer` | [MIT](NeoJiYuTrainer/LICENSE) | Python 核心包、命令行与公共资源 |
| `NeoJiYuTrainerHooks` | [MIT](NeoJiYuTrainerHooks/LICENSE) | 原生课堂防护与广播窗口菜单 |
| `NeoJiYuTrainerHost` | [MIT](NeoJiYuTrainerHost/LICENSE) | 无界面原生宿主 |
| `NeoJiYuTrainerNet` | [MIT](NeoJiYuTrainerNet/LICENSE) | 原生网络库 |
| `NeoJiYuTrainerTests` | [MIT](NeoJiYuTrainer/LICENSE) | 单元、集成与打包测试 |
| `NeoJiYuTrainerUI` | [GPLv3](LICENSE) | PySide6 图形界面与 GUI 启动入口 |
| `NeoJiYuTrainerUITests` | [GPLv3](LICENSE) | 界面回归测试与截图工具 |
| `Pack` | [MIT](Pack/LICENSE) | 打包与构建脚本 |
| `Scripts` | [MIT](Scripts/LICENSE) | 启动与人工冒烟脚本 |

文档、工作流和根目录配置默认沿用根目录的 [GPLv3](LICENSE)。完整版按 GPLv3 分发，纯 CLI 版的项目代码采用 MIT。源码文件的许可见 SPDX 标识。

在 EXE 后加 `--licenses` 查看随附声明，保存方法见[查看许可证](Docs/Usage/Cli.md#查看许可证)。发布页提供对应提交的项目源码和[第三方组件源码与重建说明](Pack/Packaging/Licenses/Sources.md)。

Copyright (C) 2026 JasonFang0109c
