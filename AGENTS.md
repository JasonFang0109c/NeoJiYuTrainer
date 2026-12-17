# 仓库协作规范

适用于本仓库全部代码、测试、构建与文档修改。本文件放阅读入口、硬性约束、协作流程与文档索引；与 `Docs/` 重叠的规则以 `Docs/` 的完整版为准，子智能体数量、沟通说明与完成汇报等只在本文件维护的规则以本文件为准。

| 主题 | 完整版 |
| --- | --- |
| 代码风格、排版、Docstring、注释、组件库资料、界面视觉规范 | [代码风格规范](Docs/Dev/Style.md) |
| 验证范围与命令、截图、残留清理、运行日志、提交信息与提交粒度 | [开发与提交规范](Docs/Dev/Contributing.md) |
| 构建、打包、体积控制、运行数据、GitHub Actions 工作流 | [构建说明](Docs/Dev/Build.md) |
| 模块职责、目录结构、新增功能接入 | [项目结构](Docs/Dev/Structure.md) |
| 版本号与发布流程 | [版本规范](Docs/Dev/Versioning.md) |
| 界面与命令行使用说明 | [GUI 模式](Docs/Usage/Gui.md) 丨 [命令行](Docs/Usage/Cli.md) |

## 阅读范围

按改动范围决定读什么，不必通读全部文档：

