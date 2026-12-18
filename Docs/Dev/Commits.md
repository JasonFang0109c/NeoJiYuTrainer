# 提交规范

[返回首页](../../README.md) 丨 [开发与验证](Contributing.md) 丨 [版本规范](Versioning.md) 丨 [项目结构](Structure.md)

采用 [Conventional Commits 1.0.0](https://www.conventionalcommits.org/zh-hans/v1.0.0/)。`type` 与 `scope` 用小写英文；`description`、正文与 footer 说明用中文；机器识别关键字、代码标识符、文件名、命令参数、issue 编号与提交哈希保留原样。

## 格式

```text
<type>(<scope>): <中文描述>

<可选正文：说明原因、实现方式与实际验证>

<可选 footer：Token: 值 或 Token #值>
```

- Header 使用半角圆括号与冒号，冒号后留一个空格；不添加任务编号或其他前缀。
- 描述不以句号结尾，使用“新增”“修复”“补充”等明确动作。
- Header 整行不超过 50 个字符（按字符数而非字节或显示宽度），包含类型、可选 scope 与冒号后的空格；50/72 采用通用 Git 约定，见 [git-commit 文档](https://git-scm.com/docs/git-commit)。
- 正文可省略；与 Header 间留一个空行，每行不超过 72 个字符，可分段。
- 一个 `scope`；确无合适范围时可省略写成 `type: 中文描述`，但不使用逗号、斜杠或空格并列多个 scope。
- 一次提交围绕一个明确目的，不虚构 issue、任务编号、测试结果或未完成的验证；只描述源码、文档、测试与构建配置的改动，不描述被 `.gitignore` 排除的产物或缓存。

### 类型

| 类型 | 用途 |
| --- | --- |
| `feat` | 新增功能 |
| `fix` | 修复缺陷（包括紧急修复） |
| `docs` | 调整文档 |
| `style` | 调整格式，不改变程序逻辑 |
| `refactor` | 重构现有实现，不新增功能或修复缺陷 |
| `perf` | 优化性能 |
| `test` | 新增或调整测试 |
| `build` | 调整构建、打包或依赖 |
| `ci` | 调整持续集成配置或工作流 |
| `chore` | 其他维护事项，如开发工具配置 |
| `revert` | 通过新提交撤销既有改动 |

## 项目作用域

| scope | 对应职责 |
| --- | --- |
| `repo` | 全仓结构与协作规范 |
| `start` | 启动与注册 |
| `cli` | 通用命令行 |
| `gui` | 通用界面 |
| `message` / `command` / `device` / `files` / `names` / `scan` / `shell` / `logs` / `settings` / `student` | 对应功能页面与业务（重放攻击组内跨页面改动用 `replay`） |
| `classroom` | 课堂助手整体 |
| `guard` | 课堂防护注入与防护业务（不涉及整个课堂助手时） |
| `exit` | 退出与托盘状态机 |
| `packets` | 报文 |
| `system` | 系统适配 |
| `driver` | 内核驱动、安装与内核强杀 |
| `host` | 原生宿主 `NeoJiYuTrainerHost/` |
| `hooks` | 原生课堂防护 `NeoJiYuTrainerHooks/` |
| `net` | 原生网络库 `NeoJiYuTrainerNet/` |
| `native` | 多个原生项目或原生构建的共同改动 |
| `shared` | 公共基础 |
| `resources` | 图标资源 |
| `pack` | 打包 |
| `tests` | 测试框架本身（业务测试按对应功能 scope） |
| `docs` | 文档 |
| `ci` | 工作流 |
| `deps` | 依赖 |

按主功能选择最具体的作用域；跨模块时选择共同职责，没有合适范围时用 `repo`。文件传送测试用 `test(files)`，命令行文档用 `docs(cli)`，GUI 通用组件/菜单/任务队列用 `gui`。新增 scope 必须职责独立并同步更新此表，不为临时文件或实现细节增设。

## 破坏性变更与 footer

- 破坏性变更不在 Header 加 `!`，照常写 `type(scope): 中文描述`，在 footer 写 `BREAKING CHANGE: 中文说明`（说明具体影响与迁移方式）；任意类型均可包含破坏性变更。
- footer 位于正文末尾，与 body 间留一个空行；没有 body 时与 Header 间留一个空行。每项写成 `Token: 值` 或 `Token #值`；多词 token 用 `-` 连接（如 `Reviewed-by`）；只有 `BREAKING CHANGE` 允许空格。
- 关联 issue 放 footer：关闭用 `Closes #编号` / `Fixes #编号`，仅引用用 `Refs: #编号`；没有关联就省略，不编造编号。
- `revert` 提交正文说明撤销原因，并用 `Refs: <真实提交哈希>` 标明被撤销的提交；新增撤销提交，不改写历史。

## 发布语义

`feat`、`fix`、破坏性变更分别对应 SemVer 的 MINOR、PATCH、MAJOR；破坏性变更优先，其他类型（含 `refactor`、`perf`）本身不隐含递增级别，按实际兼容性判断。当前 `0.y.z` 阶段的不兼容改动按[版本规范](Versioning.md#递增规则)递增次版本号。这些对应关系只用于判断发布影响，不代表提交后自动修改版本号。

## 示例

```text
fix(Packets): 修复长消息打包越界

原实现直接写入固定大小的报文缓冲区，超长文本会导致越界。
按编码后的字节数拆分消息，并为每条消息保留字符串结束符。
```

```text
feat(cli): 移除旧的参数别名

统一参数名称，减少同一选项的多种写法。

BREAKING CHANGE: 旧别名不再接受，调用方需按帮助信息更新命令。
```

## 本地 Git 配置

首次克隆到新位置后执行，确保中文路径与模板生效：

```powershell
git config --local commit.template .gitmessage
git config --local i18n.commitEncoding utf-8
git config --local i18n.logOutputEncoding utf-8
git config --local core.quotepath false
```

`.gitmessage` 只提供编辑提示，不会自动校验提交信息格式。
