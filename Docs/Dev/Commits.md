# 提交规范

[返回首页](../../README.md) 丨 [开发与验证](Contributing.md) 丨 [版本规范](Versioning.md) 丨 [项目结构](Structure.md)

采用 [Conventional Commits 1.0.0](https://www.conventionalcommits.org/zh-hans/v1.0.0/)。`type` 和 `scope` 用小写英文，描述、正文和 footer 中的说明用中文；关键字、代码标识符、文件名、参数、issue 编号及提交哈希保留原样。

## 格式

```text
<type>(<scope>): <中文描述>

<必填正文：说明原因、实现方式与实际验证>

<可选 footer：Token: 值 或 Token #值>
```

- Header 使用半角圆括号与冒号，冒号后留一个空格；不添加任务编号或其他前缀。
- 描述不以句号结尾，使用“新增”“修复”“补充”等明确动作。
- Header 最多 50 个字符，包含类型、scope、括号、冒号和空格。正文必填，与 Header 之间空一行，每行最多 72 个字符。参见 [git-commit 文档](https://git-scm.com/docs/git-commit)。
- 所有提交类型（包括 `test`）都必须填写且只填写一个 `scope`。多词用 `-` 连接，禁止用逗号、斜杠或空格并列多个作用域。选取规则见[项目作用域](#项目作用域)。
- 一次提交只处理一个目的。仅引用真实的任务、issue 和已完成的验证。由 `.gitignore` 排除的产物和缓存不写入提交信息。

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

按主功能选择最具体的作用域；跨模块时选共同职责，没有合适范围时用 `repo`。例如，文件传送测试用 `test(files)`，命令行文档用 `docs(cli)`，GUI 通用组件、菜单和任务队列用 `gui`。新增作用域需职责独立并同步更新此表。

## 破坏性变更与 footer

- 任何类型都可以包含破坏性变更。Header 仍写 `type(scope): 中文描述`，不加 `!`。在 footer 用 `BREAKING CHANGE: 中文说明` 写清影响和迁移方式。
- footer 与上一段空一行。每项写 `Token: 值` 或 `Token #值`。多词 token 用 `-` 连接（如 `Reviewed-by`），只有 `BREAKING CHANGE` 允许空格。
- 关联 issue 放 footer：关闭用 `Closes #编号` / `Fixes #编号`，仅引用用 `Refs: #编号`；没有关联就省略，不编造编号。
- `revert` 提交正文说明撤销原因，并用 `Refs: <真实提交哈希>` 标明被撤销的提交；新增撤销提交，不改写历史。

## 发布语义

当前处于 `0.y.z` 阶段，新增功能和不兼容改动升次版本号，兼容修复升修订号。进入 `1.0.0` 后，破坏性变更升主版本号，优先于 `feat`（MINOR）和 `fix`（PATCH）。

`refactor`、`perf` 等按兼容性判断。提交类型不会自动修改版本号。详见[递增规则](Versioning.md#递增规则)。

## 示例

```text
fix(packets): 修复长消息打包越界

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
