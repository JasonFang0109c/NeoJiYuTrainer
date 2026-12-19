# 版本规范

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [工作流说明](Workflows.md) 丨 [提交规范](Commits.md) 丨 [项目结构](Structure.md)

项目采用 [语义化版本 2.0.0](https://semver.org/lang/zh-CN/)（SemVer），当前处于 `0.y.z` 阶段：版本可快速演进，公共接口不承诺稳定。首个正式版为 `0.1.0`，此前只发布过 nightly。

## 版本号格式

```text
主版本号.次版本号.修订号                 正式版，例如 0.1.0
主版本号.次版本号.修订号-<7位提交哈希>    nightly 显示版本，例如 0.1.0-1a8ede3
```

- 正式版只有纯版本号；nightly 的显示版本在基础版本号后追加 7 位提交哈希。EXE 内的版本资源与 GUI/CLI `--version` 输出版本号本身（不带 `v`）；产物文件名统一为 `<名称>-v<显示版本>[_debug].exe`，调试版在显示版本后追加 `_debug` 后缀。
- nightly 的发布标题为 `Nightly Build v<基础版本号>`（如 `Nightly Build v0.1.0`），发布说明的 `**Version:**` 为 `v<显示版本>`（如 `v0.1.0-a81124b`）；正式版发布标题和 `**Version:**` 使用 `v<版本号>`。`v` 是文件名、标签与发布标题的显示前缀，不属于 SemVer 版本号。
- 带提交哈希的显示版本按 SemVer 先行版本处理，不改变同版本线内的排序。
### 递增规则

当前 `0.y.z` 阶段：

| 改动内容 | 递增位置 | 示例 |
| --- | --- | --- |
| 不兼容改动或大幅行为调整 | 次版本号（不升主版本号） | `0.1.0` → `0.2.0` |
| 向下兼容的新功能 | 次版本号 | `0.1.0` → `0.2.0` |
| 向下兼容的问题修复 | 修订号 | `0.1.0` → `0.1.1` |
| 文档、注释、测试、工作流等不影响产物的改动 | 不递增 | 保持 `0.1.0` |

- `0.y.z` 升次版本号时修订号归零；升 `1.0.0` 时次版本号与修订号一并归零；`1.0.0` 之后按 SemVer 递增。
- 已发布版本号不得复用：修复只能发布新的修订号，不能覆盖同一标签的产物。
- 提交类型与 SemVer 的对应（`feat`→MINOR、`fix`→PATCH、破坏性变更→MAJOR）只用于判断发布影响，不自动修改版本号；详见[提交规范](Commits.md#发布语义)。

## 版本号唯一来源

| 位置 | 作用 |
| --- | --- |
| `NeoJiYuTrainer/Shared/Version.py` 的 `__version__` | 唯一权威来源，构建脚本与工作流都读取它 |
| `NeoJiYuTrainer/__init__.py` | 重新导出 `__version__` |
| `Build/Assets/version.txt` | 构建时写入并打包进 EXE，供界面与命令行显示 |

`Shared/Version.py` 提供 `display_version` 拼接函数（测试与工具使用）和 `runtime_version`（读取打包内显示版本，`Shared/BuildInfo.py` 转调）；`Pack/Build.ps1` 与 `.github/workflows/Build.yml` 在构建时各自按同一规则拼接产物显示版本。`NeoJiYuTrainerTests/Pack/TestVersioning.py` 校验版本格式、包导出与 `--version`；`Pack/Build.ps1` 拒绝非法 SemVer，`Release.yml` 拒绝与源码不一致或标签已存在的版本。

## 发布通道

| 通道 | 触发方式 | 标签 | Release 属性 | 资产文件名 |
| --- | --- | --- | --- | --- |
| 正式版 | Actions 页面手动运行 `Release` | `vX.Y.Z`（与版本号一致，不复用） | 正式版，`make_latest: true` | 六种固定名（`NeoJiYuTrainer.exe`、`NeoJiYuTrainer_debug.exe`、`NeoJiYuTrainer_Cli.exe`、`NeoJiYuTrainer_Cli_debug.exe`、`NeoJiYuTrainer_Gui.exe`、`NeoJiYuTrainer_Gui_debug.exe`）及各自 `-vX.Y.Z.exe` / `-vX.Y.Z_debug.exe` 副本 |
| nightly | 推送到 `main` 且改动影响产物，或手动运行 | `nightly`（同日原地更新，跨日删除重建） | 预发布，`make_latest: false` | 六种 `<名称>-v<显示版本>.exe`（正常版）与 `<名称>-v<显示版本>_debug.exe`（调试版），覆盖完整版、纯 CLI 版、纯 GUI 版 |

- 标签 `v` 前缀是 Git 惯例，不属于 SemVer 版本号。
- 两个通道都提供完整版、纯 CLI 版、纯 GUI 版三种形态，每种形态各有正常版与调试版，共六个 EXE。同一形态的正常版与调试版代码相同，差别只在默认日志等级：正常版默认 `WARNING`（GUI 可在设置里切到 `INFO`/`ERROR`），调试版固定从 `DEBUG` 起全量记录。完整版同时提供 GUI 与 CLI，纯 CLI 版不含 Qt/界面，纯 GUI 版不含命令行入口。
- 正式版发布六个固定名文件及各自带 `v` 版本号的副本；nightly 只有六个带 `v<显示版本>`（含 7 位提交哈希）的资产，同日更新原地覆盖，跨日重建后 `nightly` 标签与下载页地址不变。
- nightly 的发布说明构建时间与同日复用判断均使用 UTC。

## 发布正式版

1. 修改 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__` 为目标版本并提交到 `main`。
2. 在仓库 `Actions` 页面选择 `Release`，点击 `Run workflow`，分支选 `main`；版本号只取源码值，无单独覆盖输入。
3. 可勾选 `draft` 先创建草稿，确认后到 Releases 页面发布。
4. 发布前工作流校验版本号与源码一致、正式版无预发布后缀、标签 `vX.Y.Z` 尚不存在；任一项失败即中止，不覆盖已发布内容。
5. 运行结束后生成 `NeoJiYuTrainer vX.Y.Z` 发布并成为最新正式版；发布说明列出上一个 `v*` 标签以来的提交标题。

详细工作流步骤与资产机制见[工作流说明](Workflows.md#release)。

## 参考规范

- [语义化版本 2.0.0（中文）](https://semver.org/lang/zh-CN/) / [SemVer 官网](https://semver.org/)
- [Calendar Versioning](https://calver.org/)（日期版本方案，本项目未采用）
- [Keep a Changelog 1.1.0（中文）](https://keepachangelog.com/zh-CN/1.1.0/)（日期与更新日志组织）
- [PEP 440](https://packaging.python.org/en/latest/specifications/version-specifiers/)（Python 生态版本规范）
- [GitHub Releases 文档](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)
