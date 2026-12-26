# SPDX-License-Identifier: GPL-3.0-or-later
"""侧边导航：一级入口、面板宽度动画与标题栏顶部按钮。"""

import contextlib

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QSize,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import (
    NavigationDisplayMode,
    NavigationItemPosition,
    NavigationPanel,
    NavigationTreeWidget,
)
from qfluentwidgets.components.navigation.navigation_widget import NavigationWidget

from NeoJiYuTrainerUI.Gui.Theme import apply_text_color
from NeoJiYuTrainerUI.Gui.Window.Data import (
    SIDEBAR_BUTTON_HEIGHT,
    SIDEBAR_BUTTON_INSET,
    SIDEBAR_BUTTON_TOP,
    SIDEBAR_BUTTON_WIDTH,
    SIDEBAR_COLLAPSED_WIDTH,
    SIDEBAR_HEADER_INSET,
    TITLE_BAR_MARGIN,
)


class SidebarTreeWidget(NavigationTreeWidget):
    """保留分组选择，同时在图标模式下彻底隐藏后代节点。"""

    expansionChanged = Signal(bool)

    # 与组件库的导航项同尺寸：收起时正方形图标块，展开时撑满面板。
    ITEM_HEIGHT = 36
    COMPACT_WIDTH = 40

    def setExpanded(self, isExpanded, ani=False):
        """设置分组状态；树节点即时布局，避免尺寸动画与面板动画竞争。

        ``ani`` 只用于兼容组件库的调用签名，本类始终即时布局。
        """
        changed = self.isExpanded != isExpanded
        self.isExpanded = isExpanded
        self.itemWidget.setExpanded(isExpanded)
        self._layout_tree()
        if changed:
            self.expansionChanged.emit(isExpanded)
            self.expanded.emit()

    def setCompacted(self, isCompacted):
        """切换显示模式，保留逻辑展开状态供下一次展开使用。"""
        NavigationWidget.setCompacted(self, isCompacted)
        self.itemWidget.setCompacted(isCompacted)
        # 后代节点由面板的 _setWidgetCompacted 统一遍历，这里只处理自身。
        self._layout_tree()

    def insertChild(self, index, child):
        super().insertChild(index, child)
        child.setCompacted(self.isCompacted)
        self._layout_tree()

    def setSelected(self, isSelected):
        """隐藏子项改变选择时同步刷新祖先的选中标记。"""
        super().setSelected(isSelected)
        parent = self.treeParent
        while parent is not None:
            parent.itemWidget.update()
            parent = parent.treeParent

    def clone(self):
        """图标模式的弹出菜单也使用同一套节点逻辑。"""
        root = type(self)(self._icon, self.text(), self.isSelectable, self.parent())
        root.nodeDepth = self.nodeDepth
        root.setSelected(self.isSelected)
        root.setTextColor(self.lightTextColor, self.darkTextColor)
        root.setIndicatorColor(
            self.itemWidget.lightIndicatorColor, self.itemWidget.darkIndicatorColor
        )
        root.clicked.connect(self.clicked)
        self.selectedChanged.connect(root.setSelected)
        for child in self.treeChildren:
            root.addChild(child.clone())
        root.setExpanded(self.isExpanded)
        return root

    def _layout_tree(self):
        height = self.ITEM_HEIGHT
        for child in self.treeChildren:
            visible = self.isExpanded and not self.isCompacted
            child.setVisible(visible)
            if visible:
                height += child.height() + self.vBoxLayout.spacing()
        width = self.COMPACT_WIDTH if self.isCompacted else self.EXPAND_WIDTH
        self.setFixedSize(width, height)
        self.vBoxLayout.invalidate()
        self.vBoxLayout.activate()
        self.update()
        if self.treeParent is not None:
            self.treeParent._layout_tree()

    def _onClicked(self, triggerByUser, clickArrow):
        # 叶节点只切换页面；库的默认实现还会给叶节点启动尺寸动画。
        if self.treeChildren and not self.isCompacted:
            self.setExpanded(not self.isExpanded)
        if not clickArrow or self.isCompacted:
            self.clicked.emit(triggerByUser)


