"""Recursive native block inputs, body drop targets, and data definition controls."""

from copy import deepcopy
import json
import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication,
    QGraphicsOpacityEffect, QGraphicsPathItem, QGraphicsProxyWidget, QGraphicsScene, QHBoxLayout, QLabel, QLineEdit,
    QInputDialog, QMenu, QMessageBox, QDialog, QPushButton, QWidget)

from .block_registry import (BLOCKS, REPORTERS, accepts, INPUT_CHOICES,
                             OPERATOR_CHOICES, OPERATOR_LABELS, PALETTE_KINDS, palette_label, CONDITIONALS, CHAIN_KINDS,
                             C_BLOCK_KINDS, C_BLOCK_CHOICES, WAIT_MODES, BLOCK_LAYOUTS, DROPDOWN_TYPES)
from .code import (Block, CodeStack, EventHat, CustomHat, MotionCommand, WaitCommand, CostumeCommand,
    MOTION_KINDS, new_id, make_block, node_inputs, set_input, walk_nodes, operand,
    locate_node, validate_socket, block_input_specs, block_body_names,
    add_conditional_branch, remove_conditional_branch, add_chain_input, remove_chain_input, chain_input_count, MAX_COMMANDS,
    selector_spec)
from .values import value, text

BODY_INSET = 18


class AdjustmentButton(QPushButton):
    """Compact native button with a crisp symbol independent of the UI font."""

    def __init__(self, symbol, editor, category):
        super().__init__(symbol)
        self.editor, self.category = editor, category
        self.setFixedSize(14, 14)

    def paintEvent(self, event):
        from .appearance import block_text_color

        painter = QPainter(self)
        active = self.isEnabled()
        highlighted = active and (self.underMouse() or self.hasFocus() or self.isDown())
        foreground = block_text_color(self.editor.window.settings)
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
        from .code_ui import INPUT_HEIGHT, apply_input_palette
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
        from .code_ui import paint_input_background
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


def widget_scene_point(widget, point):
    parent = widget
    while parent.graphicsProxyWidget() is None:
        parent = parent.parentWidget()
    offset = QPointF(widget.mapTo(parent, QPoint(0, 0)))
    return parent.graphicsProxyWidget().mapToScene(offset + point)


class BlockLabel(QLabel):
    def set_variable_icon(self, temporary=False):
        from .code_ui import VARIABLE_ICON_WIDTH, VARIABLE_ICON_GAP
        self.has_variable_icon = self.editor.window.settings.block_icons
        self.temporary_variable_icon = temporary
        self.setContentsMargins(VARIABLE_ICON_WIDTH + VARIABLE_ICON_GAP if self.has_variable_icon else 0, 0, 0, 0)
        self.setAccessibleName(("Temporary variables: " if temporary else "Variables: ") + self.accessibleName())

    def set_global_icon(self):
        from .code_ui import CLOUD_ICON_WIDTH, CLOUD_ICON_GAP
        self.has_cloud_icon = self.editor.window.settings.block_icons
        self.setContentsMargins(CLOUD_ICON_WIDTH + CLOUD_ICON_GAP if self.has_cloud_icon else 0, 0, 0, 0)
        self.setAccessibleName("Global custom block: " + self.text())

    def paintEvent(self, event):
        super().paintEvent(event)
        if getattr(self, "has_variable_icon", False):
            from .appearance import block_text_color
            from .code_ui import VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT, paint_variable_icon
            painter = QPainter(self)
            paint_variable_icon(painter, QRectF(0, (self.height() - VARIABLE_ICON_HEIGHT) // 2,
                                               VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT),
                                block_text_color(self.editor.window.settings), self.temporary_variable_icon)
        if getattr(self, "has_cloud_icon", False):
            from .appearance import block_text_color
            from .code_ui import CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT, paint_cloud_icon
            painter = QPainter(self)
            paint_cloud_icon(painter, QRectF(0, (self.height() - CLOUD_ICON_HEIGHT) // 2,
                                            CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT),
                             block_text_color(self.editor.window.settings))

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
            from .code_ui import (SOUND_ICON_WIDTH, SOUND_ICON_GAP, ANIMATION_ICON_WIDTH, ANIMATION_ICON_GAP)
            icon_width = (SOUND_ICON_WIDTH + SOUND_ICON_GAP if self.has_sound_icon else
                          ANIMATION_ICON_WIDTH + ANIMATION_ICON_GAP)
            self.setContentsMargins(icon_width, 0, 0, 0)
            self.setAccessibleName(("Sound" if self.has_sound_icon else "Animation") + ": " + self.text() + " block")

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.has_sound_icon or self.has_animation_icon:
            from .appearance import block_text_color
            from .code_ui import (SOUND_ICON_WIDTH, SOUND_ICON_HEIGHT, paint_sound_icon,
                                  ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT, paint_animation_icon)
            painter = QPainter(self)
            color = block_text_color(self.editor.window.settings)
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
        from .code_ui import block_font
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
            from .code_ui import CBlockInput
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
            from .code_ui import MathInput
            spec = BLOCKS["math"].inputs[0]
            if isinstance(node.inputs["function"], Block):
                self._add_socket(row, node, spec)
            else:
                widget = MathInput(editor, node)
                row.addWidget(widget)
                editor.sockets.append((node.id, spec, widget))
        if main_header and node.kind in ("wait", "wait_until"):
            from .code_ui import WaitModeInput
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
                from .code_ui import OperatorInput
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
            from .code_ui import ReferenceInput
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
        from .custom_blocks import definitions, argument_specs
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
        from .appearance import block_text_color, css_color

        foreground = block_text_color(self.editor.window.settings)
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
        from .code_ui import category_color
        color = category_color(self.definition.category, self.editor.window.settings)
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
        from .code_ui import BLOCK_HEIGHT, HAT_RISE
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
            from .code_ui import block_path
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
        from .appearance import block_text_color
        from .code_ui import category_color
        color = category_color(BLOCKS[self.kind].category, self.editor.window.settings)
        self.setBrush(color)
        self.setPen(QPen(block_text_color(self.editor.window.settings) if self.isSelected() else color.darker(140),
                         3 if self.isSelected() else 1))
        super().paint(painter, option, widget)

    def mousePressEvent(self, event):
        from .code_ui import BlockItem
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


