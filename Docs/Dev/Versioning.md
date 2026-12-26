# 版本规范

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [工作流说明](Workflows.md) 丨 [提交规范](Commits.md) 丨 [项目结构](Structure.md)

项目采用[语义化版本 2.0.0](https://semver.org/lang/zh-CN/)（SemVer），目前处于 `0.y.z` 阶段，公共接口尚未承诺稳定。首个正式版为 `0.1.0`。

## 版本号格式

```text
主版本号.次版本号.修订号                 正式版，例如 0.1.0
主版本号.次版本号.修订号-<7位提交哈希>    nightly 显示版本，例如 0.1.0-1a8ede3
```

- 正式版使用基础版本号。nightly 追加实际构建提交哈希的前 7 位，示例中的 `1a8ede3` 用来定位对应源码。
- EXE 版本资源和 `--version` 显示版本本身。文件名、正式版标签和发布标题另加 `v` 前缀。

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
- 提交类型用于判断发布影响，版本号由维护者手动更新。详见[发布语义](Commits.md#发布语义)。

## 版本号唯一来源

| 位置 | 作用 |
| --- | --- |
| `NeoJiYuTrainer/Shared/Version.py` 的 `__version__` | 唯一权威来源，构建脚本与工作流都读取它 |
| `NeoJiYuTrainer/__init__.py` | 重新导出 `__version__` |
| `Build/Assets/version.txt` | 构建时写入并打包进 EXE，供界面与命令行显示 |

`pyproject.toml` 的 `0.0.0` 仅供 uv 读取。修改项目版本时只改 `Shared/Version.py`。

- `display_version()` 只追加一次非空提交后缀。`Pack/Build.ps1` 与 `Build.yml` 也按基础版本和提交后缀生成显示版本。
- `Shared/BuildInfo.py` 的 `version_text()` 调用 `runtime_version()`。优先读包内 `version.txt`，源码运行或文件缺失、为空、读取失败时回退到 `__version__`。
- [TestVersioning.py](../../NeoJiYuTrainerTests/Pack/TestVersioning.py) 检查版本格式、包导出、`--version`、后缀去重和资源回退。

## 发布通道

| 通道 | 触发方式 | 标签 | Release 属性 | 资产文件名 |
| --- | --- | --- | --- | --- |
| 正式版 | Actions 手动运行 `Release` | `vX.Y.Z` | 正式版，`make_latest: true` | 4 个固定名 EXE 及对应的 4 个带版本号的副本 |
| nightly | 推送到 `main` 且命中[构建路径](Workflows.md#nightlybuild)，或手动运行 | `nightly` | 预发布，`make_latest: false` | 4 个带版本号的 EXE |

- 完整版固定名为 `NeoJiYuTrainer.exe` 和 `NeoJiYuTrainer_debug.exe`，包含 GUI 和 CLI。
- 纯 CLI 版固定名为 `NeoJiYuTrainer_Cli.exe` 和 `NeoJiYuTrainer_Cli_debug.exe`，不含 Qt。
- 带版本号的文件用 `<名称>-v<显示版本>[_debug].exe`。同一形态的正常版与调试版共用代码，区别见[日志等级](Contributing.md#运行日志)。
- nightly 按 UTC 日期同日更新、跨日重建。[预发布入口](https://github.com/JasonFang0109c/NeoJiYuTrainer/releases/tag/nightly)固定，具体文件名随构建提交变化。

## 发布正式版

1. 修改 `NeoJiYuTrainer/Shared/Version.py` 的 `__version__` 为目标版本并提交到 `main`。
2. 在仓库 `Actions` 页面选择 `Release`，点击 `Run workflow`，分支选 `main`；版本号只取源码值，无单独覆盖输入。
3. 可勾选 `draft` 先创建草稿，确认后到 Releases 页面发布。
4. 确认[版本和标签检查](Workflows.md#release)通过，核对 `NeoJiYuTrainer vX.Y.Z` 的文件、校验值与更新说明。草稿需手动发布后才会成为最新正式版。

## 参考规范

- [语义化版本 2.0.0（中文）](https://semver.org/lang/zh-CN/) / [SemVer 官网](https://semver.org/)
- [Calendar Versioning](https://calver.org/)（日期版本方案，本项目未采用）
- [Keep a Changelog 1.1.0（中文）](https://keepachangelog.com/zh-CN/1.1.0/)（日期与更新日志组织）
- [PEP 440](https://packaging.python.org/en/latest/specifications/version-specifiers/)（Python 生态版本规范）
- [GitHub Releases 文档](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)