class _SidebarChrome(QObject):
    """同步侧边栏按钮与标题栏内容的位置和层级。"""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.window = panel.window()
        self.tools = QWidget(self.window)
        self.return_visible = False
        self._raise_pending = False
        self._settle_pending = False

        panel.topLayout.removeWidget(panel.returnButton)
        panel.topLayout.removeWidget(panel.menuButton)
        for button in (panel.returnButton, panel.menuButton):
            button.setParent(self.tools)
            button.setFixedSize(SIDEBAR_BUTTON_WIDTH, SIDEBAR_BUTTON_HEIGHT)
        panel.topLayout.setContentsMargins(4, SIDEBAR_HEADER_INSET, 4, 0)
        panel.topLayout.setSpacing(4)
        self.set_return_visible(False)

    def set_return_visible(self, visible):
        """把返回键、菜单键与标题文字切换到对应的横向槽位。"""
        self.return_visible = bool(visible)
        panel = self.panel
        panel.returnButton.move(0, 0)
        menu_x = SIDEBAR_BUTTON_WIDTH if self.return_visible else 0
        panel.menuButton.move(menu_x, 0)

        # 首页只占一个按钮槽，保留标题栏其余区域用于拖动和双击最大化。
        slot_count = 2 if self.return_visible else 1
        self.tools.setGeometry(
            SIDEBAR_BUTTON_INSET,
            SIDEBAR_BUTTON_TOP,
            SIDEBAR_BUTTON_WIDTH * slot_count,
            SIDEBAR_BUTTON_HEIGHT,
        )
        # 子页面显示返回键时，菜单按钮与标题栏内容一起右移一个按钮宽度。
        title_bar = self.window.titleBar
        title_inset = TITLE_BAR_MARGIN + (
            SIDEBAR_BUTTON_WIDTH if self.return_visible else 0
        )
        title_bar.hBoxLayout.setContentsMargins(title_inset, 0, 0, 0)
        title_bar.hBoxLayout.activate()
        self.tools.raise_()

    def show_tools(self):
        self.tools.show()
        self.raise_later()

    def hide_tools(self):
        self.tools.hide()

    def raise_tools(self):
        self.tools.raise_()

    def raise_later(self):
        """在 FluentWindow 本轮标题栏 raise 后将导航按钮抬到最上层。"""
        if self._raise_pending:
            return
        self._raise_pending = True
        QTimer.singleShot(0, self._raise_safe)

    def settle_later(self):
        """窗口重排后重设按钮和标题栏位置。"""
        if self._settle_pending:
            return
        self._settle_pending = True
        QTimer.singleShot(0, self._settle_safe)

    def _raise_safe(self):
        self._raise_pending = False
        with contextlib.suppress(RuntimeError):
            self.tools.raise_()

    def _settle_safe(self):
        self._settle_pending = False
        with contextlib.suppress(RuntimeError):
            self.set_return_visible(self.return_visible)


