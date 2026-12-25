# 界面规范

[返回首页](../../README.md) 丨 [代码风格](Style.md) 丨 [项目结构](Structure.md) 丨 [GUI 使用说明](../Usage/Gui.md)

组件库资料与 WinUI 3 对齐的视觉常量。界面数值以 `NeoJiYuTrainerUI/Gui/Theme.py`、`Gui/Window/Data.py` 与 `Gui/Widgets/Page.py` 的常量为准；新增控件或调整样式时先复用常量，不在页面里写字面量。

## 组件库资料

界面组件来自 `qfluentwidgets`（PySide6 分支）。只在新增或改动组件用法时查证；调整布局参数、文案或已有控件不必重新翻文档：

- [QFluidWidgets 文档](https://qfluentwidgets.com/)
- [PySide6 分支源码](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6)
- [PySide6 示例](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6/examples)

以 PySide6 分支与本项目安装的 `PySide6-Fluent-Widgets` 为准，不套用 PyQt5/PyQt6 示例。文档、示例与本地版本冲突时，先导入、读源码或写最小测试验证。窗口材质统一走 `Gui/WindowEffect.py`（基于组件库 `windowEffect`，通过 ctypes 调用 DWM 接口），不在页面里自行调用 Win32 材质 API。

## 界面视觉规范

### 三档圆角

| 令牌 | 值 | 用在哪 |
| --- | --- | --- |
| `ControlCornerRadius` | 4 | 控件与列表底衬：按钮、输入框、下拉框、表格、树 |
| `SurfaceCornerRadius` | 8 | 大容器：页面卡片、快捷入口与功能入口卡片 |
| `OverlayCornerRadius` | 8 | 浮出层：对话框、弹出菜单（含下拉框菜单、托盘菜单） |

依据 Windows 11 WinUI 3 几何资源与 Fluent 2 形状：WinUI 只有 4 与 8 两档（`Control` 给页内控件，`Overlay` 给顶层容器，`ToolTip` 保留 4 像素是明确例外）；卡片使用 8 像素，内部表格与树仍用 4 像素，使用方把 `SectionCard` 边距设为 0 时（如铺满卡片的表格），表格圆角传 `SURFACE_CORNER_RADIUS`，避免两层弧线叠加。常量在 `Theme.py` 的 `CONTROL_CORNER_RADIUS`、`SURFACE_CORNER_RADIUS`、`OVERLAY_CORNER_RADIUS`。

### 页面骨架

带顶部导航的容器页（重放攻击、课堂助手）自上而下为“组标题 → 导航栏 → 子页面卡片”：

| 位置 | 值 | 依据 |
| --- | --- | --- |
| 组标题顶部留白 | 24 | 与普通页 `Page` 上边距一致 |
| 组标题到导航项文字 | 16 | WinUI 控件与标头间距 |
| 选中指示条到卡片 | 24 | WinUI 内容区域间距 |

标题与导航同属页头、导航与内容分属两级，按 8:12 排成 2:3；导航项自带上下 10 像素内边距，布局只补 6 像素。参见[内容布局和间距](https://learn.microsoft.com/windows/apps/design/style/spacing)。

顶部导航栏使用 `Pivot`：

| 项 | 值 | 说明 |
| --- | --- | --- |
| 导航项字号 | 14（`NAV_ITEM_PIXELS`） | 与卡片正文 `BodyLabel` 同号，比组标题 `SubtitleLabel` 的 20 小一档 |
| 选中指示条 | 16×3，下缘留 4 | `PivotHeaderItem` 模板的 `SelectedPipe`（`setIndicatorLength(16)`） |
| 导航栏宽度 | 自身 `sizeHint` | `addWidget(pivot, 0, Qt.AlignLeft)`；不另加 `addStretch()` 平分多余宽度 |

### 窗口尺寸

| 项 | 值 | 依据 |
| --- | --- | --- |
| 默认窗口 | 1024×768（`WINDOW_DEFAULT_WIDTH`、`WINDOW_DEFAULT_HEIGHT`） | WinUI 3 空白模板的默认主窗口尺寸（4:3），比 16:9 更窄 |
| 最小窗口 | 960×640（`WINDOW_MIN_WIDTH`、`WINDOW_MIN_HEIGHT`） | 现有页面布局能完整容纳的最小尺寸，离线布局测试按此校验 |

WinUI 3 空白模板未显式设置窗口尺寸时默认约 1024×768（[winappCli WinUI 3 design guidance](https://github.com/microsoft/winappCli/blob/main/plugins/winui/agent-plugin/skills/winui-design/SKILL.md)）；窗口大小可由 `AppWindow.Resize` 显式设置（[Manage app windows](https://learn.microsoft.com/en-us/windows/apps/develop/ui/manage-app-windows)）。本项目直接采用空白模板的默认尺寸 1024×768，不再使用偏宽的 16:9；该尺寸比 16:9 更窄，适合侧边导航加内容卡片的桌面工具。WinUI Gallery 也建议启动窗口不要过大（[WinUI-Gallery #1606](https://github.com/microsoft/WinUI-Gallery/issues/1606)）。默认与最小尺寸常量都在 `Gui/Window/Data.py`，首次显示与“清除数据”重置都从这里取值；有窗口位置记录时优先恢复记录，没有记录或记录损坏时才使用默认尺寸，并按当前屏幕可用区域收窄、居中。

### 信息按钮

- 所有说明入口统一用 `info_button()` 的 ⓘ 图标，放在所在标题行或卡片头部的最右端（`addStretch()` 之后），不紧跟标题靠左；同一行还有状态文字或工具按钮时，ⓘ 位于最右侧。
- 页面标题行用 `page_heading()` 的右侧操作区放 ⓘ；卡片标题行用 `card_heading()`（传入说明时自动把 ⓘ 放到卡片头部右端，整体加入卡片，不用 `addLayout`）；列表控件行（如文件传送的“待传送文件”）把 ⓘ 放在该行工具按钮之后。
- 解释收进 `info_button()` 的悬停提示，同一处只留一句常读提示。依据 Windows 11 设置卡片（`SettingsCard`）把动作与帮助控件对齐到卡片右侧的布局惯例，以及 WinUI 3 卡片头部“标题在左、操作在右”的布局：[Guidelines for app settings](https://learn.microsoft.com/en-us/windows/apps/design/app-settings/guidelines-for-app-settings)、[SettingsCard](https://learn.microsoft.com/en-us/dotnet/communitytoolkit/windows/settingscontrols/settingscard)。

### 侧边导航

左侧 `SidebarPanel` 与右侧内容区共用顶部基线，返回与菜单按钮叠在面板左上角，图标与标题排在按钮右侧；侧边栏收展不改变按钮与标题栏位置，页面路由变化时按返回按钮显隐切换菜单与标题栏横向位置：

| 项 | 值 | 依据 |
| --- | --- | --- |
| 导航首项顶边 | 内容区顶边 + 5 | WinUI `NavigationViewPaneContentGridMargin` 上 3 + `NavigationViewItemButtonMargin` 上 2 |
| 侧边栏顶部留白 | 47（`SIDEBAR_HEADER_INSET`） | 面板内容从第 6 像素开始，加 47 后首项落在内容区顶边下 5 像素 |
| 收起宽度 | 48（`SIDEBAR_COLLAPSED_WIDTH`） | 与图标栏同宽，动画与窄窗口自动收起都收敛到此值 |
| 顶部按钮位置 | 面板左上角 (5, 6)（`SIDEBAR_BUTTON_INSET`、`SIDEBAR_BUTTON_TOP`） | 与 WinUI 面板头部工具按钮内缩一致 |
| 顶部按钮 | 40×36（`SIDEBAR_BUTTON_WIDTH`、`SIDEBAR_BUTTON_HEIGHT`） | 返回与菜单各占一格：首页只显示菜单占左槽；子页面显示返回并把菜单移到右槽 |
| 标题栏左缘 | 46（`TITLE_BAR_OFFSET`） | 组件库固定值，项目不改 |
| 图标与标题左缘 | 首页 52、子页面 92 | 标题栏留出按钮右侧 6 像素；子页面显示返回后，菜单与标题栏内容一起右移一个按钮宽 |

两个按钮由 `SidebarPanel._install_tools` 建成窗口顶层浮层，不参与面板与标题栏布局，因此不会被面板宽度排队或覆盖；浮层需在 `showEvent`/`hideEvent` 同步显隐，并保持抬到最上层。窗口宽度低于 `minimumExpandWidth` 时展开的侧边栏浮在窗口上（`MENU`，接口宽度收到 48），超过时贴边展开（`EXPAND`）。组件库只在 `EXPAND`/`COMPACT` 间自动往返，`SidebarPanel.eventFilter` 在变宽到阈值以上时调用 `expand(useAni=False)` 把浮出切换为贴边展开，排在本轮尺寸事件之后执行。导航首项下沉量加在 `topLayout` 上边距；改数值时同步 `Gui/Window/Data.py` 常量，不在 `Sidebar.py` 另写一份。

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

- 常量与取值函数集中在 `NeoJiYuTrainerUI/Gui/Theme.py`：`card_fill()`、`card_stroke()`、`window_background(dark=None)`、`tone_color(tone)`（`ok`/`warning`/`error`/`neutral`）、`scroll_colors()`。
- 卡片统一继承 `FluentCard`（在 `Gui/Widgets/Common.py` 用 `paintEvent` 画填充与描边），不直接用 `SimpleCardWidget`；对话框统一用 `FluentDialog`（组件库 `Dialog` 的轻封装），不直接用 `Dialog`。卡片圆角由 `FluentCard.__init__` 统一设为 `SURFACE_CORNER_RADIUS`，`SectionCard`、`ShortcutCard`、`ActionCard` 继承即可。
- 浮出层圆角覆盖到 `OVERLAY_CORNER_RADIUS`：菜单用 `round_menu()` 把 9 像素改成 8（`FluentComboBox`、托盘菜单创建后调用）；对话框沿用组件库默认样式。`ToolTip` 保留组件库 4 像素；描边与阴影仍由组件库绘制。
- 数据表格表头统一由 `table_widget()` 安装 `ResizableHeader`：列边界两侧各 6 像素都可拖动并显示左右拖动光标；表格不直接用 `QHeaderView`，数据列不设 `Stretch`（文件树首列例外），末列默认跟随剩余宽度（日志表以内容列自适应为例外）。
- 状态文字颜色走 `tone_color()`，滚动条走 `scroll_colors()`，不写 `#c42b1c` 等字面量；状态圆点与文字使用同一 `tone`。
- 页面标题用 `page_heading()`，卡片标题用 `card_heading()`（传入说明时标题行最右端带 ⓘ，整体加入卡片，不用 `addLayout`）；所有 ⓘ 信息按钮统一右端对齐，见[信息按钮](#信息按钮)；解释收进 `info_button()` 的悬停提示，同一处只留一句常读提示。
- 强调色走 `accent_color(accent)`，由 `WindowService.apply_theme_accent` 调组件库 `setThemeColor`；`system_accent_color()` 读取 `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Accent` 的 `AccentColorMenu`（ABGR），读不到再试 `DWM\AccentColor`，最后回落 `#0078d4`。选择存 `NeoJiYuTrainer.ini` 的 `[Gui] ThemeAccent`，默认橙色；选项菜单顺序为跟随系统、默认（橙色）、蓝色。
- 云母与亚克力材质开启时窗口必须全透明，只有实色材质使用窗口底色；`MainWindow._normalBackgroundColor` 按材质返回底色，`apply_window_material` 委托 `WindowService` 统一应用材质。
