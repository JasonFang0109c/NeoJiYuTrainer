# SPDX-License-Identifier: GPL-3.0-or-later
"""WindowService 的界面协调逻辑。"""

import base64
import contextlib
import struct

from PySide6.QtCore import (
    QByteArray,
    QPointF,
    QRectF,
    Qt,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    fontStyleSheet,
    getFont,
    isDarkTheme,
    qconfig,
    setTheme,
    setThemeColor,
)
from qframelesswindow.titlebar.title_bar_buttons import (
    CloseButton,
    MaximizeButton,
    MinimizeButton,
)
from qframelesswindow.utils import toggleMaxState

from NeoJiYuTrainer.Features.Settings.Data import (
    ACCENT_SYSTEM,
    CLOSE_BEHAVIOR_SETTINGS_KEY,
    DEFAULT_CLOSE_BEHAVIOR,
    FIRST_CLOSE_PROMPT_SETTINGS_KEY,
    MATERIAL_ACRYLIC,
    MATERIAL_SOLID,
    MICA_SETTINGS_KEY,
    THEME_ACCENT_LABELS,
    THEME_ACCENT_SETTINGS_KEY,
    WINDOW_GEOMETRY_SETTINGS_KEY,
    WINDOW_MATERIAL_LABELS,
    WINDOW_MATERIAL_SETTINGS_KEY,
    WINDOW_MATERIALS,
    is_known_theme_accent,
    normalize_close_behavior,
    normalize_switch,
    normalize_theme_accent,
    normalize_window_material,
    window_material_available,
)
from NeoJiYuTrainer.Shared.Settings import STATUS_NO_ERROR
from NeoJiYuTrainerUI.Gui.Theme import (
    CAPTION_FONT_PIXELS,
    accent_color,
    qss_text_color,
    window_background,
)
from NeoJiYuTrainerUI.Gui.WindowEffect import apply_acrylic, apply_mica, clear_material

# 组件库标题栏按钮按 46×32 绘制图标；标题栏高 48 时只把背景铺满，
# 图标仍按 32 像素高在按钮内垂直居中绘制，不能拉伸或顶到上方。
_CAPTION_ICON_HEIGHT = 32


def _draw_caption_background(painter, button):
    """按按钮当前状态把标题栏按钮背景铺满整个按钮矩形。"""
    _, background = button._getColors()
    painter.setBrush(background)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRect(button.rect())


