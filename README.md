<div align="center">
<h1>NeoJiYuTrainer</h1>
<img src="NeoJiYuTrainer/Resources/Icons/App.svg" width="150" height="150" alt="NeoJiYuTrainer">
<p>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer"><img alt="GitHub stars" src="https://img.shields.io/github/stars/JasonFang0109c/NeoJiYuTrainer?style=flat&color=orange"></a>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer/releases"><img alt="GitHub release" src="https://img.shields.io/github/v/release/JasonFang0109c/NeoJiYuTrainer?style=flat&color=green&include_prereleases"></a>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly"><img alt="Nightly Build" src="https://img.shields.io/badge/Nightly-Build-purple?style=flat"></a>
   <a href="https://github.com/JasonFang0109c/NeoJiYuTrainer/issues"><img alt="GitHub issues" src="https://img.shields.io/github/issues/JasonFang0109c/NeoJiYuTrainer?style=flat&color=red"></a>
</p>
<p>专门对抗极域电子教室的课堂工具：老师全屏广播时自动改成窗口，既能自由操作，也能继续看演示；还可以阻止远程控制、自动处理“黑屏安静”</p>
<p>同时提供学生端启停、文本消息、远程命令、文件传送、设备操作、局域网扫描、反弹终端与课堂防护，图形界面和命令行合并为同一个 Windows EXE</p>
<p>界面使用 PySide6-Fluent-Widgets 组件库，提供统一的 Fluent 风格窗口与控件</p>
</div>

---

> [!WARNING]
> 本项目只用于**已获授权的教学环境测试与安全研究**，禁止用于任何未授权的目标，也禁止用于干扰他人正常使用。
>
> - 使用前请确认你已取得目标设备与网络的管理或测试授权。
> - 严禁将本工具用于恶意用途；恶意使用与本项目无关，作者不承担任何责任。
> - 因使用本工具产生的一切后果由使用者自行承担。
>
> 首次启动图形界面时会弹出同一意旨的声明，输入确认语句后“同意并继续”才可用；确认过一次后不再弹出。

## 功能

- **课堂助手**：广播窗口自动窗口化、黑屏窗口处理、假全屏（默认 `Ctrl+Alt+F`）与广播窗口右键菜单；读取/解密极域密码；本机学生端启停与 4705 端口管理。
- **课堂防护**：按 8 个策略位允许或阻止教师监视、控制，阻止关闭窗口/结束进程，按需放行或静默拒绝教师程序；支持 32 位学生端启动时自动加载（可选内核驱动提供进程保护与内核强杀）。
- **重放攻击**：文本消息（多行、超长分条）、远程命令（SYSTEM 执行，长度不受报文限制）、文件传送（传送文件或文件夹到目标桌面）、设备操作（重启、关机、注销、蓝屏）、局域网扫描（同网段 ARP 扫描并设为当前目标）。
- **反弹终端**：本机监听、目标连回的交互式命令行会话。
- **设备备注、运行日志、设置与调试**：IPv4 地址映射易读名称；日志按功能/等级/关键词筛选并导出或删除；主题材质、快捷键、驱动与高级配置；复刻上游调试控制台与应急操作。
- **六种构建产物**：完整版同一个 EXE 同时提供 GUI 与 CLI（无参数打开 GUI，带参数运行 CLI），另提供纯 CLI 版与纯 GUI 版，每种都分正常版和调试版；目标地址与端口在相关页面间共享。

## 操作模式

| 模式 | 启动方式 | 说明 |
| --- | --- | --- |
| GUI | 双击 EXE；源码 `python -m NeoJiYuTrainer` | 首次启动显示使用须知，确认后进入图形界面 |
| CLI | 完整版 `NeoJiYuTrainer-v<显示版本>.exe <分组> <子命令> ...`，或纯 CLI 版 `NeoJiYuTrainer_Cli-v<显示版本>.exe ...`；源码 `python -m NeoJiYuTrainer ...` | 在终端执行并按条目输出；分组为 `remote`、`classroom`、`names`、`logs`、`settings`、`debug`。纯 CLI 版无参数时显示帮助；纯 GUI 版只打开图形界面。 |

