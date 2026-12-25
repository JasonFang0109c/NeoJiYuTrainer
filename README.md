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
> 首次启动图形界面时，输入确认语句并点击“同意并继续”；确认后不再提示。

## 功能

- **课堂助手**：广播窗口化、黑屏处理、假全屏（默认 `Ctrl+Alt+F`）、广播窗口右键菜单、读取或解密极域密码、启停本机学生端与管理 4705 端口。
- **课堂防护**：按策略放行或拦截教师端监视、控制及关闭窗口、结束进程等操作；可选用户态自保护与独立看门狗。
- **重放攻击**：文本消息、远程命令、文件传送、设备操作与局域网扫描。
- **反弹终端**：交互式命令行会话。
- **设备备注、运行日志、设置与调试**：为 IPv4 地址命名，筛选、导出或删除日志，设置外观与快捷键，并提供调试与维护工具。
- **四种构建产物**：完整版和纯 CLI 版，各有正常版与调试版；相关页面共用目标地址与端口。

## 操作模式

| 模式 | 启动方式 | 说明 |
| --- | --- | --- |
| GUI | 双击完整版 EXE；源码 `python -m NeoJiYuTrainer` | 首次启动须确认使用须知 |
| CLI | 完整版 `NeoJiYuTrainer-v<显示版本>.exe <分组> <子命令> ...`，或纯 CLI 版 `NeoJiYuTrainer_Cli-v<显示版本>.exe ...`；源码 `python -m NeoJiYuTrainer ...` | 分组：`remote`、`classroom`、`names`、`logs`、`settings`、`debug`；纯 CLI 版无参数显示帮助 |

完整版带参数时输出到原终端，不另开窗口；提示符立即返回，在 cmd 中可用 `start /wait` 等待。纯 CLI 版运行至结束才返回。PowerShell 用 `.\` 前缀，cmd 可直接写文件名。详见 [CLI 使用说明](Docs/Usage/Cli.md)。

## 下载

发布通道：

| 通道 | 触发 | 资产与版本 | 下载 |
| --- | --- | --- | --- |
| nightly | 推送到 `main` 且命中构建路径；纯文档不触发 | 四种 EXE，命名 `<名称>-v<显示版本>[_debug].exe`；标题 `Nightly Build vX.Y.Z`，说明中的 `Version` 为 `vX.Y.Z-<7位提交哈希>` | [Nightly Build](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly) |
| 正式版 | 在 Actions 手动运行 `Release` | 四种固定文件名 `NeoJiYuTrainer.exe`、`NeoJiYuTrainer_debug.exe`、`NeoJiYuTrainer_Cli.exe`、`NeoJiYuTrainer_Cli_debug.exe`，均附带 `vX.Y.Z` 的副本；标签 `vX.Y.Z` | [最新正式版](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/latest)（发布后可下载） |

版本与发布见[版本规范](Docs/Dev/Versioning.md)，构建触发条件见[工作流说明](Docs/Dev/Workflows.md)。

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
| Docker Desktop | Windows 容器模式，使用 `jiyu-native` 容器 | 编译 `NeoJiYuTrainerHost`、`NeoJiYuTrainerHooks`、`NeoJiYuTrainerNet` | 仅重建原生组件时 |

`uv sync` 按 `uv.lock` 同步 `.venv`。各原生项目的 `Build.ps1` 将产物同步到 `NeoJiYuTrainer/Resources/Native/`；容器工具链与搭建步骤见[原生构建](Docs/Dev/Native.md)。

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

功能以本项目源码和文档为准。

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
| `NeoJiYuTrainerTests` | `Gui/` 为 [GPLv3](LICENSE)，其余为 [MIT](NeoJiYuTrainer/LICENSE) | 单元、集成、GUI 与打包测试 |
| `NeoJiYuTrainerUI` | [GPLv3](LICENSE) | PySide6 图形界面与 GUI 启动入口 |
| `Pack` | [MIT](Pack/LICENSE) | 打包与构建脚本 |
| `Scripts` | [MIT](Scripts/LICENSE) | 启动与人工冒烟脚本 |

文档、工作流和根目录配置默认沿用根目录的 [GPLv3](LICENSE)。完整版按 GPLv3 分发，纯 CLI 版的项目代码采用 MIT。源码文件的许可见 SPDX 标识。

在完整版或纯 CLI 版 EXE 后加 `--licenses` 可查看随附的许可证和版权声明。发布页链接本次构建的项目源码和[完整版第三方源码说明](Pack/Packaging/Licenses/Sources.md)。

Copyright (C) 2026 JasonFang0109c
