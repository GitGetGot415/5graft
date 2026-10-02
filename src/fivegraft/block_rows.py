"""Nested socket rows, labels, and block body geometry."""


from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsPathItem, QGraphicsProxyWidget, QHBoxLayout, QLabel,
    QMenu, QPushButton, QWidget,
)

from .appearance import css_color

from .custom_blocks import definitions, argument_specs

from .block_registry import (
    BLOCKS, REPORTERS, INPUT_CHOICES, OPERATOR_CHOICES,
    OPERATOR_LABELS, CONDITIONALS, CHAIN_KINDS, C_BLOCK_KINDS,
    BLOCK_LAYOUTS, DROPDOWN_TYPES,
)
from .code import Block, node_inputs, block_input_specs, chain_input_count, MAX_COMMANDS, selector_spec
from .block_style import (
    ANIMATION_ICON_GAP, ANIMATION_ICON_HEIGHT, ANIMATION_ICON_WIDTH, BLOCK_HEIGHT,
    CLOUD_ICON_GAP, CLOUD_ICON_HEIGHT, CLOUD_ICON_WIDTH, HAT_RISE,
    SOUND_ICON_GAP, SOUND_ICON_HEIGHT, SOUND_ICON_WIDTH, VARIABLE_ICON_GAP,
    VARIABLE_ICON_HEIGHT, VARIABLE_ICON_WIDTH, block_font, block_path,
    category, category_color, paint_animation_icon, paint_cloud_icon,
    paint_sound_icon, paint_variable_icon,
)
from .block_items import BlockItem
from .block_inputs import CBlockInput, LiteralInput, MathInput, OperatorInput, ReferenceInput, WaitModeInput


BODY_INSET = 18


class AdjustmentButton(QPushButton):
    """Compact native button with a crisp symbol independent of the UI font."""

    def __init__(self, symbol, editor, category):
        super().__init__(symbol)
        self.editor, self.category = editor, category
        self.setFixedSize(14, 14)

    def paintEvent(self, event):

        painter = QPainter(self)
        active = self.isEnabled()
        highlighted = active and (self.underMouse() or self.hasFocus() or self.isDown())
        foreground = QColor(self.editor.window.theme.block_text)
        overlay = QColor("white" if foreground == QColor("black") else "black")
        overlay.setAlpha(65 if highlighted else 35 if active else 15)
        painter.setBrush(overlay)
        border = QColor(foreground)
        border.setAlpha(180)
        painter.setPen(QPen(border, 1) if self.hasFocus() else Qt.PenStyle.NoPen)
        painter.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))
        foreground.setAlpha(round(foreground.alpha() * (1 if active else 100 / 255)))
        painter.setPen(QPen(foreground, 2))
        center = QPointF(self.width() / 2, self.height() / 2)
        painter.drawLine(center - QPointF(3, 0), center + QPointF(3, 0))
        if self.text() == "+":
            painter.drawLine(center - QPointF(0, 3), center + QPointF(0, 3))


