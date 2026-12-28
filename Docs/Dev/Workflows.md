# 工作流说明

[返回首页](../../README.md) 丨 [版本规范](Versioning.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

工作流位于 [`.github/workflows/`](../../.github/workflows/)。版本号和文件名见[版本规范](Versioning.md)。

| 文件 | 名称 | 触发 | 用途 |
| --- | --- | --- | --- |
| `Checks.yml` | `Checks` | `main` 测试推送、相关 PR、`Build.yml` 调用 | Windows 离线检查 |
| `Build.yml` | `Build` | Nightly 或 Release 调用 | 检查通过后构建并上传 EXE |
| `NightlyBuild.yml` | `Nightly Build` | 推送到 `main` 且命中路径过滤，或 Actions 页面手动运行 | 构建 nightly 并滚动更新 `nightly` 预发布 |
| `Release.yml` | `Release` | 仅 Actions 页面手动运行 | 校验版本与标签后创建正式发布 `vX.Y.Z` |

两个发布任务都用 `GITHUB_TOKEN` 写入仓库。遇到 403 时，检查工作流的 `contents: write` 和仓库 `Settings > Actions > General > Workflow permissions`。

## Checks

- **推送**。向 `main` 推送 `NeoJiYuTrainerTests/` 或 `NeoJiYuTrainerUITests/` 的改动时，比较推送前后差异。若同时命中[构建路径](#nightlybuild)，由 Nightly 检查。旧提交不可读时保留独立检查。
- **PR**。向 `main` 发起或更新涉及测试或构建路径的 PR 时，以只读权限检查 GitHub 生成的合并提交。
- **检查**。在 `windows-latest` 上按锁文件配置环境，分步运行核心测试、离屏界面测试和 `compileall`。任一步返回非零即停止检查和打包。摘要列出检出提交的 SHA、标题和结果，PR 另列来源分支提交的 SHA。
- **并发**。纯测试推送和 PR 只检查，不打包或发布。新检查取消同分支或同 PR 的旧检查，独立于 Nightly。

## Build

`Build.yml` 通过 `workflow_call` 接收 `channel`，可选 `stable`（默认）或 `nightly`。两者都构建完整版与纯 CLI 版的正常版、调试版，共 4 个 EXE。

1. **检查与检出**。调用 `Checks.yml`，检查和打包均用触发提交。推送时取最后一条提交，包括纯测试或文档提交。
2. **准备环境**。在 `windows-latest` 上用 `astral-sh/setup-uv@v10.4.2` 配置 uv 0.14.0 和 Python 3.14.10，运行 `uv sync --locked --no-dev`。
3. **读取版本**。基础版本取自 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__`。`nightly` 追加构建提交哈希的前 7 位，`stable` 显式传 `-Commit ""`。
4. **构建和上传**。运行 `Pack/Build.ps1 -Clean -Version <基础版本> -Commit <提交哈希>`。将 4 个带版本号的 EXE 从 `Output/` 复制到 `dist/`，上传为 `NeoJiYuTrainer-build`，保留 7 天。

两个通道的发布说明都包含 4 个文件的 SHA256、`--licenses` 用法、构建提交的源码归档和该提交的[第三方源码清单](../../Pack/Packaging/Licenses/Sources.md)。

## NightlyBuild

向 `main` 推送时，以下任一路径有改动就会触发构建。过滤按路径匹配，因此仅修改根目录 `README.md` 或 `Docs/` 会跳过构建，修改 `Pack/` 下的 Markdown 也会触发。

- 应用与原生项目包括 `NeoJiYuTrainer/`、`NeoJiYuTrainerUI/`、`NeoJiYuTrainerHost/`、`NeoJiYuTrainerHooks/` 和 `NeoJiYuTrainerNet/`。
- 构建与脚本包括 `Pack/`、`Scripts/` 和 `.github/workflows/`。
- 环境文件包括 `pyproject.toml`、`uv.lock` 和 `.python-version`。

在 Actions 手动运行时跳过路径过滤。只有 `main` 分支会发布。并发组 `nightly-build` 设置了 `cancel-in-progress: true`，新运行会取消旧运行。

- 标题为 `Nightly Build v<基础版本>`。说明中的 `Version` 为 `v<显示版本>`，另列 UTC 构建时间、工作流链接和本次构建提交。
- 按现有预发布的 UTC 创建日期判断是否复用。同日更新说明和资产，再移动 `nightly` 标签。移动失败时工作流会警告，此时以说明中的构建提交为准。
- 跨日先删除旧预发布和标签，再重新创建。上传时覆盖同名文件，并删除本次 4 个 EXE 以外的旧资产。

## Release

- 在 Actions 手动运行。勾选 `draft` 时先生成草稿，确认后在 Releases 页面发布。并发组 `release` 使用 `cancel-in-progress: false`。
- `Build.yml` 完成 `stable` 构建后，`Release.yml` 从 4 个带版本号的 EXE 复制出[固定名副本](Versioning.md#发布通道)。发布时共上传 8 个文件，SHA256 按固定名列出。
- 发布前核对基础版本与 `Shared/Version.py` 一致、版本号不含 `-`、标签 `vX.Y.Z` 尚不存在。任一检查失败即中止。
- 更新说明列出上一个 `v*` 标签以来的提交标题。首次发布找不到标签时，最多列出最近 30 条。
- 正式发布设置 `make_latest: true`、`prerelease: false`、`overwrite_files: false`，保留已发布的同名资产。