class NestedEditorMixin:
    def custom_catalog_signature(self):
        from .custom_blocks import definitions, return_types
        catalog = definitions(self.window.project)
        self._custom_results = return_types(catalog)
        return tuple((owner, ref, tuple(tuple(p.items()) for p in stack.event.parts),
                      stack.event.global_scope, self._custom_results[ref])
                     for ref, (owner, stack) in catalog.items())

    def block_result(self, node):
        if node.kind == "custom_reporter":
            return self._custom_results.get(node.inputs["definition"], "value")
        return BLOCKS[node.kind].result

    def refresh_custom_palette(self):
        from .custom_blocks import available_definitions, make_call, signature
        from .custom_block_ui import CustomPaletteBlock
        sid = self.window.project.active_track.sprite.id
        current = (id(self.window.project), sid, self.custom_catalog_signature())
        if current == getattr(self, "_custom_palette_signature", None):
            return
        self._custom_palette_signature = current
        row = self.palette_rows["Custom"]
        for token in list(self.palette_blocks):
            if token.startswith("custom:"):
                widget = self.palette_blocks.pop(token)
                row.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        for ref, stack in available_definitions(self.window.project, sid).items():
            token = "custom:" + ref
            widget = CustomPaletteBlock(self, token, make_call(stack), signature(stack.event), stack.event.parts)
            self.palette_blocks[token] = widget
            row.addWidget(widget)
        self.refresh_block_tray()

    def palette_kind(self, token):
        return self.default_block(token).kind if token.startswith(("custom:", "arg:")) else token

    def _commit_custom_project(self, change):
        checkpoint = self.window._sprite_state()
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        self._commit_depth += 1
        try:
            change(self.window.project)
            self.window.project.validate()
            self.window._sprite_checkpoint = checkpoint
            self.window._sprite_edited()
        except ValueError as error:
            self.window.project.restore(checkpoint)
            QMessageBox.warning(self, "Custom block could not be changed", str(error))
        finally:
            self._commit_depth -= 1
            self._sync_deferred = False
            self.sync()

    def open_custom_editor(self, ref=None):
        from .custom_block_ui import CustomBlockDialog
        from .custom_blocks import definitions, normalize_calls, delete_definition
        hat = definitions(self.window.project)[ref][1].event if ref else None
        editor = CustomBlockDialog(self.window.settings, hat, self)
        if editor.exec() != QDialog.DialogCode.Accepted:
            return
        draft = editor.draft

        def change(project):
            if ref:
                target = definitions(project)[ref][1].event
                removed = {p["id"] for p in target.parts} - {p["id"] for p in draft.parts}
                target.parts, target.global_scope = deepcopy(draft.parts), draft.global_scope
                normalize_calls(project)
                if removed:
                    delete_definition(project, ref, parameters=removed)
            else:
                stack = CodeStack(new_id(), 40, 60 + len(self.program.stacks) * 45, draft)
                self.program.stacks.append(stack)
                self.program.execution_order.append(stack.id)
            self.selected_id = draft.id

        self._commit_custom_project(change)

    def delete_custom_definition(self, ref):
        from .custom_blocks import uses, delete_definition
        count, sprites = uses(self.window.project, ref)
        message = (f"Deleting this custom block will also delete all {count} uses across {sprites} sprites "
                   "in this project. Delete the definition and its uses?")
        result = QMessageBox.warning(self, "Delete custom block", message,
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Cancel)
        if result == QMessageBox.StandardButton.Yes:
            self.selected_id = None
            self._commit_custom_project(lambda project: delete_definition(project, ref))

    def build_execution_controls(self, layout):
        footer = QHBoxLayout()
        self.seed_button = QPushButton("Set seed")
        self.seed_button.setAccessibleName("Set project random seed")
        self.seed_button.clicked.connect(self.set_seed)
        footer.addWidget(self.seed_button)
        self.seed_label = QLabel()
        self.seed_label.setAccessibleName("Project random seed")
        footer.addWidget(self.seed_label)
        footer.addStretch()
        layout.addLayout(footer)
        self.diagnostic = QLabel()
        self.diagnostic.setWordWrap(True)
        self.diagnostic.setAccessibleName("Code diagnostic")
        self.diagnostic.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.diagnostic)

    def set_seed(self):
        project = self.window.project
        seed, accepted = QInputDialog.getInt(self, "Set random seed",
            "Seed (the same seed reproduces the same random sequence):",
            project.random_seed, -(2 ** 31), 2 ** 31 - 1)
        if not accepted or seed == project.random_seed:
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        self.window._sprite_checkpoint = self.window._sprite_state()
        project.random_seed = seed
        self.window._sprite_edited()

    def refresh_diagnostic(self):
        project = self.window.project
        self.seed_label.setText(f"Seed: {project.random_seed}")
        self.seed_button.setToolTip("Set the saved project seed for random math. "
                                   "Playback, scrubbing, and exports use the same sequence.")
        try:
            project.evaluator().evaluate(project.playhead_tick)
            self.diagnostic.setText("")
        except ValueError as error:
            self.diagnostic.setText(str(error))

    def build_stacks(self, *, stacks=None, scene=None, items=None, reuse=False):
        for _ in self.iter_build_stacks(stacks=stacks, scene=scene, items=items, reuse=reuse):
            pass

    def iter_build_stacks(self, *, stacks=None, scene=None, items=None, reuse=False):
        """Yield between blocks so large first-time layouts can share the UI thread."""
        from .code_ui import BLOCK_HEIGHT, CONTROL_FOOTER_HEIGHT, BlockItem, CostumeInput
        from shiboken6 import delete
        scene = self.view.scene() if scene is None else scene
        items = self.items if items is None else items
        previous = dict(items) if reuse else {}
        items.clear()
        self.sockets, self.targets = [], []

        def simple_item(stack, node, kind, index):
            item = previous.get(node.id)
            if (type(item) is BlockItem and item.kind == kind and
                    (kind != "event" or item.event_mode == node.mode)):
                previous.pop(node.id)
                item.stack_id, item.index = stack.id, index
                if item.input is not None:
                    if kind == "event" and node.mode == "receive":
                        item.input.refresh_broadcasts()
                    value = (node.broadcast if node.mode == "receive" else node.tick) if kind == "event" else operand(node)
                    if type(item.input) is CostumeInput and item.input.model() is not self.costume_model:
                        item.input.setModel(self.costume_model)
                        item.input.setValue(value)
                    elif item.input.saved_value != value:
                        item.input.setValue(value)
                    item.input.saved_value = value
                item.setVisible(True)
                item.update()
                return item
            return BlockItem(self, stack, node, kind, index)

        def build(stack, nodes, owner, x, y):
            for index, node in enumerate(nodes):
                rich = isinstance(node, Block) or any(isinstance(v, Block) for v in node_inputs(node).values())
                item = (RichBlockItem(self, stack, node, node.kind, index) if rich else
                        simple_item(stack, node, node.kind, index))
                if item.scene() is None:
                    scene.addItem(item)
                item.setPos(x, y)
                items[node.id] = item
                item.owner = owner
                item.setSelected(node.id == self.selected_id)
                if not rich and item.input is not None and node.kind in (*MOTION_KINDS, "wait"):
                    self.sockets.append((node.id, BLOCKS[node.kind].inputs[0], item.input))
                if not rich and node.kind == "wait":
                    self.sockets.append((node.id, selector_spec(node), item.mode_input))
                if not rich and node.kind == "switch_costume":
                    self.sockets.append((node.id, BLOCKS[node.kind].inputs[0], item.input))
                yield
                openings = []
                for branch_index, body_name in enumerate(block_body_names(node)):
                    body = node.bodies[body_name]
                    if branch_index and node.kind in CONDITIONALS:
                        specs = () if body_name == "else" else (block_input_specs(node)[branch_index],)
                        row = InputRow(self, node, paint_background=False, specs=specs,
                                       label_text="else" if body_name == "else" else "else if")
                        item.headers.append(row)
                        proxy = QGraphicsProxyWidget(item)
                        proxy.setWidget(row)
                        proxy.setPos(BODY_INSET, item.height - CONTROL_FOOTER_HEIGHT)
                        row.resize(row.sizeHint().width(), max(BLOCK_HEIGHT, row.sizeHint().height()))
                        item.height = proxy.pos().y() + row.height()
                        item.width = max(item.width, row.width() + 18)
                    top = y + item.height
                    body_owner = (node.id, body_name)
                    self.targets.append((body_owner, 0, QPointF(x + BODY_INSET, top), item.width, node.id))
                    bottom = yield from build(stack, body, body_owner, x + BODY_INSET, top)
                    item.width = max(item.width, *(items[n.id].width + BODY_INSET for n in body), 120)
                    bottom = max(bottom, top + BLOCK_HEIGHT)
                    openings.append((top - y, bottom - y))
                    item.height = bottom - y + CONTROL_FOOTER_HEIGHT
                if node.kind in CONDITIONALS:
                    controls, layout = adjustment_controls()
                    for symbol, name, tip, handler, attribute in (
                            ("+", "Add else branch", "Add else; further clicks insert else if before the final else.",
                             self.add_else_branch, "branch_button"),
                            ("-", "Remove else branch", "Remove the last else if, then else. Its blocks detach beside this block.",
                             self.remove_else_branch, "remove_branch_button")):
                        button = adjustment_button(symbol, name, tip, symbol == "+" or "else" in node.bodies,
                            lambda checked=False, node_id=node.id, change=handler: change(node_id),
                            self, BLOCKS[node.kind].category)
                        layout.addWidget(button)
                        setattr(item, attribute, button)
                    controls.adjustSize()
                    proxy = QGraphicsProxyWidget(item)
                    proxy.setWidget(controls)
                    proxy.setPos(item.width - controls.width() - 2,
                                 item.height - (CONTROL_FOOTER_HEIGHT + controls.height()) / 2)
                if openings:
                    item.layout_shape(openings)
                    item.setZValue(-1)
                y += item.height
                if node.kind not in REPORTERS:
                    self.targets.append((owner, index + 1, QPointF(x, y), item.width, node.id))
            return y
        for stack in self.program.stacks if stacks is None else stacks:
            y = stack.y
            if stack.event:
                if isinstance(stack.event, CustomHat):
                    from .custom_block_ui import CustomDefinitionItem
                    item = CustomDefinitionItem(self, stack)
                else:
                    if any(isinstance(v, Block) for v in node_inputs(stack.event).values()):
                        item = RichBlockItem(self, stack, Block(stack.event.id, "event", node_inputs(stack.event)), "event", -1)
                    else:
                        item = simple_item(stack, stack.event, "event", -1)
                        self.sockets.append((stack.event.id, BLOCKS["event"].inputs[0], item.mode_input))
                        if stack.event.mode == "receive":
                            self.sockets.append((stack.event.id, BLOCKS["event"].inputs[2], item.input))
                if item.scene() is None:
                    scene.addItem(item)
                item.setPos(stack.x, y)
                item.owner = stack.id
                item.setSelected(stack.event.id == self.selected_id)
                items[stack.event.id] = item
                y += item.height
                self.targets.append((stack.id, 0, QPointF(stack.x, y), item.width, stack.event.id))
                yield
            yield from build(stack, stack.commands, stack.id, stack.x, y)
        # Rebuilds run after mouse-release handling. Explicitly dispose removed
        # graphics items and their embedded controls without clearing survivors.
        for item in previous.values():
            scene.removeItem(item)
            delete(item)

    def palette_drag_pixmap(self, kind):
        """Render the same geometry and inputs as a newly placed block."""
        node = self.default_block(kind)
        stack = CodeStack(new_id(), 0, 0, node if isinstance(node, EventHat) else None,
                          [] if isinstance(node, EventHat) else [node])
        scene = QGraphicsScene()
        sockets, targets = self.sockets, self.targets
        try:
            self.build_stacks(stacks=[stack], scene=scene, items={})
            bounds = scene.itemsBoundingRect()
            # Render at the current display scale to avoid a blurry preview
            # when zoomed in. The pixmap's logical size stays in scene units.
            scale = self.view.zoom * self.devicePixelRatioF()
            pixmap = QPixmap(max(1, math.ceil(bounds.width() * scale)),
                             max(1, math.ceil(bounds.height() * scale)))
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            scene.render(painter, QRectF(0, 0, pixmap.width(), pixmap.height()), bounds)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            return pixmap, bounds.topLeft()
        finally:
            scene.clear()
            self.sockets, self.targets = sockets, targets

    @staticmethod
    def body_container(program, owner):
        if isinstance(owner, tuple):
            return locate_node(program, owner[0])[3].bodies[owner[1]]
        return next(s.commands for s in program.stacks if s.id == owner)

    def snap_target(self, point, hat=False, excluded=()):
        if hat:
            return None
        candidates = []
        for owner, index, target, width, previous in getattr(self, "targets", []):
            if previous in excluded or isinstance(owner, tuple) and owner[0] in excluded:
                continue
            dx, dy = abs(point.x() - target.x()), abs(point.y() - target.y())
            if dx <= 85 and dy <= 24:
                candidates.append((dx + dy * 2, owner, index, target))
        return min(candidates, key=lambda c: c[0])[1:] if candidates else None

    def show_insertion(self, point, hat=False, excluded=()):
        self.hide_insertion()
        target = self.snap_target(point, hat, excluded)
        if target:
            path = QPainterPath()
            path.moveTo(0, 0)
            path.lineTo(160, 0)
            self.insertion = self.view.scene().addPath(path, QPen(self.palette().text().color(), 5))
            self.insertion.setPos(target[2])
            self.insertion.setZValue(1000)
        return target

    def socket_target(self, point, result, excluded=()):
        # The smallest containing socket wins (nested reporters overlap their parents).
        candidates = []
        for node_id, spec, widget in getattr(self, "sockets", []):
            if node_id in excluded or not accepts(spec.type, result):
                continue
            parent = widget
            while parent is not None and parent.graphicsProxyWidget() is None:
                parent = parent.parentWidget()
            if parent is None:
                continue
            rect = QRectF(widget.rect())
            rect.translate(widget.mapTo(parent, QPoint(0, 0)))
            rect = parent.graphicsProxyWidget().mapRectToScene(rect)
            x_margin, y_margin = 8 / self.view.zoom, 6 / self.view.zoom
            if rect.adjusted(-x_margin, -y_margin, x_margin, y_margin).contains(point):
                candidates.append((rect.width() * rect.height(), node_id, spec, rect))
        return min(candidates, key=lambda c: c[0])[1:] if candidates else None

    def show_socket_insertion(self, target):
        from .code_ui import socket_path
        self.insertion = self.view.scene().addPath(
            socket_path(target[2], target[1].type == "boolean"), QPen(QColor("#55CC77"), 3))
        self.insertion.setZValue(1001)

    def palette_insertion(self, point, kind):
        kind = self.palette_kind(kind)
        if kind in REPORTERS:
            self.hide_insertion()
            target = self.socket_target(point, BLOCKS[kind].result)
            if target:
                self.show_socket_insertion(target)
                self.insertion.setZValue(1000)
        else:
            self.show_insertion(point, kind == "event")

    def default_block(self, kind):
        if kind.startswith("custom:"):
            from .custom_blocks import available_definitions, make_call
            catalog = available_definitions(self.window.project, self.window.project.active_track.sprite.id)
            return make_call(catalog[kind[7:]])
        if kind.startswith("arg:"):
            from .custom_blocks import available_definitions
            _, ref, parameter = kind.split(":")
            catalog = available_definitions(self.window.project, self.window.project.active_track.sprite.id)
            part = next(p for p in catalog[ref].event.parts if p["id"] == parameter)
            return Block(new_id(), "custom_boolean" if part["kind"] == "boolean" else "custom_argument",
                         {"definition": ref, "parameter": parameter})
        if kind == "event":
            return EventHat(new_id())
        if kind in MOTION_KINDS:
            return MotionCommand(new_id(), kind, 10 if kind.startswith("change") else 0)
        if kind == "wait":
            return WaitCommand(new_id(), 30)
        if kind == "switch_costume":
            return CostumeCommand(new_id(), self.window.project.active_track.sprite.active_costume_id)
        if kind in ("sound", "sound_effect", "sound_filter"):
            sounds = self.window.project.active_track.sprite.sounds
            return make_block(kind, sound_id=sounds[0].id if sounds else "")
        return make_block(kind)

    def detached(self, program, node, point):
        x, y = self.workspace_position(point)
        stack = CodeStack(new_id(), x, y, node if isinstance(node, EventHat) else None,
                          [] if isinstance(node, EventHat) else [node])
        program.stacks.append(stack)
        program.execution_order.append(stack.id)
        return stack

    def replace_input(self, program, node_id, name, replacement, *, keep_old=True):
        stack, container, key, node = locate_node(program, node_id)
        if name == "_selector" and not isinstance(node, Block):
            node = Block(node.id, node.kind, node_inputs(node))
            container[key] = node
        old = node_inputs(node).get(name)
        if keep_old and isinstance(old, Block):
            self.detached(program, old, QPointF(40, 60 + len(program.stacks) * 45))
        set_input(node, name, replacement)
        if name == "_selector":
            if isinstance(replacement, Block):
                for spec in block_input_specs(node):
                    node.inputs.setdefault(spec.name, deepcopy(spec.default))
            else:
                node.inputs.pop(name, None)
                allowed = {spec.name for spec in block_input_specs(node)}
                for extra in set(node.inputs) - allowed:
                    child = node.inputs.pop(extra)
                    if isinstance(child, Block):
                        self.detached(program, child, QPointF(40, 60 + len(program.stacks) * 45))

    def create_block(self, kind, point):
        token = kind
        kind = self.palette_kind(kind)
        if kind not in BLOCKS:
            return
        try:
            node = self.default_block(token)
        except ValueError as error:
            self.diagnostic.setText(str(error))
            return
        program = deepcopy(self.program)
        if kind in REPORTERS:
            target = self.socket_target(point, BLOCKS[kind].result)
            if target is None and self.socket_target(point, "value") is not None:
                self.diagnostic.setText("This reporter does not fit this input.")
                return
            if target:
                self.replace_input(program, target[0], target[1].name, node)
            else:
                self.detached(program, node, point)
        else:
            target = self.snap_target(point, isinstance(node, EventHat))
            if target:
                self.body_container(program, target[0]).insert(target[1], node)
            else:
                self.detached(program, node, point)
        self.selected_id = node.id
        self.commit(program)

    def add_reporter_input(self, node_id):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or found[3].kind not in CHAIN_KINDS:
            return
        add_chain_input(found[3])
        self.selected_id = node_id
        self.commit(program)

    def remove_reporter_input(self, node_id):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or found[3].kind not in CHAIN_KINDS or chain_input_count(found[3]) <= 2:
            return
        removed = remove_chain_input(found[3])
        if isinstance(removed, Block):
            item = self.items.get(node_id)
            # Nested reporters share their containing statement's graphics item.
            if node_id not in self.items:
                item = next(item for item in self.items.values() if hasattr(item, "header") and
                            any(label.node.id == node_id for header in item.headers
                                for label in header.findChildren(ReporterLabel)))
            self.detached(program, removed, item.pos() + QPointF(item.width + 40, 0))
        self.selected_id = node_id
        self.commit(program)

    def add_else_branch(self, node_id):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or found[3].kind not in CONDITIONALS:
            return
        add_conditional_branch(found[3])
        self.selected_id = node_id
        self.commit(program)

    def remove_else_branch(self, node_id):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or found[3].kind not in CONDITIONALS or "else" not in found[3].bodies:
            return
        condition, body = remove_conditional_branch(found[3])
        item = self.items[node_id]
        point = item.pos() + QPointF(item.width + 40, 0)
        if isinstance(condition, Block):
            self.detached(program, condition, point)
            point += QPointF(0, max(header.height() for header in item.headers) + 24)
        if body:
            self.detached(program, body[0], point).commands = body
        self.selected_id = node_id
        self.commit(program)

    def edit_operator(self, node_id, kind):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or kind not in OPERATOR_CHOICES.get(found[3].kind, ()):
            return
        found[3].kind = kind
        self.commit(program)

    def edit_c_block(self, node_id, kind):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or found[3].kind not in C_BLOCK_KINDS or kind not in dict(C_BLOCK_CHOICES).values():
            return
        node = found[3]
        if kind == ("if" if node.kind == "if_else" else node.kind):
            return
        replacement = make_block(kind)
        item = self.items[node_id]
        point = item.pos() + QPointF(item.width + 40, 0)
        for name, value in node.inputs.items():
            if name in replacement.inputs:
                replacement.inputs[name] = value
            elif isinstance(value, Block):
                self.detached(program, value, point)
                point += QPointF(0, 60)
        for name, body in node.bodies.items():
            if name != "body" and body:
                self.detached(program, body[0], point).commands = body
                point += QPointF(0, max(60, 32 * len(body)))
        node.kind, node.inputs = replacement.kind, replacement.inputs
        node.bodies = {"body": node.bodies["body"]}
        self.selected_id = node_id
        self.commit(program)

    def edit_event_mode(self, node_id, mode):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or not isinstance(found[3], EventHat) or mode not in INPUT_CHOICES["event_mode"]:
            return
        node = found[3]
        if mode == node.mode:
            return
        node.mode = mode
        self.selected_id = node_id
        self.commit(program)

    def edit_wait_mode(self, node_id, kind):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None or found[3].kind not in ("wait", "wait_until") or kind not in dict(WAIT_MODES).values():
            return
        _, container, key, node = found
        if kind == node.kind:
            return
        item = self.items[node_id]
        point = item.pos() + QPointF(item.width + 40, 0)
        old_input = node_inputs(node)["ticks" if kind == "wait_until" else "condition"]
        if isinstance(old_input, Block):
            self.detached(program, old_input, point)
        replacement = WaitCommand(node.id, 30) if kind == "wait" else make_block("wait_until")
        replacement.id = node.id
        container[key] = replacement
        self.selected_id = node_id
        self.commit(program)

    def edit_input(self, node_id, name, v):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None:
            return
        node = found[3]
        set_input(node, name, v)
        self.commit(program)

    def edit_value(self, block_id, v):
        found = locate_node(self.program, block_id)
        if found is None:
            return
        node = found[3]
        if isinstance(node, EventHat):
            return super().edit_value(block_id, v)
        self.edit_input(block_id, next(iter(node_inputs(node))), v)

    def reporter_menu(self, menu, node_id, spec):
        submenu = menu.addMenu("Insert reporter: " + spec.name)
        for kind in PALETTE_KINDS:
            if kind in REPORTERS and accepts(spec.type, BLOCKS[kind].result):
                submenu.addAction(palette_label(kind), lambda k=kind: self.insert_reporter(node_id, spec.name, k))

    def add_input_menu(self, menu, node_id):
        node = locate_node(self.program, node_id)[3]
        if isinstance(node, EventHat):
            for spec in BLOCKS["event"].inputs:
                self.reporter_menu(menu, node_id, spec)
            return
        if node.kind == "graphics" and node.inputs["mode"] in ("reset", "show", "hide"):
            return
        for spec in block_input_specs(node):
            if spec.type in ("number", "boolean", "text", "value", *DROPDOWN_TYPES):
                self.reporter_menu(menu, node_id, spec)
        selector = selector_spec(node)
        if selector is not None and "_selector" not in node_inputs(node):
            self.reporter_menu(menu, node_id, selector)

    def insert_reporter(self, node_id, name, kind):
        try:
            node = self.default_block(kind)
        except ValueError as error:
            self.diagnostic.setText(str(error))
            return
        program = deepcopy(self.program)
        self.replace_input(program, node_id, name, node)
        self.commit(program)

    def remove_node(self, program, node_id, *, suffix=False):
        stack, container, key, node = locate_node(program, node_id)
        if container is None:
            self.remove_stack(program, stack)
            return stack
        if isinstance(container, list):
            nodes = container[key:] if suffix else [node]
            if suffix:
                del container[key:]
            else:
                del container[key:key + 1]
            if not stack.commands and stack.event is None:
                self.remove_stack(program, stack)
            return nodes
        parent = container if not isinstance(container, dict) else next(n for n in program.nodes() if node_inputs(n).get(key) is node)
        specs = BLOCKS["event"].inputs if isinstance(parent, EventHat) else block_input_specs(parent)
        spec = next(i for i in specs if i.name == key)
        default = (self.window.project.active_track.sprite.active_costume_id
                   if spec.type == "costume" else spec.default)
        self.replace_input(program, parent.id, key, deepcopy(default), keep_old=False)
        return [node]

    def drop_reporter(self, node_id, point, *, position=None):
        found = locate_node(self.program, node_id)
        if found is None or found[3].kind not in REPORTERS:
            return
        node = found[3]
        excluded = {n.id for n in walk_nodes([node])}
        raw_target = self.socket_target(point, "value")
        if raw_target and raw_target[0] in excluded:
            return
        target = self.socket_target(point, BLOCKS[node.kind].result, excluded)
        if raw_target and target is None:
            self.diagnostic.setText("This reporter does not fit this input.")
            return
        if target and node_inputs(locate_node(self.program, target[0])[3]).get(target[1].name) is node:
            return
        program = deepcopy(self.program)
        moved = self.remove_node(program, node_id)[0]
        if target:
            self.replace_input(program, target[0], target[1].name, moved)
        else:
            # Socket targeting follows the pointer, but a free drop preserves
            # the grab offset and therefore the preview's top-left position.
            self.detached(program, moved, point if position is None else position)
        self.commit(program)

    def detach_reporter(self, node_id):
        self.drop_reporter(node_id, QPointF(60, 80 + len(self.program.stacks) * 60))

    def delete_node(self, node_id):
        found = locate_node(self.program, node_id)
        if found and isinstance(found[3], CustomHat):
            self.delete_custom_definition(node_id)
            return
        program = deepcopy(self.program)
        self.remove_node(program, node_id)
        self.commit(program)

    def delete_selected(self, *, whole_stack=False):
        if self.drag:
            self.cancel_move()
            return
        found = locate_node(self.program, self.selected_id)
        if found:
            if isinstance(found[3], CustomHat) or whole_stack and isinstance(found[0].event, CustomHat):
                self.delete_custom_definition(found[0].event.id)
                return
            program = deepcopy(self.program)
            if whole_stack:
                self.remove_stack(program, next(s for s in program.stacks if s.id == found[0].id))
            else:
                self.remove_node(program, self.selected_id)
            self.selected_id = None
            self.commit(program)

    def selected_blocks(self):
        found = locate_node(self.program, self.selected_id)
        if not found:
            return None
        stack, container, key, node = found
        if container is None:
            copied = deepcopy(stack)
        else:
            copied = CodeStack(new_id(), commands=deepcopy(container[key:] if isinstance(container, list) else [node]))
        sprite = self.window.project.active_track.sprite
        return copied, {c.id: c.name for c in sprite.costumes}, {s.id: s.name for s in sprite.sounds}

    def insert_copy(self, copied, point, *, snap=True):
        from .code import Program
        source, costume_names, sound_names = copied
        sprite = self.window.project.active_track.sprite
        costume_mapping = {ref: next((c.id for c in sprite.costumes if c.id == ref or c.name == name), sprite.active_costume_id)
                           for ref, name in costume_names.items()}
        sound_mapping = {ref: next((s.id for s in sprite.sounds if s.id == ref or s.name == name), "")
                         for ref, name in sound_names.items()}
        stack = Program([source], [source.id]).duplicate(costume_mapping, sound_mapping).stacks[0]
        stack.x, stack.y = self.workspace_position(point)
        program = deepcopy(self.program)
        reporter = len(stack.commands) == 1 and stack.commands[0].kind in REPORTERS
        target = self.snap_target(point, stack.event is not None or reporter) if snap else None
        if target:
            body = self.body_container(program, target[0])
            body[target[1]:target[1]] = stack.commands
        else:
            program.stacks.append(stack)
            program.execution_order.append(stack.id)
        self.selected_id = stack.event.id if stack.event else stack.commands[0].id
        self.commit(program)

    def begin_move(self, block_id, point, *, single=False):
        self.window.stop_playback()
        stack, container, key, node = locate_node(self.program, block_id)
        nodes = stack.commands if container is None else container[key:] if isinstance(container, list) else [node]
        if single:
            nodes = [] if container is None else [node]
        ids = [n.id for n in walk_nodes(nodes)]
        if container is None:
            ids.insert(0, node.id)
        ids = [n for n in ids if n in self.items]
        self.drag = {"block_id": block_id, "press": point, "single": single,
                     "index": -1 if container is None else key,
                     "positions": {n: self.items[n].pos() for n in ids}, "moved": False,
                     "inputs": {n: self.items[n].input.grab() for n in ids if self.items[n].input is not None}}

    def begin_reporter_move(self, node_id, point, widget):
        self.window.stop_playback()
        self.cancel_move()
        self.select(node_id)
        self.view.setFocus()
        origin = widget_scene_point(widget, QPointF())
        self.drag = {"reporter": node_id, "press": point, "origin": origin, "position": origin,
                     "pixmap": widget.drag_pixmap(), "preview": None, "positions": {}, "moved": False,
                     "source_widget": widget, "source_item": self.items.get(node_id)}

    def preview_move(self, point, screen_position=None):
        if self.drag is None or "reporter" not in self.drag:
            return super().preview_move(point, screen_position)
        drag = self.drag
        delta = point - drag["press"]
        if not drag["moved"] and delta.manhattanLength() < QApplication.startDragDistance():
            return
        drag["moved"] = True
        drag["position"] = drag["origin"] + delta
        if drag["preview"] is None:
            if drag["source_item"] is not None:
                drag["source_opacity"] = drag["source_item"].opacity()
                drag["source_item"].setOpacity(0)
            else:
                # Opacity keeps the embedded label's mouse grab and layout
                # alive while hiding the original reporter and its children.
                effect = QGraphicsOpacityEffect(drag["source_widget"])
                effect.setOpacity(0)
                drag["source_widget"].setGraphicsEffect(effect)
            drag["preview"] = self.view.scene().addPixmap(drag["pixmap"])
            drag["preview"].setZValue(1000)
            drag["preview"].setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        drag["preview"].setPos(drag["position"])
        deleting = self.over_palette(point, screen_position)
        self.show_palette_delete(deleting)
        self.hide_insertion()
        if not deleting:
            node = locate_node(self.program, drag["reporter"])[3]
            target = self.socket_target(point, BLOCKS[node.kind].result, {n.id for n in walk_nodes([node])})
            if target:
                self.show_socket_insertion(target)

    def cancel_move(self):
        if self.drag is not None and "reporter" in self.drag:
            if self.drag["preview"] is not None:
                self.view.scene().removeItem(self.drag["preview"])
                if self.drag["source_item"] is not None:
                    self.drag["source_item"].setOpacity(self.drag["source_opacity"])
                else:
                    self.drag["source_widget"].setGraphicsEffect(None)
            self.drag = None
        super().cancel_move()

    def finish_move(self, point, screen_position=None):
        if self.drag is None:
            return
        # Cleanup restores the original scene before committing the new model.
        # Keep that intermediate layout off screen until the deferred rebuild;
        # rebuilding here would delete the item handling the mouse release.
        resume_updates = self.view.updatesEnabled()
        if resume_updates:
            self.view.setUpdatesEnabled(False)
        try:
            self._finish_move(point, screen_position)
        finally:
            if resume_updates:
                QTimer.singleShot(0, self._finish_drop_repaint)

    def _finish_drop_repaint(self):
        try:
            if self._pending:
                self.rebuild()
        finally:
            self.view.setUpdatesEnabled(True)

    def _finish_move(self, point, screen_position=None):
        if "reporter" in self.drag:
            self.preview_move(point, screen_position)
            drag = self.drag
            deleting = self.over_palette(point, screen_position)
            self.cancel_move()
            if drag["moved"]:
                if deleting:
                    self.delete_node(drag["reporter"])
                else:
                    self.drop_reporter(drag["reporter"], point, position=drag["position"])
            return
        deleting = self.over_palette(point, screen_position)
        self.preview_move(point, screen_position)
        drag = self.drag
        position = QPointF(self.items[drag["block_id"]].pos())
        found = locate_node(self.program, drag["block_id"])
        node = found[3]
        reporter = getattr(node, "kind", None) in REPORTERS
        target = self.snap_target(position, isinstance(node, EventHat) or reporter, drag["positions"])
        self.cancel_move()
        if not drag["moved"]:
            return
        if deleting and isinstance(node, CustomHat):
            self.delete_custom_definition(node.id)
            return
        if reporter and not deleting:
            self.drop_reporter(node.id, point, position=position)
            return
        program = deepcopy(self.program)
        source, container, key, _ = locate_node(program, node.id)
        single = drag["single"]
        if single and container is None and source.commands:
            first_position = self.items[source.commands[0].id].pos()
            remaining = source.commands
            source.commands = []
            detached = self.detached(program, remaining[0], first_position)
            detached.commands = remaining
            if not deleting:
                source.x, source.y = self.workspace_position(position)
            else:
                self.remove_stack(program, source)
                self.selected_id = None
        elif deleting:
            self.remove_node(program, node.id, suffix=not single)
            self.selected_id = None
            for block_id in drag["positions"]:
                self.items[block_id].hide()
        elif container is None:
            source.x, source.y = self.workspace_position(position)
        elif target and target[:2] == (getattr(self.items[node.id], "owner", source.id), key):
            return
        elif (not target and container is source.commands and key == 0 and source.event is None
              and (not single or len(container) == 1)):
            source.x, source.y = self.workspace_position(position)
        else:
            # Targets use indices from before extraction. Reconnect the old
            # neighbors and account for the removed item when moving downward.
            target_body = self.body_container(program, target[0]) if target else None
            target_index = target[1] if target else None
            if single and target_body is container and target_index > key:
                target_index -= 1
            moved = self.remove_node(program, node.id, suffix=not single)
            if target:
                target_body[target_index:target_index] = moved
            else:
                detached = self.detached(program, moved[0], position)
                detached.commands = moved
        self.commit(program)
        if deleting and self.program is not program:
            for block_id in drag["positions"]:
                self.items[block_id].show()
