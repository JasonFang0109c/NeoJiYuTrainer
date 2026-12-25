# 仓库协作规范

适用于本仓库的代码、测试、构建与文档修改。协作流程以本文为准，技术事实以源码和对应文档为准。

## 文档索引

| 主题 | 文档 |
| --- | --- |
| 代码风格、排版、命名、Docstring 与注释 | [代码风格规范](Docs/Dev/Style.md) |
| 组件库资料与界面视觉规范 | [界面规范](Docs/Dev/Interface.md) |
| 开发环境、验证范围、截图与运行日志 | [开发与验证](Docs/Dev/Contributing.md) |
| 提交类型、作用域、格式与本地 Git 配置 | [提交规范](Docs/Dev/Commits.md) |
| 环境准备、源码运行、EXE 构建、体积控制、输出与清理、运行数据 | [构建说明](Docs/Dev/Build.md) |
| 原生构建容器、三个原生项目构建 | [原生构建](Docs/Dev/Native.md) |
| Windows 11 26H2 兼容性（SAC/SMAA、Qt） | [兼容性说明](Docs/Dev/Compatibility.md) |
| GitHub Actions 构建与发布工作流 | [工作流说明](Docs/Dev/Workflows.md) |
| 版本号格式、递增规则、唯一来源与发布流程 | [版本规范](Docs/Dev/Versioning.md) |
| 目录结构、模块职责与新增功能接入 | [项目结构](Docs/Dev/Structure.md) |
| GUI 与 CLI 使用指南（面向用户） | [GUI](Docs/Usage/Gui.md) 丨 [CLI](Docs/Usage/Cli.md) |
| 已知待办与暂不修复项 | [TODO.md](TODO.md) |

## 快速开始

- 开发环境与依赖由本机已安装的 uv 管理：在仓库根目录执行 `uv sync`，按 `.python-version` 使用 Python 3.14.10 并创建/更新 `.venv`；依赖与锁文件为 `pyproject.toml`、`uv.lock`（CI 使用 `uv sync --locked --no-dev`）。
- 运行源码：`uv run python -m NeoJiYuTrainer`；测试：`uv run python -B -m unittest discover -s NeoJiYuTrainerTests -t .`；构建 EXE：`powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1`。完整说明见[构建说明](Docs/Dev/Build.md)与[开发与验证](Docs/Dev/Contributing.md)。

## 阅读范围

按改动范围决定读什么，不必通读全部文档：

