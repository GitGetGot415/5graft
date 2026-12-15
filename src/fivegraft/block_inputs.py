"""Native input widgets for blocks and reporter sockets."""

from __future__ import annotations

import json
import math

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QFontMetricsF, QIcon, QPalette, QPainter
from PySide6.QtWidgets import (
    QLineEdit, QMenu, QSpinBox, QComboBox,
    QStyle, QStyleOptionComboBox, QStyleOptionFrame, QStyleOptionSpinBox,
    QStyledItemDelegate, QStyleOptionViewItem,
)

from .appearance import css_color
from .code import (
    MAX_POSITION, MIN_POSITION, MAX_PROJECT_TICK, Block, COSTUME_CHOICES, ALL_SOUNDS, validate_socket,
)
from .block_registry import (
    BLOCKS, OPERATOR_CHOICES, OPERATOR_LABELS, Input,
    MATH_FUNCTIONS, C_BLOCK_CHOICES, WAIT_MODES,
)
from .block_style import (
    INPUT_HEIGHT, LABELS, TICK_HELP, block_font,
    block_menu_palette, category, input_palette, paint_input_background,
    text_width, tooltip,
)


from .values import value, text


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
        foreground = (self.parent().editor.window.theme.block_text if selected else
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
        self.width_limit_label = "Previous costume"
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
        if getattr(self, "width_limit_label", None) == "Previous costume":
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
        self.width_limit_label = {"costume": "Previous costume", "sound": "Choose sound"}.get(spec.type)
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


def parse_literal(source):
    try:
        result = json.loads(source)
    except (ValueError, json.JSONDecodeError):
        result = source
    return value(result)


def literal_text(v, socket=None):
    if socket == "temp_variable":
        return v
    return json.dumps(v, ensure_ascii=False) if isinstance(v, str) else text(v)


class LiteralInput(QLineEdit):
    def __init__(self, editor, node, spec, v):
        super().__init__(literal_text(v, spec.type))
        self.editor, self.node_id, self.spec, self.saved = editor, node.id, spec, v
        self.block_category = BLOCKS[node.kind].category
        self.setAccessibleName(f"{BLOCKS[node.kind].label}: {spec.name} ({spec.type})")
        self.setToolTip("Enter or leave the field to commit. Escape cancels. Right-click to insert a reporter.")
        if spec.type == "temp_variable":
            self.setMaxLength(255)
            self.setToolTip("Type a temporary variable name. Names are case-sensitive and local to this stack execution. "
                            "Enter or leave the field to commit. Escape cancels.")
        if node.kind == "sound" and spec.name == "start_time":
            self.setAccessibleName("sound: start time in seconds")
            self.setToolTip("Position in seconds after the sound's trimmed beginning; 0 starts at the beginning. "
                            "Ignored for stop and reset. "
                            "Enter or leave the field to commit. Right-click to insert a reporter.")
        elif node.kind in ("sound_effect", "sound_filter"):
            unit = ("percent" if node.inputs.get("effect") == "volume" else "semitones") if spec.name == "value" else {
                "frequency": "Hz", "peak": "resonance Q"}.get(spec.name, spec.type)
            self.setAccessibleName(f"{BLOCKS[node.kind].label}: {spec.name} ({unit})")
            self.setToolTip(BLOCKS[node.kind].help + " Enter or leave the field to commit. Right-click to insert a reporter.")
        self.setMinimumWidth(24)
        self.setMaximumWidth(180)
        self.setFixedHeight(INPUT_HEIGHT)
        inset = 12 if spec.type == "boolean" else 6
        self.setTextMargins(inset, 0, inset, 0)
        apply_input_palette(self)
        self.textChanged.connect(lambda: self.setFixedWidth(min(180, max(24,
            self.fontMetrics().horizontalAdvance(self.text()) + 2 * inset + 4))))
        self.textChanged.emit(self.text())
        self.editingFinished.connect(self.commit)

    def paintEvent(self, event):
        paint_input_background(self, self.spec.type == "boolean")
        super().paintEvent(event)

    def commit(self):
        if self.editor._rebuilding:
            return
        try:
            v = self.text() if self.spec.type == "temp_variable" else parse_literal(self.text())
            validate_socket(v, self.spec.type)
        except ValueError as error:
            self.setText(literal_text(self.saved, self.spec.type))
            self.editor.diagnostic.setText(str(error))
            return
        if v != self.saved or type(v) is not type(self.saved):
            self.saved = v
            self.editor.edit_input(self.node_id, self.spec.name, v)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setText(literal_text(self.saved, self.spec.type))
            self.editor.view.setFocus()
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        # A menu parented to an embedded input becomes part of its block's scene stacking.
        proxy = menu.graphicsProxyWidget()
        if proxy is not None:
            proxy.setWidget(None)
            proxy.deleteLater()
        menu.setParent(self.editor.view, menu.windowFlags())
        if self.spec.type != "temp_variable":
            self.editor.reporter_menu(menu, self.node_id, self.spec)
        menu.exec(event.globalPos())
        menu.deleteLater()

