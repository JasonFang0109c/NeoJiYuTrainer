# 工作流说明

[返回首页](../../README.md) 丨 [版本规范](Versioning.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

仓库工作流位于 `.github/workflows/`，版本语义见[版本规范](Versioning.md)：

| 文件 | 名称 | 触发 | 用途 |
| --- | --- | --- | --- |
| `Build.yml` | `Build` | 被下面两个工作流调用 | 公共构建：回查构建提交、解析版本、跑全量测试与 `compileall`、运行 `Pack/Build.ps1 -Clean`、整理并上传 `dist/*.exe` 产物 |
| `NightlyBuild.yml` | `Nightly Build` | 推送到 `main` 且命中路径过滤，或 Actions 页面手动运行 | 构建 nightly 并滚动更新 `nightly` 预发布 |
| `Release.yml` | `Release` | 仅 Actions 页面手动运行 | 校验版本与标签后创建正式发布 `vX.Y.Z` |

两个发布工作流都使用 `GITHUB_TOKEN`，仓库需允许 Actions 写入内容；发布返回 403 时，在 `Settings > Actions > General > Workflow permissions` 允许读写。

## Build

- `Build.yml` 可被 `workflow_call` 调用，唯一输入为 `channel`（`stable` / `nightly`，默认 `stable`）；不再提供只构建部分变体的选项，只要触发构建就固定产出完整版、纯 CLI 版、纯 GUI 版各自正常版与调试版共六个 EXE。
- **构建提交回查**（仅 nightly）：在本次推送范围 `before..HEAD`（无有效 `before` 时取当前提交）中逆序查找最后一次改动构建路径的提交并 `git checkout` 它。匹配 `NeoJiYuTrainer/`、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/`、`NeoJiYuTrainerNet/`、`NeoJiYuTrainerDriver/`、`NeoJiYuTrainerUI/`、`Pack/`、`Scripts/`、`pyproject.toml`、`uv.lock`、`.python-version`、`.github/workflows/`。只要有一个版本的 EXE 可能受提交影响，六个产物就一起构建；纯文档 tip 不会成为构建内容。
- **版本解析**：基础版本号取自 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__`。nightly 的显示版本为“基础版本号-7 位构建提交哈希”；stable 的发布版本与显示版本都是基础版本号。`Pack/Build.ps1` 接收基础版本号与提交哈希（stable 传 `-Commit ""` 关闭哈希），产物文件名为 `<形态>-v<显示版本>[_debug].exe`。
- **检查与构建**：在 `windows-latest` 通过 `astral-sh/setup-uv@v10.4.2` 安装 uv 0.14.0 与 Python 3.14.10，执行 `uv sync --locked --no-dev` 同步 `.venv`，运行 `unittest discover -s NeoJiYuTrainerTests -t . -v` 与 `compileall -q NeoJiYuTrainer NeoJiYuTrainerTests`，再执行 `Pack/Build.ps1 -Clean -Version <基础版本> -Commit <提交哈希>`，默认构建六种产物。
- **资产整理**：构建脚本只产出 `Output/<名称>-v<显示版本>[_debug].exe`；工作流把六种产物（`NeoJiYuTrainer`、`NeoJiYuTrainer_Cli`、`NeoJiYuTrainer_Gui` 各含正常版与 `_debug` 调试版）复制为 `dist/<名称>-v<显示版本>[_debug].exe`，并以 artifact `NeoJiYuTrainer-build` 上传，保留 7 天；正式版发布时再由 `Release.yml` 复制六种固定名副本。

## NightlyBuild

- 触发条件：推送到 `main` 且命中路径过滤（`NeoJiYuTrainer/**`、`NeoJiYuTrainerHost/**`、`NeoJiYuTrainerHooks/**`、`NeoJiYuTrainerNet/**`、`NeoJiYuTrainerDriver/**`、`NeoJiYuTrainerUI/**`、`Pack/**`、`Scripts/**`、`pyproject.toml`、`uv.lock`、`.python-version`、`.github/workflows/**`）；也可在 Actions 页面手动运行，手动运行不受路径过滤限制（需选择 `main` 分支才会发布）。
- 使用并发组 `nightly-build`（`cancel-in-progress: true`），新运行会取消未完成的旧运行。
- 发布前同样经 `Build.yml` 的构建提交回查；产物、显示版本哈希、`nightly` 标签与提交列表都指向构建提交，不指向纯文档 tip。
- 同日复用：若现有 `nightly` 预发布在 GitHub 的 UTC 创建日期与本次运行日期一致，则原地更新资产与说明，不新建发布；否则先删除旧 `nightly` 预发布与标签再发布。同日复用后会把 `nightly` 标签移动到本次构建提交，保证标签与资产一致。
- 资产固定为六个：完整版正常/调试、纯 CLI 版正常/调试、纯 GUI 版正常/调试（文件名带 `v<显示版本>`，调试版追加 `_debug`）。发布用 `overwrite_files: true`，随后删除不属于本次显示版本的资产，避免旧提交或多版本文件堆积。
- 发布标题为 `Nightly Build v<基础版本号>`，说明中的 `**Version:**` 为 `v<显示版本>`，并列出构建时间（UTC）、工作流运行链接、构建提交链接、六个资产的 SHA256；提交列表只列本次构建提交。

## Release

- 仅手动触发；输入 `draft` 可先创建草稿，确认后在 Releases 页面发布。
- 调用 `Build.yml`（`channel: stable`，固定构建六种产物），发布前校验：基础版本号与 `Shared/Version.py` 一致、版本号无 `-` 预发布后缀、标签 `vX.Y.Z` 尚不存在；任一不满足即失败。
- 发布资产共十二个：六种固定名（`NeoJiYuTrainer.exe`、`NeoJiYuTrainer_debug.exe`、`NeoJiYuTrainer_Cli.exe`、`NeoJiYuTrainer_Cli_debug.exe`、`NeoJiYuTrainer_Gui.exe`、`NeoJiYuTrainer_Gui_debug.exe`）与对应的六个 `v<版本号>` 副本（调试版 `_debug` 后缀）；完整版同时包含 GUI 与 CLI，纯 CLI/纯 GUI 版只包含各自形态。
- 发布说明列出上一个 `v*` 标签以来的提交标题，并附六个固定名文件的 SHA256；设置 `make_latest: true`、`prerelease: false`、`overwrite_files: false`（不覆盖已发布资产）。
- 使用并发组 `release`，`cancel-in-progress: false`，避免两次发布互相干扰。
