<div align="center">
<h1>代码风格规范</h1>
<p>
   <img alt="Python 3.14" src="https://img.shields.io/badge/Python-3.14-3776AB?style=for-the-badge&logo=python&logoColor=white&labelColor=212121">
   <img alt="Ruff" src="https://img.shields.io/badge/格式化与检查-Ruff-261230?style=for-the-badge&logo=ruff&logoColor=white&labelColor=212121">
</p>
<p><a href="../../README.md">← 返回项目首页</a> 丨 <a href="Contributing.md">开发与提交规范</a> 丨 <a href="Structure.md">项目结构</a></p>
</div>

---

Python 用 Ruff 排版和检查，[C/C++](#cc-原生代码) 用 clang-format 排版，[Rust](#rust-原生代码) 用 rustfmt 排版、Clippy 检查。三种语言都用 4 个空格缩进，目标行宽为 88 列。注释和接口文档用中文手写。**每写完一处代码就格式化一次**，不要攒到提交前统一处理。

## 工具与配置

配置在根目录 [pyproject.toml](../../pyproject.toml)：ruff 格式化与 lint、行宽 88、目标版本 `py314`。开发工具单独放在 [requirements-dev.txt](../../requirements-dev.txt)，不进打包产物。

```powershell
python -m pip install -r requirements-dev.txt
```

`NeoJiYuTrainer/Packets/Constants.py` 保存逐字节对齐的十六进制报文数组（`store`），整体被 ruff 排除。该文件只手工维护：新增报文时沿用现有每行字节数与缩进，不要为对齐重排已有行，否则会产生上千行的无意义改动。

## 文件与目录命名

仓库里的目录名与文件名一律用大驼峰(PascalCase),每个词首字母大写、不用下划线与连字符:`NeoJiYuTrainer/Features/Student/Service.py`、`NeoJiYuTrainerUI/Gui/Window/Main.py`、`Docs/Usage/Gui.md`。Python 模块名随文件名走,导入语句写完整路径,`from NeoJiYuTrainer.Features.Student import Service`。

缩写按一个单词处理,只大写首字母:`Cli.py`、`Gui/`、`Tree.py`、`Dll`、`Sys`、`Ip`、`Udp`、`X64`、`X86`、`Api`、`Svg`、`Ico`。

以下位置按各自的约定固定,不参与大驼峰:

| 位置 | 命名 | 原因 |
| --- | --- | --- |
| `.github/workflows/` 目录 | 全小写 | GitHub Actions 只认这个目录名;目录里的工作流文件名仍用大驼峰 |
| `__init__.py`、`__main__.py` | 固定 | Python 包与入口的固定名字 |
| Cargo 与 rustfmt 配置 | `Cargo.toml`、`Cargo.lock`、`.cargo/config.toml`、`rustfmt.toml` | Cargo 与 rustfmt 按固定文件名与目录名识别 |
| `pyproject.toml`、`requirements.txt`、`requirements-dev.txt`、`.gitignore`、`.gitattributes`、`.gitmessage`、`AGENTS.md`、`README.md`、`LICENSE` | 固定 | 工具与平台按名字识别 |
| `NeoJiYuTrainerHooks/Mhook/`、`NeoJiYuTrainerHooks/DisasmLib/` 内部文件 | 原样 | 第三方裸源码,保持与本家一致,便于比对升级 |
| 构建产物 | 由打包脚本决定 | `NeoJiYuTrainer-<显示版本>.exe`、`NeoJiYuTrainer_Debug-<显示版本>.exe` |
| 运行数据文件名 | 大驼峰 | `Log/Runtime.log`、`Log/Cli.log`、`Log/Fatal.log`、`Log/Pending.txt`、`CrashInfo-<时间>.txt`；配置文件是 `NeoJiYuTrainer.ini` |
| `NeoJiYuTrainer.ini` 的键名 | `[JTSettings]` 用上游 PascalCase，扩展段同样 PascalCase | `DisableDriver`、`AutoIncludeFullWindow`、`[Gui] ThemeAccent`；代码里仍用 `core/student/exe_path`、`gui/window/material` 路径键，映射在 `Shared/Settings.py` 的 `KEY_SPECS` |

新增目录或文件时直接按此命名。改名属于跨模块改动,必须同时更新导入、文档里的路径与测试断言,跑完 `ruff check` 与全量 `unittest` 再提交。

## 排版规则

- 行宽 88 个字符，超长由 `ruff format` 自行换行；无法拆分的超长字符串要提成模块级常量后再引用。
- 4 空格缩进，双引号优先，两个顶层定义之间空两行，方法之间空一行。
- 导入顺序为“标准库 / 第三方 / 本项目”，每组之间空一行；不使用通配符导入（如 `from .common import *`）。
- 不在同一行塞多条语句，不用行尾分号，不留行尾空白。
- 不手工对齐 `=`、`:` 或续行括号；续行样式以 `ruff format` 的输出为准，不要为了竖排再改回去。

## Docstring

采用 Google 风格：段落关键字用英文（`Args`、`Returns`、`Yields`、`Raises`、`Attributes`），说明文字用中文，首行是一句以句号结尾的摘要。

代码已在部分模块使用类型注解与 `from __future__ import annotations`，新增代码沿用所在模块的风格，不要求统一回填注解。`Args` 段落仍按“参数名: 说明”书写，不在 Docstring 里重复类型。

只为模块、公共类、公共函数和逻辑复杂的函数写 Docstring；私有小函数不强制，名字能说清楚就不写。接口的参数、返回值与异常发生变化时必须同步更新 Docstring，不写与实现不符的历史描述。

```python
def split_message(content):
    """按报文容量把长文本拆成多条消息。

    逐个字符累计 UTF-16 编码后的字节数，超出 MESSAGE_MAX_BYTES 时先交付
    已累积的内容，保证拆出的每条消息都能被学生端完整接收。

    Args:
        content: 待拆分文本，不能包含 NUL 字符。

    Yields:
        每轮产出的消息片段，拼接后与 content 完全一致。

    Raises:
        ValueError: 文本包含 NUL 字符时抛出。
    """
```

```python
@dataclass
class SendOptions:
    """一次发送任务的参数。

    Attributes:
        target: 目标地址，支持单个 IPv4、末段范围与 /24 网段。
        port: 学生端 UDP 端口，默认 4705。
        loops: 发送轮数，必须大于 0。
        cancel_event: 用于中途取消发送的事件对象，未传入时不支持取消。
    """
```

只有一行摘要就够的模块，直接写一句，不凑段落：

```python
"""报文构造、消息分片与目标地址解析。"""
```

## 注释

注释解释“为什么”，不复述代码“做了什么”。一律使用整行中文注释，写在被解释代码的上一行、与代码同缩进；不使用行尾短注释。

```python
# 表头复选框只同步筛选结果，避免把隐藏行也带上导出范围。
self.header_checkbox.setChecked(checked)
```

```python
# 屏蔽信号后再填充，否则每插一行都会触发一次选中状态重算。
self.table.blockSignals(True)
```

- 注释与代码一起维护：改动逻辑时同步改动注释，过时注释直接删掉而不是留着。
- 不提交被注释掉的旧代码，历史留在 Git 里。
- 待办写成 `# TODO(负责人): 具体动作`，负责人缺省时可省略括号。
- 术语首次出现时写中文并附英文原词，例如“报文（DMOC）”。

## C/C++ 原生代码

原生代码的排版由容器内的 `clang-format` 完成，配置在根目录 [.clang-format](../../.clang-format)；工具装在 `jiyu-native` 镜像里，宿主机不需要额外安装。具体构建与容器用法见[原生构建容器](Build.md#原生构建容器)。

规则与 Python 侧保持一致：

- 4 空格缩进、行宽 88、不使用 Tab。
- 大括号按 Allman 风格另起一行；指针与引用符号靠类型，例如 `const char* data`。
- 不手工竖排对齐赋值、声明与宏。
- 不自动排序 `#include`：`winsock2.h` 必须先于 `windows.h`，顺序本身有语义。
- 仓库内全部 C/C++ 源码（`NeoJiYuTrainerHooks/` 含 `Mhook/` 与 `DisasmLib/`、`NeoJiYuTrainerDriver/`）统一按本配置格式化，不再保留 `DisableFormat` 例外；`NeoJiYuTrainerHost/` 与 `NeoJiYuTrainerNet/` 已迁移为 Rust，不适用 clang-format。
- `Mhook/`、`DisasmLib/` 是第三方裸源码，格式化只改排版；升级第三方版本时用同一份配置重新格式化，或者用忽略空白的 diff 和上游对照。
- 格式化属于 `style` 改动，与功能改动分开提交；改动单个文件时只格式化该文件，避免把无关文件一起带进提交。

在容器内格式化单个文件或一组文件：

```powershell
docker exec jiyu-native clang-format -i C:\src\NeoJiYuTrainerHooks\Menu.cpp
docker exec jiyu-native cmd /c "clang-format -i C:\src\NeoJiYuTrainerHooks\*.cpp C:\src\NeoJiYuTrainerHooks\*.h"
```

提交前检查是否还有未格式化的自有代码：

```powershell
docker exec jiyu-native cmd /c "clang-format --dry-run --Werror C:\src\NeoJiYuTrainerHooks\*.cpp C:\src\NeoJiYuTrainerHooks\*.h"
```

### C/C++ 文档注释

导出给 Python 或其它模块使用的 C 接口、公共结构体与跨进程协议使用 Doxygen 的 Javadoc 风格，正文用中文、标签用英文；内部实现继续使用现有的整行中文 `//` 注释，不强制加标签。

- 写在声明上方，使用 `/** ... */`，首行 `@brief` 是一句以句号结尾的摘要。
- 参数用 `@param`，返回值用 `@return`，异常或失败条件用 `@throws` 或 `@note`。
- 成员说明写在成员上方；不使用行尾 `///<`，与 Python“注释写在上一行”的规则一致。
- 只给调用方需要知道的契约写：单位、所有权、线程约束、失败返回值，不复述函数名。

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

`NeoJiYuTrainerHost/` 与 `NeoJiYuTrainerNet/` 的排版交给容器内的 `rustfmt`（通过 `cargo fmt`），静态检查交给 `clippy`，两个工程各有一份 `rustfmt.toml` 与 `Cargo.toml` 的 `[lints]`；依赖统一用 `windows-sys` 与 `parking_lot` 等外部 crate，由各自的 `Cargo.lock` 锁定。工具装在 `jiyu-native` 镜像里，宿主机不需要 Rust。

- 排版固定 4 空格缩进、行宽 88、UTF-8 无 BOM、LF，使用块缩进与折行尾随逗号；`rustfmt.toml` 只写稳定选项（`edition`、`style_edition`、`max_width`、`tab_spaces`、`hard_tabs`、`newline_style`）。`brace_style`、`control_brace_style`、`imports_granularity`、`group_imports`、`wrap_comments` 只支持 nightly，不写进配置；大括号沿用 Rust 官方默认同行风格，不照搬 C/C++ 的 Allman。默认 `use_small_heuristics = "Default"` 会随 88 自动收缩；不手工竖排对齐赋值、声明与属性。
- 源文件与源码目录按仓库规则使用大驼峰，并沿用迁移前 C/C++ 与上游命名：`NeoJiYuTrainerNet/Src/` 保留 `JiYuNetApi.rs`（C ABI 导出）、`JyUdpAttack.rs`（UDP 发送与扫描）、`NetUtils.rs`（windows-sys 封装）、`HttpServer.rs`、`ShellServer.rs`；`NeoJiYuTrainerHost/Src/` 保留 `App.rs`、`AppPublic.rs`、`Inject32.rs`、`JiYuApi.rs`、`TrainerWorker.rs`、`Logger.rs`、`MsgCenter.rs`、`NtHlp.rs`、`PathHelper.rs`、`RegHlp.rs`、`SettingHlp.rs`、`StringHlp.rs`、`StringSplit.rs`、`SysHlp.rs`。在 `JiYuNetApi.rs` / `JiYuApi.rs` 用 `#[path = "HttpServer.rs"] mod http_server;` 一类写法映射为 Rust 的小写模块标识符；函数、变量、字段用 `snake_case`，类型用 `UpperCamelCase`，常量用 `SCREAMING_SNAKE_CASE`。对外导出的 `JiyuNet*`、`JiyuScriptServer*`、`JiyuTrainer*`、`JiyuClassroom*`、`JiyuHotkey*` 等保持旧 C ABI 符号名（x86 的 Host 用 `export_name` 保留旧 `__stdcall` 修饰名），`#[repr(C)]` 结构体的字段顺序就是 ABI，不得重排。
- 导入分两组：`std::...` 在前，`crate::...` 在后，组间空一行；不用通配符导入。`rustfmt` 只负责组内排序，不自动合并或移动分组，分组由手写保证；`Cargo.toml` 的 `wildcard_imports = "deny"` 负责拦截通配符。
- 注释一律使用整行中文 `//` 写在被解释代码上方，与代码同缩进，解释“为什么”或契约，不复述代码；不写行尾注释，不保留注释掉的旧代码。待办写成 `// TODO(负责人): 具体动作`；术语首次出现写中文并附英文原词；魔法数字要说明来源或改动风险。
- 模块顶部使用 `//!` 写一句以句号结尾的中文摘要，对应 Python 模块 Docstring。公开 FFI 函数、公共结构体与复杂内部函数用 `///` 文档注释：首行一句中文摘要，之后按需用英文小节标题 `# Safety`、`# Arguments`、`# Returns`、`# Errors`，正文用中文。所有公开 `unsafe fn` 必须有 `# Safety` 小节，写清调用方必须保证的指针有效性、缓冲区容量、生命周期与线程安全契约；普通私有小函数不强制，名字能说清就不写。
- 每个 `unsafe` 块紧邻上一行必须有 `// SAFETY:`（英文标签固定，正文中文），说明该块依赖的不变量和为何安全，不能只写“已检查非空”。`unsafe fn` 内部每个不安全操作同样单独包进 `unsafe` 块；不得把不会导致未定义行为的操作标成 `unsafe`，也不得让安全接口产生未定义行为。Cargo 的 `unsafe_op_in_unsafe_fn = "deny"`、`missing_safety_doc = "deny"`、`undocumented_unsafe_blocks = "deny"` 负责机械检查；确需局部豁免时用 `#[expect(clippy::..., reason = "...")]` 并写明原因，不用无限期的 `#[allow]`。
- 格式化与静态检查命令（x86 目标同源，检查一次 x64 即可）：

```powershell
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerNet; & 'C:\Rust\cargo\bin\cargo.exe' fmt --all"
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerNet; & 'C:\Rust\cargo\bin\cargo.exe' fmt --all -- --check"
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerNet; & 'C:\Rust\cargo\bin\cargo.exe' clippy --locked --release --target x86_64-pc-windows-msvc -- -D warnings"
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerHost; & 'C:\Rust\cargo\bin\cargo.exe' fmt --all -- --check"
docker exec jiyu-native powershell -NoProfile -Command "Set-Location C:\src\NeoJiYuTrainerHost; & 'C:\Rust\cargo\bin\cargo.exe' clippy --locked --release --target x86_64-pc-windows-msvc --lib --bin neojy_inject32 -- -D warnings"
```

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

规则依据：Rust Style Guide、Rust API Guidelines 的文档约定、Rust 标准库的 Safety comments 政策与 Microsoft Pragmatic Rust Guidelines（unsafe 与 FFI）。

## 组件库资料

界面组件来自 `qfluentwidgets`，只在新增或改动组件用法时查证，调整布局参数、文案或已有控件不必重新翻文档：

- [QFluidWidgets 文档](https://qfluentwidgets.com/)
- [PySide6 分支源码](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6)
- [PySide6 示例](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6/examples)

以 PySide6 分支与本项目安装的 `PySide6-Fluent-Widgets` 版本为准，不套用 PyQt5/PyQt6 示例。文档、示例与本地版本冲突时，先导入、读源码或写最小测试验证，再改代码。亚克力与云母统一调用组件自带的 `windowEffect`，不自行用 ctypes 操作窗口材质。

## 界面视觉规范

界面数值以 Windows 11 的 WinUI 3 主题资源为准：颜色、圆角与语义色写在 `NeoJiYuTrainerUI/Gui/Theme.py`，侧边栏/标题栏布局常量在 `NeoJiYuTrainerUI/Gui/Window/Data.py`，导航字号等控件常量在 `NeoJiYuTrainerUI/Gui/Widgets/Page.py`；改界面时先取对应位置的常量，不要就地写字面量。`qfluentwidgets` 的默认值只作参考：浅色下它的卡片描边比 WinUI 淡，窗口底色也偏蓝。

### 三档圆角

| 令牌 | 值 | 用在哪 |
| --- | --- | --- |
| `ControlCornerRadius` | 4 | 控件与列表底衬：按钮、输入框、下拉框、表格、树 |
| `SurfaceCornerRadius` | 8 | 大容器：页面卡片、快捷入口与功能入口卡片 |
| `OverlayCornerRadius` | 8 | 浮出层：对话框、弹出菜单（含下拉框展开的菜单、托盘菜单） |

WinUI 3 的全局资源只有两个：`ControlCornerRadius`（4）与 `OverlayCornerRadius`（8）。官方[几何文档](https://learn.microsoft.com/Windows/apps/design/signature-experiences/geometry)把 4 像素分给“页内元素，如按钮与列表底衬”，把 8 像素分给“窗口、浮出层、对话框这类顶层容器”，并明确 `ToolTip` 因尺寸小而例外保留 4 像素；[Fluent 2 形状](https://fluent2.microsoft.design/shapes)补充说明大尺寸组件的圆角放大到 8 像素。卡片比控件大得多，Windows 11 设置里的设置卡片实测圆角 8 像素、同页按钮 4 像素，所以项目单独加一档 `SURFACE_CORNER_RADIUS` 给卡片；卡片里的表格与树仍用控件圆角 4 像素，嵌套时才不会互相打架；表格铺满卡片时（`SectionCard` 边距为 0）要把表格圆角传成卡片的值（`table_widget(..., radius=SURFACE_CORNER_RADIUS)`），否则卡片与表格各画一条弧线，看起来是两层圆角。项目里对应 `Theme.py` 的 `CONTROL_CORNER_RADIUS`、`SURFACE_CORNER_RADIUS` 与 `OVERLAY_CORNER_RADIUS`。

### 页面骨架

带顶部导航的容器页（重放攻击、课堂助手）自上而下是“组标题 → 导航栏 → 子页面卡片”，三段留白按 WinUI 的间距阶梯固定：

| 位置 | 值 | 依据 |
| --- | --- | --- |
| 组标题顶部留白 | 24 | 与普通页 `Page` 的 24 像素上边距一致，换页时标题不上下跳 |
| 组标题到导航项文字 | 16 | 对应 WinUI“控件与标头 8 epx” |
| 选中指示条到卡片 | 24 | 对应 WinUI“内容区域之间 12 epx” |

两者按 8:12 排成 2:3：标题与导航同属页头，贴得近；导航与内容换了一组，拉开一档。导航项自带上下各 10 像素内边距，所以布局里只补 6 像素。参见[内容布局和间距](https://learn.microsoft.com/Windows/apps/design/style/spacing)。

导航栏用 `Pivot`，规格如表：

| 项 | 值 | 说明 |
| --- | --- | --- |
| 导航项字号 | 14（`NAV_ITEM_PIXELS`） | 与卡片正文 `BodyLabel` 同号，比组标题 `SubtitleLabel` 的 20 小一档 |
| 选中指示条 | 16×3，下缘留 4 | `PivotHeaderItem` 模板的 `SelectedPipe`，即 `setIndicatorLength(16)` |
| 导航栏宽度 | 自身 `sizeHint` | 用 `addWidget(pivot, 0, Qt.AlignLeft)`；组件库 `sizePolicy` 是 `Minimum`，行内加 `addStretch()` 会把多余宽度平分给它 |

### 侧边导航

左侧导航栏（`SidebarPanel`）与右侧内容区共用一条顶部基线，但比内容区略低；返回与菜单按钮叠在面板左上角，图标与标题排在按钮右侧；侧边栏收展不改变按钮与标题栏的位置，页面路由变化时则按返回按钮显隐同步切换菜单与标题栏的横向位置：

| 项 | 值 | 依据 |
| --- | --- | --- |
| 导航首项顶边 | 内容区顶边 + 5 | 对应 WinUI 的 `NavigationViewPaneContentGridMargin` 上 3 像素与 `NavigationViewItemButtonMargin` 上 2 像素 |
| 侧边栏顶部留白 | 47（`SIDEBAR_HEADER_INSET`） | 面板内容从第 6 像素开始，加 47 后首项正好落在内容区顶边之下 5 像素 |
| 收起宽度 | 48（`SIDEBAR_COLLAPSED_WIDTH`） | 与图标栏同宽，收展动画与窗口过窄时的自动收起都收敛到这个值 |
| 顶部按钮位置 | 面板左上角 (5, 6)（`SIDEBAR_BUTTON_INSET`、`SIDEBAR_BUTTON_TOP`） | 与 WinUI 面板头部里工具按钮的内缩一致，紧贴面板左缘，不再跟着标题栏起点后移 |
| 顶部按钮 | 40×36（`SIDEBAR_BUTTON_WIDTH`、`SIDEBAR_BUTTON_HEIGHT`） | 返回与菜单各占一格：首页只显示菜单并占左槽；子页面显示返回并把菜单移到右槽 |
| 标题栏左缘 | 46（`TITLE_BAR_OFFSET`） | 组件库固定值，项目不改 |
| 图标与标题左缘 | 首页 52、子页面 92 | 标题栏留出按钮右侧 6 像素；子页面显示返回后，菜单与标题栏内容一起右移一个按钮宽 |

首页菜单位于返回按钮的槽位，图标与标题紧接菜单右侧，留出 7 像素间距；进入子页面后，返回按钮出现，菜单移到右槽，图标与标题同步右移 40 像素，保持间距不变。两个按钮由 `SidebarPanel._install_tools` 建成窗口顶层的浮层，不参与面板与标题栏的布局，因此既不会被面板宽度排队，也不会被标题栏的几何覆盖；工具层抬到最上方后仍覆盖在展开面板与标题栏之上，保证按钮可点。`SidebarPanel.showEvent`/`hideEvent` 需同步工具层显隐，因为工具层的父控件是窗口而非面板。侧边栏收展不改变工具按钮与标题栏内容的位置。

窗口宽度低于 `minimumExpandWidth` 时展开的侧边栏浮在窗口上（`MENU` 模式，面板的父控件是窗口、接口宽度收到 48），宽度够时贴边展开（`EXPAND`，面板回到 `NavigationInterface` 里参与布局）。组件库只在 `EXPAND` 与 `COMPACT` 之间自动往返，浮出状态没有对应分支，`SidebarPanel.eventFilter` 因此在窗口变宽到阈值以上时调用 `expand(useAni=False)` 把浮出换成贴边展开：面板宽度不变，只是重新参与布局，内容区随之被推到它右侧。换布局排在本轮尺寸事件之后执行，避免在窗口缩放中重排面板。

导航项本身不自带间距，首项的下沉量加在侧边栏顶部，所以 `SidebarPanel` 用 `topLayout` 的上边距——组件库会把“顶部”位置的导航项插进同一个布局，用间距只会把它们排在按钮之后。改动这些数值时同步改 `NeoJiYuTrainerUI/Gui/Window/Data.py` 的常量，不要在 `Sidebar.py` 里另写一份。

### 颜色

| 令牌 | 浅色 | 深色 | 用在哪 |
| --- | --- | --- | --- |
| `CardBackgroundFillColorDefault` | `#B3FFFFFF` | `#0DFFFFFF` | 卡片填充 |
| `CardStrokeColorDefault` | `#0F000000` | `#19000000` | 卡片描边 |
| `SolidBackgroundFillColorBase` | `#F3F3F3` | `#202020` | 窗口底色（实色材质） |
| 语义色 ok | `#107C10` | `#6CCB5F` | 状态行、成功提示 |
| 语义色 warning | `#9D5D00` | `#FCE100` | 需要留意但可恢复的状态 |
| 语义色 error | `#C42B1C` | `#FF99A4` | 失败、越界、被占用等错误 |
| 语义色 neutral | `#605E5C` | `#A0A0A0` | 中性说明文字 |
| 滚动条滑块 | 黑色 27% | 白色 24% | 滚动时短暂出现的细滑块 |
| 强调色 blue | `#0067c0` | 同左 | 默认主题色：选中条、主按钮、开关 |
| 强调色 orange | `#f98524` | 同左 | 可选主题色，色相取自 WinUI 的橙 |
| 强调色 system | 读系统强调色 | 同左 | “跟随系统”时使用，取不到回落 `#0078d4` |

浅色下卡片是 70% 的白，压在灰底上刚好浮起一层；描边只有 6% 的黑，负责收边而不是勾轮廓。深色下填充几乎透明，靠 10% 的黑色描边把卡片压在深色背景上。语义色只用于文字与图标，不给背景上色。

### 落点

- `NeoJiYuTrainerUI/Gui/Theme.py` 存常量与取值函数：`card_fill()`、`card_stroke()`、`window_background(dark=None)`、`tone_color(tone)`（`ok`/`warning`/`error`/`neutral`）、`scroll_colors()`。
- `NeoJiYuTrainerUI/Gui/Widgets/Common.py` 的 `FluentCard` 用 `paintEvent` 画填充与描边，`FluentDialog` 追加一条 QSS 覆盖组件库写死的 10 像素对话框圆角。
- 新增卡片一律继承 `FluentCard`，不要直接用 `SimpleCardWidget`；新增对话框用 `FluentDialog`，不要直接用 `Dialog`。
- 卡片圆角由 `FluentCard.__init__` 统一设成 `SURFACE_CORNER_RADIUS`，`SectionCard`、`ShortcutCard`、`ActionCard` 都继承它，不再各自写字面量。
- 浮出层圆角覆盖到 `OVERLAY_CORNER_RADIUS`：`FluentDialog` 追加 `#centerWidget` 的圆角；菜单用 `round_menu()` 把组件库写死的 9 像素改成 8（下拉框走 `FluentComboBox`、托盘菜单在创建后调用）。`ToolTip` 不去覆盖，组件库给的 4 像素正是规范里的例外值。描边与阴影仍由组件库绘制，只是不再保留它自己的菜单圆角数值。
- 表格表头统一用 `table_widget()` 装好的 `ResizableHeader`：它把列边界两侧各 6 像素都算作拖动区（Qt 自带只有 2 像素，缩放比例高的屏幕上抓不准），悬停时给出左右拖动光标；自定义表格不要再直接 `QHeaderView`，也不要给列设 `Stretch`，末列保持 `stretchLastSection` 跟随剩余宽度即可。
- 状态文字的颜色一律走 `tone_color()`，不在页面里写 `#c42b1c` 这类字面量；滚动条滑块同理，用 `scroll_colors()` 取色。状态圆点与文字用同一个 `tone` 上色，不能只给文字上色。
- 页面标题用 `page_heading()`，卡片标题用 `card_heading()`（标题加右侧 ⓘ 与伸缩位，整体作为一个 widget 加进卡片，不要用 `addLayout`）。需要解释的规则收进 `info_button()` 的悬停提示，不写成常驻的 `CaptionLabel` 段落。同一处只留一句必须常读的提示，其余交给 ⓘ 与运行日志。
- 强调色走 `accent_color(accent)`，由 `WindowService.apply_theme_accent` 调组件库的 `setThemeColor` 下发；组件库 1.11 没有读取系统强调色的接口，`system_accent_color()` 自己读 `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Accent` 的 `AccentColorMenu`（ABGR 排列），读不到再退 `DWM\AccentColor`，最后回落 `#0078d4`。选择存在 `NeoJiYuTrainer.ini` 的 `[Gui] ThemeAccent`，默认蓝色。
- 云母与亚克力材质开启时窗口必须是全透明，只有实色材质才用窗口底色；主窗口 `MainWindow._normalBackgroundColor` 按材质返回底色，`MainWindow.apply_window_material` 委托给 `NeoJiYuTrainerUI/Gui/Window/Service.py` 的 `WindowService` 统一应用窗口材质。

## 每次写完代码跑格式化

改完任意 `.py` 文件后立刻执行，让格式化成为一次独立动作，不要留到最后：

```powershell
.\.venv\Scripts\python.exe -m ruff format .
.\.venv\Scripts\python.exe -m ruff check --fix .
```

提交前确认没有待格式化内容：

```powershell
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
```

- `--check` 只报告不修改，用于确认工作区已格式化；有输出时本地先跑一次不带 `--check` 的命令。
- 只改 Markdown 时不涉及此步骤。
- 格式化属于 [`style`](Contributing.md#提交信息) 改动，与功能改动分开提交，便于审阅时跳过纯排版差异。