def adjustment_button(symbol, name, tip, enabled, callback, editor, category):
    button = AdjustmentButton(symbol, editor, category)
    button.setAccessibleName(name)
    button.setToolTip(tip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setEnabled(enabled)
    button.clicked.connect(callback)
    return button


def adjustment_controls():
    controls = QWidget()
    controls.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    layout = QHBoxLayout(controls)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    return controls, layout


def widget_scene_point(widget, point):
    parent = widget
    while parent.graphicsProxyWidget() is None:
        parent = parent.parentWidget()
    offset = QPointF(widget.mapTo(parent, QPoint(0, 0)))
    return parent.graphicsProxyWidget().mapToScene(offset + point)


class BlockLabel(QLabel):
    def set_variable_icon(self, temporary=False):
        self.has_variable_icon = self.editor.window.settings.block_icons
        self.temporary_variable_icon = temporary
        self.setContentsMargins(VARIABLE_ICON_WIDTH + VARIABLE_ICON_GAP if self.has_variable_icon else 0, 0, 0, 0)
        self.setAccessibleName(("Temporary variables: " if temporary else "Variables: ") + self.accessibleName())

    def set_global_icon(self):
        self.has_cloud_icon = self.editor.window.settings.block_icons
        self.setContentsMargins(CLOUD_ICON_WIDTH + CLOUD_ICON_GAP if self.has_cloud_icon else 0, 0, 0, 0)
        self.setAccessibleName("Global custom block: " + self.text())

    def paintEvent(self, event):
        super().paintEvent(event)
        if getattr(self, "has_variable_icon", False):
            painter = QPainter(self)
            paint_variable_icon(painter, QRectF(0, (self.height() - VARIABLE_ICON_HEIGHT) // 2,
                                               VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT),
                                self.editor.window.theme.block_text, self.temporary_variable_icon)
        if getattr(self, "has_cloud_icon", False):
            painter = QPainter(self)
            paint_cloud_icon(painter, QRectF(0, (self.height() - CLOUD_ICON_HEIGHT) // 2,
                                            CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT),
                             self.editor.window.theme.block_text)

    def point(self, event):
        # QGraphicsProxyWidget synthesizes globalPosition without the view's
        # zoom. Map local widget coordinates through the proxy instead.
        return widget_scene_point(self, event.position())

    def screen_point(self, point):
        view = self.editor.view
        return view.viewport().mapToGlobal(view.mapFromScene(point))


class ReporterLabel(BlockLabel):
    def __init__(self, editor, node):
        super().__init__(OPERATOR_LABELS.get(node.kind, BLOCKS[node.kind].label))
        self.editor, self.node = editor, node
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName(OPERATOR_LABELS.get(node.kind, BLOCKS[node.kind].label) +
                               " reporter; drag to detach")
        if BLOCKS[node.kind].category in ("Variables", "Temporary"):
            self.set_variable_icon(temporary=BLOCKS[node.kind].category == "Temporary")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.begin_reporter_move(self.node.id, self.point(event), self.parentWidget())
            event.accept()

    def mouseMoveEvent(self, event):
        point = self.point(event)
        self.editor.preview_move(point, self.screen_point(point))
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = self.point(event)
            self.editor.finish_move(point, self.screen_point(point))
            event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self.editor.view)
        menu.addAction("Detach reporter", lambda: self.editor.detach_reporter(self.node.id))
        menu.addAction("Delete reporter", lambda: self.editor.delete_node(self.node.id))
        menu.exec(event.globalPos())
        menu.deleteLater()


class StatementLabel(BlockLabel):
    def __init__(self, editor, node):
        super().__init__(BLOCKS[node.kind].label)
        self.editor, self.node = editor, node
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.has_sound_icon = editor.window.settings.block_icons and BLOCKS[node.kind].category == "Sound"
        self.has_animation_icon = editor.window.settings.block_icons and BLOCKS[node.kind].category == "Animation"
        if BLOCKS[node.kind].category in ("Variables", "Temporary"):
            self.setAccessibleName(self.text() + " block")
            self.set_variable_icon(temporary=BLOCKS[node.kind].category == "Temporary")
        if self.has_sound_icon or self.has_animation_icon:
            icon_width = (SOUND_ICON_WIDTH + SOUND_ICON_GAP if self.has_sound_icon else
                          ANIMATION_ICON_WIDTH + ANIMATION_ICON_GAP)
            self.setContentsMargins(icon_width, 0, 0, 0)
            self.setAccessibleName(("Sound" if self.has_sound_icon else "Animation") + ": " + self.text() + " block")

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.has_sound_icon or self.has_animation_icon:
            painter = QPainter(self)
            color = self.editor.window.theme.block_text
            if self.has_sound_icon:
                paint_sound_icon(painter, QRectF(0, (self.height() - SOUND_ICON_HEIGHT) / 2,
                                               SOUND_ICON_WIDTH, SOUND_ICON_HEIGHT), color)
            else:
                paint_animation_icon(painter, QRectF(0, (self.height() - ANIMATION_ICON_HEIGHT) // 2,
                                                   ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT), color)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.select(self.node.id)
            self.editor.view.setFocus()
            self.editor.begin_move(self.node.id, self.point(event),
                                   single=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))

    def mouseMoveEvent(self, event):
        point = self.point(event)
        self.editor.preview_move(point, self.screen_point(point))

    def mouseReleaseEvent(self, event):
        point = self.point(event)
        self.editor.finish_move(point, self.screen_point(point))

    def contextMenuEvent(self, event):
        self.editor.select(self.node.id)
        menu = QMenu(self.editor.view)
        menu.addAction("Duplicate", self.editor.duplicate_selected)
        menu.addAction("Copy", self.editor.copy_selected)
        menu.addAction("Delete", self.editor.delete_selected)
        self.editor.add_input_menu(menu, self.node.id)
        menu.exec(event.globalPos())
        menu.deleteLater()