完整版与纯 GUI 版为窗口化程序：双击不创建控制台窗口；完整版带参数运行时把输出写回启动它的终端而不另开窗口，提示符会立即返回，需要等待时使用 `start /wait`。纯 CLI 版为控制台程序，直接在终端输出并等待结束。PowerShell 需写 `.\` 前缀，cmd 可直接写文件名；详细参数与示例见 [CLI 使用说明](Docs/Usage/Cli.md) 与 [CLI 示例](Docs/Usage/CliExamples.md)。

## 下载

当前发布通道：

| 通道 | 触发 | 资产与版本 | 下载 |
| --- | --- | --- | --- |
| nightly | 推送到 `main` 且改动涉及构建路径时自动更新；纯文档不触发 | 六种产物（完整版、纯 CLI 版、纯 GUI 版各含正常版与调试版），文件名 `<名称>-v<显示版本>[_debug].exe`；发布标题 `Nightly Build vX.Y.Z`，说明中的 `Version` 为 `vX.Y.Z-<7位提交哈希>` | [Nightly Build](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly) |
| 正式版 | 在 Actions 页面手动运行 `Release`，当前暂无发布 | 六种固定名 `NeoJiYuTrainer.exe`、`NeoJiYuTrainer_debug.exe`、`NeoJiYuTrainer_Cli.exe`、`NeoJiYuTrainer_Cli_debug.exe`、`NeoJiYuTrainer_Gui.exe`、`NeoJiYuTrainer_Gui_debug.exe`，另附各自带 `vX.Y.Z` 版本号副本；标签 `vX.Y.Z` | [最新正式版](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/latest) |

版本号与发布流程见[版本规范](Docs/Dev/Versioning.md)；工作流机制与触发路径见[工作流说明](Docs/Dev/Workflows.md)。

## 文档

### 使用文档

| 文档 | 内容 |
| --- | --- |
| [GUI 模式使用说明](Docs/Usage/Gui.md) | 首次启动、权限、页面操作、课堂助手、文件传送、反弹终端、扫描、托盘与退出 |
| [GUI 设置与调试](Docs/Usage/GuiSettings.md) | 设置页六张卡片、内核驱动、软件高级配置、调试页、运行日志、运行数据与排障 |
| [CLI 模式使用说明](Docs/Usage/Cli.md) | 运行环境、命令总表、参数参考、行为限制与问题排查 |
| [CLI 示例](Docs/Usage/CliExamples.md) | 消息、命令、文件、设备、终端、扫描、学生端、防护、日志与设置示例 |

### 开发文档

| 文档 | 内容 |
| --- | --- |
| [开发与验证](Docs/Dev/Contributing.md) | 开发环境、验证范围与命令、截图、本机 IP 自测、运行日志 |
| [项目结构](Docs/Dev/Structure.md) | 目录布局、模块职责、边界与新增功能步骤 |
| [构建说明](Docs/Dev/Build.md) | 环境准备、源码运行、EXE 构建、输出与清理、体积控制、运行数据 |
| [原生构建](Docs/Dev/Native.md) | 原生构建容器、四个原生项目构建、驱动签名与校验 |
| [兼容性说明](Docs/Dev/Compatibility.md) | Windows 11 26H2 驱动策略、HVCI、Smart App Control、Administrator Protection、Qt 与内核特征码 |
| [工作流说明](Docs/Dev/Workflows.md) | GitHub Actions 构建、nightly 与正式版发布机制 |
| [版本规范](Docs/Dev/Versioning.md) | 版本号格式、递增规则、唯一来源、发布通道与发布步骤 |
| [代码风格规范](Docs/Dev/Style.md) | 工具配置、命名、排版、Docstring、注释与 C/C++、Rust 约定 |
| [界面规范](Docs/Dev/Interface.md) | 组件库资料与 WinUI 3 视觉常量（圆角、布局、颜色） |
| [提交规范](Docs/Dev/Commits.md) | Conventional Commits 类型、项目作用域、格式、破坏性变更与本地 Git 配置 |

## 开发快速开始

| 依赖 | 版本 / 形态 | 用途 | 何时需要 |
| --- | --- | --- | --- |
| Python + uv | Python 3.14.10（由 `.python-version` 固定）；uv 管理 `.venv` 与锁定依赖（`pyproject.toml`、`uv.lock`） | 源码运行、测试、EXE 构建 | 所有开发与构建都需要 |
| Docker Desktop | Windows 容器模式；`jiyu-native` 容器（内含 Rust、MSVC、Windows SDK / WDK 与 clang-format） | 重新编译原生组件（`NeoJiYuTrainerHost`、`NeoJiYuTrainerHooks`、`NeoJiYuTrainerNet`、`NeoJiYuTrainerDriver`） | 仅修改原生源码或需要重建 `NeoJiYuTrainer/Resources/Native/` 产物时需要；普通 Python / 界面开发、测试与 EXE 构建不需要 |

日常源码运行、测试与 EXE 构建只需要 Python 3.14.10 和 uv：`uv sync` 会按 `uv.lock` 创建/更新 `.venv`。Docker Desktop 仅在重新编译原生组件时使用，且必须切换到 Windows 容器模式（Linux 容器无法运行 `jiyu-native` 镜像）；容器提供 Rust 1.100.1、MSVC、Windows SDK 10.0.26100、WDK 与 clang-format，四个原生项目的 `Build.ps1` 会把构建产物同步回 `NeoJiYuTrainer/Resources/Native/`。首次建立容器、重建镜像与驱动签名步骤见[原生构建](Docs/Dev/Native.md)。

```powershell
uv sync
uv run python -m NeoJiYuTrainer
```

完整环境、构建与验证命令见[构建说明](Docs/Dev/Build.md)与[开发与验证](Docs/Dev/Contributing.md)；修改前请阅读 [AGENTS.md](AGENTS.md)。

## 项目来源和第三方仓库

### 项目来源

- [imengyu/JiYuTrainer](https://github.com/imengyu/JiYuTrainer)（MIT）：上游与主要功能参考，包括课堂窗口识别修复、假全屏规则、Knock1 解密、课堂防护 Hook 思路、远程命令确认、内核驱动保护/强杀思路与 Mhook/disasm-lib 源码。本项目按自身接口重新实现为可选驱动，不引入自动更新与远程上报。
- [Jiyu_udp_attack](https://github.com/ht0Ruial/Jiyu_udp_attack)：UDP 报文结构参考。

### 第三方仓库

- [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6)（GPL-3.0）：界面使用的 Fluent 风格组件库，提供侧边栏、卡片、对话框与主题切换等。若用于商业分发，请核对上游授权条款。
- [curl](https://github.com/curl/curl)：文件传送在目标端调用系统自带 `curl.exe`。
- [mhook](https://github.com/martona/mhook)：课堂防护 DLL 使用的第三方 Hook 库，源码位于 `NeoJiYuTrainerHooks/`。
- [DisasmLib](https://github.com/martona/mhook/tree/master/disasm-lib)：随 mhook 引入的反汇编库（Copyright 2004 Matt Conover），源码位于 `NeoJiYuTrainerHooks/DisasmLib/`。
- Rust 原生依赖：[windows-sys](https://crates.io/crates/windows-sys)（0.101.0）、[parking_lot](https://crates.io/crates/parking_lot)（0.13.0）与 [httparse](https://crates.io/crates/httparse)（1.10.1）：编译进 `NeoJiYuTrainerHost` 与 `NeoJiYuTrainerNet` 的原生 DLL。

当前仓库的具体行为以本项目代码和文档为准。

## 贡献者

- [JasonFang0109c](https://github.com/JasonFang0109c)
- [Leogyx](https://github.com/Leogyx)
- [仙道领域绝巅](https://github.com/suiyuanlixin)

## 许可证

| 模块 | 协议 | 说明 |
| --- | --- | --- |
| `NeoJiYuTrainerUI` | [GPL-3.0-or-later](LICENSE) | PySide6 图形界面、GUI 启动入口及界面测试 |
| `NeoJiYuTrainer` | [MIT](NeoJiYuTrainer/LICENSE) | Python 核心包、命令行与公共资源 |
| `NeoJiYuTrainerHost` | [MIT](NeoJiYuTrainerHost/LICENSE) | 无界面原生宿主 |
| `NeoJiYuTrainerHooks` | [MIT](NeoJiYuTrainerHooks/LICENSE) | 原生课堂防护与广播窗口菜单 |
| `NeoJiYuTrainerNet` | [MIT](NeoJiYuTrainerNet/LICENSE) | 原生网络库 |
| `NeoJiYuTrainerDriver` | [MIT](NeoJiYuTrainerDriver/LICENSE) | 可选内核驱动 |
| `Pack` | [MIT](Pack/LICENSE) | 打包、构建与驱动签名脚本 |
| `Scripts` | [MIT](Scripts/LICENSE) | 启动与人工冒烟脚本 |

`NeoJiYuTrainerTests/Gui/` 随界面模块使用 GPL-3.0-or-later，其余测试文件随对应模块使用 MIT；文档、工作流与根目录配置默认沿用根目录 [GPL-3.0-or-later](LICENSE)。`NeoJiYuTrainerUI` 与核心包、原生组件一起打包进完整版或纯 GUI 版 EXE 时，整个 EXE 成品按 GPL-3.0-or-later 分发；纯 CLI 版只包含 `NeoJiYuTrainer`、原生项目与打包构建模块，按 MIT 授权；单独使用、修改或再分发 `NeoJiYuTrainer`、原生项目、`Pack`、`Scripts` 等 MIT 模块时，按各自目录中的 MIT 许可证授权。源文件头的 SPDX 标识用于进一步明确文件所属许可。

向本仓库提交 Pull Request 即视为同意按对应模块的许可证授权你的贡献。

界面依赖的第三方组件（[PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6) 按 GPL-3.0、[PySide6](https://pypi.org/project/PySide6/) 按 LGPL-3.0/GPL/商业许可、[PySideSix-Frameless-Window](https://pypi.org/project/PySideSix-Frameless-Window/) 按 LGPLv3）与上游代码（[JiYuTrainer](https://github.com/imengyu/JiYuTrainer) 按 MIT、Mhook 按 MIT、DisasmLib 按上游 JiYuTrainer 的 MIT 声明分发）仍归各自权利人所有，并按其原始许可证分发，不因本仓库的分模块许可而改变；完整来源清单见[项目来源和第三方仓库](#项目来源和第三方仓库)。

Copyright (C) 2026 JasonFang0109c
