"""Native, painted block workspace for per-sprite timeline motion."""

from __future__ import annotations

from copy import deepcopy
from collections import OrderedDict
from functools import lru_cache
import json
import math
from time import perf_counter

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetricsF, QIcon, QPalette, QPixmap, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication, QGraphicsItem, QGraphicsPathItem, QGraphicsProxyWidget,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMenu, QFrame, QLayout,
    QMessageBox, QScrollArea, QSplitter, QSpinBox, QComboBox, QStyle, QStyleOptionComboBox,
    QStyleOptionFrame, QStyleOptionGraphicsItem, QStyleOptionSpinBox, QStyledItemDelegate,
    QStyleOptionViewItem, QToolButton, QVBoxLayout, QWidget, QPushButton,
)

from .canvas import image_for
from .appearance import appearance_colors, block_text_color, color_from_hex, css_color, code_background
from .resources import asset_path, recolor_accent_pixels
from .loading_ui import LoadingOverlay
from .code import (CodeStack, EventHat, MotionCommand, WaitCommand, CostumeCommand,
                   operand, COMMAND_KINDS, MOTION_KINDS, MAX_POSITION,
                   MIN_POSITION, MAX_PROJECT_TICK, MAX_WORKSPACE_COORDINATE, new_id, Block, COSTUME_CHOICES, ALL_SOUNDS)
from .block_registry import (BLOCKS, REPORTERS, CATEGORIES, OPERATOR_CHOICES, OPERATOR_LABELS, Input,
                             PALETTE_KINDS, palette_label, MATH_FUNCTIONS, C_BLOCK_CHOICES, WAIT_MODES,
                             BLOCK_LAYOUTS, DROPDOWN_TYPES)

MIME_BLOCK = "application/x-fivegraft-block"
BLOCK_HEIGHT = 26
CONTROL_FOOTER_HEIGHT = 16
HAT_RISE = 16
HAT_HEIGHT = BLOCK_HEIGHT + HAT_RISE
INPUT_HEIGHT = 22
BLOCK_PADDING = 10
CONTENT_GAP = 8
SOUND_ICON_WIDTH = 18
SOUND_ICON_HEIGHT = 16
SOUND_ICON_GAP = 5
ANIMATION_ICON_WIDTH = 15
ANIMATION_ICON_HEIGHT = 15
ANIMATION_ICON_GAP = 5
CLOUD_ICON_WIDTH = 18
CLOUD_ICON_HEIGHT = 12
CLOUD_ICON_GAP = 5
VARIABLE_ICON_WIDTH = 22
VARIABLE_ICON_HEIGHT = 14
VARIABLE_ICON_GAP = 5
CODE_ZOOM_LEVELS = (.25, .5, .75, 1, 1.25, 1.5, 2, 3, 4)
MAX_CACHED_WORKSPACES = 3
MAX_CACHED_BLOCKS = 12000
ASYNC_LAYOUT_BLOCKS = 200
LABELS = {"set_x": "set x to", "set_y": "set y to",
          "change_x": "change x by", "change_y": "change y by",
          "event": "when", "wait": "wait",
          "switch_costume": "costume"}
LABELS.update({k: d.label for k, d in BLOCKS.items()})
TICK_HELP = ("Absolute, zero-based timeline tick: 120 ticks per second. "
             "The End bar sets project length. Waits delay only their own stack.")


def category(kind):
    if kind.startswith(("custom:", "arg:")):
        return "Custom"
    return BLOCKS[kind].category


def category_color(name, settings):
    if settings.appearance == "Custom":
        entry = settings.custom_block_colors[name]
        value = entry["color"] if entry["source"] == "custom" else getattr(settings, f"custom_{entry['source']}")
        return color_from_hex(value)
    colors, _ = appearance_colors(settings)
    value = colors["block_colors"][name]
    return color_from_hex(colors[value] if value in ("primary", "secondary") else value)


def block_font():
    font = QFont(QApplication.font())
    font.setBold(True)
    return font


@lru_cache(maxsize=4)
def sound_block_pixmap(color):
    pixmap = recolor_accent_pixels(QPixmap(str(asset_path("Sound.png"))), QColor(color))
    return pixmap.scaled(SOUND_ICON_WIDTH, SOUND_ICON_HEIGHT, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.FastTransformation) if not pixmap.isNull() else pixmap


def paint_sound_icon(painter, rect, color):
    pixmap = sound_block_pixmap(color.name(QColor.NameFormat.HexArgb))
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    if pixmap.isNull():
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "S")
    else:
        painter.drawPixmap(rect.topLeft(), pixmap)


@lru_cache(maxsize=4)
def animation_block_pixmap(color):
    pixmap = recolor_accent_pixels(QPixmap(str(asset_path("Animation.png"))), QColor(color))
    return pixmap.scaled(ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.FastTransformation) if not pixmap.isNull() else pixmap


def paint_animation_icon(painter, rect, color):
    pixmap = animation_block_pixmap(color.name(QColor.NameFormat.HexArgb))
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    if pixmap.isNull():
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "A")
    else:
        painter.drawPixmap(rect.topLeft(), pixmap)


@lru_cache(maxsize=4)
def cloud_block_pixmap(color):
    pixmap = recolor_accent_pixels(QPixmap(str(asset_path("Cloud.png"))), QColor(color))
    return pixmap.scaled(CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.FastTransformation) if not pixmap.isNull() else pixmap


def paint_cloud_icon(painter, rect, color):
    pixmap = cloud_block_pixmap(color.name(QColor.NameFormat.HexArgb))
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    if pixmap.isNull():
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "G")
    else:
        painter.drawPixmap(rect.topLeft(), pixmap)


@lru_cache(maxsize=4)
def variable_block_pixmap(color, temporary=False):
    filename = "Temp Variable.png" if temporary else "Variable.png"
    pixmap = recolor_accent_pixels(QPixmap(str(asset_path(filename))), QColor(color))
    return pixmap.scaled(VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.FastTransformation) if not pixmap.isNull() else pixmap


def paint_variable_icon(painter, rect, color, temporary=False):
    pixmap = variable_block_pixmap(color.name(QColor.NameFormat.HexArgb), temporary)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    if pixmap.isNull():
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "T" if temporary else "V")
    else:
        painter.drawPixmap(rect.topLeft(), pixmap)


def input_palette(control):
    palette = QApplication.palette()
    color = category_color(control.block_category, control.editor.window.settings)
    background = QColor(*(round(channel * .82 + 255 * .18)
                          for channel in (color.red(), color.green(), color.blue())))
    foreground = block_text_color(control.editor.window.settings)
    for role in (QPalette.ColorRole.Base, QPalette.ColorRole.Button):
        palette.setColor(role, background)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(role, foreground)
    palette.setColor(QPalette.ColorRole.Mid, color.darker(130))
    return palette


def block_menu_palette(control):
    palette = input_palette(control)
    selected = category_color(control.block_category, control.editor.window.settings)
    palette.setColor(QPalette.ColorRole.Highlight, selected)
    palette.setColor(QPalette.ColorRole.HighlightedText,
                     block_text_color(control.editor.window.settings))
    return palette


def text_width(text, font):
    metrics = QFontMetricsF(font)
    return math.ceil(max(max(metrics.horizontalAdvance(line), metrics.boundingRect(line).width())
                         for line in text.split("\n")))


def block_width(content_width, hat=False):
    # Only hats need extra width for their raised arch (ending at x=78).
    return max(88 if hat else 0, content_width + 2 * BLOCK_PADDING)


def socket_path(rect, boolean=False):
    path = QPainterPath()
    if boolean:
        tip = min(12, rect.height() / 2)
        path.moveTo(rect.left() + tip, rect.top())
        for point in (QPointF(rect.right() - tip, rect.top()),
                      QPointF(rect.right(), rect.center().y()),
                      QPointF(rect.right() - tip, rect.bottom()),
                      QPointF(rect.left() + tip, rect.bottom()),
                      QPointF(rect.left(), rect.center().y())):
            path.lineTo(point)
        path.closeSubpath()
    else:
        radius = rect.height() / 2
        path.addRoundedRect(rect, radius, radius)
    return path


def paint_input_background(control, boolean=False):
    palette = input_palette(control)
    painter = QPainter(control)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(palette.base())
    painter.setPen(QPen(palette.highlight().color() if control.hasFocus() else palette.mid().color(), 1))
    painter.drawPath(socket_path(QRectF(control.rect()).adjusted(0.5, 0.5, -0.5, -0.5), boolean))
    painter.end()


def apply_input_palette(control):
    palette = input_palette(control)
    control.setFont(block_font())
    proxy = control.graphicsProxyWidget()
    if proxy is not None:
        proxy.setPalette(palette)
    control.setPalette(palette)
    literal = isinstance(control, QLineEdit)
    selector = "QLineEdit" if literal else "QSpinBox" if isinstance(control, QSpinBox) else "QComboBox"
    numeric = isinstance(control, QSpinBox) or literal
    padding = "0px" if literal else "1px 6px" if numeric else "1px 4px"
    # Resolve colors from the application, not the embedded widget's cached
    # stylesheet palette, so existing controls follow every theme change.
    control.setStyleSheet(
        f"{selector} {{ background: {'transparent' if numeric else css_color(palette.base().color())}; "
        f"color: {css_color(palette.text().color())}; "
        f"border: {'none' if numeric else '1px solid ' + css_color(palette.mid().color())}; "
        f"border-radius: 0px; padding: {padding}; }}"
        "QSpinBox QLineEdit { border: none; border-radius: 0px; background: transparent; }")
    control.setPalette(palette)
    if isinstance(control, CostumeInput):
        if not isinstance(control.itemDelegate(), BlockMenuDelegate):
            control.setItemDelegate(BlockMenuDelegate(control))
        control.apply_menu_palette()
        control.fit_width()
        if not getattr(control, "_width_connected", False):
            control.currentTextChanged.connect(control.fit_width)
            control._width_connected = True


