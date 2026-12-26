# 界面规范

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [项目结构](Structure.md) 丨 [GUI 使用说明](../Usage/Gui.md)

界面样式沿用 WinUI 3。颜色和圆角取自 `NeoJiYuTrainerUI/Gui/Theme.py`，字体栈见 `Gui/Application.py` 的 `font_families()`，窗口布局见 `Gui/Window/Data.py`，页面间距见 `Gui/Widgets/Page.py`。新增控件时复用这些常量。

## 组件库资料

界面组件来自 `qfluentwidgets`（PySide6 分支）。新增或改动组件用法时可查阅：

- [QFluentWidgets 文档](https://qfluentwidgets.com/)
- [PySide6 分支源码](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6)
- [PySide6 示例](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6/examples)

用法以 PySide6 分支及项目锁定版本为准。窗口材质由 `Gui/WindowEffect.py` 统一处理，页面不直接调用 Win32 材质 API。

## 界面视觉规范

### 字体与排版

依据 [Typography in Windows](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/typography)、[XAML 主题资源中的字号表](https://learn.microsoft.com/en-us/windows/apps/develop/platform/xaml/xaml-theme-resources#the-xaml-type-ramp) 与 [应用设置指南](https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings)：

- Windows 11 的界面字体为 **Segoe UI Variable**（字重 100–700，光学尺寸 8–36pt 自动适配），中文由 **Microsoft YaHei UI** 补足；Windows 10 没有可变字体时回退 **Segoe UI**。整个界面只使用一种 UI 字体，命令、终端与调试输出等宽文本除外。
- 大多数文字用 Regular，标题与需要强调的短标题用 Semibold；不使用 Bold（700）或 Italic 代替 Semibold。Windows 11 建议的最小字号为 14px Semibold、12px Regular。
- 默认左对齐，只有图标下方文字等极少数场景居中；IPv4 分段输入的短数字段与启动遮罩文字属于例外。单行建议保持 50–60 个字符。字号以有效像素计，不随窗口大小改写。

| WinUI 样式 | 字重 | 字号 / 行高 | `qfluentwidgets` 类 | 本项目用途 |
| --- | --- | --- | --- | --- |
| Caption | Regular | 12 / 16 | `CaptionLabel` | 说明、辅助信息、设置项说明 |
| Body | Regular | 14 / 20 | `BodyLabel` | 正文、卡片标题、设置项名称 |
| Body Strong | Semibold | 14 / 20 | `StrongBodyLabel` | 需要强调的短标题（不用于设置项名称） |
| Body Large | Regular | 18 / 24 | 无对应标签 | 需要时用 `getFont(18)` 或改用 20px `SubtitleLabel` |
| Body Large Strong | Semibold | 18 / 24 | 无对应标签 | 同上 |
| Subtitle | Semibold | 20 / 28 | `SubtitleLabel` | 页面标题、组标题 |
| Title | Semibold | 28 / 36 | `TitleLabel` | 关于页大标题 |
| Title Large | Semibold | 40 / 52 | `LargeTitleLabel` | 首页大标题 |
| Display | Semibold | 68 / 92 | `DisplayLabel` | 预留 |

实现约定：

- `Gui/Application.py` 的 `font_families()` 按 `Segoe UI Variable → Segoe UI → Microsoft YaHei UI → Microsoft YaHei → PingFang SC` 组装字体栈；`configure_application()` 同时写入 `QApplication`（默认 14px Body）与 `qconfig.fontFamilies`。Qt 必须首选基础族 `Segoe UI Variable`；专用的 `Segoe UI Variable Text` 会把 DemiBold（600）解析成 Bold（700）。
- `qfluentwidgets` 的标签已按上表提供字号与 DemiBold（600）；它的表格、树委托与表头默认使用 13px 且表头居中，项目通过 `BodyTableItemDelegate`（`table_widget()`）、`CompactTreeItemDelegate` 与 `ResizableHeader` 统一为 14px Body、主文字色和左对齐表头。
- 组件内部与 WinUI 不一致的固定样式在项目封装层修正：`FluentDialog` 把标题设为 20px Semibold、正文使用 14px Regular 与主文字色并允许换行、取消按钮使用主文字色，并隐藏组件库额外的 12px 窗口标题条，对应 WinUI `ContentDialog`；`GuiService._notify` 把 `InfoBar` 标题设为 14px Semibold、正文设为 14px Regular 与主文字色，对应 WinUI `InfoBar`；`WindowService.refresh_title_bar` 把标题栏标题从组件库 QSS 覆盖的 13px 改回 12px Caption 主文字色，并在主题切换后重新应用；`configure_application` 把未安装 `ToolTipFilter` 的控件所使用的 Qt 原生提示气泡字体设为 12px Caption。组件库内部与 WinUI 一致的样式继续沿用：`ToolTip` 12px、菜单主项 14px 与快捷键提示 12px（Caption）、对话框正文 14px。
- 启动遮罩使用 `TitleLabel`（28px Semibold）显示应用名，版本号与状态提示使用 `CaptionLabel`（12px Regular）并分别应用主文字色与次要文字色。
- 命令输入（远程命令与调试命令输入）、反弹终端与调试输出使用 `Theme.monospace_font()`（Cascadia Mono → Consolas → Courier New，14px）。
- `Theme.py` 的 `CAPTION_FONT_PIXELS`、`BODY_FONT_PIXELS` 供直接设置字体的代码引用；其余优先使用 Fluent 标签类，不写零散字号。
- 设置页按 [SettingsCard 模板](https://github.com/CommunityToolkit/Windows/blob/main/components/SettingsControls/src/SettingsCard/SettingsCard.xaml) 排版：Header 使用 `BodyLabel`（Body 14 Regular），Description 使用可换行的 `CaptionLabel`（Caption 12 Regular），并以次要文本色显示；不要用 `StrongBodyLabel` 或 Bold 加粗设置项名称。

### 文本颜色

依据 [XAML 主题资源](https://learn.microsoft.com/en-us/windows/apps/develop/platform/xaml/xaml-theme-resources)、[WinUI Gallery 颜色资源](https://github.com/microsoft/WinUI-Gallery/blob/main/WinUIGallery/Samples/Color/brushes.json) 与 [颜色规范](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/color)：

| WinUI 令牌 | 浅色 | 深色 | 用在哪 |
| --- | --- | --- | --- |
| `TextFillColorPrimary` | `#E4000000` | `#FFFFFFFF` | 正文、标题与大多数控件的默认前景 |
| `TextFillColorSecondary` | `#9E000000` | `#C5FFFFFF` | 说明、元数据、标题下的说明和辅助文字 |
| `TextFillColorTertiary` | `#72000000` | `#87FFFFFF` | 仅按压状态，不用于普通文本 |
| `TextFillColorDisabled` | `#5C000000` | `#5DFFFFFF` | 仅禁用状态 |
| `AccentTextFillColorPrimary/Secondary` | 跟随主题强调色 | 同左 | 链接和强调操作文字 |
| `TextOnAccentFillColorPrimary/Secondary` | 由组件库强调色控件提供 | 同左 | 强调色背景上的文字 |

- 正文与标题默认用 Primary；Secondary 只表达层级较低的说明、元数据和辅助文字，不能反过来用低对比度 Tertiary 显示正文。高对比度主题下 Primary/Secondary/Tertiary 跟随 `SystemColorWindowTextColor`，Disabled 跟随 `SystemColorGrayTextColor`；前景文字与背景的对比度应满足 4.5:1。
- 项目在 `Gui/Theme.py` 定义 `TEXT_FILL_COLORS`、`text_color(role, dark=None)`、`qss_text_color(role, dark=None)`、`qss_color(color)` 与 `apply_text_color(widget, role)`。Fluent 标签调用自身的 `setTextColor` 同时登记深浅两套颜色，主题切换时自动跟随；其他控件退回 QSS 样式表。
- 项目自建的所有 Fluent 标签都显式调用 `apply_text_color` 或 `apply_tone`：页面标题、卡片标题、正文与入口标题使用 `primary`；说明、元数据、计数、统计、进度与提示类 `CaptionLabel` 使用 `secondary`；状态文字使用 `TONE_COLORS` 的语义色（错误用 `error`，需要留意的输入或等待用 `warning`，正常用 `ok`，空闲用 `neutral`），任务底栏 `TaskFooter.status` 与目标计数 `TargetControls.target_count` 同样按语气色切换并在主题变化后刷新。组件库自带控件（按钮、输入框、下拉框、复选框、菜单等）的浅色默认文字由组件库固定为纯黑，项目不逐实例覆写；项目封装层（标题栏、对话框、InfoBar、表格与树、调试输出）按上述令牌对齐。
- 表格与树的表头和条目使用 14px Body 和 `primary` 文字色；组件库内部固定样式按 WinUI 核对后在项目封装层统一修正，不在页面里逐个覆盖。
- 链接和强调按钮沿用项目强调色或组件库的强调色控件，不使用固定蓝色；禁用态由 Qt 与组件库按系统调色板绘制。

### 三档圆角

| 令牌 | 值 | 用在哪 |
| --- | --- | --- |
| `ControlCornerRadius` | 4 | 控件与列表底衬：按钮、输入框、下拉框、表格、树 |
| `SurfaceCornerRadius` | 8 | 大容器：页面卡片、快捷入口与功能入口卡片 |
| `OverlayCornerRadius` | 8 | 浮出层：对话框、弹出菜单（含下拉框菜单、托盘菜单） |

`Theme.py` 按用途定义 `CONTROL_CORNER_RADIUS`、`SURFACE_CORNER_RADIUS`、`OVERLAY_CORNER_RADIUS`。工具提示保留 4 像素圆角。

表格和树默认使用 4 像素圆角。若 `SectionCard` 的边距为 0，表格铺满卡片，改传 `SURFACE_CORNER_RADIUS`，让两层边缘重合。

### 页面骨架

带顶部导航的容器页（重放攻击、课堂助手）自上而下为“组标题 → 导航栏 → 子页面卡片”：

| 位置 | 值 | 依据 |
| --- | --- | --- |
| 组标题顶部留白 | 24 | 与普通页 `Page` 上边距一致 |
| 组标题到导航项文字 | 16 | WinUI 控件与标头间距 |
| 选中指示条到卡片 | 24 | WinUI 内容区域间距 |

标题、导航和内容的间距采用 16 和 24 像素，对应 8 和 12 像素的两倍。导航项自带上下各 10 像素内边距，布局顶部只需再补 6 像素。参见[内容布局和间距](https://learn.microsoft.com/windows/apps/design/style/spacing)。

顶部导航栏使用 `Pivot`：

| 项 | 值 | 说明 |
| --- | --- | --- |
| 导航项字号 | 14（`NAV_ITEM_PIXELS`） | 与卡片正文 `BodyLabel` 同号，比组标题 `SubtitleLabel` 的 20 小一档 |
| 选中指示条 | 16×3，下缘留 4 | `PivotHeaderItem` 模板的 `SelectedPipe`（`setIndicatorLength(16)`） |
| 导航栏宽度 | 自身 `sizeHint` | `addWidget(pivot, 0, Qt.AlignLeft)`；不另加 `addStretch()` 平分多余宽度 |

### 窗口尺寸

| 项 | 值 | 依据 |
| --- | --- | --- |
| 默认窗口 | 1024×768（`WINDOW_DEFAULT_WIDTH`、`WINDOW_DEFAULT_HEIGHT`） | 4:3，适合侧边导航与内容卡片并排显示 |
| 最小窗口 | 960×640（`WINDOW_MIN_WIDTH`、`WINDOW_MIN_HEIGHT`） | 现有页面布局能完整容纳的最小尺寸，离线布局测试按此校验 |

尺寸常量在 `Gui/Window/Data.py`。启动时优先恢复上次的位置和大小，并把越界部分移回当前屏幕。首次启动、记录损坏或清除数据后，按可用区域调整默认大小并居中。

设计参考：[winappCli WinUI 3 design guidance](https://github.com/microsoft/winappCli/blob/main/plugins/winui/agent-plugin/skills/winui-design/SKILL.md) 丨 [Manage app windows](https://learn.microsoft.com/en-us/windows/apps/develop/ui/manage-app-windows) 丨 [WinUI-Gallery #1606](https://github.com/microsoft/WinUI-Gallery/issues/1606)

### 信息按钮

- 用 `info_button()` 创建 ⓘ，放在标题行最右端。状态文字或其他工具按钮排在它前面。说明写在悬停提示中，页面只保留一句常用提示。
- 页面标题用 `page_heading()` 的右侧操作区。卡片标题用 `card_heading()`，传入说明后会自动添加 ⓘ，把整个标题控件加入卡片即可。
- 列表工具栏在 `addStretch()` 和其他按钮之后放 ⓘ，例如文件传送页的“待传送文件”。

布局参考：[Guidelines for app settings](https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings) 丨 [SettingsCard](https://learn.microsoft.com/en-us/dotnet/communitytoolkit/windows/settingscontrols/settingscard)

### 设置行与首页入口

- 设置页按用途分成互不切换的卡片。高级配置和调试各有自己的卡片，两个区域同时可见，不用在卡片内部翻页寻找选项。
- 设置行沿用 Windows 设置卡片的信息层级：左侧放名称和可选说明，右侧放开关或选项框。名称使用 `BodyLabel`（Body 14 Regular），说明用支持换行的 `CaptionLabel`（Caption 12 Regular）并以 `TextFillColorSecondary` 显示；设置项名称不使用 `StrongBodyLabel` 或 Bold。开关保留组件库本身的外观；不用统一的自定义控件替代已有输入控件。
- 当前 PySide6 组件库的 `SettingCard` 把自身固定为 50 或 70 像素高，适合短标题和单行内容。选项说明有中文换行需求时，复用项目的 `SectionCard` 与 Fluent 子控件承载可展开的行高，避免正文被固定卡片高度截断。
- 说明提供理解当前选项所需的信息。详细条件和安全限制继续留在悬停提示中，避免把连续几行设置撑成密集段落。
- 只有上层用途不同的设置才分成多个卡片。卡片间距用页面级 20 像素，卡片内的设置行组间距用 16 像素，文字与操作控件之间保留 20 像素缓冲。窄窗口下由整页滚动区承载，不缩小开关与输入控件。
- 首页的发布、文档、仓库和反馈快捷入口使用纵向卡片。上方放 40 像素图标，下方依次放标题和最多两行的说明，外链箭头位于右下角。卡片内边距统一为 26 像素。功能入口按用途分组并两列排列，说明支持换行。
- 关于页的品牌标识与文字放进普通页面卡片，不以超大居中标识挤占信息卡片的首屏空间。项目名先读后续介绍，链接继续使用标准超链接控件。

设置行层级依据 [Microsoft app settings guidelines](https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings) 和 Windows Community Toolkit 的 [SettingsCard](https://learn.microsoft.com/en-us/dotnet/communitytoolkit/windows/settingscontrols/settingscard)。入口卡片与分组借鉴组件库 [CardWidget](https://qfluentwidgets.com/pages/components/cardwidget) 的承载方式；实际控件以项目锁定的 PySide6 组件实现为准。

### 侧边导航

左侧 `SidebarPanel` 与右侧内容区顶部对齐。返回和菜单按钮位于面板左上角，图标和标题排在右边。侧边栏收展时位置固定，切换页面时按返回按钮是否可见调整。

| 项 | 值 | 依据 |
| --- | --- | --- |
| 导航首项顶边 | 内容区顶边 + 5 | WinUI `NavigationViewPaneContentGridMargin` 上 3 + `NavigationViewItemButtonMargin` 上 2 |
| 侧边栏顶部留白 | 47（`SIDEBAR_HEADER_INSET`） | 面板内容从第 6 像素开始，加 47 后首项落在内容区顶边下 5 像素 |
| 收起宽度 | 48（`SIDEBAR_COLLAPSED_WIDTH`） | 与图标栏同宽，动画与窄窗口自动收起都收敛到此值 |
| 顶部按钮位置 | 面板左上角 (5, 6)（`SIDEBAR_BUTTON_INSET`、`SIDEBAR_BUTTON_TOP`） | 与 WinUI 面板头部工具按钮内缩一致 |
| 顶部按钮 | 40×36（`SIDEBAR_BUTTON_WIDTH`、`SIDEBAR_BUTTON_HEIGHT`） | 返回与菜单各占一格：首页只显示菜单占左槽；子页面显示返回并把菜单移到右槽 |
| 标题栏左缘 | 46（`TITLE_BAR_OFFSET`） | 组件库固定值，项目不改 |
| 图标与标题左缘 | 首页 52、子页面 92 | 标题栏留出按钮右侧 6 像素；子页面显示返回后，菜单与标题栏内容一起右移一个按钮宽 |

- `SidebarPanel._install_tools` 把两个按钮放在窗口顶层。`showEvent` 和 `hideEvent` 同步显隐，窗口布局变化后要保证按钮仍在最上层。
- 窗口宽度低于 `minimumExpandWidth` 时，侧边栏以 `MENU` 模式浮出，布局只占 48 像素。达到阈值后可贴边展开（`EXPAND`）。
- 组件库只在 `EXPAND` 和 `COMPACT` 间自动切换。窗口变宽时，`SidebarPanel.eventFilter` 在本轮尺寸事件后调用 `expand(useAni=False)`，让浮层转为贴边显示。
- 首项偏移由 `topLayout` 上边距控制，数值统一改 `Gui/Window/Data.py`。

### 颜色

| 令牌 | 浅色 | 深色 | 用在哪 |
| --- | --- | --- | --- |
| `CardBackgroundFillColorDefault` | `#B3FFFFFF` | `#0DFFFFFF` | 卡片填充 |
| `CardStrokeColorDefault` | `#0F000000` | `#19000000` | 卡片描边 |
| `SolidBackgroundFillColorBase` | `#F3F3F3` | `#202020` | 窗口底色（实色材质） |
| 语义色 ok | `#107C10` | `#6CCB5F` | 状态行、成功提示 |
| 语义色 warning | `#9D5D00` | `#FCE100` | 需留意但可恢复的状态 |
| 语义色 error | `#C42B1C` | `#FF99A4` | 失败、越界、被占用等错误 |
| 语义色 neutral | `#9E000000` | `#C5FFFFFF` | 中性状态与次要文字（与 `TextFillColorSecondary` 一致） |
| 滚动条滑块 | 黑色 27% | 白色 24% | 滚动时短暂出现的细滑块 |
| 强调色 orange | `#f98524` | 同左 | 默认主题色：选中条、主按钮、开关、CLI Rich 强调色 |
| 强调色 blue | `#0067c0` | 同左 | 可选主题色 |
| 强调色 system | 读系统强调色 | 同左 | “跟随系统”时使用，取不到回落 `#0078d4` |

浅色卡片为 70% 白压在灰底上，描边 6% 黑负责收边；深色填充几乎透明，靠 10% 黑描边分层。语义色只用于文字与图标，不给背景上色。

### 落点

- `Gui/Theme.py` 提供 `card_fill()`、`card_stroke()`、`window_background(dark=None)`、`text_color(role)`、`qss_text_color(role, dark=None)`、`qss_color(color)`、`apply_text_color(widget, role)`、`tone_color(tone)` 和 `scroll_colors()`。
- `Gui/Widgets/Common.py` 的 `FluentCard` 统一设置 `SURFACE_CORNER_RADIUS`，在 `paintEvent` 绘制填充与描边。`SectionCard`、`ShortcutCard`、`ActionCard` 继承它。对话框用 `FluentDialog`，统一按 WinUI `ContentDialog` 设置标题字重、正文换行、取消按钮文字色与隐藏重复的窗口标题条；组件库构造时按父窗口宽度预插的正文换行会先清回原文，再交给 `wordWrap` 按对话框正文区宽度排布。
- 浮出层圆角覆盖到 `OVERLAY_CORNER_RADIUS`：菜单用 `round_menu()` 把 9 像素改成 8（`FluentComboBox`、托盘菜单创建后调用）；对话框沿用组件库默认样式。`ToolTip` 保留组件库 4 像素；描边与阴影仍由组件库绘制。
- `table_widget()` 安装 `ResizableHeader`，列边界两侧各 6 像素均可拖动，表头字号、文字色与左对齐由 `ResizableHeader` 统一为 14px Body 主文字色，左内边距 16px 与单元格对齐；`FileTreeHeader` 另行按树缩进为首列左侧全选框预留文字内边距。数据列避免使用 `Stretch`，文件树首列除外。默认让末列填满剩余宽度，日志表改由内容列填满。
- 标题栏标题由 `WindowService.refresh_title_bar()` 统一为 12px Caption 主文字色，主窗口主题切换完成后重新应用；原生 Qt 提示气泡字体由 `configure_application()` 统一设为 12px。调试输出在主题切换后按已记录内容重绘语义色，清空按钮同步清空记录。
- 状态文字颜色走 `tone_color()`，滚动条走 `scroll_colors()`，不写 `#c42b1c` 等字面量；状态圆点与文字使用同一 `tone`。
- `WindowService.apply_theme_accent` 把 `accent_color(accent)` 的结果交给 `setThemeColor`。选项顺序为跟随系统、默认（橙色）、蓝色，保存在 `NeoJiYuTrainer.ini` 的 `[Gui] ThemeAccent`。
- `system_accent_color()` 先读 `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Accent` 的 `AccentColorMenu`（ABGR），再试 `DWM\AccentColor`。两者都不可用时回退到 `#0078d4`。
- 云母与亚克力材质开启时窗口必须全透明，只有实色材质使用窗口底色；`MainWindow._normalBackgroundColor` 按材质返回底色，`apply_window_material` 委托 `WindowService` 统一应用材质。