| 改动范围 | 需要阅读 |
| --- | --- |
| 改文档 | 被改文档，以及引用了同一行为的其他文档 |
| 改命令行启动或 `NeoJiYuTrainer/Features/*/Cli.py` | `NeoJiYuTrainer/Start/Cli.py`、`NeoJiYuTrainer/Start/Parser.py`、对应功能的 `Cli.py` 与 `Service.py`（如有）、[CLI 文档](Docs/Usage/Cli.md) |
| 改 `NeoJiYuTrainerUI/Gui/`、`NeoJiYuTrainer/Start/Gui.py` 或 `NeoJiYuTrainerUI/Features/*/Gui/` | [GUI 文档](Docs/Usage/Gui.md)、[项目结构](Docs/Dev/Structure.md)、[界面视觉规范](Docs/Dev/Style.md#界面视觉规范)、对应页面与服务、涉及的测试 |
| 改功能业务、报文、系统适配或公共基础 | [项目结构](Docs/Dev/Structure.md)、对应 `NeoJiYuTrainer/Features/`、`NeoJiYuTrainer/Packets/`、`NeoJiYuTrainer/System/`、`NeoJiYuTrainer/Shared/` 模块与调用方 |
| 改构建、打包或工作流 | [构建说明](Docs/Dev/Build.md)、[项目结构](Docs/Dev/Structure.md) |
| 改 `NeoJiYuTrainerHooks/`、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/` 或 `NeoJiYuTrainer/Resources/Native/` 产物 | [构建说明](Docs/Dev/Build.md)、对应原生项目 README 与源码、涉及的测试 |
| 改代码风格、注释或 Docstring | [代码风格规范](Docs/Dev/Style.md)、涉及的模块 |
| 改提交或协作规范 | 本文件、[开发与提交规范](Docs/Dev/Contributing.md) |

只改文档时不需要读源码；只改某一模块时不需要读其他模块。确有必要时再扩大范围，例如改动涉及跨模块行为、或文档与代码不一致。

## 硬性约束

| 约束 | 要求 |
| --- | --- |
| 改动范围 | 只动工作区内的文件；确有必要越界时先说明原因并取得确认，临时脚本与验证产物放 `Build/`（由 `.gitignore` 排除）并用完删除 |
| 系统配置 | 不改网卡 IP、路由、DNS、防火墙全局策略、系统代理、环境变量与电源计划；验证网络行为优先在进程内构造数据或走回环地址，确需调整时先说明恢复办法 |
| 依赖安装 | 一律装进仓库内 `.venv`，版本记入 `requirements.txt` 与 `requirements-dev.txt`，不装到全局环境 |
| 忽略文件 | `.gitignore` 排除的内容不进 Git、不写进提交信息；`git add` 不用 `-f`、`-A` |
| 用户数据 | `Data/` 与 `Output/Data/`（分别为源码运行与 EXE 运行的数据目录）是用户的备注、设置与日志，任何时候都不删 |
| 提交 | 一个任务一次提交，验证通过后立即提交，不集中到任务收尾时处理，见[提交粒度](Docs/Dev/Contributing.md#提交粒度) |
| 构建时机 | 先提交再构建：EXE 文件名带的是构建那一刻 `HEAD` 的短哈希，提交前构建只会得到上一轮的版本号。顺序为改完 → 跑测试 → 提交 → 构建 → 冒烟；构建或冒烟发现问题就补一个提交再重新构建，见[EXE 构建](Docs/Dev/Build.md#构建-exe) |
| 构建 | 改动 `NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/` 的逻辑、`Pack/`、`Scripts/` 或依赖清单时必须构建并冒烟，命令见[EXE 构建](Docs/Dev/Build.md#构建-exe)与[原生构建容器](Docs/Dev/Build.md#原生构建容器) |
| 验证 | 只跑这次改动真正能打断的检查，见[验证](Docs/Dev/Contributing.md#验证) |
| 联网查证 | 开发中遇到不确定或不清楚的内容（第三方库用法、Windows 接口行为、报错含义、版本兼容性等）随时自己联网搜索，不必等用户提醒或确认；优先使用会话已安装的检索工具：MCP（如 open-websearch 的 `search` / `fetchWebContent`）、agent 自带 `WebSearch` / `WebFetch` 或第三方插件，MCP 不可用时再退回 `WebSearch` / `WebFetch`。宁可多查几次，也不要凭印象写。结论以官方文档或源码为准，关键依据写进注释或文档，见[联网查证](Docs/Dev/Contributing.md#联网查证) |
| 格式化 | 每改完一处 Python 立即执行 `ruff format` 与 `ruff check`；每改完一处 C/C++ 在 `jiyu-native` 容器内执行 `clang-format`；每改完一处 Rust 在容器内执行 `cargo fmt` 与 `cargo clippy`。提交前必须再跑 `ruff format --check .`、`ruff check .`、`clang-format --dry-run --Werror`、`cargo fmt --all -- --check` 与 `cargo clippy --locked --release --target x86_64-pc-windows-msvc -- -D warnings`，未通过不得提交；纯排版改动按 `style` 单独提交，见[每次写完代码跑格式化](Docs/Dev/Style.md#每次写完代码跑格式化)与[Rust 原生代码](Docs/Dev/Style.md#rust-原生代码) |
| 收尾清理 | 汇报前执行 `Pack/CleanBuild.ps1 -KeepExecutables`：`Build/` 整个删掉，空的 `Data/` 一起删，`Output/` 里最近一轮 EXE 保留，见[残留清理](Docs/Dev/Build.md#残留清理) |
| Docker 镜像清理 | 重建原生构建镜像后，删除本项目产生的无用旧镜像（旧版镜像与 `docker image ls` 中 `<none>` 的悬空中间镜像）；删除前核对镜像来源与容器引用，只清理确认属于本项目的镜像，不清理其他项目镜像或运行中容器正在使用的镜像，见[原生构建容器](Docs/Dev/Build.md#原生构建容器) |
| 界面视觉 | 颜色、圆角与语义色从 `NeoJiYuTrainerUI/Gui/Theme.py` 取，侧边栏/标题栏布局常量从 `Gui/Window/Data.py` 取，不写字面量，见[界面视觉规范](Docs/Dev/Style.md#界面视觉规范) |
| 组件库 | 以 PySide6 分支与本项目安装的 `PySide6-Fluent-Widgets` 为准，不套用 PyQt5/PyQt6 示例，见[组件库资料](Docs/Dev/Style.md#组件库资料) |

## 子智能体数量限制

- 默认并发子智能体上限：**6**。
- 简单/聚焦任务：优先不启用子智能体，由主智能体直接完成。
- 中等复杂度任务：按清晰边界拆分为 **2–3 个**子智能体，分工不重叠。
- 大型并行/研究/审查任务：通常从 **3–6 个**开始。
- 每个子智能体应负责同一模块/同一目标下的一组相关步骤，通常打包 **2–5 个工作项**。
- 不要把“改一行代码、跑一次测试、查一个函数”这类微小动作拆成独立子智能体。
- 若任务本身简单，允许一个子智能体只承担 1 个相关任务；重点是避免碎片化委派。
- 超过 **6 个**并发子智能体默认不启用；如确需更多，必须先说明理由并评估 token 成本与协调开销。
- 累计启动子智能体超过 **10 个**后，每新增一个之前，先在内部静默评估成本合理性，不向用户输出评估过程或逐条说明：
  1. 剩余任务是否真正独立且必须并行；
  2. 能否合并到已有子智能体，或由主智能体串行完成；
  3. 预期收益是否明显大于新增的 token 与协调成本。
- 仅当内部评估为“合理”时才新增子智能体；若不合理，则不新增，改为合并任务或由主智能体继续处理。
- 默认不向用户解释该评估；仅在用户主动询问时，用一句话给出结论。

## 文档规则

- 需要读者执行或定位的路径可以保留，例如构建产物、运行数据目录、验证截图位置；说明用途时按需写出具体路径。
- 纯内部缓存（字节码、工具缓存、覆盖率）不在文档中列举，统一写“由 `.gitignore` 排除”；只有[残留清理](Docs/Dev/Build.md#残留清理)这类需要点名删除对象的段落才写出具体路径。
- 命令中的解释器路径（如 `.\.venv\Scripts\python.exe`）按原样书写。
- 提交前用 `git status` 确认改动文件均已被 Git 跟踪或即将被跟踪；提交信息只描述源码、文档、测试与构建配置的改动，不描述被排除的产物或缓存。

## 沟通与说明规则

- 读者是项目负责人：通过 AI 推进开发，但不保证能读懂源码。所有问答、说明、任务汇报、改动解释和输出结果都要让“不读代码也能判断是否做对”的人看懂，不只适用于文档。
- 先给结论：这次做了什么、现在是什么状态、你需要做什么；再展开原因和步骤。不要一上来讲类名、函数名或实现细节。
- 按实际操作流程说明：在哪里操作、输入什么、看到什么算成功、失败时看哪里。代码只作为核对证据，不作为解释主体。
- 术语第一次出现时用一句白话解释，例如把“竞态”解释成“两个操作同时发生时可能互相覆盖”；不要只摆缩写、类名、文件名或“看源码”。
- 把“我已完成”“需要你做”“尚未完成/待决定”分开放。没跑的测试、没实机验证的步骤要明确说，不要用“应该可以”掩盖。
- 给选择时先给推荐方案和理由，再给备选；只把真正需要项目负责人拍板的事留成问题，其余自行判断并执行。
- 涉及驱动、签名、系统设置、卸载、删除数据等操作时，单独写“前提条件”“可能影响”“怎么恢复”，不要埋在大段文字里。
- 多文件、多步骤任务优先用表格汇报；每条结论尽量带可核对的结果（测试数量、构建产物名、日志位置、截图路径）。
- 不要假设读者记得前文或懂项目结构；必要背景用一两句话补齐。读者要的是“结果和下一步”，不是代码讲解。

## 完成后输出

每个任务收尾时按下面的结构汇报，能用表格就用表格，不复述已写在文档里的规则：

| 项 | 内容 |
| --- | --- |
| 改动摘要 | 一两句话说明做了什么、为什么这么做 |
| 提交 | 按提交顺序编号列出，一行一个，格式 `第 N 个提交：<短哈希> <type(scope): 中文描述>`；一次任务可能包含多个提交，全部列出，并说明这是本次任务的第几个 |
| 修改文件 | 逐个列出路径与一句话说明改了什么 |
| 验证 | 实际执行过的检查及结果（命令、用例数、截图位置、构建产物名与冒烟输出）；未执行的检查说明为什么不需要 |
| 遗留 | 没做完的事项、已知噪声（例如与改动无关的既有 flaky 用例）与下一步建议 |