class BlockMenuDelegate(QStyledItemDelegate):
    """Compact text rows independent of native menu columns and text colors."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.icon = QIcon()
        option.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        option.decorationSize = QSize()
        option.font = self.parent().font()
        option.palette = block_menu_palette(self.parent())
        foreground = index.data(Qt.ItemDataRole.ForegroundRole)
        if foreground is not None:
            option.palette.setBrush(QPalette.ColorRole.Text, foreground)

    def sizeHint(self, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        return QSize(text_width(option.text, option.font) + 12,
                     max(INPUT_HEIGHT, math.ceil(QFontMetricsF(option.font).height()) + 6))

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        palette = option.palette
        background = palette.highlight().color() if selected else palette.base().color()
        foreground = (block_text_color(self.parent().editor.window.settings) if selected else
                      palette.color(QPalette.ColorGroup.Active if enabled else QPalette.ColorGroup.Disabled,
                                    QPalette.ColorRole.Text))
        painter.save()
        painter.setClipRect(option.rect)
        painter.fillRect(option.rect, background)
        painter.setFont(option.font)
        painter.setPen(foreground)
        painter.drawText(option.rect.adjusted(6, 0, -6, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, option.text)
        painter.restore()


class CostumeInput(QComboBox):
    def __init__(self, editor, block_id, value):
        super().__init__()
        self.editor, self.block_id, self.saved_value = editor, block_id, value
        self.block_category = category("switch_costume")
        self.width_limit_label = "Prev costume"
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("Costume target")
        self.setModel(editor.costume_model)
        self.setItemDelegate(BlockMenuDelegate(self))
        self.setValue(value)
        self.activated.connect(self.commit)
        self._popup_z = None
        self._popup = None
        self._pressed = False
        apply_input_palette(self)

    def contextMenuEvent(self, event):
        target = next(((node_id, spec) for node_id, spec, widget in self.editor.sockets if widget is self), None)
        if target is not None:
            menu = QMenu(self.editor.view)
            self.editor.reporter_menu(menu, *target)
            menu.exec(event.globalPos())
            menu.deleteLater()
            event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.editor.select(None)
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            # Open after the initiating release has reached the embedded
            # control, so it cannot also select or dismiss the popup.
            if self.rect().contains(event.position().toPoint()):
                self.showPopup()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def fit_width(self):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        width = text_width(self.currentText(), self.font())
        if not option.currentIcon.isNull():
            width += self.iconSize().width() + 4
        limit = getattr(self, "width_limit_label", None)
        if limit is not None:
            width = min(width, text_width(limit, self.font())) + 4
        size = self.style().sizeFromContents(QStyle.ContentsType.CT_ComboBox, option,
                                            QSize(width, INPUT_HEIGHT), self)
        self.setFixedWidth(max(INPUT_HEIGHT, size.width()))

    def initStyleOption(self, option):
        super().initStyleOption(option)
        # Leave the compact field's full width for the costume name.
        if getattr(self, "width_limit_label", None) == "Prev costume":
            option.currentIcon = QIcon()

    def paintEvent(self, event):
        if getattr(self, "width_limit_label", None) is None:
            return super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        field = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                            QStyle.SubControl.SC_ComboBoxEditField, self)
        width = field.width() - 4
        if not option.currentIcon.isNull():
            width -= option.iconSize.width() + 4
        option.currentText = self.fontMetrics().elidedText(option.currentText, Qt.TextElideMode.ElideRight,
                                                         max(0, width))
        painter = QPainter(self)
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option, painter, self)
        self.style().drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option, painter, self)
        painter.end()

    def apply_menu_palette(self):
        palette = block_menu_palette(self)
        view = self.view()
        view.setFont(self.font())
        view.setStyleSheet(
            f"QAbstractItemView {{ background: {css_color(palette.base().color())}; "
            f"color: {css_color(palette.text().color())}; padding: 0px; }}")
        view.setPalette(palette)
        view.viewport().setPalette(palette)
        if self._popup is not None:
            self._popup.setPalette(palette)
        view.viewport().update()

    def showPopup(self):
        self.editor.select(None)
        self._popup = self.view().window()
        self.apply_menu_palette()
        option = QStyleOptionViewItem()
        option.initFrom(self.view())
        menu_width = max((self.itemDelegate().sizeHint(option, self.model().index(i, 0)).width()
                          for i in range(self.count())), default=0)
        menu_width += 2 * self.view().frameWidth()
        if self.count() > self.maxVisibleItems():
            menu_width += self.view().verticalScrollBar().sizeHint().width()
        bounds = self.editor.view.mapToScene(self.editor.view.viewport().rect()).boundingRect()
        self.view().setMinimumWidth(min(menu_width, max(0, int(bounds.width()) - 4)))
        self._popup.installEventFilter(self)
        super().showPopup()
        popup_proxy = self._popup.graphicsProxyWidget()
        if popup_proxy is not None:
            # Windows 11 can install a widget shadow before Qt embeds this
            # popup. That effect makes the proxy render an invisible menu.
            self._popup.setGraphicsEffect(None)
            # Qt places embedded combo popups using the screen bounds, but
            # the workspace clips them to its viewport. Keep every menu row
            # reachable even when the field is next to a workspace edge.
            view = self.editor.view
            bounds = view.mapToScene(view.viewport().rect().adjusted(1, 1, -1, -1)).boundingRect()
            popup_proxy.resize(min(popup_proxy.size().width(), bounds.width()),
                               min(popup_proxy.size().height(), bounds.height()))
            rect = popup_proxy.sceneBoundingRect()
            position = QPointF(max(bounds.left(), min(rect.left(), bounds.right() - rect.width())),
                               max(bounds.top(), min(rect.top(), bounds.bottom() - rect.height())))
            controls = self.editor.zoom_controls
            if controls.isVisible():
                reserved = view.mapToScene(controls.rect().translated(
                    view.viewport().mapFromGlobal(controls.mapToGlobal(QPoint(0, 0))))).boundingRect()
                if QRectF(position, rect.size()).intersects(reserved):
                    # These fixed QWidget controls sit above the entire scene;
                    # raising the menu's graphics item cannot protect its clicks.
                    margin = 1 / view.zoom
                    bounds.setBottom(max(bounds.top() + margin, reserved.top() - margin))
                    popup_proxy.resize(popup_proxy.size().width(), min(
                        popup_proxy.size().height(), bounds.height()))
                    position.setY(max(bounds.top(), bounds.bottom() - popup_proxy.sceneBoundingRect().height()))
            popup_proxy.setPos(popup_proxy.parentItem().mapFromScene(position))
            self.view().scrollTo(self.view().currentIndex())

    def eventFilter(self, watched, event):
        if watched is self._popup and event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            # Rich blocks embed the whole input row, not each selector. Walk
            # through reporter/row widgets to find the owning scene proxy.
            widget = self
            proxy = widget.graphicsProxyWidget()
            while proxy is None and widget.parentWidget() is not None:
                widget = widget.parentWidget()
                proxy = widget.graphicsProxyWidget()
            if proxy is not None:
                block = proxy.topLevelItem()
                if event.type() == QEvent.Type.Show and self._popup_z is None:
                    # Embedded popups inherit their block's stacking order, so
                    # raising only the popup cannot put it above other blocks.
                    self._popup_z = block.zValue()
                    scene = block.scene()
                    if scene is not None:
                        block.setZValue(max(item.zValue() for item in scene.items()) + 1)
                    # Else headers and branch controls are sibling proxies.
                    # Raise the popup's owning row above those siblings too.
                    if proxy is not block:
                        self._popup_proxy_z = proxy.zValue()
                        proxy.setZValue(max(item.zValue() for item in proxy.parentItem().childItems()) + 1)
                elif event.type() == QEvent.Type.Hide and self._popup_z is not None:
                    block.setZValue(self._popup_z)
                    self._popup_z = None
                    if getattr(self, "_popup_proxy_z", None) is not None:
                        proxy.setZValue(self._popup_proxy_z)
                        self._popup_proxy_z = None
        return super().eventFilter(watched, event)

    def setValue(self, value):
        self.setCurrentIndex(self.findData(value))

    def commit(self, _index):
        value = self.currentData()
        if value != self.saved_value:
            self.saved_value = value
            self.editor.edit_value(self.block_id, value)


class ReferenceInput(CostumeInput):
    """Use the same native popup handling for every embedded reference selector."""

    def __init__(self, editor, node, spec, value):
        QComboBox.__init__(self)
        self.editor, self.block_id, self.saved_value = editor, node.id, value
        self.block_category = category(node.kind)
        self.input_name = spec.name
        self.reference_type = spec.type
        self.width_limit_label = {"costume": "Prev costume", "sound": "Choose sound"}.get(spec.type)
        if spec.type == "costume":
            self.setItemDelegate(BlockMenuDelegate(self))
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName(BLOCKS[node.kind].label + ": " +
                               ("costume" if spec.type == "costume" else "sound" if spec.type == "sound" else
                                "type" if spec.name == "curve" else spec.name.replace("_id", "")))
        from .block_registry import INPUT_CHOICES
        options = ([(v, v) for v in INPUT_CHOICES[spec.type]] if spec.type in INPUT_CHOICES else
                   [("this sprite", "@self"), *((t.name, t.sprite.id) for t in editor.window.project.visual_tracks)]
                   if spec.type == "sprite" else
                   [(name, name) for name in editor.window.project.variables] if spec.type == "variable" else
                   [(name, name) for name in editor.window.project.broadcasts] if spec.type == "broadcast" else
                   [(s.name, s.id) for s in editor.window.project.active_track.sprite.sounds] if spec.type == "sound" else
                   [(c.name, c.id) for c in editor.window.project.active_track.sprite.costumes])
        if spec.type == "sound":
            options[:0] = [("Choose sound", ""), ("All sounds", ALL_SOUNDS)]
        elif spec.type == "costume":
            options[:0] = COSTUME_CHOICES
        elif spec.type in ("variable", "broadcast"):
            options[:0] = [("Choose " + spec.type, "")]
        for label, ref in options:
            if spec.type == "sound_mode" and ref == "play until done":
                label = "play"
            if spec.type == "event_mode" and ref == "receive":
                label = "broadcast"
            self.addItem(label, ref)
        self.setValue(value)
        self.activated.connect(self.commit)
        self._popup_z = self._popup = None
        self._pressed = False
        apply_input_palette(self)

    def refresh_broadcasts(self):
        if self.reference_type != "broadcast":
            return
        options = [("Choose broadcast", ""), *((name, name) for name in self.editor.window.project.broadcasts)]
        if [(self.itemText(i), self.itemData(i)) for i in range(self.count())] == options:
            return
        was_blocked = self.blockSignals(True)
        try:
            self.clear()
            for label, ref in options:
                self.addItem(label, ref)
            self.setValue(self.saved_value)
        finally:
            self.blockSignals(was_blocked)
        self.fit_width()
        proxy = self.graphicsProxyWidget()
        if proxy is not None and hasattr(proxy.parentItem(), "layout_contents"):
            proxy.parentItem().layout_contents()

    def showPopup(self):
        self.refresh_broadcasts()
        super().showPopup()

    def commit(self, _index):
        value = self.currentData()
        if value != self.saved_value:
            self.saved_value = value
            self.editor.edit_input(self.block_id, self.input_name, value)


class EventModeInput(ReferenceInput):
    """Choose whether a when hat starts on a timeline tick or a broadcast."""

    def __init__(self, editor, node):
        super().__init__(editor, Block(node.id, "event", {}),
                         Input("mode", "event_mode", "tick"), node.mode)
        self.setItemText(self.findData("receive"), "broadcast")
        self.setAccessibleName("When mode")

    def commit(self, _index):
        mode = self.currentData()
        if mode != self.saved_value:
            self.saved_value = mode
            self.editor.edit_event_mode(self.block_id, mode)


class MathInput(CostumeInput):
    """Choose a math function while keeping its single numeric input."""

    def __init__(self, editor, node):
        QComboBox.__init__(self)
        self.editor, self.block_id = editor, node.id
        self.saved_value = node.inputs["function"]
        self.block_category = category(node.kind)
        self.input_name = "function"
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("Math operation")
        for function in MATH_FUNCTIONS:
            self.addItem(function, function)
        self.setValue(self.saved_value)
        self.activated.connect(self.commit)
        self._popup_z = self._popup = None
        self._pressed = False
        apply_input_palette(self)
        self.fit_width()

    def commit(self, _index):
        function = self.currentData()
        if function != self.saved_value:
            self.saved_value = function
            self.editor.edit_input(self.block_id, "function", function)


class CBlockInput(CostumeInput):
    """Choose a conditional or loop using the shared embedded popup behavior."""

    def __init__(self, editor, node):
        QComboBox.__init__(self)
        self.editor, self.block_id = editor, node.id
        self.saved_value = "if" if node.kind == "if_else" else node.kind
        self.block_category = category(node.kind)
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("c-block mode")
        self.setToolTip(BLOCKS[node.kind].help)
        for label, kind in C_BLOCK_CHOICES:
            self.addItem(label, kind)
        self.setValue(self.saved_value)
        self.activated.connect(self.commit)
        self._popup_z = self._popup = None
        self._pressed = False
        apply_input_palette(self)
        self.fit_width()

    def commit(self, _index):
        kind = self.currentData()
        if kind != self.saved_value:
            self.saved_value = kind
            self.editor.edit_c_block(self.block_id, kind)


class WaitModeInput(CostumeInput):
    """Switch the wait block between a tick count and a Boolean condition."""

    def __init__(self, editor, node):
        QComboBox.__init__(self)
        self.editor, self.block_id, self.saved_value = editor, node.id, node.kind
        self.block_category = category("wait")
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("Wait mode")
        for label, kind in WAIT_MODES:
            self.addItem(label, kind)
        self.setValue(node.kind)
        self.activated.connect(self.commit)
        self._popup_z = self._popup = None
        self._pressed = False
        apply_input_palette(self)

    def commit(self, _index):
        kind = self.currentData()
        if kind != self.saved_value:
            self.saved_value = kind
            self.editor.edit_wait_mode(self.block_id, kind)


class OperatorInput(CostumeInput):
    """Choose an operation using the embedded selectors' native popup handling."""

    def __init__(self, editor, node):
        QComboBox.__init__(self)
        self.editor, self.block_id, self.saved_value = editor, node.id, node.kind
        self.block_category = category(node.kind)
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName(OPERATOR_LABELS[node.kind] + " operator")
        for kind in OPERATOR_CHOICES[node.kind]:
            self.addItem(BLOCKS[kind].label, kind)
        self.setValue(node.kind)
        self.activated.connect(self.commit)
        self._popup_z = self._popup = None
        self._pressed = False
        apply_input_palette(self)

    def commit(self, _index):
        kind = self.currentData()
        if kind != self.saved_value:
            self.saved_value = kind
            self.editor.edit_operator(self.block_id, kind)


