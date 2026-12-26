# 工作流说明

[返回首页](../../README.md) 丨 [版本规范](Versioning.md) 丨 [构建说明](Build.md) 丨 [项目结构](Structure.md)

工作流位于 [`.github/workflows/`](../../.github/workflows/)。版本号和文件名见[版本规范](Versioning.md)。

| 文件 | 名称 | 触发 | 用途 |
| --- | --- | --- | --- |
| `Build.yml` | `Build` | 下列两个工作流调用 | 选择提交、校验代码、构建并上传 EXE |
| `NightlyBuild.yml` | `Nightly Build` | 推送到 `main` 且命中路径过滤，或 Actions 页面手动运行 | 构建 nightly 并滚动更新 `nightly` 预发布 |
| `Release.yml` | `Release` | 仅 Actions 页面手动运行 | 校验版本与标签后创建正式发布 `vX.Y.Z` |

两个发布任务都用 `GITHUB_TOKEN` 写入仓库。遇到 403 时，检查工作流的 `contents: write` 和仓库 `Settings > Actions > General > Workflow permissions`。

## Build

`Build.yml` 通过 `workflow_call` 接收 `channel`，可选 `stable`（默认）或 `nightly`。两者都构建完整版与纯 CLI 版的正常版、调试版，共 4 个 EXE。

1. **选择提交**。`stable` 使用当前提交。`nightly` 在 `before..GITHUB_SHA` 中从新到旧查找首个命中[构建路径](#nightlybuild)的提交，并检出该提交。`before` 缺失、全零、无法解析或范围内没有匹配项时，使用当前提交。
2. **准备环境**。在 `windows-latest` 上通过 `astral-sh/setup-uv@v10.4.2` 配置 uv 0.14.0 和 Python 3.14.10，运行 `uv sync --locked --no-dev`。
3. **读取版本**。基础版本取自 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__`。`nightly` 追加构建提交哈希的前 7 位，`stable` 显式传 `-Commit ""`。
4. **离线检查**。运行[两套 unittest](Contributing.md#验证)，再执行 `compileall -q NeoJiYuTrainer NeoJiYuTrainerUI NeoJiYuTrainerTests NeoJiYuTrainerUITests`。
5. **构建和上传**。运行 `Pack/Build.ps1 -Clean -Version <基础版本> -Commit <提交哈希>`。从 `Output/` 复制 4 个带版本号的 EXE 到 `dist/`，上传为 `NeoJiYuTrainer-build`，保留 7 天。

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