class InputRow(QWidget):
    def __init__(self, editor, node, *, reporter=False, paint_background=True, specs=None, label_text=None):
        super().__init__()
        self.editor = editor
        definition = BLOCKS[node.kind]
        self.definition, self.reporter = definition, reporter
        self.result = editor.block_result(node)
        self.paint_background = paint_background
        self.setAccessibleName(OPERATOR_LABELS.get(node.kind, definition.label) +
                               (" reporter" if reporter else " block inputs"))
        self.setFont(block_font())
        self.refresh_colors()
        row = QHBoxLayout(self)
        row.setContentsMargins(14 if reporter else 8, 2, 14 if reporter else 8, 2)
        row.setSpacing(5)
        main_header = specs is None
        if node.kind in ("custom_call", "custom_reporter", "custom_argument", "custom_boolean"):
            self._custom_contents(row, node, reporter)
            self.adjustSize()
            return
        if node.kind in BLOCK_LAYOUTS:
            self._layout_contents(row, node, reporter)
            if node.kind in CHAIN_KINDS:
                self._add_input_controls(row, node)
            self.adjustSize()
            return
        if main_header and node.kind in C_BLOCK_KINDS:
            if isinstance(node.inputs.get("_selector"), Block):
                self._add_socket(row, node, selector_spec(node))
            else:
                widget = CBlockInput(editor, node)
                row.addWidget(widget)
                editor.sockets.append((node.id, selector_spec(node), widget))
        else:
            label = ReporterLabel(editor, node) if reporter else StatementLabel(editor, node)
            if label_text is not None:
                label.setText(label_text)
            row.addWidget(label)
        if node.kind == "math":
            spec = BLOCKS["math"].inputs[0]
            if isinstance(node.inputs["function"], Block):
                self._add_socket(row, node, spec)
            else:
                widget = MathInput(editor, node)
                row.addWidget(widget)
                editor.sockets.append((node.id, spec, widget))
        if main_header and node.kind in ("wait", "wait_until"):
            if isinstance(node.inputs.get("_selector"), Block):
                self._add_socket(row, node, selector_spec(node))
            else:
                widget = WaitModeInput(editor, node)
                row.addWidget(widget)
                editor.sockets.append((node.id, selector_spec(node), widget))
        if main_header:
            specs = block_input_specs(node)
            if node.kind in CONDITIONALS and "_selector" not in node.inputs:
                specs = specs[:1]
        for spec in specs:
            if spec.name == "_selector" or main_header and spec.name.startswith("condition_"):
                continue
            if node.kind == "event" and (spec.name == "tick" and node.inputs["mode"] == "receive" or
                    spec.name == "broadcast" and node.inputs["mode"] == "tick"):
                continue
            if node.kind == "graphics" and node.inputs["mode"] in ("reset", "show", "hide") and spec.name != "mode":
                continue
            if (node.kind in ("go_to", "rotation", "layering", "graphics", "sound_effect", "sound_filter", "var", "temp_var") and
                    spec.name in ("ticks", "curve", "easing") and not isinstance(node.inputs["mode"], Block) and node.inputs["mode"] != "tween"):
                continue
            if node.kind == "sound" and spec.name == "start_time":
                if node.inputs.get("mode") in ("stop", "reset"):
                    continue
                row.addWidget(QLabel("from"))
            if node.kind == "math" and spec.name == "function":
                continue
            if node.kind in OPERATOR_CHOICES and spec.name == "b":
                if isinstance(node.inputs.get("_selector"), Block):
                    self._add_socket(row, node, selector_spec(node))
                else:
                    widget = OperatorInput(editor, node)
                    row.addWidget(widget)
                    editor.sockets.append((node.id, selector_spec(node), widget))
            elif (len(specs) > 1 and node.kind not in OPERATOR_CHOICES and
                  node.kind not in (*CHAIN_KINDS, "math", "graphics", "rotation", "layering", "sound", "sound_effect", "sound_filter",
                                    "var", "temp_var", "get") and spec.name != "mode"):
                row.addWidget(QLabel("costume" if spec.type == "costume" else
                                     "type" if spec.name == "curve" else spec.name.replace("_id", "")))
            if node.kind == "graphics" and spec.name == "value":
                row.addWidget(QLabel("effect by" if node.inputs["mode"] == "change" else "effect to"))
            if node.kind == "graphics" and spec.name in ("ticks", "curve", "easing"):
                row.addWidget(QLabel("type" if spec.name == "curve" else spec.name))
            if node.kind in ("sound_effect", "sound_filter"):
                change = node.inputs["mode"] == "change"
                label = {"sound_id": "of sound", "value": "by" if change else "to",
                         "frequency": "by frequency" if change else "to frequency", "peak": "Hz peak (Q)",
                         "ticks": "ticks", "curve": "type", "easing": "easing"}.get(spec.name)
                if label:
                    row.addWidget(QLabel(label))
            if node.kind in ("var", "temp_var") and spec.name == "value":
                row.addWidget(QLabel("by" if node.inputs["mode"] == "change" else "to"))
            if node.kind in ("var", "temp_var") and spec.name in ("ticks", "curve", "easing"):
                row.addWidget(QLabel("type" if spec.name == "curve" else spec.name))
            if node.kind in ("rotation", "layering"):
                label = {"value": "by" if node.inputs["mode"] == "change" else "to",
                         "ticks": "ticks", "curve": "type", "easing": "easing"}.get(spec.name)
                if label:
                    row.addWidget(QLabel(label))
            if node.kind == "get" and spec.name == "sprite_id":
                row.addWidget(QLabel("of"))
            self._add_socket(row, node, spec)
            if node.kind == "sound_effect" and spec.name == "value":
                row.addWidget(QLabel("%" if node.inputs["effect"] == "volume" else "semitones"))
        if main_header and node.kind in CHAIN_KINDS:
            self._add_input_controls(row, node)
        self.adjustSize()

    def _add_socket(self, row, node, spec):
        v = node.inputs.get(spec.name, spec.default)
        if isinstance(v, Block):
            widget = InputRow(self.editor, v, reporter=True)
        elif spec.type in ("costume", "sound", "sprite", "variable", "broadcast") or spec.type in INPUT_CHOICES:
            widget = ReferenceInput(self.editor, node, spec, v)
        else:
            widget = LiteralInput(self.editor, node, spec, v)
        row.addWidget(widget)
        if spec.type in ("number", "boolean", "value", "text", *DROPDOWN_TYPES):
            self.editor.sockets.append((node.id, spec, widget))

    def fit_width(self):
        self.adjustSize()

    def _layout_contents(self, row, node, reporter):
        specs = {spec.name: spec for spec in block_input_specs(node)}
        layout = BLOCK_LAYOUTS[node.kind]
        if node.kind == "join":
            layout += tuple(specs)
        for token in layout:
            if token == "@label":
                row.addWidget(ReporterLabel(self.editor, node) if reporter else StatementLabel(self.editor, node))
            elif token in specs:
                self._add_socket(row, node, specs[token])
            else:
                row.addWidget(QLabel(token))

    def _add_input_controls(self, row, node):
        self.input_controls, buttons = adjustment_controls()
        controls = (
            ("+", "Add input", "Add an input." if node.kind == "join" else "Add an input and operator.",
             chain_input_count(node) < MAX_COMMANDS, self.editor.add_reporter_input, "add_input_button"),
            ("-", "Remove input", "Remove the last input; its reporter detaches beside this block.",
             chain_input_count(node) > 2, self.editor.remove_reporter_input, "remove_input_button"))
        for symbol, name, tip, enabled, handler, attribute in controls:
            button = adjustment_button(symbol, name, tip, enabled,
                lambda checked=False, node_id=node.id, change=handler: change(node_id),
                self.editor, self.definition.category)
            buttons.addWidget(button)
            setattr(self, attribute, button)
        row.addWidget(self.input_controls)

    def _custom_contents(self, row, node, reporter):
        catalog = definitions(self.editor.window.project)
        target = catalog[node.inputs["definition"]][1].event
        label_type = ReporterLabel if reporter else StatementLabel
        if node.kind in ("custom_argument", "custom_boolean"):
            part = next(p for p in target.parts if p["id"] == node.inputs["parameter"])
            label = label_type(self.editor, node)
            label.setText(part["text"])
            row.addWidget(label)
            return
        specs = {spec.name: spec for spec in argument_specs(target)}
        if target.global_scope and self.editor.window.settings.block_icons and target.parts[0]["kind"] != "label":
            badge = label_type(self.editor, node)
            badge.setText("")
            badge.set_global_icon()
            row.addWidget(badge)
        for index, part in enumerate(target.parts):
            if part["kind"] == "label":
                label = label_type(self.editor, node)
                label.setText(part["text"])
                if target.global_scope and index == 0:
                    label.set_global_icon()
                row.addWidget(label)
                continue
            spec = specs["arg_" + part["id"]]
            child = node.inputs[spec.name]
            widget = (InputRow(self.editor, child, reporter=True) if isinstance(child, Block) else
                      LiteralInput(self.editor, node, spec, child))
            widget.setAccessibleName(part["text"] + " custom input")
            row.addWidget(widget)
            self.editor.sockets.append((node.id, spec, widget))

    def refresh_colors(self):

        foreground = self.editor.window.theme.block_text
        self.setStyleSheet("InputRow { background: transparent; border: none; } "
                           f"QLabel {{ color: {css_color(foreground)}; background: transparent; }}")
        for button in self.findChildren(AdjustmentButton):
            button.update()

    def drag_pixmap(self):
        # A standalone header normally uses its graphics item's background.
        # Include a background when grabbing just the widget for a drag preview.
        previous = self.paint_background
        self.paint_background = True
        try:
            return self.grab()
        finally:
            self.paint_background = previous

    def paintEvent(self, event):
        if not self.paint_background:
            return
        color = category_color(self.definition.category, self.editor.window.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(color)
        painter.setPen(QPen(color.darker(150), 1))
        path = QPainterPath()
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.reporter and self.result == "boolean":
            path.moveTo(12, r.top())
            for x, y in ((r.right() - 12, r.top()), (r.right(), r.center().y()),
                         (r.right() - 12, r.bottom()), (12, r.bottom()), (r.left(), r.center().y())):
                path.lineTo(x, y)
            path.closeSubpath()
        elif self.reporter:
            path.addRoundedRect(r, 12, 12)
        else:
            path.addRect(r)
        painter.drawPath(path)


class RichBlockItem(QGraphicsPathItem):
    def __init__(self, editor, stack, block, kind, index):
        super().__init__()
        self.editor, self.stack_id, self.block_id = editor, stack.id, block.id
        self.kind, self.index = kind, index
        self.input = None
        self.setFlag(self.GraphicsItemFlag.ItemIsSelectable)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        display = block if isinstance(block, Block) else Block(block.id, block.kind, node_inputs(block))
        self.header = InputRow(editor, display, reporter=kind in REPORTERS, paint_background=False,
                               label_text="if" if kind in CONDITIONALS else None)
        self.headers = [self.header]
        proxy = QGraphicsProxyWidget(self)
        proxy.setWidget(self.header)
        self.width = self.header.sizeHint().width()
        self.header_height = max(BLOCK_HEIGHT, self.header.sizeHint().height())
        self.header.resize(self.width, self.header_height)
        self.hat = kind == "event"
        self.height = self.header_height + (HAT_RISE if self.hat else 0)
        if self.hat:
            proxy.setPos(0, HAT_RISE)
        self.setToolTip(BLOCKS[kind].help or BLOCKS[kind].label)
        self.layout_shape([])

    def layout_shape(self, openings):
        path = QPainterPath()
        if self.kind == "event":
            path = block_path(self.width, True, self.height)
        elif self.kind in REPORTERS:
            if self.header.result == "boolean":
                path.moveTo(12, 0)
                for x, y in ((self.width - 12, 0), (self.width, self.height / 2), (self.width - 12, self.height),
                             (12, self.height), (0, self.height / 2)):
                    path.lineTo(x, y)
                path.closeSubpath()
            else:
                path.addRoundedRect(0, 0, self.width, self.height, 14, 14)
        else:
            path.addRect(0, 0, self.width, self.height)
            for top, bottom in openings:
                cutout = QPainterPath()
                cutout.addRect(BODY_INSET, top, self.width, bottom - top)
                path = path.subtracted(cutout)
        self.setPath(path)

    def paint(self, painter, option, widget=None):
        color = category_color(BLOCKS[self.kind].category, self.editor.window.theme)
        self.setBrush(color)
        self.setPen(QPen(self.editor.window.theme.block_text if self.isSelected() else color.darker(140),
                         3 if self.isSelected() else 1))
        super().paint(painter, option, widget)

    def mousePressEvent(self, event):
        BlockItem.mousePressEvent(self, event)

    def mouseMoveEvent(self, event):
        self.editor.preview_move(event.scenePos(), event.screenPos())

    def mouseReleaseEvent(self, event):
        self.editor.finish_move(event.scenePos(), event.screenPos())

    def contextMenuEvent(self, event):
        self.editor.select(self.block_id)
        menu = QMenu()
        menu.addAction("Duplicate", self.editor.duplicate_selected)
        menu.addAction("Copy", self.editor.copy_selected)
        self.editor.add_paste_action(menu, event.scenePos())
        menu.addAction("Delete", self.editor.delete_selected)
        self.editor.add_input_menu(menu, self.block_id)
        menu.exec(event.screenPos())