def block_path(width, hat=False, height=None):
    if height is None:
        height = HAT_HEIGHT if hat else BLOCK_HEIGHT
    path = QPainterPath()
    path.moveTo(0, HAT_RISE if hat else 0)
    if hat:
        path.cubicTo(12, -3, 62, -3, 78, HAT_RISE)
        path.lineTo(width, HAT_RISE)
    else:
        path.lineTo(width, 0)
    path.lineTo(width, height)
    path.lineTo(0, height)
    path.closeSubpath()
    return path


def tooltip(kind):
    if kind == "event":
        return "Start this stack at a selected timeline tick or when its selected broadcast is sent."
    if kind == "wait":
        return BLOCKS[kind].help
    if kind not in (*MOTION_KINDS, "switch_costume"):
        return BLOCKS[kind].help or ("Read an evaluated value at this point in execution." if kind in REPORTERS else
                                   "Nested bodies run in order. Each loop iteration yields at least one tick. The End bar sets project length.")
    if kind == "switch_costume":
        return "Select a named costume, or Next/Previous in browser order with wraparound. Switching does not show a hidden sprite."
    direction = "rightward" if kind.endswith("x") else "downward"
    action = ("Assign an absolute stage coordinate." if kind.startswith("set") else
              "Add this signed amount to the currently evaluated coordinate.")
    return f"{action} Coordinates use the sprite's top-left corner and increase {direction}."


class OperandInput(QSpinBox):
    def __init__(self, editor, block_id, kind, value):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.editor, self.block_id, self.kind = editor, block_id, kind
        self.block_category = category(kind)
        self.saved_value = value
        self.setRange(0 if kind in ("event", "wait") else MIN_POSITION,
                      (MAX_PROJECT_TICK - (kind == "event")) if kind in ("event", "wait") else MAX_POSITION)
        self.setValue(value)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("Timeline tick" if kind == "event" else LABELS[kind] + " operand")
        self.setToolTip((TICK_HELP if kind == "event" else tooltip(kind)) +
                        " Enter or leave the field to commit; Escape cancels.")
        apply_input_palette(self)
        self.editingFinished.connect(self.commit)

    def fit_width(self):
        edit = self.lineEdit()
        edit.ensurePolished()
        metrics = QFontMetricsF(edit.font(), edit)
        width = math.ceil(max(metrics.horizontalAdvance(edit.text()),
                              metrics.boundingRect(edit.text()).width()))
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        field = self.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option,
                                            QStyle.SubControl.SC_SpinBoxEditField, self)
        line_option = QStyleOptionFrame()
        edit.initStyleOption(line_option)
        line_option.rect = field.translated(-field.topLeft())
        contents = edit.style().subElementRect(QStyle.SubElement.SE_LineEditContents, line_option, edit)
        margins = edit.textMargins()
        # Native styles can reserve space even with spin buttons hidden. Use
        # the actual field and its contents, plus line-edit margins and cursor.
        chrome = self.width() - contents.width()
        self.setFixedWidth(max(24, width + chrome + margins.left() + margins.right() + 6))

    def paintEvent(self, event):
        paint_input_background(self)
        super().paintEvent(event)

    def setValue(self, value):
        super().setValue(value)
        # QSpinBox suppresses line-edit signals when setting text itself,
        # including restoring an uncommitted edit with Escape.
        proxy = self.graphicsProxyWidget()
        if proxy is not None:
            proxy.parentItem().layout_contents()

    def commit(self):
        if self.editor._rebuilding:
            return
        if self.value() != self.saved_value:
            value = self.value()
            self.saved_value = value
            self.editor.edit_value(self.block_id, value)

    def focusInEvent(self, event):
        self.editor.select(self.block_id)
        super().focusInEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setValue(self.saved_value)
            self.editor.view.setFocus()
            event.accept()
        else:
            super().keyPressEvent(event)


