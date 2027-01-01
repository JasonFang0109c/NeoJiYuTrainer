# 界面规范

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [项目结构](Structure.md) 丨 [GUI 使用说明](../Usage/Gui.md)

界面样式沿用 WinUI 3。颜色、圆角与字号常量在 `NeoJiYuTrainerUI/Gui/Theme.py`，字体栈在 `Gui/Application.py` 的 `font_families()`，窗口布局与尺寸在 `Gui/Window/Data.py`，页面间距在 `Gui/Widgets/Page.py`；新增控件复用这些常量。

## 组件库资料

界面组件来自 `qfluentwidgets`（PySide6 分支），用法以该分支及项目锁定版本为准：[文档](https://qfluentwidgets.com/) 丨 [PySide6 源码](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6) 丨 [PySide6 示例](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6/examples)。窗口材质由 `Gui/WindowEffect.py` 统一处理，页面不直接调用 Win32 材质 API。

## 界面视觉规范

### 字体与排版

#### 字体栈与字重

- Windows 11 界面字体 **Segoe UI Variable**（字重 100–700、光学尺寸 8–36pt 自适应），中文由 **Microsoft YaHei UI** 补足；Windows 10 回退 **Segoe UI**。全界面只用一种 UI 字体，命令、终端与调试输出等宽文本除外。
- 正文 Regular，强调短标题 Semibold；拉丁字符不用 Bold（700）或 Italic 代替 Semibold。Windows 11 建议最小字号：14px Semibold、12px Regular。
- **Microsoft YaHei UI**/**Microsoft YaHei** 只有 Regular（400）、Light、Bold（700），无 Semibold（600）：请求 600 时中文按 Bold 渲染（与 700 逐像素一致），仅拉丁字符得到真正 Semibold。项目不引入中文字体：中文标题照常请求 Semibold（实为 Bold），正文与卡片标题用 Regular，以字号与颜色分层。
- 默认左对齐；居中仅用于图标下方文字、IPv4 短数字段与启动遮罩文字，右对齐用于关于页右列值、日志条数与消息文件名。单行建议 50–60 字符；字号以有效像素计，不随窗口改写。

#### 字号阶梯

| WinUI 样式 | 字重 | 字号 / 行高 | `qfluentwidgets` 类 | 本项目用途 |
| --- | --- | --- | --- | --- |
| Caption | Regular | 12 / 16 | `CaptionLabel` | 说明、辅助信息、设置项说明 |
| Body | Regular | 14 / 20 | `BodyLabel` | 正文、卡片标题、设置项名称、关于页卡片分组标题 |
| Body Strong | Semibold | 14 / 20 | `StrongBodyLabel` | 强调短标题、首页功能卡标题 |
| Body Large | Regular | 18 / 24 | 无对应标签 | 必要时 `getFont(18)` 或改用二级标题 |
| Body Large Strong | Semibold | 18 / 24 | `BodyLabel` + `getFont(18, QFont.Weight.DemiBold)` | 首页横幅链接卡标题 |
| Subtitle（二级标题） | Semibold | 17 / 24（由 20 / 28 折算） | `SubtitleLabel` 覆盖 | 首页功能分组、设置页分区标题 |
| Title | Semibold | 28 / 36 | `TitleLabel` | 关于页大标题 |
| Title（一级标题） | Semibold | 24 / 31（由 28 / 36 折算） | `TitleLabel` 覆盖 | 页面一级标题、顶部导航容器页组标题 |
| Title Large | Semibold | 40 / 52 | `LargeTitleLabel` | 首页大标题 |
| Display | Semibold | 68 / 92 | `DisplayLabel` | 预留 |

设置项名称与说明、设置页分区标题、关于页分组卡标题由页面封装用内置 `QLabel` 按上表设置，不用 Fluent 标签类；其余标签沿用组件库内置字号与 DemiBold（600）。

#### 排版约定

- `font_families()` 按 `Segoe UI Variable → Segoe UI → Microsoft YaHei UI → Microsoft YaHei → PingFang SC` 组装字体栈，`configure_application()` 写入 `QApplication`（默认 14px Body）与 `qconfig.fontFamilies`。Qt 必须首选基础族 `Segoe UI Variable`，`Segoe UI Variable Text` 会把 DemiBold（600）解析成 Bold（700）。
- 组件库表格、树委托与表头默认 13px 且表头居中；项目用 `BodyTableItemDelegate`（`table_widget()`）、`CompactTreeItemDelegate` 与 `ResizableHeader` 统一为 14px Body、主文字色、左对齐表头。表格/树文字默认 primary，错误单元格可设 `tone_color("error")`（如启停学生端页的 4705 端口占用单元格）。
- 一、二级标题按 WinUI 阶梯同以 24 / 28 缩放（px）：Title 28 / 36 → **24 / 31**（`36 × 24 ÷ 28 ≈ 30.9` 取 31）；Subtitle 20 / 28 → **17 / 24**（`20 × 24 ÷ 28 ≈ 17.1` 取 17，行高 24）。`page_title_label()` 生成 24 / 31 Semibold 主文字色一级标题，供 `page_heading()` 与顶部导航容器页组标题共用；首页功能分组与设置页分区标题用 17 / 24 Semibold 主文字色。
- 启动遮罩 `TitleLabel`（28px Semibold，主文字色）显示应用名；版本号与状态提示均用 `CaptionLabel`（12px Regular，次要文字色）。
- 命令输入（远程命令、调试命令）、反弹终端与调试输出用 `Theme.monospace_font()`（Cascadia Mono → Consolas → Courier New，14px）。
- 直接设置字体与行高时引用 `Theme.py` 的 `*_FONT_PIXELS` 与 `*_LINE_HEIGHT` 常量；其余优先用 Fluent 标签类，不写零散字号。

### 颜色

#### 文本颜色

| WinUI 令牌 | 浅色 | 深色 | 用在哪 |
| --- | --- | --- | --- |
| `TextFillColorPrimary` | `#E4000000` | `#FFFFFFFF` | 正文、标题与多数控件默认前景 |
| `TextFillColorSecondary` | `#9E000000` | `#C5FFFFFF` | 说明、元数据、辅助文字 |
| `TextFillColorTertiary` | `#72000000` | `#87FFFFFF` | 仅按压状态 |
| `TextFillColorDisabled` | `#5C000000` | `#5DFFFFFF` | 仅禁用状态 |
| `AccentTextFillColorPrimary/Secondary` | 跟随主题强调色 | 同左 | 链接与强调操作文字 |
| `TextOnAccentFillColorPrimary/Secondary` | 由组件库强调色控件提供 | 同左 | 强调色背景上的文字 |

- 正文与标题默认 Primary；Secondary 只用于较低层级说明、元数据与辅助文字；Tertiary 仅按压，Disabled 仅禁用；前景与背景对比度应不低于 4.5:1。WinUI 高对比度下这几档改用 `SystemColorWindowTextColor`、`SystemColorGrayTextColor`，本项目尚未适配，只用浅/深固定令牌。
- `Gui/Theme.py` 定义 `TEXT_FILL_COLORS` 及取色/应用函数（见[实现落点](#实现落点)）。Fluent 标签调用 `apply_text_color` 经 `setTextColor` 登记深浅两套颜色，主题切换自动跟随；其他控件退回 QSS。
- 自建 Fluent 标签显式 `apply_text_color` 或 `apply_tone`：页面/卡片标题、正文与入口标题用 `primary`；说明、元数据、普通计数、统计、进度与提示 CaptionLabel 用 `secondary`；状态与随任务变化的计数/统计用 `TONE_COLORS` 语气色（正常/成功 `ok`、需留意 `warning`、错误 `error`、空闲 `neutral`），如 `TaskFooter.status`、`TargetControls.target_count`、扫描计数与文本消息统计，主题切换时刷新。
- 组件库按钮、输入框、下拉框、菜单默认浅色纯黑，项目不逐实例覆写；复选框与侧边栏导航项有少量设为 `primary` 的例外。标题栏、对话框、InfoBar、表格与树、调试输出等封装层按上述令牌对齐。链接与强调按钮用项目或组件库强调色控件，不用固定蓝色；组件库禁用态用固定半透明 QSS，项目封装控件用 `TextFillColorDisabled`。

#### 表面、语义与强调色

| 令牌 | 浅色 | 深色 | 用在哪 |
| --- | --- | --- | --- |
| 内容层填充 | `#F3F3F3` | `#4C3A3A3A` | 右侧内容层；浅色同 `SolidBackgroundFillColorBase`，深色为 `LayerFillColorDefault` |
| 卡片填充 | `#80FFFFFF` | `#0DFFFFFF` | 卡片；叠内容层上浅色约 `#F9F9F9`、深色约 `#333333`；浅色为 50% 白，比 Toolkit `CardBackgroundFillColorDefault`（`#B3FFFFFF`）暗 |
| `CardStrokeColorDefault` | `#0F000000` | `#19000000` | 卡片描边、内容层上/左边缘 |
| 首页链接卡 | 填充 `#F2F9F9F9`、描边 `#EAEAEA` | 填充 `#F2272727`、描边 `#2E2E2E` | 横幅内链接卡，填充 95% 不透明 |
| 首页横幅底色 | `#F7E7D6 → 透明` | `#281711 → 透明` | 横幅自上而下的暖色渐变 |
| `SolidBackgroundFillColorBase` | `#F3F3F3` | `#202020` | 窗口实色底色；标题栏与侧边栏透出此色或 Mica/亚克力 |
| 语义色 ok | `#107C10` | `#6CCB5F` | 状态行、成功提示 |
| 语义色 warning | `#9D5D00` | `#FCE100` | 需留意但可恢复的状态 |
| 语义色 error | `#C42B1C` | `#FF99A4` | 失败、越界、被占用等错误 |
| 语义色 neutral | `#9E000000` | `#C5FFFFFF` | 中性状态与次要文字（同 `TextFillColorSecondary`） |
| 滚动条滑块 | 黑色 27% | 白色 24% | 滚动时短暂出现的细滑块 |
| 强调色 orange | `#f98524` | 同左 | 默认主题色：选中条、主按钮、开关、CLI Rich 强调色 |
| 强调色 blue | `#0067c0` | 同左 | 可选主题色 |
| 强调色 system | 系统强调色 | 同左 | “跟随系统”，取不到回落 `#0078d4` |

- 设置页强调色顺序为跟随系统、默认（橙色）、蓝色；`WindowService.apply_theme_accent()` 将 `accent_color(accent)` 交给 `setThemeColor`，保存在 `NeoJiYuTrainer.ini` 的 `[Gui] ThemeAccent`。
- `system_accent_color()` 先读 `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Accent` 的 `AccentColorMenu`（ABGR），再读 `HKCU\Software\Microsoft\Windows\DWM` 的 `AccentColor`。
- 窄窗 `MENU` 浮出菜单沿用组件库实色底与 7px 右侧圆角，常规最小窗宽下不触发。语义色只用于文字与图标，不着背景。滚动条由 `scroll_colors()` 取色：滑块 2px 宽，滚动时出现并在停止 900ms 后淡出；侧边栏滚动条常隐藏。

#### 材质与内容层

- 默认材质 Mica，按 Mica 标准模式：开启 Mica/亚克力时窗口全透明，标题栏与侧边栏透出材质或实色底；右侧内容层固定铺内容层填充（浅色不随材质透底，仅纯色材质下与侧边栏同色；深色 `#202020` 上约呈 `#282828`）。材质不可用或应用失败回退纯色，仅纯色材质用窗口底色；`MainWindow._normalBackgroundColor` 按材质返回底色，`apply_window_material` 委托 `WindowService`。
- 右侧 `ContentPanel`（继承 `StackedWidget`）始终绘制内容层：以 `layer_fill()` 填充，左上 8px 圆角，上/左各 1px `CardStrokeColorDefault` 描边；替代组件库默认的左上 10px 圆角、1px 上/左边框与浅色 50% 白底（`rgba(255,255,255,0.5)`）。页面与滚动区透明，露出内容层。

### 三档圆角

依据 Geometry in Windows 与 WinUI `NavigationView`：`ControlCornerRadius` 4、`OverlayCornerRadius` 8、`NavigationViewContentGridCornerRadius` 8（内容层左上角）；项目令牌在 `Gui/Theme.py`：

| 令牌 | 值 | 项目用在哪 |
| --- | --- | --- |
| `CONTROL_CORNER_RADIUS` | 4 | 表格 `table_widget()`、文件树、首页功能卡 `ActionCard`、设置卡；组件库按钮、输入框、下拉框沿用组件库 5px 圆角，未套用此令牌 |
| `SURFACE_CORNER_RADIUS` | 8 | 右侧内容层左上角、首页横幅及链接卡、`SectionCard`、关于页品牌卡与分组卡；非 WinUI 资源名 |
| `OVERLAY_CORNER_RADIUS` | 8 | 弹出菜单（下拉框菜单、托盘菜单）；`round_menu()` 把组件库 9px 改为 8px，对话框未应用此令牌 |

- 工具提示、表格与树默认 4px；`SectionCard` 为 8px，边距 0、表格铺满时传 `SURFACE_CORNER_RADIUS`（如设备备注页）使两层边缘重合。
- 对话框沿用组件库/系统默认圆角；菜单、边框与阴影均由组件库绘制。

### 页面布局

#### 通用页面与顶部导航

普通页 `Page` 内容边距 28/24，纵向间距 20。顶部导航容器页（重放攻击、课堂助手）自上而下为“组标题 → 导航栏 → 子页面滚动区”：子页面放在 `SmoothScrollArea` 内的 `QStackedWidget`，`add_tab()` 隐藏子页面重复的标题行，矮窗口在滚动区内滚到底部。首页、关于页与调试页整页滚动，统一由 `scroll_page()` 创建滚动区、内容宿主并调用 `clear_scroll_background()`；调试页快捷操作按 3 列排布，避免最小窗口下横向溢出。

| 位置 | 值 | 依据 |
| --- | --- | --- |
| 组标题顶部留白 | 24 | 与普通页 `Page` 上边距一致 |
| 组标题到导航项文字 | 16 | WinUI 控件与标头间距 |
| 选中指示条到卡片 | 24 | WinUI 内容区域间距 |

标题、导航与内容的间距取 16 和 24px，即 8 和 12px 的两倍。导航项自带上下各 10px 内边距，布局顶部只需补 6px。

顶部导航栏用 `Pivot`：

| 项 | 值 | 说明 |
| --- | --- | --- |
| 导航项字号 | 14（`NAV_ITEM_PIXELS`） | 与卡片正文 `BodyLabel` 同号，小于页面标题 24 |
| 选中指示条 | 16×3，贴 Pivot 底边 | 由 `setIndicatorLength(16)` 指定；组件库未实现 WinUI 模板的 4px 下缘留白 |
| 导航栏宽度 | 自身 `sizeHint` | `addWidget(pivot, 0, Qt.AlignLeft)`，不另加 `addStretch()` 平分多余宽度 |

#### 窗口尺寸

| 项 | 值 | 依据 |
| --- | --- | --- |
| 默认窗口 | 1024×768（`WINDOW_DEFAULT_WIDTH`、`WINDOW_DEFAULT_HEIGHT`） | 4:3，适合侧边导航与内容卡片并排 |
| 最小窗口 | 960×640（`WINDOW_MIN_WIDTH`、`WINDOW_MIN_HEIGHT`） | 现有页面布局能完整容纳的最小尺寸，离线布局测试按此校验 |

尺寸常量在 `Gui/Window/Data.py`。启动时恢复上次位置和大小并把越界部分移回当前屏幕；首次启动、记录损坏或清除数据后按可用区域调整默认大小并居中。屏幕可用区域变化时重新夹取窗口。

#### 信息按钮与标题行

- `info_button()` 创建 28×28 的 ⓘ（图标 16px，顶部悬停提示延迟 300ms），放在标题行最右端，状态文字或其他工具按钮排在它前面；说明写入悬停提示，页面只留一句常用提示。通用图标按钮 `tool_button()` 固定 34×34，同样用顶部悬停提示。
- `page_heading(layout, title, action=None)` 生成页面标题行（对象名 `pageHeading`，行距 12，右侧为操作区）；容器页隐藏整个标题行。`card_heading(card, title, hint=None)` 自动创建标题行并加入 `card.body`，传入 `hint` 时在右端添加 ⓘ，返回标题标签，调用方无需再添加。
- 列表工具栏在 `addStretch()` 和其他按钮之后放 ⓘ，如文件传送页的“待传送文件”。

#### 侧边导航与标题栏

`SidebarPanel` 自窗口顶边起满高；返回与菜单按钮位于标题栏区域左上角，图标和标题在其右侧。侧边栏收展时按钮位置固定，切换页面时按返回按钮是否可见调整。

| 项 | 值 | 依据 |
| --- | --- | --- |
| 导航首项顶边 | 内容区顶边 + 5 | WinUI `NavigationViewPaneContentGridMargin` 上 3 + `NavigationViewItemButtonMargin` 上 2 |
| 侧边栏顶部留白 | 47（`SIDEBAR_HEADER_INSET`） | 面板内容从第 6px 开始，加 47 后首项落在内容区顶边（48）下 5px；由 `topLayout` 上边距控制，统一改 `Gui/Window/Data.py` |
| 收起宽度 | 48（`SIDEBAR_COLLAPSED_WIDTH`） | 与图标栏同宽，动画与窄窗自动收起都收敛到此值 |
| 顶部按钮位置 | 面板左上角 (5, 6)（`SIDEBAR_BUTTON_INSET`、`SIDEBAR_BUTTON_TOP`） | 同 WinUI 面板头部工具按钮内缩 |
| 顶部按钮 | 40×36（`SIDEBAR_BUTTON_WIDTH`、`SIDEBAR_BUTTON_HEIGHT`） | 返回与菜单各占一格：首页仅显示左槽菜单；子页面显示返回并把菜单移到右槽 |
| 标题栏左缘 | 46（`TITLE_BAR_OFFSET`） | 组件库固定值，项目不改 |
| 标题栏按钮 | 46×48（最小化、最大化、关闭） | `FluentTitleBar` 固定 48 高，按钮宽沿用组件库 46；`WindowService._install_caption_buttons` 设按钮高为 `bar.height()` 并清空按钮布局边距 |
| 标题栏图标左缘 | 首页 52、子页面 92 | `TITLE_BAR_OFFSET` 46 + `TITLE_BAR_MARGIN` 6，子页再右移返回按钮宽 40；标题标签在 18×18 图标右侧（左缘 70/110，文字另有 4px 左右 padding；按钮右缘到图标可见间距 7px） |

- `_SidebarChrome`（`SidebarPanel._chrome`）在窗口创建 `tools` 容器，将 `returnButton` 与 `menuButton` 从 `topLayout` 移出重挂并固定 40×36；`showEvent`/`hideEvent` 经 `show_tools()`/`hide_tools()` 显隐，`raise_later()`、`settle_later()` 与窗口 `eventFilter` 维持按钮层级和位置。
- `WindowService.configure_title_bar()` 将标题栏按钮换成自定义按钮：仅悬浮/按压背景铺满高度，图标保持 46×32 垂直居中，不拉伸、不上移。`refresh_title_bar()` 将标题栏标题由组件库 QSS 的 13px 改为 12px Caption 主文字色，主题切换后重新应用。
- 宽度低于 `minimumExpandWidth` 时侧边栏以 `MENU` 模式浮出，布局只占 48px；达到阈值可贴边展开（`EXPAND`）。`NavigationService` 将阈值设为 `WINDOW_MIN_WIDTH`（960，即最小窗宽），常规合法窗口不触发浮出；组件库只在 `EXPAND`/`COMPACT` 间自动切换。窗口变宽时 `SidebarPanel.eventFilter` 用 `QTimer.singleShot(0, ...)` 延迟 `_reflow_overlay()`，仅在已展开且为 `MENU` 模式时 `expand(useAni=False)` 回到贴边展开。

#### 设置页

- 六个分区同时可见、互不切换：界面主题、程序配置、快捷键、高级配置、调试、本地数据。分区标题用二级标题（17 / 24 Semibold 主文字色；WinUI 官方示例为 Body Strong 14px 配 6 + 4px 间距，项目随 24px 页面标题同比例放大），标题行容器高 28px（24px 标题居中）以对齐右侧 28×28 信息按钮；不用 `SettingCardGroup`，分区只含标题行与直排设置卡。
- 设置项沿用 Windows 设置卡层级：左名称与可选说明、右控件。名称 Body 14 Regular 主文字色（不用 `StrongBodyLabel` 或 Bold），说明可换行 Caption 12 Regular 次要文字色。开关、选项、快捷键输入与动作按钮分别封装为 `SettingSwitchCard`、`SettingComboCard`、`SettingTextCard`、`SettingActionCard`，对应组件库 `SwitchSettingCard`、`ComboBoxSettingCard`、`SettingCard`、`PushSettingCard`。
- 快捷键输入框固定宽 152px：WinUI `TextBox` 默认最小 64、随内容，指南要求单行框略宽于预期最长输入并取 4px 网格，Community Toolkit SettingsCard 内最小宽 120。常规最长组合 `Ctrl+Alt+Shift+F24` 在 14px 下约 121px，加组件库左右内边距与边框 22px 共 143px，取 152 留余量；四修饰键或长键名在框内横向滚动。
- 设置卡最小高 70px、内边距 16px、圆角 4px，卡片填充/描边、无阴影；不再用组件库按有无说明固定的 50/70px，无说明或单行说明统一 70px，换行说明按实际行高增高。封装移除右侧控件后的尾随 16px 间隔及文字列与控件间的可伸缩弹簧，间距改为 20px 并设文字列 `stretch=1`，使其占满剩余宽度并为换行说明预留高度，避免中文裁切。Toolkit 参考：`SettingsCardSpacing` 4、`SettingsCardPadding` 16、`SettingsCardMinHeight` 68。
- 说明只写理解选项所需信息；详细条件与安全限制放悬停提示。
- 设置页间距（px）：卡片间 4；首分区距页面标题 30；相邻分区间 24（末张卡片到下一分区标题文字）；标题行到首张卡片 10、标题文字到卡片共 12（WinUI 内容区间距）；文字与控件间 20。窄窗口整页滚动，不缩小开关与输入控件。

#### 首页

- 参考上游 Fluent Pro Gallery。横幅高 336、左上圆角 8，底色见[颜色](#颜色)；右上角绘制 `App-512.png`，尺寸 `clamp(宽 × 0.27, 189, 270)`，中心 x = `宽 − 0.58 × 尺寸`，顶部裁切约 23%。标题 Title Large 主文字色（左上 28 / 20），副标题 Caption 次要色（左 28、距标题 4）。
- 横幅底部四张链接卡（发布、文档、仓库、反馈）：高 220、宽 160–198 按横幅均分，间距 12、左右边距 36，内边距上/左 24、右/下 12；图标 48（WinUI 3 推荐）、右下外链箭头 16；图标到标题 20、标题到说明 12（WinUI 3 内容区间距）；标题 Body Large Strong 主文字色，说明 Caption 次要色可换行；填充与描边见颜色表。
- 首页分组：横幅与首组、相邻分组之间均 24，左右边距 36，底部留白 36；分组按内容高度、不随窗口拉伸，余量留在末尾；分组标题用二级标题、到卡片 12；功能卡 360×84、圆角 4，图标 32（同 WinUI Gallery `ControlItemTemplate` 首页卡片），左右内边距 20 / 16、图文间距 24；标题 Body Strong 主文字色与说明 Caption 次要色垂直居中（间距 2），说明可换行；流式换行，横纵间距 12。

#### 关于页

- 顶部品牌卡 `AboutHeroCard`（`SimpleCardWidget`）：内边距 20/18、横向间距 20，左侧 72×72 应用图标，右侧 `TitleLabel` 标题与三行可换行 `BodyLabel`（14px 主文字色，行距 6）；不用超大居中标识挤占首屏。
- 下方五张 `AboutGroupCard`（`GroupHeaderCardWidget`）：项目（含项目仓库、开发者）、项目来源和第三方仓库、版本信息、组件信息、许可信息；标题 Body 14 Regular 主文字色。行用 `CardGroupWidget` 承载 20×20 图标、标题、说明及右侧值或 `HyperlinkButton`；右侧值为 `CaptionLabel` 12px 次要文字色右对齐，链接用 `HyperlinkButton`。

### 组件封装

#### 卡片

`Gui/Widgets/Common.py` 的 `FluentCard`（继承 `SimpleCardWidget`）默认使用 `SURFACE_CORNER_RADIUS`，并在 `paintEvent` 通过 `paint_card_surface()` 用 `card_fill()`/`card_stroke()` 绘制。`SectionCard` 继承它；`ShortcutCard` 沿用 8px 并按上游 `LinkCard` 覆写链接卡填充/描边。关于页 `AboutHeroCard`、`AboutGroupCard` 混入复用 8px 与卡片令牌；`ActionCard`（仿上游 `SampleCard`）与设置卡用 `CONTROL_CORNER_RADIUS`（4px）。设置页与关于页卡片由页面封装统一，文字层级用 `style_plain_label()`，不用组件库默认 6/5px 圆角与固定黑字。

#### 对话框与提示

- `Gui/Widgets/Common.py` 的 `FluentDialog`（继承 `Dialog`）按 WinUI `ContentDialog`：标题 20px Semibold、正文 14px Regular 主文字色并允许换行、取消按钮主文字色，隐藏组件库 12px 窗口标题条；构造时先把组件库按父窗口宽度预插的正文换行清回原文，再交给 `wordWrap` 按正文区宽度排布。`exec()` 结束后 `deleteLater()`，避免对话框与主题订阅累积。确认框由 `fit_dialog()` 按正文高度调整并限制在屏幕内，超长无空格片段插入零宽空格折行；对话框未覆盖圆角，沿用组件库/系统默认。
- `GuiService._notify` 把 `InfoBar` 标题设为 14px Semibold、正文 14px Regular 主文字色，对应 WinUI `InfoBar`。
- 组件库与 WinUI 一致的样式继续沿用：`ToolTip` 12px、菜单主项 14px 与快捷键提示 12px（Caption）、对话框正文 14px。未安装 `ToolTipFilter` 的控件用 Qt 原生提示，字体由 `configure_application()` 设为 12px Caption。

#### 下拉框与菜单

- 下拉框统一用 `FluentComboBox`：宽度随当前选中文字、最小 64px（同 WinUI `ComboBox` 默认 `MinWidth`，WinUI Gallery 设置页不设固定宽）；左侧文字边距 12、文字到右箭头 12（`COMBO_BOX_PADDING_QSS` 右/左内边距 33/11，含 1px 边框），文字左对齐，切换时同步收放。
- `round_menu()` 把菜单圆角从组件库 9px 改为 `OVERLAY_CORNER_RADIUS`（8px），在 `FluentComboBox` 创建下拉菜单与托盘菜单创建后调用；菜单边框与阴影沿用组件库。

#### 表格与树

- `table_widget()` 安装 `ResizableHeader`，列边界两侧各 6px 均可拖动，悬停时显示左右拖动光标；表头由 `ResizableHeader` 统一为 14px Body 主文字色左对齐，左内边距 16px 与单元格对齐。`FileTreeHeader` 另行按树缩进为首列左侧全选框预留文字内边距。数据列避免 `Stretch`，文件树首列除外；`table_widget()` 默认让末列填满剩余宽度，日志表 `LogTableWidget` 关闭末列拉伸后让第 5 列“功能”按剩余宽度自适应。
- 表格与树委托分别用 `BodyTableItemDelegate`、`CompactTreeItemDelegate` 统一 14px Body 主文字色。

#### 滚动条与调试输出

`soften_scroll_bars()` 把滚动条滑块固定为 2px，只在滚动时显示并在停止 900ms 后淡出；侧边栏滚动条常隐藏。状态文字颜色走 `tone_color()`，不写 `#c42b1c` 等字面色值，状态圆点与文字用同一 `tone`。调试输出在主题切换后按已记录内容重绘语义色，清空按钮同步清空记录。

### 实现落点

| 文件 | 主要内容 |
| --- | --- |
| `Gui/Theme.py` | 字体、圆角、颜色常量；`card_fill()`、`card_stroke()`、`window_background(dark=None)`、`link_card_fill(dark=None)`、`link_card_stroke(dark=None)`、`layer_fill(dark=None)`、`banner_background(dark=None)`、`text_color(role="primary", dark=None)`、`qss_text_color(role="primary", dark=None)`、`qss_color(color)`、`apply_text_color(widget, role="primary")`、`tone_color(tone)`、`apply_tone(widget, tone, force=False)`、`refresh_tone(widget)`、`scroll_colors()` |
| `Gui/Application.py` | `font_families()`、`configure_application()`：字体栈、应用默认字体、原生提示字体与初始主题 |
| `Gui/Widgets/Common.py` | `page_title_label()`、`page_heading()`、`card_heading()`、`info_button()`、`tool_button()`、`style_plain_label()`、`paint_card_surface()`、`FluentCard`、`FluentDialog`、`fit_dialog()`、`ContentPanel`、`FluentComboBox`、`round_menu()`、`scroll_page()`、`clear_scroll_background()`、滚动条辅助 |
| `Gui/Widgets/Page.py` | `Page`、`TabbedPage`、`NetworkPage`、`ResizableHeader`、`FileTreeHeader`、`BodyTableItemDelegate`、`CompactTreeItemDelegate`、`table_widget()`、`LogTableWidget` |
| `Gui/Menu/Sidebar.py`、`Menu/Service.py` | `SidebarPanel`、`_SidebarChrome`、`NavigationService`、`install_sidebar()` |
| `Gui/Window/Service.py`、`Main.py`、`WindowEffect.py` | 标题栏与自定义按钮、材质、主题色、窗口几何；`MainWindow` 委托层 |
| `Gui/Service.py` | `GuiService._notify()`、信息条样式、`_dialog()`/`_confirm()` 与任务失败收尾 |
| `Features/Home/Page.py` | `ShortcutCard`、`ActionCard`、`_BannerWidget`、`_SampleSection`、`HomePage` |
| `Features/Settings/Page.py` | `SettingsPage`、`SettingsSection`、`SettingSwitchCard`、`SettingComboCard`、`SettingTextCard`、`SettingActionCard` |
| `Features/About/Page.py` | `AboutHeroCard`、`AboutGroupCard`、`AboutPage` |

## 参考资料

- 字体与排版：[Typography in Windows](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/typography)、[XAML 主题资源字号表](https://learn.microsoft.com/en-us/windows/apps/develop/platform/xaml/xaml-theme-resources#the-xaml-type-ramp)、[XAML 主题资源](https://learn.microsoft.com/en-us/windows/apps/develop/platform/xaml/xaml-theme-resources)
- 颜色与圆角：[WinUI Gallery 颜色资源](https://github.com/microsoft/WinUI-Gallery/blob/main/WinUIGallery/Samples/Color/brushes.json)、[颜色规范](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/color)、[Geometry in Windows](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/geometry)、[4 像素网格](https://learn.microsoft.com/en-us/windows/apps/design/layout/alignment-margin-padding)
- 布局与窗口：[间距](https://learn.microsoft.com/windows/apps/design/style/spacing)、[内容基础](https://learn.microsoft.com/en-us/windows/apps/design/basics/content-basics)、[winappCli WinUI 3 design guidance](https://github.com/microsoft/winappCli/blob/main/plugins/winui/agent-plugin/skills/winui-design/SKILL.md)、[Manage app windows](https://learn.microsoft.com/en-us/windows/apps/develop/ui/manage-app-windows)、[WinUI-Gallery #1606](https://github.com/microsoft/WinUI-Gallery/issues/1606)、[Title bar](https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/title-bar)、[Mica](https://learn.microsoft.com/en-us/windows/apps/design/style/mica)
- 设置与控件：[WinUI Gallery 设置页](https://github.com/microsoft/WinUI-Gallery/blob/main/WinUIGallery/Pages/SettingsPage.xaml)、[TextBox](https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/text-box)、[应用设置指南](https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings)、[SettingsCard](https://learn.microsoft.com/en-us/dotnet/communitytoolkit/windows/settingscontrols/settingscard)、[SettingsCard 模板](https://github.com/CommunityToolkit/Windows/blob/main/components/SettingsControls/src/SettingsCard/SettingsCard.xaml)、[Fluent Pro Gallery](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/master/examples/gallery)、[ControlItemTemplate](https://github.com/microsoft/WinUI-Gallery/blob/main/WinUIGallery/Styles/ItemTemplates.xaml)
- 组件库：[CardWidget](https://qfluentwidgets.com/pages/components/cardwidget)、[设置卡](https://qfluentwidgets.com/zh/pages/components/settingcard)