class _CaptionMinimizeButton(MinimizeButton):
    """最小化按钮：背景铺满标题栏，图标按原 32 像素高居中。"""

    def paintEvent(self, event):
        painter = QPainter(self)
        color, _ = self._getColors()
        _draw_caption_background(painter, self)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(color, 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        x = (self.width() - 10) // 2
        y = (self.height() - _CAPTION_ICON_HEIGHT) // 2 + 16
        painter.drawLine(x, y, x + 10, y)


class _CaptionMaximizeButton(MaximizeButton):
    """最大化按钮：背景铺满标题栏，图标按原 32 像素高居中。"""

    def paintEvent(self, event):
        painter = QPainter(self)
        color, _ = self._getColors()
        _draw_caption_background(painter, self)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(color, 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        ratio = self.devicePixelRatioF()
        offset = (self.height() - _CAPTION_ICON_HEIGHT) / 2
        painter.scale(1 / ratio, 1 / ratio)
        if not self._isMax:
            painter.drawRect(
                int(18 * ratio),
                int((11 + offset) * ratio),
                int(10 * ratio),
                int(10 * ratio),
            )
        else:
            y0 = (13 + offset) * ratio
            painter.drawRect(int(18 * ratio), int(y0), int(8 * ratio), int(8 * ratio))
            x0 = int(18 * ratio) + int(2 * ratio)
            dw = int(2 * ratio)
            path = QPainterPath(QPointF(x0, y0))
            path.lineTo(x0, y0 - dw)
            path.lineTo(x0 + 8 * ratio, y0 - dw)
            path.lineTo(x0 + 8 * ratio, y0 - dw + 8 * ratio)
            path.lineTo(x0 + 8 * ratio - dw, y0 - dw + 8 * ratio)
            painter.drawPath(path)


class _CaptionCloseButton(CloseButton):
    """关闭按钮：背景铺满标题栏，关闭图标按原 46×32 区域居中。"""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        color, _ = self._getColors()
        _draw_caption_background(painter, self)
        stroke_color = color.name()
        path_nodes = self._svgDom.elementsByTagName("path")
        for index in range(path_nodes.length()):
            path_nodes.at(index).toElement().setAttribute("stroke", stroke_color)
        renderer = QSvgRenderer(self._svgDom.toByteArray())
        offset = (self.height() - _CAPTION_ICON_HEIGHT) / 2
        renderer.render(painter, QRectF(0, offset, self.width(), _CAPTION_ICON_HEIGHT))


class WindowService:
    """组织同一职责的界面操作，保留窗口作为 Qt 信号接收者。"""

    def __init__(self, window):
        self.window = window
        self._watched_screen = None

    def configure_title_bar(self):
        """让标题栏按钮背景铺满高度、图标保持居中，并修正标题文字样式。"""
        bar = self.window.titleBar
        self._install_caption_buttons(bar)
        bar.buttonLayout.setContentsMargins(0, 0, 0, 0)
        # 组件库标题栏的 QSS 把 CaptionLabel 覆盖成 13px，需要用自己的样式
        # 拉回 WinUI Caption 12px 与主文字色；主题切换后由主窗口重新应用。
        self.refresh_title_bar()

    def _install_caption_buttons(self, bar):
        """把组件库按钮换成只扩展背景高度、图标不拉伸的标题栏按钮。"""
        window = self.window
        for old in (bar.minBtn, bar.maxBtn, bar.closeBtn):
            bar.buttonLayout.removeWidget(old)
            old.hide()
            old.setParent(None)
            old.deleteLater()
        bar.minBtn = _CaptionMinimizeButton(bar)
        bar.maxBtn = _CaptionMaximizeButton(bar)
        bar.closeBtn = _CaptionCloseButton(bar)
        bar.minBtn.clicked.connect(window.showMinimized)
        bar.maxBtn.clicked.connect(lambda _checked=False: toggleMaxState(window))
        bar.closeBtn.clicked.connect(window.close)
        bar.maxBtn.setMaxState(window.isMaximized())
        for button in (bar.minBtn, bar.maxBtn, bar.closeBtn):
            button.setFixedHeight(bar.height())
            bar.buttonLayout.addWidget(button)

    def refresh_title_bar(self):
        """按当前主题写入标题栏标题的 12px Caption 字体与主文字色。"""
        label = getattr(getattr(self.window, "titleBar", None), "titleLabel", None)
        if label is None:
            return
        font = fontStyleSheet(getFont(CAPTION_FONT_PIXELS))
        label.setStyleSheet(
            "QLabel#titleLabel { %s; color: %s; }" % (font, qss_text_color("primary"))
        )

    def watch_screen_geometry(self):
        """跟随当前屏幕的可用区域变化，任务栏移动后重新夹取窗口。

        Windows 11 26H2 允许运行时切换小任务栏、移动任务栏或改变缩放；
        窗口只在启动时夹取的话，底部按钮可能被任务栏挡住。
        """
        window = self.window
        screen = window.screen() or QApplication.primaryScreen()
        if screen is None or screen is self._watched_screen:
            return
        previous = self._watched_screen
        if previous is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                previous.availableGeometryChanged.disconnect(
                    self._on_screen_geometry_changed
                )
        screen.availableGeometryChanged.connect(self._on_screen_geometry_changed)
        self._watched_screen = screen

    def stop_watching_screen(self):
        """窗口关闭后断开屏幕几何信号，避免已销毁窗口继续收到回调。"""
        screen, self._watched_screen = self._watched_screen, None
        if screen is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                screen.availableGeometryChanged.disconnect(
                    self._on_screen_geometry_changed
                )

    def _on_screen_geometry_changed(self, _geometry):
        """屏幕可用区域变化后重新夹取，并继续跟随新屏幕。"""
        window = self.window
        if getattr(window, "_navigation_closed", False):
            self.stop_watching_screen()
            return
        self._clamp_to_screen()
        self.watch_screen_geometry()

    def _load_close_behavior(self):
        """读取关闭行为配置，配置损坏时回落默认值并记录原因。"""
        window = self.window
        window._close_behavior_error = ""
        raw = window.settings.value(CLOSE_BEHAVIOR_SETTINGS_KEY, DEFAULT_CLOSE_BEHAVIOR)
        try:
            return normalize_close_behavior(raw)
        except ValueError:
            window._close_behavior_error = "关闭窗口行为配置无效，已恢复默认托盘模式"
            return DEFAULT_CLOSE_BEHAVIOR

    def _load_first_close_prompt_shown(self):
        window = self.window
        return normalize_switch(
            window.settings.value(FIRST_CLOSE_PROMPT_SETTINGS_KEY, False), False
        )

    def _load_window_material(self):
        """读取窗口材质，配置缺失时用旧版背景模糊开关换算。"""
        window = self.window
        raw = window.settings.value(WINDOW_MATERIAL_SETTINGS_KEY, None)
        legacy_raw = window.settings.value(MICA_SETTINGS_KEY, None)
        legacy = normalize_switch(legacy_raw, None)
        material = normalize_window_material(raw, legacy)
        if window_material_available(material):
            return material
        if raw is None and legacy_raw is None:
            # 空配置沿用默认材质；Windows 10 没有云母与亚克力时静默回退纯色，
            # 不算配置错误，避免每次启动都报“已保存材质不受支持”。
            window.logs.debug(
                "设置",
                "当前系统不支持默认窗口材质，已回退纯色",
                "材质：%s" % material,
            )
        else:
            window.logs.warning(
                "设置",
                "当前系统不支持已保存的窗口材质，已回退纯色",
                "材质：%s" % material,
            )
        return MATERIAL_SOLID

    def _load_theme_accent(self):
        """读取主题色设置，配置缺失或无法识别时用默认橙色。"""
        window = self.window
        raw = window.settings.value(THEME_ACCENT_SETTINGS_KEY, None)
        normalized = normalize_theme_accent(raw)
        if raw is not None and not is_known_theme_accent(raw):
            window.logs.warning(
                "设置",
                "主题色配置无法识别，已回退默认",
                "原值：%r；默认：%s" % (raw, normalized),
            )
        return normalized

    def prepare_theme_accent(self, accent):
        """在页面构造前应用主题色，避免页面建好后再逐个重绘。

        Args:
            accent: 设置里保存的主题色标识。
        """
        window = self.window
        window.system_accent_color = accent_color(accent)
        setThemeColor(window.system_accent_color, lazy=True)

    def apply_theme_accent(self, accent):
        """把主题色交给组件库并重绘页面。

        选中态、指示条与链接色都在控件绘制时取 ``themeColor()``，改完颜色
        必须重绘，否则要等下一次悬停或切页才刷新。

        Args:
            accent: ``THEME_ACCENTS`` 中的主题色标识。
        """
        window = self.window
        color = accent_color(accent)
        window.system_accent_color = color
        if QColor(qconfig.themeColor.value) == color:
            return
        # lazy 只推迟不可见页面，当前可见控件仍立即换肤。
        setThemeColor(color, lazy=True)
        for page in window.pages.values():
            page.update()
        window.update()

    def set_theme_accent(self, accent):
        """保存主题色并立即生效，写盘失败时回滚。

        Args:
            accent: 设置页选中的主题色标识。
        """
        window = self.window
        target = normalize_theme_accent(accent)
        previous = window.theme_accent
        window.theme_accent = target
        self.apply_theme_accent(target)
        window.pages["settings"].set_theme_accent(target)
        window.settings.set_value(THEME_ACCENT_SETTINGS_KEY, target)
        window.settings.sync()
        if window.settings.status() != STATUS_NO_ERROR:
            window.logs.error(
                "设置",
                "主题色保存失败",
                "设置文件：%s；原因：%s"
                % (window.settings.file_name(), window.settings.message or "写入失败"),
            )
            window.theme_accent = previous
            self.apply_theme_accent(previous)
            window.pages["settings"].set_theme_accent(previous)
            window._notify("设置保存失败", "无法写入设置文件", "错误")
            return
        window.logs.info(
            "设置", "主题色已更新", "主题色：%s" % THEME_ACCENT_LABELS[target]
        )

    def refresh_system_accent(self):
        """跟随系统时，系统强调色变了就重新应用一次。

        注册表没有变更通知，只在窗口重新激活时比对一次颜色，代价很小。
        """
        window = self.window
        if window.theme_accent != ACCENT_SYSTEM:
            return
        color = accent_color(ACCENT_SYSTEM)
        if color == window.system_accent_color:
            return
        window.logs.info(
            "设置", "系统强调色变化，已重新应用主题色", "颜色：%s" % color.name()
        )
        self.apply_theme_accent(ACCENT_SYSTEM)

    def apply_window_material(self, material):
        """按材质切换窗口背景效果。

        Args:
            material: ``WINDOW_MATERIALS`` 中的材质标识。

        Note:
            云母与亚克力都调用组件自带的 ``windowEffect``：云母走
            ``setMicaEffect``，亚克力走 ``setAcrylicEffect`` 配合窗口玻璃区域。
            纯色则彻底清掉系统效果并把背景刷回不透明色。
        """
        window = self.window
        material = normalize_window_material(material)
        if not window_material_available(material):
            # 启动路径可能带着旧配置里的 mica/acrylic 进来，统一回退纯色，
            # 避免 Windows 10 上把背景刷成透明却没有实际材质。
            material = MATERIAL_SOLID
        window.window_material = material
        dark_theme = isDarkTheme()
        # 主题切换会启动一段底色动画，动画终点按切换前的材质计算，可能在
        # 这里设好底色之后又把窗口刷回透明，必须先停掉再改色。
        window.backgroundColorAni.stop()
        # 云母与亚克力互斥，先统一关掉库的云母开关，避免系统 backdrop 叠在亚克力上。
        window.setMicaEffectEnabled(False)
        if material == MATERIAL_SOLID:
            clear_material(window)
            # 库关闭材质后不会恢复底色，这里自己刷回不透明，否则窗口全透明。
            window.setBackgroundColor(window_background(dark_theme))
            return
        # 库只在部分系统上把背景刷成透明，自己刷一遍，否则材质被底色盖住。
        window.setBackgroundColor(QColor(0, 0, 0, 0))
        if material == MATERIAL_ACRYLIC:
            applied = apply_acrylic(window, dark_theme)
        else:
            applied = apply_mica(window, dark_theme)
        if applied is False:
            window.logs.warning(
                "设置",
                "应用窗口材质失败，已回退纯色背景",
                "材质：%s；深色：%s" % (material, dark_theme),
            )
            clear_material(window)
            window.setBackgroundColor(window_background(dark_theme))
            window.window_material = MATERIAL_SOLID

    def _restore_window_geometry(self):
        """恢复上次退出时的窗口位置与大小，越界时夹回当前屏幕。"""
        window = self.window
        raw = window.settings.value(WINDOW_GEOMETRY_SETTINGS_KEY, "")
        if not isinstance(raw, str) or not raw.strip():
            window.logs.debug("应用", "没有可恢复的窗口位置，使用默认大小")
            # 默认 1024×768（WinUI 3 空白模板尺寸）在 150% 缩放的 1080p
            # 屏幕上可能高于工作区，先按屏幕收窄再居中，避免首次启动底部按钮
            # 落在屏幕外。
            window._clamp_to_screen()
            window._center_on_screen()
            return
        try:
            stored = QByteArray(base64.b64decode(raw.encode("ascii"), validate=True))
        except ValueError, UnicodeEncodeError:
            window.logs.warning("设置", "窗口位置记录已损坏，使用默认大小")
            window._clamp_to_screen()
            window._center_on_screen()
            return
        if not window.restoreGeometry(stored):
            adjusted = self._geometry_for_current_screen(stored)
            if adjusted is None or not window.restoreGeometry(adjusted):
                window.logs.warning("设置", "窗口位置恢复失败，使用默认大小")
                window._clamp_to_screen()
                window._center_on_screen()
                return
            window.logs.debug("应用", "已按当前屏幕宽度恢复窗口位置")
        window._clamp_to_screen()
        window.logs.debug(
            "应用",
            "已恢复窗口位置",
            "位置：%s；大小：%sx%s"
            % (window.pos().toTuple(), window.width(), window.height()),
        )

    def _geometry_for_current_screen(self, stored):
        """Qt 会拒绝屏幕宽度变化超过 25% 的旧记录；改写记录的屏幕宽度后重试。"""
        screen = self.window.screen() or QApplication.primaryScreen()
        if screen is None:
            return None
        data = bytes(stored)
        width = screen.geometry().width()
        if (
            width <= 0
            or len(data) < 50
            or data[:4] != b"\x01\xd9\xd0\xcb"
            or struct.unpack_from(">H", data, 4)[0] < 2
        ):
            return None
        adjusted = bytearray(data)
        adjusted[46:50] = struct.pack(">i", int(width))
        return QByteArray(bytes(adjusted))

    def _clamp_to_screen(self):
        """把窗口夹回当前屏幕可用区域，并在需要时收窄宽高。"""
        window = self.window
        screen = window.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry()
        width = min(window.width(), bounds.width())
        height = min(window.height(), bounds.height())
        if (width, height) != (window.width(), window.height()):
            window.resize(width, height)
            window.logs.debug(
                "应用",
                "窗口尺寸超出屏幕，已收窄",
                "屏幕：%sx%s；窗口：%sx%s"
                % (bounds.width(), bounds.height(), width, height),
            )
        frame = window.frameGeometry()
        left = max(bounds.left(), min(frame.left(), bounds.right() - frame.width() + 1))
        top = max(bounds.top(), min(frame.top(), bounds.bottom() - frame.height() + 1))
        if (left, top) != (frame.left(), frame.top()):
            window.move(left, top)

    def _center_on_screen(self):
        """把窗口放到当前屏幕中央，用于恢复默认布局。"""
        window = self.window
        screen = window.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry()
        window.move(
            bounds.center().x() - window.width() // 2,
            bounds.center().y() - window.height() // 2,
        )

    def _save_window_geometry(self):
        """把当前窗口位置与大小写入设置文件。"""
        window = self.window
        # 最小化状态下的几何是任务栏图标位置，写进去会让下次启动出现在角落。
        if window.isMinimized():
            return
        window.settings.set_value(
            WINDOW_GEOMETRY_SETTINGS_KEY,
            base64.b64encode(bytes(window.saveGeometry())).decode("ascii"),
        )
        window.settings.sync()
        if window.settings.status() != STATUS_NO_ERROR:
            window.logs.warning(
                "设置",
                "窗口位置保存失败",
                "设置文件：%s；原因：%s"
                % (window.settings.file_name(), window.settings.message or "写入失败"),
            )

    def set_theme(self, theme):
        """切换界面主题；主题不写入配置文件，下次启动仍用浅色。

        Args:
            theme: ``Theme`` 枚举值，来自设置页的下拉框。
        """
        window = self.window
        if theme == qconfig.themeMode.value:
            return
        # 深浅主题只改颜色不改尺寸，组件库的 lazy 模式会让隐藏页在首次绘制前补齐。
        setTheme(theme, save=False, lazy=True)
        window.logs.info("应用", "界面主题已切换", "主题：%s" % theme)

    def set_window_material(self, material):
        """保存窗口材质并立即生效，写盘失败时回滚到原材质。

        Args:
            material: 设置页下拉框选中的材质标识。
        """
        window = self.window
        text = str(material or "").strip().casefold()
        if not any(
            text in (item, WINDOW_MATERIAL_LABELS[item].casefold())
            for item in WINDOW_MATERIALS
        ):
            window.logs.warning(
                "设置", "窗口材质值无效，已忽略改动", "输入：%r" % (material,)
            )
            return
        target = normalize_window_material(material)
        if not window_material_available(target):
            window.logs.warning("设置", "当前系统不支持该窗口材质，已忽略改动")
            window.pages["settings"].set_window_material(window.window_material)
            return
        previous = window.window_material
        window.window_material = target
        window.apply_window_material(target)
        if window.window_material != target:
            # 系统调用失败时 apply_window_material 已回退纯色；把回退结果
            # 写进设置并同步下拉框，避免界面仍显示失效材质或下次启动重复失败。
            window.settings.set_value(
                WINDOW_MATERIAL_SETTINGS_KEY, window.window_material
            )
            window.settings.sync()
            window.pages["settings"].set_window_material(window.window_material)
            window.logs.error(
                "设置",
                "窗口材质应用失败，已回退纯色",
                "原材质：%s；目标：%s" % (previous, target),
            )
            window._notify("设置", "无法应用所选窗口材质，已回退纯色", "错误")
            return
        window.settings.set_value(WINDOW_MATERIAL_SETTINGS_KEY, target)
        window.settings.sync()
        if window.settings.status() != STATUS_NO_ERROR:
            window.logs.error(
                "设置",
                "窗口材质保存失败",
                "设置文件：%s；原因：%s"
                % (window.settings.file_name(), window.settings.message or "写入失败"),
            )
            window.window_material = previous
            window.apply_window_material(previous)
            window.pages["settings"].set_window_material(previous)
            window._notify("设置保存失败", "无法写入设置文件", "错误")
            return
        window.logs.info(
            "设置",
            "窗口材质已更新",
            "材质：%s" % WINDOW_MATERIAL_LABELS[target],
        )

    def set_close_behavior(self, behavior):
        """保存关闭窗口行为，写盘失败时回滚到原行为。

        Args:
            behavior: 待保存的行为值，非法值会被拒绝并提示用户。
        """
        window = self.window
        try:
            normalized = normalize_close_behavior(behavior)
        except ValueError as error:
            window.logs.error(
                "设置", "关闭窗口行为保存失败", "输入：%s；异常：%s" % (behavior, error)
            )
            window._notify("设置保存失败", str(error), "错误")
            return False
        previous = window.close_behavior
        window.close_behavior = normalized
        window.settings.set_value(CLOSE_BEHAVIOR_SETTINGS_KEY, normalized)
        window.settings.sync()
        if window.settings.status() != STATUS_NO_ERROR:
            window.logs.error(
                "设置",
                "关闭窗口行为保存失败",
                "设置文件：%s；原因：%s"
                % (window.settings.file_name(), window.settings.message or "写入失败"),
            )
            window.close_behavior = previous
            window.pages["settings"].set_close_behavior(previous)
            window._notify("设置保存失败", "无法写入设置文件", "错误")
            return False
        window.logs.info(
            "设置",
            "关闭窗口行为已更新",
            "原行为：%s；新行为：%s" % (previous, normalized),
        )
        return True