| 改动范围 | 需要阅读 |
| --- | --- |
| 改文档 | 被改文档，以及引用同一行为的其他文档 |
| 改命令行启动或 `NeoJiYuTrainer/Features/*/Cli.py` | `NeoJiYuTrainer/Start/Cli.py`、`NeoJiYuTrainer/Start/Parser.py`、对应功能的 `Cli.py` 与 `Service.py`（如有）、[CLI 文档](Docs/Usage/Cli.md)、涉及的测试 |
| 改 `NeoJiYuTrainerUI/Gui/`（含 `Application.py` 启动入口）或 `NeoJiYuTrainerUI/Features/*/` | [GUI 文档](Docs/Usage/Gui.md)、[界面规范](Docs/Dev/Interface.md)、[项目结构](Docs/Dev/Structure.md)、对应页面与服务、涉及的测试 |
| 改功能业务、报文、系统适配或公共基础 | [项目结构](Docs/Dev/Structure.md)、对应 `NeoJiYuTrainer/Features/`、`NeoJiYuTrainer/Packets/`、`NeoJiYuTrainer/System/`、`NeoJiYuTrainer/Shared/` 模块与调用方 |
| 改构建、打包或工作流 | [构建说明](Docs/Dev/Build.md)、[原生构建](Docs/Dev/Native.md)、[工作流说明](Docs/Dev/Workflows.md)、[项目结构](Docs/Dev/Structure.md) |
| 改 `NeoJiYuTrainerHooks/`、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerNet/` 或 `NeoJiYuTrainer/Resources/Native/` 产物 | [原生构建](Docs/Dev/Native.md)、对应原生项目 README 与源码、涉及的测试 |
| 改代码风格、注释或 Docstring | [代码风格规范](Docs/Dev/Style.md)、涉及的模块 |
| 改版本或发布流程 | [版本规范](Docs/Dev/Versioning.md)、[工作流说明](Docs/Dev/Workflows.md) |
| 改提交或协作规范 | 本文件、[提交规范](Docs/Dev/Commits.md) |

只改文档时不需要读源码；只改某一模块时不需要读其他模块。确有必要时再扩大范围，例如改动涉及跨模块行为、或文档与代码不一致。

## 硬性约束

| 约束 | 要求 |
| --- | --- |
| 改动范围 | 只动工作区内的文件；确有必要越界时先说明原因并取得确认，临时脚本与验证产物放 `Build/`（由 `.gitignore` 排除）并用完删除 |
| 系统配置 | 不改网卡 IP、路由、DNS、防火墙全局策略、系统代理、环境变量与电源计划；验证网络行为优先在进程内构造数据或走回环地址，确需调整时先说明恢复办法 |
| 依赖安装 | 依赖只装进 uv 管理的 `.venv`；Python 版本固定在 `.python-version`，依赖写入 `pyproject.toml` 并锁定在 `uv.lock`，用 `uv sync` 同步（CI 使用 `uv sync --locked --no-dev`） |
| 第三方依赖 | 编写或重构模块前按[第三方依赖](#第三方依赖)评估选型；变更依赖或锁文件后运行受影响测试、构建 EXE 并冒烟 |
| 忽略文件 | `.gitignore` 排除的内容不进 Git、不写进提交信息；`git add` 不用 `-f`、`-A` |
| 用户数据 | `Output/Data/` 保存 EXE 用户的备注、设置与日志；人工操作不删，清理只按[清理脚本](Docs/Dev/Build.md#清理脚本)删除其中的 `Log/`，保留 `NeoJiYuTrainer.ini`、备注和其他数据 |
| 验证 | 按[改动范围](Docs/Dev/Contributing.md#验证)选择检查；构建与冒烟要求见[构建与冒烟](#构建与冒烟) |
| 格式化 | 改完 Python 立即跑 Ruff 格式化与检查；改完 C/C++ 或 Rust 立即在 `jiyu-native` 容器内跑 `clang-format` 或 `cargo fmt` 与 `cargo clippy`。提交前按[格式化命令](Docs/Dev/Style.md#格式化命令)复核，未通过不得提交；纯排版改动单独用 `style` 提交，纯 Markdown 改动不跑代码格式检查 |
| 收尾清理 | 汇报前按[清理脚本](Docs/Dev/Build.md#清理脚本)执行 `Pack/CleanBuild.ps1 -KeepExecutables`，删除 `Build/`、源码运行产生的 `Data/Log/` 及清理后为空的 `Data/`，保留最近一轮 EXE |
| Docker 镜像清理 | 重建原生构建镜像后，删除本项目产生的无用旧镜像（旧版镜像与 `docker image ls` 中 `<none>` 的悬空中间镜像）；删除前核对镜像来源与容器引用，只清理确认属于本项目的镜像，不清理其他项目镜像或运行中容器正在使用的镜像，见[原生构建容器](Docs/Dev/Native.md#原生构建容器) |
| 界面视觉 | 颜色、圆角与语义色从 `NeoJiYuTrainerUI/Gui/Theme.py` 取，侧边栏/标题栏布局常量从 `Gui/Window/Data.py` 取，不写字面量，见[界面视觉规范](Docs/Dev/Interface.md#界面视觉规范) |
| 组件库 | 以 PySide6 分支与本项目安装的 `PySide6-Fluent-Widgets` 为准，不套用 PyQt5/PyQt6 示例，见[组件库资料](Docs/Dev/Interface.md#组件库资料) |

## 协作流程

### 验证

- 改动行为时同步更新相关文档、测试与源码注释。
- 遇到不稳定的测试，先确认是否与本次改动相关；如实报告既有失败，不靠反复重跑掩盖问题。

### 分支与提交位置

默认在当前分支工作，验证通过后直接做本地提交。当前在 `main` 时直接提交到 `main`，不为提交另建分支，也不擅自切换分支。未经用户明确要求，不推送到远程仓库。提交格式见[提交规范](Docs/Dev/Commits.md)。

### 提交粒度

**每个可独立验证的任务对应一次提交。** 各任务验证通过后，可以集中在收尾阶段提交，但不同任务仍分开提交。提交前检查 `git status` 与 `git diff`，只暂存该任务已完成的相关文件，不纳入无关改动或忽略文件。

### 构建与冒烟

改动原生逻辑、`Pack/`、`Scripts/`、依赖清单或锁文件时，必须按[原生构建](Docs/Dev/Native.md)与[EXE 构建](Docs/Dev/Build.md#构建-exe)执行适用的构建和冒烟检查。

按“改动 → 测试 → 提交 → 构建 → 冒烟”执行，让 EXE 文件名使用本次提交的短哈希。构建或冒烟发现本次改动的问题时，修复并重新验证。确认最新提交属于本任务且未推送到任何远程仓库后，用 `git commit --amend` 更新该提交，不另补提交，再重新构建和冒烟。若已推送或无法确认，保留提交历史，不擅自改写或强推。

### 遗留处理

汇报前完成并验证所有能在当前权限、工作区与安全边界内自行处理的事项，包括可安全运行的离线测试和冒烟检查。只把需要项目负责人决定或提供条件的事项列为遗留，例如破坏性或对外操作、系统修改、真机或特定网络、账号与产品取舍。说清受限原因、需要用户做什么、风险与恢复方式。

### 待办清单（TODO.md）

- 根目录 [TODO.md](TODO.md) 集中记录已评估、**暂时不修复**的已知事项；每条写明状态、暂不修复原因、影响范围、后续处理前提，以及涉及系统设置时的风险与恢复方式。
- 查询或汇报“遗留”前先核对 TODO.md：已登记且仍决定暂不修复的事项注明“见 TODO.md”，不当作本次新增遗留；只有需要项目负责人决定或提供外部条件的新事项才按[遗留处理](#遗留处理)判断。
- 决定修复 TODO.md 中的某项时，完成后删除对应条目，同步相关源码注释、文档与测试，并随该项任务提交；不要把未完成的高风险改动从 TODO.md 中悄悄移除。
- 新增暂不修复事项前须先确认不能在本轮安全解决，并经项目负责人确认后写入 TODO.md；规则变化同步更新本文件。

## 任务列表同步

开始步骤即标“进行中”，完成步骤立即标“已完成”，禁止到最后批量勾选。每次工具调用或阶段切换前核对列表，发现滞后立即修正；跳过、合并或取消的步骤同步更新。

## 联网查证

遇到不确定的技术事实或做法（接口、版本、系统行为、报错或规范等）时主动联网核验，不凭印象补全。

1. 优先用 opensearch MCP 的 `web_search`（显式传 `numResults: 15`）；需要原文时用 `web_fetch`。
2. MCP 不可用、超时或结果不全时，用 `WebSearch` / `WebFetch` 或已启用的搜索、文档插件。

优先采用官方文档、源码与本地实测；实测与资料不符时记录差异。为关键外部依据保留链接、源码路径或版本号。汇报时列出搜索次数、实际结果总条数及主要来源。

## 第三方依赖

编写或重构模块前先判断能否用成熟第三方库替代自写代码（协议解析、重试与超时、进程/端口枚举、文件锁、编码解码、并发与数据结构等）；能明显减少代码量、提高稳定性或性能就引入，不为“零依赖”而重复造轮子，也不为少量代码引入重依赖。

- **选型与查证**：按[联网查证](#联网查证)搜索并核对候选库的官方文档、上游仓库活跃度、最近发布与安全公告、许可证（与 GPL-3.0 分发兼容，MIT/Apache/BSD/PSF 等优先）、Python 3.14/Rust 1.100/Windows 11 26H2 支持、是否可离线运行、是否需要额外系统配置或服务。
- **采纳标准**：明显减少代码量或提高稳定性/性能；不显著增大 EXE/DLL 体积、不引入数百 MB 的传递依赖；已有依赖或标准库能解决时优先复用（如 `pywin32`、`windows`、`parking_lot`）；引入后同步依赖清单、锁文件、许可证说明与相关文档，并在最终汇报说明选型理由与取舍。
- **清理与升级**：移除未使用或过时的依赖与 feature；升级前核对 changelog/破坏性变更与最低工具链版本；Python 依赖写入 `pyproject.toml` 并由 `uv.lock` 锁定，装入由 uv 管理的 `.venv`（开发工具放入 `[dependency-groups]` 的 `dev` 组），升级依赖后运行 `uv lock` 与 `uv sync`；Rust 依赖写入 `Cargo.toml` 并在 `jiyu-native` 容器内更新 `Cargo.lock`；依赖或打包配置变化后按[验证](Docs/Dev/Contributing.md#验证)运行测试并构建 EXE 冒烟。
- **不采纳的情形**：只为节省少量代码引入大体积原生依赖、已停止维护、存在未修复安全公告、需要修改系统网络/安全配置或联网运行时服务的库，改用现有能力或保留手写实现，并在汇报中说明原因。

## 子智能体数量限制

- 默认并发上限 **6**：简单/聚焦任务直接由主智能体完成，必要时只用 1 个子智能体；中等复杂度拆 **2–3** 个；大型并行任务通常 **3–6** 个。
- 每个子智能体负责同一模块/目标下的一组相关步骤（通常 2–5 项），不把微小动作拆成独立子智能体；分工不重叠。
- 超过 6 个默认不启用；确需更多必须先说明理由，并评估 token 成本与协调开销。
- 累计启动超过 10 个子智能体后，每新增一个前先静默评估：剩余任务是否真正独立且必须并行、能否合并或由主智能体串行完成、收益是否明显大于新增成本。仅当评估为合理时才新增；不向用户输出评估过程，仅在用户主动询问时用一句话给出结论。

## 文档规则

- AI 专用指令、流程与约束只写本文件；开发事实与方法放 `Docs/Dev/`，用户操作放 `Docs/Usage/`。未经项目负责人明确要求，不把 AI 专用内容写入其他文档或界面。
- 用户指南按操作步骤说明结果、前提与风险，保留必要的标题层级、表格、示例、命令、参数和路径，不写内部实现或开发排查细节。
- 信息按钮的悬停提示只解释功能、使用条件与结果，不用源码标识或开发术语，尽量一句话且不超过 50 个汉字；需要时分行写短句。
- 字节码、工具缓存和覆盖率等内部产物统一写“由 `.gitignore` 排除”，只在[清理脚本](Docs/Dev/Build.md#清理脚本)等需要点名时列出路径。命令中的解释器路径（如 `.\.venv\Scripts\python.exe`）按原样写。

## 沟通与说明规则

- 先用白话交代结果、现状和用户是否需要操作，补足必要背景。只在解释实现、定位源码或排错时引用必要的代码与标识，首次出现的术语用一句话解释。
- 操作说明按实际顺序写：在哪里操作、输入什么、怎样确认成功、失败看哪里。涉及系统设置、卸载或删除数据时，单列前提、影响和恢复方法。
- 分清已完成、未验证和需要用户决定的事项。需要选择时先给推荐及理由，再列备选；其余自行处理。
- 多文件或多步骤任务优先用表格，附可核对的用例数、产物名、日志或截图位置。

## 完成后输出

按以下结构简要汇报，不复述文档已有规则：

| 项 | 内容 |
| --- | --- |
| 改动摘要 | 一两句白话说明改了什么、为什么改、对使用有什么影响 |
| 提交 | 按顺序列出，每行格式为 `第 N 个提交：<短哈希> <type(scope): 中文描述>` |
| 修改文件 | 逐个列出路径与用途 |
| 验证 | 实际检查与结果，说明跳过的检查及原因 |
| 遗留 | 需项目负责人决定或提供条件的事项、已知噪声与下一步建议 |
