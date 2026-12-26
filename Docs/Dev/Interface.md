# 界面规范

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [项目结构](Structure.md) 丨 [GUI 使用说明](../Usage/Gui.md)

界面样式沿用 WinUI 3。颜色和圆角取自 `NeoJiYuTrainerUI/Gui/Theme.py`，窗口布局见 `Gui/Window/Data.py`，页面间距见 `Gui/Widgets/Page.py`。新增控件时复用这些常量。

## 组件库资料

界面组件来自 `qfluentwidgets`（PySide6 分支）。新增或改动组件用法时可查阅：

- [QFluentWidgets 文档](https://qfluentwidgets.com/)
- [PySide6 分支源码](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6)
- [PySide6 示例](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6/examples)

用法以 PySide6 分支及项目锁定版本为准。窗口材质由 `Gui/WindowEffect.py` 统一处理，页面不直接调用 Win32 材质 API。

## 界面视觉规范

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
- 设置行沿用 Windows 设置卡片的信息层级：左侧放名称和可选说明，右侧放开关或选项框。名称使用 `StrongBodyLabel`，说明用支持换行的 `CaptionLabel`。开关保留组件库本身的外观；不用统一的自定义控件替代已有输入控件。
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
| 语义色 neutral | `#605E5C` | `#A0A0A0` | 中性说明文字 |
| 滚动条滑块 | 黑色 27% | 白色 24% | 滚动时短暂出现的细滑块 |
| 强调色 orange | `#f98524` | 同左 | 默认主题色：选中条、主按钮、开关、CLI Rich 强调色 |
| 强调色 blue | `#0067c0` | 同左 | 可选主题色 |
| 强调色 system | 读系统强调色 | 同左 | “跟随系统”时使用，取不到回落 `#0078d4` |

浅色卡片为 70% 白压在灰底上，描边 6% 黑负责收边；深色填充几乎透明，靠 10% 黑描边分层。语义色只用于文字与图标，不给背景上色。

### 落点

- `Gui/Theme.py` 提供 `card_fill()`、`card_stroke()`、`window_background(dark=None)`、`tone_color(tone)` 和 `scroll_colors()`。
- `Gui/Widgets/Common.py` 的 `FluentCard` 统一设置 `SURFACE_CORNER_RADIUS`，在 `paintEvent` 绘制填充与描边。`SectionCard`、`ShortcutCard`、`ActionCard` 继承它。对话框用 `FluentDialog`。
- 浮出层圆角覆盖到 `OVERLAY_CORNER_RADIUS`：菜单用 `round_menu()` 把 9 像素改成 8（`FluentComboBox`、托盘菜单创建后调用）；对话框沿用组件库默认样式。`ToolTip` 保留组件库 4 像素；描边与阴影仍由组件库绘制。
- `table_widget()` 安装 `ResizableHeader`，列边界两侧各 6 像素均可拖动。数据列避免使用 `Stretch`，文件树首列除外。默认让末列填满剩余宽度，日志表改由内容列填满。
- 状态文字颜色走 `tone_color()`，滚动条走 `scroll_colors()`，不写 `#c42b1c` 等字面量；状态圆点与文字使用同一 `tone`。
- `WindowService.apply_theme_accent` 把 `accent_color(accent)` 的结果交给 `setThemeColor`。选项顺序为跟随系统、默认（橙色）、蓝色，保存在 `NeoJiYuTrainer.ini` 的 `[Gui] ThemeAccent`。
- `system_accent_color()` 先读 `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Accent` 的 `AccentColorMenu`（ABGR），再试 `DWM\AccentColor`。两者都不可用时回退到 `#0078d4`。
- 云母与亚克力材质开启时窗口必须全透明，只有实色材质使用窗口底色；`MainWindow._normalBackgroundColor` 按材质返回底色，`apply_window_material` 委托 `WindowService` 统一应用材质。