class BlockItem(QGraphicsPathItem):
    def __init__(self, editor, stack, block, kind, index):
        self.editor, self.stack_id, self.block_id = editor, stack.id, block.id
        self.kind, self.index = kind, index
        self.hat = kind == "event"
        self.event_mode = block.mode if self.hat else None
        self.height = HAT_HEIGHT if self.hat else BLOCK_HEIGHT
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(tooltip(kind))
        self.input = None
        if self.hat and block.mode == "receive":
            self.input = ReferenceInput(editor, Block(block.id, "event", {}),
                                        Input("broadcast", "broadcast", ""), block.broadcast)
        elif kind == "event":
            self.input = OperandInput(editor, block.id, kind, block.tick)
        elif kind == "switch_costume":
            self.input = CostumeInput(editor, block.id, block.costume_id)
        else:
            self.input = OperandInput(editor, block.id, kind, block.tick if self.hat else operand(block))
        if self.input is not None:
            proxy = QGraphicsProxyWidget(self)
            proxy.setWidget(self.input)
            changed = (self.input.currentTextChanged if isinstance(self.input, CostumeInput)
                       else self.input.lineEdit().textChanged)
            changed.connect(self.layout_contents)
        self.mode_input = None
        if self.hat or kind == "wait":
            self.mode_input = EventModeInput(editor, block) if self.hat else WaitModeInput(editor, block)
            QGraphicsProxyWidget(self).setWidget(self.mode_input)
            self.mode_input.currentTextChanged.connect(self.layout_contents)
        self.layout_contents()
        self.refresh_pen()

    def layout_contents(self):
        kind = self.kind
        text_y = HAT_RISE if self.hat else 0
        self.has_animation_icon = self.editor.window.settings.block_icons and category(kind) == "Animation"
        self.icon_space = ANIMATION_ICON_WIDTH + ANIMATION_ICON_GAP if self.has_animation_icon else 0
        self.label_rect = QRectF(BLOCK_PADDING + self.icon_space, text_y,
                                 text_width(LABELS[kind], block_font()), BLOCK_HEIGHT)
        right = self.label_rect.right()
        if self.mode_input is not None:
            self.mode_input.fit_width()
            proxy = self.mode_input.graphicsProxyWidget()
            proxy.setPos(right + CONTENT_GAP, text_y + (BLOCK_HEIGHT - INPUT_HEIGHT) / 2)
            right = proxy.pos().x() + self.mode_input.width()
        if self.input is not None:
            self.input.fit_width()
            proxy = self.input.graphicsProxyWidget()
            proxy.setPos(right + CONTENT_GAP, text_y + (BLOCK_HEIGHT - INPUT_HEIGHT) / 2)
            right = proxy.pos().x() + self.input.width()
        self.width = block_width(right - BLOCK_PADDING, self.hat)
        self.setPath(block_path(self.width, self.hat))

    def refresh_pen(self):
        color = category_color(category(self.kind), self.editor.window.settings)
        self.setBrush(color)
        self.setPen(QPen(block_text_color(self.editor.window.settings) if self.isSelected() else color.darker(140),
                         3 if self.isSelected() else 1))

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.refresh_pen()
        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawPath(self.path())
        painter.setFont(block_font())
        painter.setPen(block_text_color(self.editor.window.settings))
        if self.has_animation_icon:
            paint_animation_icon(painter, QRectF(BLOCK_PADDING, (BLOCK_HEIGHT - ANIMATION_ICON_HEIGHT) // 2,
                                                ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT), painter.pen().color())
        painter.drawText(self.label_rect, Qt.AlignmentFlag.AlignVCenter, LABELS[self.kind])

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.select(self.block_id)
            self.editor.view.setFocus()
            self.editor.begin_move(self.block_id, event.scenePos(),
                                   single=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self.editor.preview_move(event.scenePos(), event.screenPos())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.finish_move(event.scenePos(), event.screenPos())
            event.accept()

    def contextMenuEvent(self, event):
        self.editor.select(self.block_id)
        menu = QMenu()
        if self.kind in (*MOTION_KINDS, "wait"):
            self.editor.add_input_menu(menu, self.block_id)
        menu.addAction("Duplicate", self.editor.duplicate_selected)
        menu.addAction("Copy", self.editor.copy_selected)
        self.editor.add_paste_action(menu, event.scenePos())
        menu.addSeparator()
        menu.addAction("Delete stack" if self.hat else "Delete block (reconnect neighbors)",
                       lambda: self.editor.delete_selected())
        if not self.hat:
            menu.addAction("Delete entire stack", lambda: self.editor.delete_selected(whole_stack=True))
        menu.exec(event.screenPos())
        event.accept()


def full_preview_parts(kind):
    """The default workspace header, with empty display-only input sockets."""
    definition = BLOCKS[kind]
    inputs = {spec.name: spec for spec in definition.inputs}
    label = OPERATOR_LABELS.get(kind, definition.label)
    if kind in BLOCK_LAYOUTS:
        layout = BLOCK_LAYOUTS[kind]
        if kind == "join":
            layout += tuple(inputs)
    else:
        layouts = {
            "event": ("@label", "mode", "tick"),
            "wait": ("@label", Input("mode", "wait_mode"), "ticks"),
            "if": (Input("mode", "c_block_mode"), "condition"),
            "go_to": ("@label", "mode", "x", "y"),
            "rotation": ("@label", "mode", "to", "value"),
            "layering": ("@label", "mode", "to", "value"),
            "graphics": ("@label", "mode", "effect", "effect to", "value"),
            "sound": ("@label", "mode", "from", "start_time", "sound_id"),
            "sound_effect": ("@label", "mode", "effect", "of sound", "sound_id", "to", "value", "%"),
            "sound_filter": ("@label", "mode", "filter", "of sound", "sound_id",
                             "to frequency", "frequency", "Hz peak (Q)", "peak"),
            "var": ("@label", "mode", "variable", "to", "value"),
            "temp_var": ("@label", "mode", "variable", "to", "value"),
            "get": ("@label", "property", "of", "sprite_id"),
        }
        layout = layouts.get(kind, ("@label", *(spec for spec in definition.inputs if not spec.optional)))
        if kind in OPERATOR_CHOICES:
            layout = ("@label", "a", Input("operator", "calculate_operator"), "b")
    parts = []
    for token in layout:
        if isinstance(token, Input):
            parts.append(("input", token.type))
        elif token == "@label":
            parts.append(("label", label))
        elif token in inputs:
            if kind == "go_to" and token in ("x", "y"):
                parts.append(("label", token))
            parts.append(("input", inputs[token].type))
        else:
            parts.append(("label", token))
    return parts


class PaletteBlock(QWidget):
    def __init__(self, editor, kind):
        super().__init__()
        self.editor, self.kind, self.press = editor, kind, None
        self.drag_kind = kind
        definition = BLOCKS[kind]
        self.hat = False
        self.label_padding = 18 if definition.result else BLOCK_PADDING
        if kind == "event":
            self.label = palette_label(kind)
        elif kind not in MOTION_KINDS:
            self.label = palette_label(kind)
        else:
            default = 10 if kind.startswith("change") else 0
            self.label = f"{LABELS[kind]} [{default}]"
        self.block_height = HAT_HEIGHT if self.hat else BLOCK_HEIGHT
        self.refresh_font()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(palette_label(kind) + " palette block")
        self.setToolTip(tooltip(kind) + " Drag into the workspace, or press Enter to add.")
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def refresh_font(self):
        self.setFont(block_font())
        definition = BLOCKS[self.kind]
        full = self.editor.window.settings.block_tray == "Full"
        show_icons = self.editor.window.settings.block_icons
        self.has_sound_icon = show_icons and definition.category == "Sound"
        self.has_animation_icon = show_icons and definition.category == "Animation"
        self.has_variable_icon = show_icons and definition.category in ("Variables", "Temporary")
        self.icon_space = (SOUND_ICON_WIDTH + SOUND_ICON_GAP if self.has_sound_icon else
                           ANIMATION_ICON_WIDTH + ANIMATION_ICON_GAP if self.has_animation_icon else
                           VARIABLE_ICON_WIDTH + VARIABLE_ICON_GAP if self.has_variable_icon else 0)
        self.hat = self.editor.window.settings.block_tray != "Compact" and self.kind == "event"
        self.preview_parts = (full_preview_parts(self.kind) if full and definition.category != "Custom" else [])
        self.preview_widths = [text_width(value, self.font()) if part == "label" else
                               44 if value in DROPDOWN_TYPES else 30 for part, value in self.preview_parts]
        c_block = self.editor.window.settings.block_tray != "Compact" and self.kind == "if"
        self.block_height = (BLOCK_HEIGHT * 2 + CONTROL_FOOTER_HEIGHT if c_block else
                             HAT_HEIGHT if self.hat else BLOCK_HEIGHT)
        content_width = (sum(self.preview_widths) + 8 * (len(self.preview_parts) - 1)
                         if self.preview_parts else text_width(self.label, self.font()))
        self.block_width = max(48 if definition.result else 0,
                               block_width(content_width + self.icon_space, self.hat)
                               + 2 * (self.label_padding - BLOCK_PADDING))
        self.outline = QPainterPath()
        if definition.result == "boolean":
            self.outline.moveTo(16, 0)
            for x, y in ((self.block_width - 16, 0), (self.block_width, BLOCK_HEIGHT / 2),
                         (self.block_width - 16, BLOCK_HEIGHT), (16, BLOCK_HEIGHT), (0, BLOCK_HEIGHT / 2)):
                self.outline.lineTo(x, y)
            self.outline.closeSubpath()
        elif definition.result:
            self.outline.addRoundedRect(0, 0, self.block_width, BLOCK_HEIGHT, BLOCK_HEIGHT / 2, BLOCK_HEIGHT / 2)
        elif c_block:
            outer = QPainterPath()
            outer.addRect(0, 0, self.block_width, self.block_height)
            opening = QPainterPath()
            opening.addRect(18, BLOCK_HEIGHT, self.block_width, BLOCK_HEIGHT)
            self.outline = outer.subtracted(opening)
        else:
            self.outline = block_path(self.block_width, self.hat)
        self.setFixedSize(self.block_width + 6, self.block_height + 6)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(3, 3)
        color = category_color(category(self.kind), self.editor.window.settings)
        painter.setPen(QPen(self.palette().text().color() if self.hasFocus() else color.darker(140), 2))
        painter.setBrush(color)
        painter.drawPath(self.outline)
        painter.setPen(block_text_color(self.editor.window.settings))
        if self.has_sound_icon:
            paint_sound_icon(painter, QRectF(self.label_padding, (BLOCK_HEIGHT - SOUND_ICON_HEIGHT) / 2,
                                            SOUND_ICON_WIDTH, SOUND_ICON_HEIGHT), painter.pen().color())
        elif self.has_animation_icon:
            paint_animation_icon(painter, QRectF(self.label_padding, (BLOCK_HEIGHT - ANIMATION_ICON_HEIGHT) // 2,
                                                ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT), painter.pen().color())
        elif self.has_variable_icon:
            paint_variable_icon(painter, QRectF(self.label_padding, (BLOCK_HEIGHT - VARIABLE_ICON_HEIGHT) // 2,
                                               VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT), painter.pen().color(),
                                temporary=category(self.kind) == "Temporary")
        if self.preview_parts:
            x, y = self.label_padding + self.icon_space, HAT_RISE if self.hat else 0
            for (part, value), width in zip(self.preview_parts, self.preview_widths):
                if part == "label":
                    painter.setPen(block_text_color(self.editor.window.settings))
                    painter.drawText(QRectF(x, y, width, BLOCK_HEIGHT), Qt.AlignmentFlag.AlignVCenter, value)
                else:
                    rect = QRectF(x, y + 4, width, BLOCK_HEIGHT - 8)
                    painter.setPen(QPen(color.darker(140), 1))
                    painter.setBrush(color.lighter(165))
                    if value in DROPDOWN_TYPES:
                        painter.drawRoundedRect(rect, 3, 3)
                        arrow = QPainterPath()
                        arrow.moveTo(rect.right() - 12, rect.center().y() - 2)
                        arrow.lineTo(rect.right() - 4, rect.center().y() - 2)
                        arrow.lineTo(rect.right() - 8, rect.center().y() + 3)
                        arrow.closeSubpath()
                        painter.fillPath(arrow, color.darker(180))
                    else:
                        painter.drawPath(socket_path(rect, value == "boolean"))
                x += width + 8
        else:
            painter.drawText(QRectF(self.label_padding + self.icon_space, HAT_RISE if self.hat else 0,
                                   self.block_width - 2 * self.label_padding - self.icon_space, BLOCK_HEIGHT),
                             Qt.AlignmentFlag.AlignVCenter, "if" if self.kind == "if_else" else self.label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = event.position().toPoint()
            self.setFocus()

    def mouseMoveEvent(self, event):
        if (self.press is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self.press).manhattanLength() >= QApplication.startDragDistance()):
            self.press = None
            mime = QMimeData()
            mime.setData(MIME_BLOCK, self.drag_kind.encode())
            drag = QDrag(self)
            drag.setMimeData(mime)
            # The scene draws the full block at workspace scale. A native
            # palette screenshot would show a second, differently sized copy.
            transparent = QPixmap(1, 1)
            transparent.fill(Qt.GlobalColor.transparent)
            drag.setPixmap(transparent)
            drag.setHotSpot(QPoint(0, 0))
            try:
                drag.exec(Qt.DropAction.CopyAction)
            finally:
                self.editor.clear_palette_preview()
                self.editor.hide_insertion()

    def mouseReleaseEvent(self, event):
        self.press = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.editor.create_block(self.drag_kind, self.editor.view.mapToScene(30, 30))
            event.accept()
        else:
            super().keyPressEvent(event)


class WorkspaceView(QGraphicsView):
    zoom_changed = Signal(float)

    def __init__(self, editor):
        super().__init__(editor)
        self.setScene(QGraphicsScene(self))
        self.editor = editor
        self.setAcceptDrops(True)
        self.setAccessibleName("Sprite scripting workspace")
        self.setToolTip("Drag blocks to connect them. Drag a block to move its suffix; Ctrl-drag extracts just that block. Left-drag empty space or middle-drag to pan. Delete removes the selected block; Escape cancels a drag.")
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setMinimumWidth(180)
        self.pan = None
        self.pan_button = None
        self.zoom = 1.0

    def set_zoom(self, zoom, anchor=None):
        zoom = max(CODE_ZOOM_LEVELS[0], min(CODE_ZOOM_LEVELS[-1], zoom))
        if zoom == self.zoom or self.editor.drag is not None:
            return
        anchor = self.viewport().rect().center() if anchor is None else anchor
        before = self.mapToScene(anchor)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.scale(zoom / self.zoom, zoom / self.zoom)
        self.zoom = zoom
        # Leave enough scrollable space to keep the zoom anchor stationary.
        center = before + QPointF((self.viewport().width() / 2 - anchor.x()) / zoom,
                                  (self.viewport().height() / 2 - anchor.y()) / zoom)
        self._center_with_space(center)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.zoom_changed.emit(zoom)

    def _center_with_space(self, center):
        width, height = self.viewport().width() / self.zoom, self.viewport().height() / self.zoom
        area = QRectF(center.x() - width / 2, center.y() - height / 2, width, height)
        self.setSceneRect(self.sceneRect().united(area.adjusted(-24, -24, 24, 24)))
        self.centerOn(center)

    def zoom_in(self, anchor=None):
        self.set_zoom(next((v for v in CODE_ZOOM_LEVELS if v > self.zoom + .001), CODE_ZOOM_LEVELS[-1]), anchor)

    def zoom_out(self, anchor=None):
        self.set_zoom(next((v for v in reversed(CODE_ZOOM_LEVELS) if v < self.zoom - .001), CODE_ZOOM_LEVELS[0]), anchor)

    def fit_to_window(self):
        if self.editor.drag is not None:
            return
        bounds = QRectF()
        for item in self.editor.items.values():
            bounds = bounds.united(item.sceneBoundingRect())
        if bounds.isEmpty():
            self.set_zoom(1)
            return
        self.set_zoom(min(max(1, self.viewport().width() - 48) / bounds.width(),
                          max(1, self.viewport().height() - 48) / bounds.height()))
        self._center_with_space(bounds.center())

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if delta > 0:
            self.zoom_in(event.position().toPoint())
        elif delta < 0:
            self.zoom_out(event.position().toPoint())
        event.accept()

    def contextMenuEvent(self, event):
        if self.itemAt(event.pos()) is not None:
            super().contextMenuEvent(event)
            return
        menu = QMenu(self)
        action = menu.addAction("Clean up", self.editor.clean_up)
        action.setEnabled(bool(self.editor.program.stacks))
        self.editor.add_paste_action(menu, self.mapToScene(event.pos()))
        menu.exec(event.globalPos())
        event.accept()

    def drawBackground(self, painter, rect):
        background = code_background(self.editor.window.settings)
        painter.fillRect(rect, background)
        color = color_from_hex(appearance_colors(self.editor.window.settings)[0]["text"])
        color.setAlpha(round(color.alpha() * 35 / 255))
        painter.setPen(QPen(color, 1.5))
        for x in range(math.floor(rect.left() / 24) * 24, math.ceil(rect.right()), 24):
            for y in range(math.floor(rect.top() / 24) * 24, math.ceil(rect.bottom()), 24):
                painter.drawPoint(QPointF(x, y))

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_BLOCK):
            kind = bytes(event.mimeData().data(MIME_BLOCK)).decode()
            self.editor.show_palette_preview(kind, self.mapToScene(event.position().toPoint()))
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MIME_BLOCK):
            kind = bytes(event.mimeData().data(MIME_BLOCK)).decode()
            self.editor.show_palette_preview(kind, self.mapToScene(event.position().toPoint()))
            self.editor.palette_insertion(self.mapToScene(event.position().toPoint()), kind)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.editor.clear_palette_preview()
        self.editor.hide_insertion()
        event.accept()

    def dropEvent(self, event):
        if event.mimeData().hasFormat(MIME_BLOCK):
            self.editor.clear_palette_preview()
            kind = bytes(event.mimeData().data(MIME_BLOCK)).decode()
            node_id = bytes(event.mimeData().data("application/x-fivegraft-node")).decode()
            if node_id:
                self.editor.drop_reporter(node_id, self.mapToScene(event.position().toPoint()))
            else:
                self.editor.create_block(kind, self.mapToScene(event.position().toPoint()))
            self.editor.hide_insertion()
            event.acceptProposedAction()

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Escape):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.editor.cancel_move()
            event.accept()
        elif event.key() == Qt.Key.Key_Delete:
            self.editor.delete_selected()
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        # Embedded dropdowns grab scene input while open. Let Qt receive the
        # first outside press so it can close the popup before blank-space pan.
        if self.scene().mouseGrabberItem() is not None:
            super().mousePressEvent(event)
            return
        blank_left = (event.button() == Qt.MouseButton.LeftButton and
                      self.itemAt(event.position().toPoint()) is None)
        if event.button() == Qt.MouseButton.MiddleButton or blank_left:
            if blank_left:
                self.editor.select(None)
            self.pan = event.position()
            self.pan_button = event.button()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.pan is not None:
            delta = event.position() - self.pan
            self.pan = event.position()
            for scroll, amount in ((self.horizontalScrollBar(), delta.x()), (self.verticalScrollBar(), delta.y())):
                scroll.setValue(scroll.value() - round(amount))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.pan is not None and event.button() == self.pan_button:
            self.pan = None
            self.pan_button = None
            self.unsetCursor()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class BlockDragOverlay(QWidget):
    """Draw the dragged group beyond the graphics view's clipping boundary."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hide()

    def paintEvent(self, event):
        editor = self.editor
        if editor.drag is None:
            return
        painter = QPainter(self)
        viewport = editor.view.viewport()
        offset = viewport.mapTo(editor, QPoint(0, 0))
        # The scene still paints the portion inside the workspace and keeps
        # its mouse grab. Only extend that same preview over adjacent widgets.
        painter.setClipRegion(QRegion(self.rect()).subtracted(QRegion(viewport.rect().translated(offset))))
        painter.translate(offset)
        painter.setTransform(editor.view.viewportTransform(), True)
        if "reporter" in editor.drag:
            painter.drawPixmap(editor.drag["position"], editor.drag["pixmap"])
            return
        for block_id in editor.drag["positions"]:
            item = editor.items[block_id]
            painter.save()
            painter.translate(item.pos())
            # Rich blocks delegate to QGraphicsPathItem.paint(), which reads
            # the style option in native code. Passing None here crashes Qt.
            option = QStyleOptionGraphicsItem()
            option.exposedRect = item.boundingRect()
            item.paint(painter, option, self)
            if item.input is not None:
                painter.drawPixmap(item.input.graphicsProxyWidget().pos(), editor.drag["inputs"][block_id])
            painter.restore()


class _PaletteFlowLayout(QLayout):
    """Wrap previews to the visible tray width, or stack them in Full/Lite."""
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self._items = []

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self.invalidate()
            return item
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), measure=True)

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        left, top, right, bottom = self.getContentsMargins()
        return size + QSize(left + right, top + bottom)

    def sizeHint(self):
        size = self.minimumSize()
        return QSize(size.width(), self.heightForWidth(size.width()))

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, measure=False)

    def _arrange(self, rect, *, measure):
        left, top, right, bottom = self.getContentsMargins()
        width = rect.width() - left - right
        compact = self.editor.window.settings.block_tray == "Compact"
        if compact:
            # A wide custom block can make the palette horizontally scrollable;
            # ordinary rows still wrap to the width the user allocated.
            width = min(width, max(1, self.editor.palette_scroll.viewport().width() - 8))
        x, y, row_height = 0, 0, 0
        spacing = max(0, self.spacing())
        for item in self._items:
            size = item.sizeHint()
            if x and (not compact or x + size.width() > width):
                x, y, row_height = 0, y + row_height + spacing, 0
            if not measure:
                item.setGeometry(QRect(rect.x() + left + x, rect.y() + top + y, size.width(), size.height()))
            x += size.width() + spacing
            row_height = max(row_height, size.height())
        return top + y + row_height + bottom


class _PaletteScrollArea(QScrollArea):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self.editor, "palette_end_space"):
            self.editor._resize_palette_end_space()

    def viewportEvent(self, event):
        result = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize and hasattr(self.editor, "palette_rows"):
            self.editor._queue_palette_reflow()
        return result


class _CodeEditorBase(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setAccessibleName("Sprite code editor")
        self._track_id = None
        self._project = None
        self._signature = None
        self._layout_signature = None
        self._rebuilding = False
        self._commit_depth = 0
        self._sync_deferred = False
        self._pending = False
        self._states = {}
        self._workspaces = OrderedDict()
        self._building = None
        self._build_timer = QTimer(self)
        self._build_timer.setSingleShot(True)
        self._build_timer.timeout.connect(self._continue_build)
        self.costume_model = QStandardItemModel(self)
        self._costume_model_signature = None
        self._costume_thumbnails = {}
        self.selected_id = None
        self._block_clipboard = None
        self.items = {}
        self.drag = None
        self.palette_preview = None
        self.insertion = None
        layout = QVBoxLayout(self)
        self.name_label = QLabel()
        self.name_label.setAccessibleName("Sprite owning this code")
        layout.addWidget(self.name_label)
        columns = QHBoxLayout()
        self.categories = QListWidget()
        self.categories.addItems(CATEGORIES)
        self.categories.setFixedWidth(88)
        self.categories.setAccessibleName("Block categories")
        for index, name in enumerate(CATEGORIES):
            self.categories.item(index).setForeground(category_color(name, self.window.settings))
        columns.addWidget(self.categories)
        palette_column = QVBoxLayout()
        self.tray_panel = QWidget()
        self.tray_panel.setLayout(palette_column)
        palette_column.setContentsMargins(0, 0, 0, 0)
        self.tray_panel.setMinimumWidth(140)
        self._tray_mode = self.window.settings.block_tray
        self._tray_user_sized = False
        self._palette_reflow_pending = False
        self._palette_flow_width = None
        self.palette_title = QLabel(CATEGORIES[0])
        palette_column.addWidget(self.palette_title)
        palette_scroll = _PaletteScrollArea(self)
        self.palette_scroll = palette_scroll
        palette_scroll.setWidgetResizable(True)
        palette_scroll.setMinimumWidth(0)
        palette_scroll.setAccessibleName("All code blocks; scroll through categories")
        palette = QWidget()
        palette_layout = QVBoxLayout(palette)
        palette_layout.setContentsMargins(4, 4, 4, 4)
        palette_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.palette_blocks = {kind: PaletteBlock(self, kind) for kind in PALETTE_KINDS}
        from .custom_block_ui import CustomPaletteBlock
        self.palette_blocks["return"] = CustomPaletteBlock(self, "return", Block(new_id(), "return", {"value": 0}),
            "return", [{"kind": "label", "text": "return"}, {"kind": "value", "text": ""}])
        self.palette_headers = {}
        self.palette_dividers = []
        self.palette_rows = {}
        for name in CATEGORIES:
            if self.palette_headers:
                divider = QFrame()
                divider.setFrameShape(QFrame.Shape.HLine)
                divider.setFrameShadow(QFrame.Shadow.Sunken)
                divider.setAccessibleName("Divider before " + name + " blocks")
                palette_layout.addWidget(divider)
                self.palette_dividers.append(divider)
            heading = QLabel(name)
            heading.setAccessibleName(name + " block section")
            heading.setStyleSheet(f"color: {css_color(category_color(name, self.window.settings))}; font-weight: bold;")
            self.palette_headers[name] = heading
            palette_layout.addWidget(heading)
            row = _PaletteFlowLayout(self)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(palette_layout.spacing())
            if name == "Custom":
                self.make_block_button = QPushButton("Make a Block")
                self.make_block_button.setAccessibleName("Make a custom block")
                self.make_block_button.clicked.connect(lambda: self.open_custom_editor())
                palette_layout.addWidget(self.make_block_button, alignment=Qt.AlignmentFlag.AlignLeft)
            if name == "Control":
                kinds = ("event", "wait", "if", "broadcast")
            else:
                kinds = (kind for kind in self.palette_blocks if category(kind) == name)
            for kind in kinds:
                row.addWidget(self.palette_blocks[kind])
            palette_layout.addLayout(row)
            self.palette_rows[name] = row
        self.palette_end_space = QWidget()
        self.palette_end_space.setFixedHeight(0)
        palette_layout.addWidget(self.palette_end_space)
        palette_layout.addStretch()
        palette_scroll.setWidget(palette)
        palette_column.addWidget(palette_scroll, 1)
        self.view = WorkspaceView(self)
        self.view.setMinimumWidth(160)
        self.tray_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.tray_splitter.setAccessibleName("Block tray and code workspace divider")
        self.tray_splitter.setChildrenCollapsible(False)
        self.tray_splitter.setHandleWidth(6)
        self.tray_splitter.addWidget(self.tray_panel)
        self.tray_splitter.addWidget(self.view)
        self.tray_splitter.setStretchFactor(0, 0)
        self.tray_splitter.setStretchFactor(1, 1)
        self.tray_splitter.handle(1).setAccessibleName("Resize block tray")
        self.tray_splitter.handle(1).setCursor(Qt.CursorShape.SplitHCursor)
        self.tray_splitter.splitterMoved.connect(self._tray_divider_moved)
        self._build_view_controls()
        self.loading_overlay = LoadingOverlay(self.view, "Rendering code…")
        columns.addWidget(self.tray_splitter, 1)
        layout.addLayout(columns, 1)
        self._jumping_category = False
        self.categories.currentRowChanged.connect(self.set_category)
        self.categories.itemClicked.connect(lambda item: self.set_category(self.categories.row(item)))
        palette_scroll.verticalScrollBar().valueChanged.connect(self._palette_scrolled)
        self.categories.setCurrentRow(0)
        self.drag_overlay = BlockDragOverlay(self)
        self.build_execution_controls(layout)
        self.sync()

    def show_palette_preview(self, kind, point):
        if self.palette_preview is None or self.palette_preview[0] != kind:
            self.clear_palette_preview()
            try:
                pixmap, offset = self.palette_drag_pixmap(kind)
            except ValueError as error:
                self.diagnostic.setText(str(error))
                return
            item = self.view.scene().addPixmap(pixmap)
            item.setOffset(offset)
            item.setZValue(1000)
            item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.palette_preview = kind, item
        self.palette_preview[1].setPos(point)

    def clear_palette_preview(self):
        if self.palette_preview is not None:
            self.view.scene().removeItem(self.palette_preview[1])
            self.palette_preview = None

    def _build_view_controls(self):
        self.zoom_controls = QWidget()
        layout = QVBoxLayout(self.zoom_controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        buttons = QHBoxLayout()
        buttons.setSpacing(0)
        layout.addLayout(buttons)
        for attr, object_name, label, description, handler in (
                ("zoom_out_button", "zoomOut", "-", "Zoom out code", self.view.zoom_out),
                ("fit_button", "zoomFit", "Fit", "Fit code to window", self.view.fit_to_window),
                ("zoom_in_button", "zoomIn", "+", "Zoom in code", self.view.zoom_in)):
            button = QToolButton()
            button.setObjectName(object_name)
            button.setText(label)
            button.setFixedSize(30, 30)
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.clicked.connect(lambda checked=False, callback=handler: callback())
            buttons.addWidget(button)
            setattr(self, attr, button)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setAccessibleName("Current code zoom")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.zoom_label)
        self.view.zoom_changed.connect(lambda zoom: self.zoom_label.setText(f"{round(zoom * 100)}%"))
        # The frame keeps these controls fixed while QGraphicsView scrolls its
        # viewport children along with the scene.
        self.window._attach_zoom_controls(self.view, self.zoom_controls)
        self.view.layout().setContentsMargins(8, 8, 24, 24)

    def refresh_appearance(self, *, font_changed=False):
        if font_changed:
            self.clear_palette_preview()
            self.hide_insertion()
            self._cancel_build()
            self._clear_workspaces()
            self.view.scene().clear()
            self.items.clear()
            self.sockets, self.targets = [], []
            self._signature = self._layout_signature = None
            for block in self.palette_blocks.values():
                block.refresh_font()
            layout = self.palette_scroll.widget().layout()
            layout.activate()
            self._resize_tray_to_content()
            if self.isVisible():
                self.rebuild()
        else:
            self._clear_workspaces()
        palette = QApplication.palette()
        palette.setColor(QPalette.ColorRole.Base, code_background(self.window.settings))
        self.setPalette(palette)
        for index, name in enumerate(CATEGORIES):
            self.categories.item(index).setForeground(category_color(name, self.window.settings))
            self.palette_headers[name].setStyleSheet(f"color: {css_color(category_color(name, self.window.settings))}; font-weight: bold;")
        for block in self.palette_blocks.values():
            block.update()
        self.view.viewport().update()
        self.view.setPalette(palette)
        self.view.viewport().setPalette(palette)
        self.view.scene().setPalette(palette)
        for asset, button in (("-.png", self.zoom_out_button), ("Fit.png", self.fit_button),
                              ("+.png", self.zoom_in_button)):
            self.window._set_accent_button_icon(button, asset, color_from_hex(self.window.settings.accent), 16)
        for item in self.items.values():
            if item.input is not None:
                apply_input_palette(item.input)
            if getattr(item, "mode_input", None) is not None:
                apply_input_palette(item.mode_input)
            if hasattr(item, "header"):
                from .nested_code_ui import InputRow, LiteralInput
                for header in item.headers:
                    header.update()
                    for row in header.findChildren(InputRow):
                        row.refresh_colors()
                    header.refresh_colors()
                    for control in header.findChildren(LiteralInput):
                        apply_input_palette(control)
                    for control in header.findChildren(CostumeInput):
                        apply_input_palette(control)
                for name in ("branch_button", "remove_branch_button"):
                    button = getattr(item, name, None)
                    if button is not None:
                        button.update()
        self.view.resetCachedContent()
        self.view.viewport().update()

    def refresh_block_tray(self):
        mode_changed = self._tray_mode != self.window.settings.block_tray
        self._tray_mode = self.window.settings.block_tray
        if mode_changed:
            self._tray_user_sized = False
        for block in self.palette_blocks.values():
            block.refresh_font()
        for row in self.palette_rows.values():
            row.invalidate()
        layout = self.palette_scroll.widget().layout()
        layout.invalidate()
        layout.activate()
        self._resize_tray_to_content()
        self._resize_palette_end_space()

    def _queue_palette_reflow(self):
        width = self.palette_scroll.viewport().width()
        if self._palette_reflow_pending or width == self._palette_flow_width:
            return
        self._palette_reflow_pending = True
        QTimer.singleShot(0, self._reflow_palette)

    def _reflow_palette(self):
        self._palette_reflow_pending = False
        self._palette_flow_width = self.palette_scroll.viewport().width()
        left, top, right, bottom = self.palette_scroll.widget().layout().getContentsMargins()
        self.make_block_button.setFixedWidth(max(1, self._palette_flow_width - left - right))
        for row in self.palette_rows.values():
            row.invalidate()
        layout = self.palette_scroll.widget().layout()
        layout.invalidate()
        layout.activate()
        self._resize_palette_end_space()

    def _tray_divider_moved(self, position, index):
        self._tray_user_sized = True
        self._queue_palette_reflow()

    def _resize_tray_to_content(self):
        if self._tray_user_sized:
            return
        layout = self.palette_scroll.widget().layout()
        left, top, right, bottom = layout.getContentsMargins()
        # The button follows the viewport; it must not preserve a previous
        # user-resized width when a new tray mode chooses its default width.
        content_width = max(self.make_block_button.sizeHint().width(),
                            *(block.width() for block in self.palette_blocks.values()),
                            *(heading.minimumSizeHint().width() for heading in self.palette_headers.values()))
        width = max(242, content_width + left + right + 2 * self.palette_scroll.frameWidth()
                    + self.palette_scroll.verticalScrollBar().sizeHint().width())
        available = self.tray_splitter.width() - self.tray_splitter.handleWidth()
        # Long full previews can scroll; leave room to work with the code.
        if self.window.settings.block_tray == "Full":
            width = min(width, max(242, available // 2))
        self.tray_splitter.setSizes([width, max(160, available - width)])

    @property
    def program(self):
        return self.window.project.active_track.sprite.program

    def set_category(self, index):
        if not 0 <= index < len(CATEGORIES):
            return
        self.palette_title.setText(CATEGORIES[index])
        self._resize_palette_end_space()
        self._jumping_category = True
        try:
            self.palette_scroll.verticalScrollBar().setValue(self.palette_headers[CATEGORIES[index]].y())
        finally:
            self._jumping_category = False

    def _resize_palette_end_space(self):
        palette = self.palette_scroll.widget()
        if palette is None:
            return
        layout = palette.layout()
        layout.activate()
        last_header = self.palette_headers[CATEGORIES[-1]]
        last_block = next(block for kind, block in reversed(self.palette_blocks.items())
                          if category(kind) == CATEGORIES[-1])
        section_height = last_block.y() + last_block.height() - last_header.y()
        height = max(0, self.palette_scroll.viewport().height() - section_height)
        if self.palette_end_space.height() != height:
            self.palette_end_space.setFixedHeight(height)
            layout.activate()

    def _palette_scrolled(self, value):
        if self._jumping_category:
            return
        scrollbar = self.palette_scroll.verticalScrollBar()
        index = max((i for i, name in enumerate(CATEGORIES)
                     if self.palette_headers[name].y() <= value + 4), default=0)
        if scrollbar.maximum() > 0 and value == scrollbar.maximum():
            index = len(CATEGORIES) - 1
        self.categories.blockSignals(True)
        self.categories.setCurrentRow(index)
        self.categories.blockSignals(False)
        self.palette_title.setText(CATEGORIES[index])

    def _workspace_signature(self):
        track = self.window.project.active_track
        return (id(self.window.project), track.id, self.program.content(), self.window.project.duration_ticks,
                tuple(self.window.project.variables), tuple(self.window.project.broadcasts),
                (tuple((t.name, t.sprite.id) for t in self.window.project.visual_tracks)
                 if any(node.kind == "get" for node in self.program.nodes()) else ()),
                tuple((c.id, c.name, (id(c.drawing), c.drawing.revision)) for c in track.sprite.costumes),
                tuple((s.id, s.name) for s in track.sprite.sounds), self.custom_catalog_signature())

    def sync(self, *, rebuild_now=False):
        if self._commit_depth:
            self._sync_deferred = True
            return
        self.refresh_custom_palette()
        self.refresh_diagnostic()
        track = self.window.project.active_track
        self.name_label.setText(f"Code: {track.name}")
        if not self.isVisible():
            return
        signature = self._workspace_signature()
        if self._building is not None:
            if signature == self._building[1]:
                return
            self._cancel_build()
        if signature == self._signature:
            return
        if rebuild_now:
            self.rebuild()
            return
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self._rebuild_if_visible)

    def _rebuild_if_visible(self):
        self._pending = False
        if self._commit_depth:
            self._sync_deferred = True
            return
        if self.isVisible():
            self.rebuild()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync()
        self._resize_tray_to_content()

    def hideEvent(self, event):
        self._cancel_build()
        super().hideEvent(event)

    _workspace_fields = ("items", "sockets", "targets", "costume_model", "_costume_model_signature",
                         "_costume_thumbnails", "_signature", "_layout_signature")

    @staticmethod
    def _dispose_workspace(workspace):
        workspace["scene"].clear()
        workspace["scene"].deleteLater()
        workspace["costume_model"].deleteLater()

    def _clear_workspaces(self):
        for workspace in self._workspaces.values():
            self._dispose_workspace(workspace)
        self._workspaces.clear()

    def _switch_workspace(self, track, signature):
        """Keep a bounded cache of complete scenes, including their shared selectors."""
        same_project = self._project is self.window.project
        if not same_project:
            self._clear_workspaces()
        cached = self._workspaces.pop(track.id, None)
        if cached is not None and cached["_signature"] != signature:
            self._dispose_workspace(cached)
            cached = None
        old = {name: getattr(self, name, None) for name in self._workspace_fields}
        old["scene"] = self.view.scene()
        old["bounds"] = self.view.sceneRect()
        if same_project and self._signature is not None:
            self._workspaces[self._track_id] = old
        self.view.setScene(QGraphicsScene(self.view) if cached is None else cached["scene"])
        if not same_project or self._signature is None:
            self._dispose_workspace(old)
        if cached is None:
            self.items, self.sockets, self.targets = {}, [], []
            self.costume_model = QStandardItemModel(self)
            self._costume_model_signature = None
            self._costume_thumbnails = {}
            self._signature = self._layout_signature = None
        else:
            for name in self._workspace_fields:
                setattr(self, name, cached[name])
            self.view.setSceneRect(cached["bounds"])
        track_ids = {t.id for t in self.window.project.visual_tracks}
        for track_id in list(self._workspaces):
            if track_id not in track_ids:
                self._dispose_workspace(self._workspaces.pop(track_id))
        while (len(self._workspaces) > MAX_CACHED_WORKSPACES or
               sum(len(w["items"]) for w in self._workspaces.values()) > MAX_CACHED_BLOCKS):
            self._dispose_workspace(self._workspaces.popitem(last=False)[1])
        return cached is not None

    def _cancel_build(self):
        self._build_timer.stop()
        self.loading_overlay.hide()
        if self._building is None:
            return
        self._building[0].close()
        self._building = None
        self.view.scene().clear()
        self.items.clear()
        self.sockets, self.targets = [], []
        self._signature = self._layout_signature = None
        self._rebuilding = False
        self.setEnabled(True)

    def _continue_build(self):
        if self._building is None:
            return
        iterator, signature, layout_signature, state = self._building
        if signature[:2] != (id(self.window.project), self.window.project.active_track.id):
            self._cancel_build()
            self.sync()
            return
        deadline = perf_counter() + .008
        try:
            for _ in range(32):
                next(iterator)
                if perf_counter() >= deadline:
                    break
        except StopIteration:
            try:
                self._finish_layout(signature, layout_signature, state)
            except Exception:
                self._cancel_build()
                raise
            self._building = None
            self._rebuilding = False
            self.setEnabled(True)
            self.loading_overlay.hide()
            self.name_label.setText(f"Code: {self.window.project.active_track.name}")
            return
        except Exception:
            self._cancel_build()
            raise
        self._build_timer.start(0)

    def _finish_layout(self, signature, layout_signature, state, previous_bounds=None):
        bounds = self.view.scene().itemsBoundingRect().adjusted(-100, -100, 500, 500)
        bounds = bounds.united(QRectF(0, 0, 1000, 800))
        if previous_bounds is not None:
            bounds = bounds.united(previous_bounds)
        self.view.setSceneRect(bounds)
        self.view.horizontalScrollBar().setValue(state[1])
        self.view.verticalScrollBar().setValue(state[2])
        self._signature = signature
        self._layout_signature = layout_signature

    def _sync_costume_model(self):
        costumes = self.window.project.active_track.sprite.costumes
        signature = tuple((c.id, c.name, c.drawing, c.drawing.revision) for c in costumes)
        if signature == self._costume_model_signature:
            return
        # Each block keeps its own selection, while all selectors share one
        # list of names and thumbnails for the active sprite.
        model = QStandardItemModel(self)
        for label, target in COSTUME_CHOICES:
            item = QStandardItem(label)
            item.setData(target, Qt.ItemDataRole.UserRole)
            model.appendRow(item)
        thumbnails = {}
        for costume in costumes:
            drawing = costume.drawing
            cached = self._costume_thumbnails.get(costume.id)
            if cached is None or cached[0] is not drawing or cached[1] != drawing.revision:
                thumbnail = image_for(drawing).scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio,
                                                      Qt.TransformationMode.FastTransformation)
                cached = (drawing, drawing.revision, QIcon(QPixmap.fromImage(thumbnail)))
            thumbnails[costume.id] = cached
            item = QStandardItem(cached[2], costume.name)
            item.setData(costume.id, Qt.ItemDataRole.UserRole)
            model.appendRow(item)
        self.costume_model.deleteLater()
        self.costume_model = model
        self._costume_model_signature = signature
        self._costume_thumbnails = thumbnails

    @staticmethod
    def _positions_only_layout_change(previous, current, previous_content, current_content):
        if (previous is None or len(previous) != len(current) or previous[:2] != current[:2]
                or previous[3:5] != current[3:5] or len(previous[2]) != len(current[2])):
            return False
        if any((old[0], old[3:]) != (new[0], new[3:])
               for old, new in zip(previous[2], current[2])):
            return False
        if not any(old[1:3] != new[1:3] for old, new in zip(previous[2], current[2])):
            return False
        # The tuple above tracks geometry. Confirm that operands and nested
        # blocks also stayed the same before translating existing controls.
        old_content, new_content = json.loads(previous_content), json.loads(current_content)
        for content in (old_content, new_content):
            for stack in content["stacks"]:
                stack.pop("x")
                stack.pop("y")
        return old_content == new_content

    def _translate_stacks(self, previous, current):
        deltas = {new[0]: QPointF(new[1] - old[1], new[2] - old[2])
                  for old, new in zip(previous[2], current[2]) if old[1:3] != new[1:3]}
        if not deltas:
            return
        for item in self.items.values():
            delta = deltas.get(item.stack_id)
            if delta is not None:
                item.setPos(item.pos() + delta)
        self.targets = [(owner, index, point + deltas[self.items[block_id].stack_id]
                         if block_id in self.items and self.items[block_id].stack_id in deltas else point,
                         width, block_id)
                        for owner, index, point, width, block_id in self.targets]

    def rebuild(self):
        if self._commit_depth:
            self._sync_deferred = True
            return
        self._pending = False
        self._cancel_build()
        track = self.window.project.active_track
        signature = self._workspace_signature()
        switching = self._track_id != track.id or self._project is not self.window.project
        previous_bounds = self.view.sceneRect()
        if self.drag is not None:
            self.cancel_move()
        if self._track_id is not None:
            self._states[self._track_id] = (self.selected_id, self.view.horizontalScrollBar().value(),
                                           self.view.verticalScrollBar().value())
        if self._project is not self.window.project:
            self._states.clear()
        state = self._states.get(track.id, (None, 0, 0))
        if switching:
            self.clear_palette_preview()
            self.hide_insertion()
            cached = self._switch_workspace(track, signature)
            self._track_id, self._project = track.id, self.window.project
            self.selected_id = state[0]
            if cached:
                self.select(self.selected_id)
                self.view.horizontalScrollBar().setValue(state[1])
                self.view.verticalScrollBar().setValue(state[2])
                return
        self._sync_costume_model()
        layout_signature = (id(self.window.project), track.id, tuple(
            (s.id, s.x, s.y, (s.event.id, s.event.mode, s.event.broadcast) if s.event else None,
             tuple((c.id, c.kind) for c in s.commands))
            for s in self.program.stacks),
            tuple(self.window.project.variables), tuple(self.window.project.broadcasts),
            (tuple((t.name, t.sprite.id) for t in self.window.project.visual_tracks)
             if any(node.kind == "get" for node in self.program.nodes()) else ()),
            tuple((c.id, c.name, (id(c.drawing), c.drawing.revision)) for c in track.sprite.costumes),
            tuple((s.id, s.name) for s in track.sprite.sounds))
        layout_signature += (self.custom_catalog_signature(),)
        if not self.program.is_static:
            layout_signature += (self.program.content(),)
        if self._layout_signature == layout_signature:
            # Operand edits, undo, timing changes, and stage dragging keep the
            # same controls alive so keyboard focus and selection survive.
            for stack in self.program.stacks:
                blocks = ([(stack.event, stack.event.tick)] if stack.event else []) + [
                    (c, operand(c)) for c in stack.commands]
                for block, value in blocks:
                    item = self.items[block.id]
                    if item.input is not None and item.input.saved_value != value:
                        item.input.saved_value = value
                        item.input.setValue(value)
                    item.update()
            self._signature = signature
            return
        if (not switching and self._layout_signature is not None
                and self._positions_only_layout_change(self._layout_signature, layout_signature,
                                                       self._signature[2], signature[2])):
            self._translate_stacks(self._layout_signature, layout_signature)
            self._finish_layout(signature, layout_signature, state, previous_bounds)
            return
        self._rebuilding = True
        try:
            self.clear_palette_preview()
            self.hide_insertion()
            self.insertion = None
            large = sum(1 for _ in self.program.nodes()) >= ASYNC_LAYOUT_BLOCKS
            if large:
                self.loading_overlay.start("Rendering code…")
            if not self.items and large:
                # No old controls are being reused, so this layout can be
                # canceled safely if the user selects another sprite.
                self._signature = self._layout_signature = None
                self._building = (self.iter_build_stacks(), signature, layout_signature, state)
                self.setEnabled(False)
                self.name_label.setText(f"Code: {track.name} (loading...)")
                self._build_timer.start(0)
                return
            self.build_stacks(reuse=not switching)
            self._finish_layout(signature, layout_signature, state, None if switching else previous_bounds)
        finally:
            if self._building is None:
                self._rebuilding = False
                self.loading_overlay.hide()

    def select(self, block_id):
        self.selected_id = block_id
        for value, item in self.items.items():
            item.setSelected(value == block_id)

    @staticmethod
    def locate(program, block_id):
        for stack in program.stacks:
            if stack.event and stack.event.id == block_id:
                return stack, -1
            for index, command in enumerate(stack.commands):
                if command.id == block_id:
                    return stack, index
        return None, None

    def commit(self, program):
        # Evaluating a changed program may pump Qt events. Keep queued
        # refreshes from deleting a dropdown or field inside its own signal.
        self._commit_depth += 1
        try:
            self._commit_program(program)
        finally:
            self._commit_depth -= 1
            if not self._commit_depth and self._sync_deferred:
                self._sync_deferred = False
                QTimer.singleShot(0, lambda: self.sync(rebuild_now=True))

    @staticmethod
    def _only_stack_positions_changed(old, new):
        if old.execution_order != new.execution_order or len(old.stacks) != len(new.stacks):
            return False
        moved = False
        for before, after in zip(old.stacks, new.stacks):
            if (before.id != after.id or before.event != after.event
                    or before.commands != after.commands):
                return False
            moved |= (before.x, before.y) != (after.x, after.y)
        return moved

    def _commit_program(self, program):
        if program.content() == self.program.content():
            self.sync()
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        sprite = self.window.project.active_track.sprite
        old = sprite.program
        layout_only = self._only_stack_positions_changed(old, program)
        old_tick = self.window.project.playhead_tick
        checkpoint = self.window._sprite_state()
        try:
            sprite.program = program
            from .custom_blocks import normalize_calls
            normalize_calls(self.window.project)
            self.window.project.playhead_tick = min(old_tick, self.window.project.duration_ticks)
            self.window.project.validate()
        except ValueError as error:
            self.window.project.restore(checkpoint)
            QMessageBox.warning(self, "Code could not be changed", str(error))
            self.rebuild()
            return
        self.window._sprite_checkpoint = checkpoint
        if layout_only:
            self.window._sprite_edited(code_layout_only=True)
        else:
            self.window._sprite_edited()
        self.sync()

    @staticmethod
    def workspace_position(point):
        return tuple(max(-MAX_WORKSPACE_COORDINATE, min(MAX_WORKSPACE_COORDINATE, round(v)))
                     for v in (point.x(), point.y()))


    def hide_insertion(self):
        if self.insertion is not None:
            self.view.scene().removeItem(self.insertion)
            self.insertion = None



    def edit_value(self, block_id, value):
        if self._track_id != self.window.project.active_visual_track_id:
            return
        program = deepcopy(self.program)
        stack, index = self.locate(program, block_id)
        if stack is None:
            return
        if index == -1:
            stack.event.tick = value
        else:
            command = stack.commands[index]
            if isinstance(command, WaitCommand):
                command.ticks = value
            elif isinstance(command, CostumeCommand):
                command.costume_id = value
            elif isinstance(command, MotionCommand):
                command.value = value
        self.commit(program)


    def copy_selected(self):
        copied = self.selected_blocks()
        if copied is not None:
            self._block_clipboard = copied

    def duplicate_selected(self):
        copied = self.selected_blocks()
        if copied is None:
            return
        item = self.items[self.selected_id]
        self.insert_copy(copied, item.pos() + QPointF(item.width + 24, 24), snap=False)

    def add_paste_action(self, menu, point):
        action = menu.addAction("Paste", lambda: self.paste_blocks(point))
        action.setEnabled(self._block_clipboard is not None)

    def clean_up(self):
        if self.drag is not None or self._building is not None or not self.program.stacks:
            return
        bounds = {}
        for item in self.items.values():
            rect = item.sceneBoundingRect()
            previous = bounds.get(item.stack_id)
            bounds[item.stack_id] = rect if previous is None else previous.united(rect)
        program = deepcopy(self.program)
        column_height = max(360, self.view.viewport().height() / self.view.zoom)
        x, y, width = 24, 24, 0
        for stack in sorted(program.stacks, key=lambda stack: (stack.x, stack.y)):
            rect = bounds.get(stack.id, QRectF(0, 0, 160, BLOCK_HEIGHT))
            height = math.ceil((rect.height() + 48) / 24) * 24
            if y > 24 and y + rect.height() > column_height:
                x += math.ceil((width + 48) / 24) * 24
                y, width = 24, 0
            stack.x, stack.y = self.workspace_position(QPointF(x, y))
            width = max(width, rect.width())
            y += height
        self.commit(program)

    def paste_blocks(self, point):
        if self._block_clipboard is not None:
            self.insert_copy(self._block_clipboard, point)


    @staticmethod
    def remove_stack(program, stack):
        program.stacks.remove(stack)
        program.execution_order.remove(stack.id)



    def over_palette(self, point, screen_position=None):
        if screen_position is None:
            screen_position = self.view.viewport().mapToGlobal(self.view.mapFromScene(point))
        return (self.palette_scroll.isVisible()
                and self.palette_scroll.rect().contains(self.palette_scroll.mapFromGlobal(screen_position)))

    def show_palette_delete(self, deleting):
        self.palette_title.setText("Release to delete" if deleting else self.categories.currentItem().text())
        if deleting:
            self.drag_overlay.setGeometry(self.rect())
            self.drag_overlay.show()
            self.drag_overlay.raise_()
            self.drag_overlay.update()
        else:
            self.drag_overlay.hide()

    def preview_move(self, point, screen_position=None):
        if self.drag is None:
            return
        delta = point - self.drag["press"]
        if not self.drag["moved"] and delta.manhattanLength() < QApplication.startDragDistance():
            return
        self.drag["moved"] = True
        for block_id, position in self.drag["positions"].items():
            self.items[block_id].setPos(position + delta)
            self.items[block_id].setZValue(10)
        deleting = self.over_palette(point, screen_position)
        self.show_palette_delete(deleting)
        if deleting:
            self.hide_insertion()
            return
        origin = self.items[self.drag["block_id"]].pos()
        self.show_insertion(origin, self.drag["index"] == -1, self.drag["positions"])

    def cancel_move(self):
        self.clear_palette_preview()
        if self.drag is not None:
            drag, self.drag = self.drag, None
            for value, position in drag["positions"].items():
                self.items[value].setPos(position)
                self.items[value].setZValue(0)
        self.hide_insertion()
        self.show_palette_delete(False)


from .nested_code_ui import NestedEditorMixin


class CodeEditor(NestedEditorMixin, _CodeEditorBase):
    """The native workspace with recursive sockets and structured bodies."""
