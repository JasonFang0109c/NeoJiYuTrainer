# 代码风格规范

[返回首页](../../README.md) 丨 [开发与验证](Contributing.md) 丨 [提交规范](Commits.md) 丨 [项目结构](Structure.md) 丨 [界面规范](Interface.md)

Python 使用 Ruff 排版与静态检查，C/C++ 使用 clang-format，Rust 使用 rustfmt 与 clippy。三种语言统一 4 空格缩进、行宽 88 列，注释和接口文档使用中文手写。每处代码改完立即格式化，提交前再统一校验（见[格式化命令](#格式化命令)）。

## 工具与配置

Python 配置在根目录 [pyproject.toml](../../pyproject.toml)：ruff 格式化与 lint、行宽 88、目标版本 `py314`。开发工具在 [requirements-dev.txt](../../requirements-dev.txt)，不进打包产物：

```powershell
python -m pip install -r requirements-dev.txt
```

`NeoJiYuTrainer/Packets/Constants.py` 保存逐字节对齐的十六进制报文数组，整体被 ruff 排除。该文件只手工维护：新增报文沿用现有每行字节数与缩进，不重排已有行。

## 文件与目录命名

目录名与文件名使用大驼峰（PascalCase，每个词首字母大写、不用下划线或连字符），例如 `NeoJiYuTrainer/Features/Student/Service.py`、`NeoJiYuTrainerUI/Gui/Window/Main.py`、`Docs/Usage/Gui.md`。Python 模块按文件名导入完整路径，例如 `from NeoJiYuTrainer.Features.Student import Service`。

缩写按一个单词处理，只大写首字母：`Cli.py`、`Gui/`、`Dll`、`Sys`、`Ip`、`Udp`、`X64`、`X86`、`Api`、`Svg`、`Ico`。

以下位置按外部工具约定固定，不参与大驼峰：

| 位置 | 命名 | 原因 |
| --- | --- | --- |
| `.github/workflows/` 目录 | 全小写 | GitHub Actions 固定目录名；其中工作流文件名仍用大驼峰 |
| `__init__.py`、`__main__.py` | 固定 | Python 包与入口固定名字 |
| `Cargo.toml`、`Cargo.lock`、`.cargo/config.toml`、`rustfmt.toml` | 固定 | Cargo 与 rustfmt 识别 |
| `pyproject.toml`、`requirements*.txt`、`.gitignore`、`.gitattributes`、`.gitmessage`、`.clang-format`、`.dockerignore`、`compose.yaml`、`AGENTS.md`、`README.md`、`LICENSE`、`LICENSE-JiYuTrainer.txt` | 固定 | 工具配置、容器编排与平台/上游许可证识别 |
| `NeoJiYuTrainerHooks/Mhook/`、`DisasmLib/` | 原样 | 第三方裸源码，保持与本家一致便于升级对比 |
| 构建产物 | 打包脚本决定 | `NeoJiYuTrainer-v<显示版本>.exe`、`NeoJiYuTrainer-v<显示版本>_debug.exe`、`NeoJiYuTrainer_Cli-v<显示版本>.exe`、`NeoJiYuTrainer_Cli-v<显示版本>_debug.exe`、`NeoJiYuTrainer_Gui-v<显示版本>.exe`、`NeoJiYuTrainer_Gui-v<显示版本>_debug.exe` |
| 运行数据文件 | 大驼峰 | `Log/Runtime.log`、`Cli.log`、`Host.log`、`Net.log`、`Fatal.log`、`CrashInfo-<时间>.txt`、`Log/Pending.txt`、`NeoJiYuTrainer.ini` |
| INI 键名 | 上游 PascalCase | `[JTSettings]` 的 `DisableDriver`、`AutoIncludeFullWindow` 等；代码内仍用 `core/...`、`gui/...` 路径键，映射在 `Shared/Settings.py` |

新增文件直接按此命名；改名属于跨模块改动，必须同步更新导入、文档和测试断言，并通过 `ruff check` 与全量 unittest。

## 排版规则

- 行宽 88 字符，超长由 `ruff format` 换行；无法拆分的超长字符串提成模块级常量。
- 4 空格缩进，双引号优先，两个顶层定义之间空两行，方法之间空一行。
- 导入顺序为“标准库 / 第三方 / 本项目”，组间空一行；不使用通配符导入。
- 不在一行写多条语句，不用行尾分号，不留行尾空白；不手工对齐 `=`、`:` 或续行括号。
- 第一方源码文件首行写 `SPDX-License-Identifier` 标识：`NeoJiYuTrainer/`、原生项目、`Pack/`、`Scripts/` 与非界面测试用 `MIT`，`NeoJiYuTrainerUI/` 与 `NeoJiYuTrainerTests/Gui/` 用 `GPL-3.0-or-later`；第三方 `NeoJiYuTrainerHooks/Mhook/`、`DisasmLib/` 保留原许可声明。模块许可说明见[许可证](../../README.md#许可证)。

## Docstring

采用 Google 风格：段标题用英文（`Args`、`Returns`、`Yields`、`Raises`、`Attributes`），说明文字用中文，首行是一句以句号结尾的摘要。已有类型注解的模块沿用其风格，不强制回填注解；`Args` 写“参数名: 说明”，不重复类型。

只为模块、公共类、公共函数和逻辑复杂的函数写 Docstring；私有小函数可由名称说明。接口的参数、返回值或异常变化时同步更新 Docstring，不保留与实现不符的描述。

```python
def split_message(content):
    """按报文容量把长文本拆成多条消息。

    逐个字符累计 UTF-16 编码后的字节数，超出 MESSAGE_MAX_BYTES 时先交付
    已累积内容，保证拆出的每条消息都能被学生端完整接收。

    Args:
        content: 待拆分文本，不能包含 NUL 字符。

    Yields:
        每轮产出的消息片段，拼接后与 content 完全一致。

    Raises:
        ValueError: 文本包含 NUL 字符时抛出。
    """
```

只有一行摘要的模块直接写一句，例如 `"""报文构造、消息分片与目标地址解析。"""`。

## 注释

注释解释“为什么”，不复述代码“做了什么”；用整行中文注释写在被解释代码上一行，与代码同缩进，不写行尾短注释。

```python
# 表头复选框只同步筛选结果，避免把隐藏行也带上导出范围。
self.header_checkbox.setChecked(checked)

# 屏蔽信号后再填充，否则每插一行都会触发一次选中状态重算。
self.table.blockSignals(True)
```

- 注释与代码一起维护：改逻辑时同步更新注释，过时注释直接删除，不提交被注释掉的旧代码。
- 待办写成 `# TODO(负责人): 具体动作`，负责人可省略。
- 术语首次出现写中文并附英文原词，例如“报文（DMOC）”。

## C/C++ 原生代码

排版由容器内的 `clang-format` 完成，配置在根目录 [.clang-format](../../.clang-format)；工具与构建见[原生构建](Native.md#原生构建容器)。

- 4 空格缩进、行宽 88、不用 Tab；大括号按 Allman 风格另起一行；指针与引用符号靠类型（`const char* data`）。
- 不手工竖排对齐赋值、声明或宏；不自动排序 `#include`（`winsock2.h` 必须先于 `windows.h`）。
- 仓库内全部 C/C++ 源码（含第三方 `NeoJiYuTrainerHooks/Mhook/`、`DisasmLib/`）统一按此配置格式化，不保留 `DisableFormat` 例外；`NeoJiYuTrainerHost/` 与 `NeoJiYuTrainerNet/` 已迁为 Rust。
- 第三方裸源码升级时用同一配置重新格式化，或用忽略空白的 diff 与上游对照；格式化改动按 `style` 单独提交，只格式化改动的文件。

### C/C++ 文档注释

对外导出或跨进程协议的 C 接口、公共结构体使用 Doxygen Javadoc 风格：标签用英文、正文用中文；内部实现沿用整行中文 `//` 注释。

- `/** ... */` 写在声明上方，首行 `@brief` 为一句中文摘要。
- 参数用 `@param`，返回值用 `@return`，失败条件用 `@throws` 或 `@note`；成员说明写在成员上方，不用行尾 `///<`。
- 只写调用方需要知道的契约：单位、所有权、线程约束、失败返回值。

```c
/**
 * @brief 按报文容量把长文本拆成多条消息。
 *
 * @param content 待拆分文本，不能包含 NUL 字符。
 * @return 每轮产出的消息片段，拼接后与原文本一致。
 * @throws std::invalid_argument 文本包含 NUL 字符时抛出。
 */
std::vector<std::string> SplitMessage(const std::string& content);
```

## Rust 原生代码

`NeoJiYuTrainerHost/` 与 `NeoJiYuTrainerNet/` 使用容器内的 `rustfmt`（`cargo fmt`）与 `clippy`；依赖、文件清单和当前模块划分见[项目结构](Structure.md)与[原生构建](Native.md)，不在此重复维护文件列表。

- 排版固定 4 空格、88 列、UTF-8 无 BOM、LF，使用块缩进与尾随逗号；`rustfmt.toml` 只写稳定选项（`edition`、`style_edition`、`max_width`、`tab_spaces`、`hard_tabs`、`newline_style`），不写 nightly 专用项；不手工竖排对齐。
- 源文件与目录用大驼峰，并用 `#[path = "..."]` 映射到 Rust 小写模块标识符；函数、变量、字段用 `snake_case`，类型用 `UpperCamelCase`，常量用 `SCREAMING_SNAKE_CASE`。
- 对外导出的 `JiyuNet*`、`JiyuScriptServer*`、`JiyuTrainer*`、`JiyuClassroom*`、`JiyuHotkey*` 等保留旧 C ABI 符号名（x86 用 `export_name` 保留 `_Name@N`）；`#[repr(C)]` 字段顺序即 ABI，不得重排。
- 导入分两组：`std::...` 在前、`crate::...` 在后，组间空一行，不用通配符导入；`Cargo.toml` 的 `wildcard_imports = "deny"` 负责拦截。
- 注释用整行中文 `//` 写在被解释代码上方，不复述代码；不写行尾注释，不保留注释掉的旧代码。`// TODO(负责人): 具体动作`；术语首次出现写中文并附英文原词；魔法数字说明来源或风险。
- 模块顶部用 `//!` 写一句中文摘要。公开 FFI 函数、公共结构体与复杂内部函数用 `///` 文档注释：首行中文摘要，之后按需用 `# Safety`、`# Arguments`、`# Returns`、`# Errors`，正文中文。所有公开 `unsafe fn` 必须有 `# Safety` 小节，写明指针有效性、缓冲区容量、生命周期与线程安全契约。
- 每个 `unsafe` 块紧邻上一行必须有 `// SAFETY:`（英文标签、中文正文），说明依赖的不变量；`unsafe fn` 内的不安全操作同样单独包进 `unsafe` 块。Cargo lints 的 `unsafe_op_in_unsafe_fn`、`missing_safety_doc`、`undocumented_unsafe_blocks` 均为拒绝级别；局部例外用 `#[expect(clippy::..., reason = "...")]` 并写明原因。

```rust
//! 反弹终端 TCP 会话：监听目标回连、收发字节并缓冲输出。

/// 查询反弹终端当前是否有客户端连接，返回 0 或 1。
///
/// # Safety
/// `handle` 必须为空，或为 ShellServerStart 返回且尚未 Stop 的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerConnected(handle: *mut c_void) -> c_int {
    // SAFETY: handle 符合上述契约，内部先判空再借用。
    ...
}
```

规则依据：Rust Style Guide、Rust API Guidelines、Rust 标准库 Safety comments 政策与 Microsoft Pragmatic Rust Guidelines。

## 格式化命令

```powershell
# Python：每次改完立即执行；提交前改为 --check
.\.venv\Scripts\python.exe -m ruff format .
.\.venv\Scripts\python.exe -m ruff check --fix .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .

# C/C++（容器内格式化单个文件；提交前用 --dry-run --Werror 全量校验）
docker exec jiyu-native clang-format -i C:\src\NeoJiYuTrainerHooks\Src\Hooks.cpp
docker exec jiyu-native cmd /c "clang-format --dry-run --Werror C:\src\NeoJiYuTrainerHooks\Src\*.cpp C:\src\NeoJiYuTrainerHooks\Src\*.h C:\src\NeoJiYuTrainerDriver\Src\*.c C:\src\NeoJiYuTrainerDriver\Src\*.h"

# Rust（Host 示例；Net 同样执行 fmt/clippy，clippy 不用 --bin）
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerHost; & 'C:\Rust\cargo\bin\cargo.exe' fmt --all"
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerHost; & 'C:\Rust\cargo\bin\cargo.exe' fmt --all -- --check"
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerHost; & 'C:\Rust\cargo\bin\cargo.exe' clippy --locked --release --target x86_64-pc-windows-msvc --lib --bin neojy_inject32 -- -D warnings"
```

`--check` 只报告不修改；有输出时先本地执行格式化再复查。只改 Markdown 时不执行本段步骤。