class SidebarPanel(NavigationPanel):
    """管理侧边栏模式、树节点和宽度动画。"""

    expandedChanged = Signal(bool)
    layoutSettled = Signal()

    def __init__(self, parent):
        # 基类构造过程可能派发显示和尺寸事件。
        self._chrome = None
        self._expanded = False
        self._overlay_reflow_pending = False
        super().__init__(parent)
        self._chrome = _SidebarChrome(self)
        self.setIndicatorAnimationEnabled(False)
        # 只动画宽度，避免旧 geometry 动画覆盖窗口高度变化。
        self.expandAni.deleteLater()
        self.expandAni = QVariantAnimation(self)
        self.expandAni.setDuration(150)
        self.expandAni.setEasingCurve(QEasingCurve.OutQuad)
        self.expandAni.valueChanged.connect(self._set_width)
        self.expandAni.finished.connect(self._onExpandAniFinished)

    def showEvent(self, event):
        super().showEvent(event)
        if self._chrome is not None:
            self._chrome.show_tools()

    def hideEvent(self, event):
        if self._chrome is not None:
            self._chrome.hide_tools()
        super().hideEvent(event)

    def setReturnButtonVisible(self, isVisible):
        super().setReturnButtonVisible(isVisible)
        if self._chrome is not None:
            self._chrome.set_return_visible(isVisible)

    def insertItem(
        self,
        index,
        routeKey,
        icon,
        text,
        onClick=None,
        selectable=True,
        position=NavigationItemPosition.TOP,
        tooltip=None,
        parentRouteKey=None,
    ):
        if routeKey in self.items:
            return None
        widget = SidebarTreeWidget(icon, text, selectable, self)
        apply_text_color(widget, "primary")
        self.insertWidget(
            index, routeKey, widget, onClick, position, tooltip, parentRouteKey
        )
        return widget

    def expand(self, useAni=True):
        """从当前几何尺寸展开，立即恢复分组的可见性。"""
        self.expandAni.stop()
        changed = not self._expanded
        self._expanded = True
        self._stopIndicatorAnimation()
        self._setWidgetCompacted(False)
        self.expandAni.setProperty("expand", True)
        self.menuButton.setToolTip(self.tr("Close Navigation"))
        # 宽度阈值与窗口缩小时的自动收起阈值一致。
        inline = (
            self.window().width() >= self.minimumExpandWidth
            and not self.isMinimalEnabled
        ) or not self._isCollapsible
        self.displayMode = (
            NavigationDisplayMode.EXPAND if inline else NavigationDisplayMode.MENU
        )
        # 属性值没变时 setStyle 只会重复解析同一份 QSS。
        menu = not inline
        if bool(self.property("menu")) != menu:
            self.setProperty("menu", menu)
            self.setStyle(QApplication.style())
        if inline:
            self._attach_to_parent()
        else:
            self._detach_to_window()
        # 浮出的面板是窗口的子控件，新排进最上层后要先让按钮浮回面板之上。
        self.displayModeChanged.emit(self.displayMode)
        if self._chrome is not None:
            self._chrome.raise_tools()
            self._chrome.raise_later()
        if changed:
            self.expandedChanged.emit(True)
        if useAni:
            self._animate_width(self.expandWidth)
        else:
            self._set_width(self.expandWidth)
            self._onExpandAniFinished()

    def collapse(self):
        """先隐藏后代节点，再收窄面板，避免选中条与子项残影。"""
        if not self._expanded:
            return
        self.expandAni.stop()
        self._expanded = False
        self._stopIndicatorAnimation()
        self._setWidgetCompacted(True)
        self.expandAni.setProperty("expand", False)
        self.menuButton.setToolTip(self.tr("Open Navigation"))
        self.expandedChanged.emit(False)
        self._animate_width(SIDEBAR_COLLAPSED_WIDTH)

    def toggle(self):
        """动画中再次操作时直接转向最新请求。"""
        if self._expanded:
            self.collapse()
        else:
            self.expand()

    def isCollapsed(self):
        return not self._expanded

    def eventFilter(self, obj, e):
        """窗口变宽后把浮出的面板收回布局，避免它盖在内容上。"""
        if (
            obj is self.window()
            and e.type() in (QEvent.Resize, QEvent.Show)
            and self._chrome is not None
        ):
            # 标题栏会在同一轮 resize/show 里 raise_，按钮要晚一拍再抬。
            self._chrome.raise_later()
            self._chrome.settle_later()
        if obj is self.window() and e.type() == QEvent.Resize:
            self._queue_overlay_reflow(e.size().width())
        return super().eventFilter(obj, e)

    def _queue_overlay_reflow(self, width):
        """条件满足时排到本轮事件之后再换布局，避免在窗口缩放中重排面板。"""
        if self._overlay_reflow_pending:
            return
        if not self._needs_overlay_reflow(width):
            return
        self._overlay_reflow_pending = True
        QTimer.singleShot(0, self._reflow_overlay_safe)

    def _reflow_overlay_safe(self):
        """延迟回调里对象可能已销毁，忽略 RuntimeError。"""
        self._overlay_reflow_pending = False
        if self._chrome is None:
            return
        with contextlib.suppress(RuntimeError):
            self._reflow_overlay()

    def _needs_overlay_reflow(self, width):
        """浮出状态的展开面板遇到变宽的窗口时需要换成贴边展开。"""
        if not self._expanded or self.displayMode != NavigationDisplayMode.MENU:
            return False
        return not self.isMinimalEnabled and width >= self.minimumExpandWidth

    def _reflow_overlay(self):
        """把 MENU 浮出切换成贴边展开。

        组件库只在 ``EXPAND`` 与 ``COMPACT`` 之间自动往返，浮出状态没有对应
        分支：窗口从窄变宽后面板仍是窗口的子控件、保持 200 像素宽压在内容区
        左侧，看上去就是最大化之后界面错乱。宽度够了就原地换成贴边展开，
        这样面板位置与宽度都不变，只是重新参与布局、把内容推到它右侧。
        """
        if not self._needs_overlay_reflow(self.window().width()):
            return
        self.expand(useAni=False)

    def _attach_to_parent(self):
        """贴边展开：面板回到窗口布局里，宽度由父容器跟着撑开。"""
        self._parent.setFixedWidth(self.width())
        if self.parent() is not self._parent:
            self.setParent(self._parent)
            self.move(0, 0)
            self.show()

    def _detach_to_window(self):
        """浮出展开：面板挂到窗口上盖住内容，先取背景再换父控件。"""
        self._parent.setFixedWidth(SIDEBAR_COLLAPSED_WIDTH)
        if self._canDrawAcrylic():
            self.acrylicBrush.grabImage(
                QRect(
                    self.mapToGlobal(QPoint()),
                    QSize(self.expandWidth, self.height()),
                )
            )
        if self.parent() is self._parent:
            position = self._parent.pos()
            self.setParent(self.window())
            self.move(position)
            self.show()

    def _animate_width(self, width):
        self.expandAni.setStartValue(self.width())
        self.expandAni.setEndValue(width)
        self.expandAni.start()

    def _set_width(self, width):
        self.resize(int(width), self.height())

    def _onExpandAniFinished(self):
        super()._onExpandAniFinished()
        self._stopIndicatorAnimation()
        if self._chrome is not None:
            self._chrome.raise_tools()
            self._chrome.raise_later()
        self.layout().activate()
        self.scrollLayout.activate()
        self.window().hBoxLayout.activate()
        self.layoutSettled.emit()


def install_sidebar(interface):
    """在注册页面前替换空面板，保留 FluentWindow 的路由与布局接线。"""
    previous = interface.panel
    previous.removeEventFilter(interface)
    interface.window().removeEventFilter(previous)
    previous.hide()
    previous.deleteLater()
    panel = SidebarPanel(interface)
    interface.panel = panel
    panel.installEventFilter(interface)
    panel.displayModeChanged.connect(interface.displayModeChanged)
    panel.setFixedHeight(interface.height())
    panel.show()
    return panel
