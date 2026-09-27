"""Recursive native block inputs, body drop targets, and data definition controls."""

from copy import deepcopy
import json

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGraphicsPathItem, QGraphicsProxyWidget, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from .block_registry import (BLOCKS, REPORTERS, MATH_FUNCTIONS, accepts,
                             OPERATOR_CHOICES, OPERATOR_LABELS, PALETTE_KINDS, palette_label, CONDITIONALS)
from .code import (Block, CodeStack, EventHat, MotionCommand, WaitCommand, CostumeCommand,
    VisibilityCommand, MOTION_KINDS, new_id, make_block, node_inputs, set_input, walk_nodes,
    locate_node, validate_socket, command_payload, block_input_specs, block_body_names,
    add_conditional_branch, remove_conditional_branch)
from .values import DataDefinition, value, text
from .runtime import RuntimeDiagnostic


def parse_literal(source):
    try:
        result = json.loads(source)
    except (ValueError, json.JSONDecodeError):
        result = source
    return value(result)


def literal_text(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, str) else text(v)


class LiteralInput(QLineEdit):
    def __init__(self, editor, node, spec, v):
        super().__init__(literal_text(v))
        from .code_ui import INPUT_HEIGHT
        self.editor, self.node_id, self.spec, self.saved = editor, node.id, spec, v
        self.setAccessibleName(f"{BLOCKS[node.kind].label}: {spec.name} ({spec.type})")
        self.setToolTip("Enter or leave the field to commit. Escape cancels. Right-click to insert a reporter.")
        self.setMinimumWidth(45)
        self.setMaximumWidth(180)
        self.setFixedHeight(INPUT_HEIGHT)
        self.setTextMargins(12, 0, 12, 0)
        self.setStyleSheet("QLineEdit { background: transparent; border: none; padding: 0px; }")
        self.textChanged.connect(lambda: self.setFixedWidth(min(180, max(45, self.fontMetrics().horizontalAdvance(self.text()) + 28))))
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
            v = parse_literal(self.text())
            validate_socket(v, self.spec.type)
        except ValueError as error:
            self.setText(literal_text(self.saved))
            self.editor.diagnostic.setText(str(error))
            return
        if v != self.saved or type(v) is not type(self.saved):
            self.saved = v
            self.editor.edit_input(self.node_id, self.spec.name, v)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setText(literal_text(self.saved))
            self.editor.view.setFocus()
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        self.editor.reporter_menu(menu, self.node_id, self.spec)
        menu.exec(event.globalPos())


class ReporterLabel(QLabel):
    def __init__(self, editor, node):
        super().__init__(OPERATOR_LABELS.get(node.kind, BLOCKS[node.kind].label))
        self.editor, self.node = editor, node
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName(BLOCKS[node.kind].label + " reporter; drag to detach")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.begin_reporter_move(self.node.id, self.point(event), self.parentWidget())
            event.accept()

    def point(self, event):
        return self.editor.view.mapToScene(self.editor.view.viewport().mapFromGlobal(event.globalPosition().toPoint()))

    def mouseMoveEvent(self, event):
        self.editor.preview_move(self.point(event), event.globalPosition().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.finish_move(self.point(event), event.globalPosition().toPoint())
            event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("Detach reporter", lambda: self.editor.detach_reporter(self.node.id))
        menu.addAction("Delete reporter", lambda: self.editor.delete_node(self.node.id))
        menu.exec(event.globalPos())


class StatementLabel(QLabel):
    def __init__(self, editor, node):
        super().__init__(BLOCKS[node.kind].label)
        self.editor, self.node = editor, node
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def point(self, event):
        return self.editor.view.mapToScene(self.editor.view.viewport().mapFromGlobal(event.globalPosition().toPoint()))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.select(self.node.id)
            self.editor.view.setFocus()
            self.editor.begin_move(self.node.id, self.point(event))

    def mouseMoveEvent(self, event):
        self.editor.preview_move(self.point(event), event.globalPosition().toPoint())

    def mouseReleaseEvent(self, event):
        self.editor.finish_move(self.point(event), event.globalPosition().toPoint())

    def contextMenuEvent(self, event):
        self.editor.select(self.node.id)
        menu = QMenu(self)
        menu.addAction("Duplicate", self.editor.duplicate_selected)
        menu.addAction("Copy", self.editor.copy_selected)
        menu.addAction("Delete", self.editor.delete_selected)
        if self.node.kind != "receive":
            self.editor.add_input_menu(menu, self.node.id)
        menu.exec(event.globalPos())


class InputRow(QWidget):
    def __init__(self, editor, node, *, reporter=False, paint_background=True, specs=None, label_text=None):
        super().__init__()
        from .code_ui import COLORS
        self.editor = editor
        definition = BLOCKS[node.kind]
        self.definition, self.reporter = definition, reporter
        self.paint_background = paint_background
        self.setAccessibleName(definition.label + (" reporter" if reporter else " block inputs"))
        self.color = COLORS[definition.category]
        self.setStyleSheet("InputRow { background: transparent; border: none; } QLabel { color: white; background: transparent; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(14 if reporter else 8, 4, 14 if reporter else 8, 4)
        row.setSpacing(5)
        label = ReporterLabel(editor, node) if reporter else StatementLabel(editor, node)
        if label_text is not None:
            label.setText(label_text)
        row.addWidget(label)
        specs = definition.inputs if specs is None else specs
        for spec in specs:
            if node.kind in OPERATOR_CHOICES and spec.name == "b":
                from .code_ui import OperatorInput
                row.addWidget(OperatorInput(editor, node))
            elif len(specs) > 1 and node.kind not in OPERATOR_CHOICES:
                row.addWidget(QLabel(spec.name.replace("_id", "")))
            v = node.inputs[spec.name]
            if isinstance(v, Block):
                widget = InputRow(editor, v, reporter=True)
            elif spec.type in ("variable", "list", "message", "costume", "function"):
                from .code_ui import ReferenceInput
                widget = ReferenceInput(editor, node, spec, v)
            else:
                widget = LiteralInput(editor, node, spec, v)
            row.addWidget(widget)
            if spec.type in ("number", "boolean", "value", "text"):
                editor.sockets.append((node.id, spec, widget))
        self.adjustSize()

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
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(self.color)
        painter.setPen(QPen(self.color.darker(150), 1))
        path = QPainterPath()
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.reporter and self.definition.result == "boolean":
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
        from .code_ui import BlockItem, COLORS, HAT_HEIGHT
        super().__init__()
        self.editor, self.stack_id, self.block_id = editor, stack.id, block.id
        self.kind, self.index = kind, index
        self.hat = kind == "receive"
        self.input = None
        self.setFlag(self.GraphicsItemFlag.ItemIsSelectable)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        display = make_block("receive", message_id=block.message_id) if self.hat else block
        if self.hat:
            display.id = block.id
        elif not isinstance(block, Block):
            display = Block(block.id, block.kind, node_inputs(block))
        self.header = InputRow(editor, display, reporter=kind in REPORTERS, paint_background=False,
                               label_text="if" if kind in CONDITIONALS else None)
        self.headers = [self.header]
        proxy = QGraphicsProxyWidget(self)
        proxy.setWidget(self.header)
        proxy.setPos(0, 16 if self.hat else 0)
        self.width = self.header.sizeHint().width()
        self.header_height = max(HAT_HEIGHT if self.hat else 32, self.header.sizeHint().height() + (16 if self.hat else 0))
        self.header.resize(self.width, self.header_height - (16 if self.hat else 0))
        self.height = self.header_height
        self.setToolTip(BLOCKS[kind].help or BLOCKS[kind].label)
        self.layout_shape([])

    def layout_shape(self, openings):
        from .code_ui import block_path
        path = QPainterPath()
        if self.hat:
            path = block_path(self.width, True)
        elif self.kind in REPORTERS:
            if BLOCKS[self.kind].result == "boolean":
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
                cutout.addRect(18, top, self.width, bottom - top)
                path = path.subtracted(cutout)
        self.setPath(path)

    def paint(self, painter, option, widget=None):
        from .code_ui import COLORS
        color = COLORS[BLOCKS[self.kind].category]
        self.setBrush(color)
        self.setPen(QPen(QColor("white") if self.isSelected() else color.darker(140), 3 if self.isSelected() else 1))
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
        if self.kind not in ("receive",):
            self.editor.add_input_menu(menu, self.block_id)
        menu.exec(event.screenPos())


class NestedEditorMixin:
    def build_data_controls(self, layout):
        row = QHBoxLayout()
        manage = QPushButton("Variables, lists and messages...")
        manage.clicked.connect(self.manage_definitions)
        row.addWidget(manage)
        seed = QPushButton("Random seed...")
        seed.clicked.connect(self.edit_seed)
        row.addWidget(seed)
        row.addStretch()
        layout.addLayout(row)
        self.inspector = QLabel()
        self.inspector.setWordWrap(True)
        self.inspector.setAccessibleName("Values at playhead")
        layout.addWidget(self.inspector)
        self.diagnostic = QLabel()
        self.diagnostic.setWordWrap(True)
        self.diagnostic.setAccessibleName("Code diagnostic")
        self.diagnostic.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.diagnostic)

    def definition_signature(self):
        return json.dumps([d.payload() for d in [*self.window.project.definitions, *self.program.definitions]], sort_keys=True)

    def reference_options(self, kind):
        if kind == "costume":
            return [(c.name, c.id) for c in self.window.project.active_track.sprite.costumes]
        return [(f"{d.name} ({scope})", d.id) for scope, defs in (("project", self.window.project.definitions), ("this sprite", self.program.definitions))
                for d in defs if d.kind == kind]

    def refresh_inspector(self):
        if not hasattr(self, "inspector"):
            return
        project = self.window.project
        definitions = [*project.definitions, *self.program.definitions]
        try:
            state = project.evaluator().evaluate(project.playhead_tick)
            entries = [f"{d.name}: {str(state.data[d.id])[:160]}" for d in definitions if d.kind != "message"]
            self.inspector.setText("At playhead: " + " · ".join(entries) if entries else "")
            self.diagnostic.setText("")
        except ValueError as error:
            self.inspector.setText("")
            self.diagnostic.setText(str(error))

    def edit_seed(self):
        project = self.window.project
        source, ok = QInputDialog.getText(self, "Random seed", "Saved seed (0 to 9223372036854775807)", text=str(project.random_seed))
        if ok:
            try:
                seed = int(source)
                if not 0 <= seed <= 2 ** 63 - 1:
                    raise ValueError("Seed is outside its range")
                self.commit_data(lambda: setattr(project, "random_seed", seed))
            except ValueError as error:
                self.diagnostic.setText(str(error))

    def commit_data(self, edit):
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        snapshot = self.window._sprite_state()
        try:
            edit()
            self.window.project.validate()
        except ValueError as error:
            self.window.project.restore(snapshot)
            self.diagnostic.setText(str(error))
            return False
        self.window._sprite_checkpoint = snapshot
        self.window._sprite_edited()
        self._layout_signature = None
        self._signature = None
        self.sync()
        return True

    def add_definition(self, name, kind="variable", initial=0, local=False):
        definition = DataDefinition(new_id(), name, kind, initial)
        destination = self.program.definitions if local else self.window.project.definitions
        return definition if self.commit_data(lambda: destination.append(definition)) else None

    def delete_definition(self, definition_id):
        project = self.window.project
        for track in project.visual_tracks:
            program = track.sprite.program
            if any(s.event and s.event.message_id == definition_id for s in program.stacks) or any(
                    v == definition_id for n in program.nodes() for name, v in node_inputs(n).items()
                    if name in ("variable_id", "list_id", "message_id")):
                self.diagnostic.setText("This definition is referenced. Retarget or remove its blocks before deleting it.")
                return False
        return self.commit_data(lambda: [defs.remove(d) for defs in [project.definitions, self.program.definitions]
                                        for d in list(defs) if d.id == definition_id])

    def manage_definitions(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Variables, lists and messages")
        layout = QVBoxLayout(dialog)
        entries = QListWidget()
        layout.addWidget(entries)
        form = QFormLayout()
        name, kind, scope = QLineEdit(), QComboBox(), QComboBox()
        kind.addItems(["variable", "list", "message"])
        scope.addItems(["Project", "This sprite"])
        initial = QPlainTextEdit()
        initial.setPlaceholderText('Initial value; one item per line for lists. Numbers and true/false are typed values. Use quotes for numeric text.')
        for label, widget in (("Name", name), ("Kind", kind), ("Scope", scope), ("Initial value / items", initial)):
            widget.setAccessibleName(label)
            form.addRow(label, widget)
        layout.addLayout(form)
        ids = []
        def refresh():
            entries.clear()
            ids.clear()
            for local, defs in ((False, self.window.project.definitions), (True, self.program.definitions)):
                for d in defs:
                    entries.addItem(f"{d.name} · {d.kind} · {'this sprite' if local else 'project'}")
                    ids.append((d, local))
        def selected(row):
            if not 0 <= row < len(ids):
                return
            d, local = ids[row]
            name.setText(d.name)
            kind.setCurrentText(d.kind)
            scope.setCurrentIndex(int(local))
            initial.setPlainText("\n".join(literal_text(v) for v in d.initial) if d.kind == "list" else literal_text(d.initial))
        entries.currentRowChanged.connect(selected)
        buttons = QHBoxLayout()
        def save(create):
            try:
                k = kind.currentText()
                v = ([parse_literal(s) for s in initial.toPlainText().splitlines()] if k == "list" else
                     "" if k == "message" else parse_literal(initial.toPlainText()))
                if create:
                    self.add_definition(name.text(), k, v, local=bool(scope.currentIndex()) and k != "message")
                elif 0 <= entries.currentRow() < len(ids):
                    d, local = ids[entries.currentRow()]
                    if d.kind != k or local != bool(scope.currentIndex()):
                        raise ValueError("Kind and scope are fixed. Create a new definition and retarget its blocks.")
                    def change():
                        d.name, d.initial = name.text(), v
                    self.commit_data(change)
                refresh()
            except ValueError as error:
                QMessageBox.warning(dialog, "Invalid initial value", str(error))
        for label, handler in (("Create", lambda: save(True)), ("Rename / set initial", lambda: save(False)),
                               ("Delete", lambda: (self.delete_definition(ids[entries.currentRow()][0].id), refresh()) if entries.currentRow() >= 0 else None)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        refresh()
        dialog.resize(570, 460)
        dialog.exec()

    def build_stacks(self):
        from .code_ui import BlockItem
        self.sockets, self.targets = [], []
        def build(stack, nodes, owner, x, y):
            for index, node in enumerate(nodes):
                rich = isinstance(node, Block) or any(isinstance(v, Block) for v in node_inputs(node).values())
                item = (RichBlockItem if rich else BlockItem)(self, stack, node, node.kind, index)
                self.view.scene().addItem(item)
                item.setPos(x, y)
                self.items[node.id] = item
                item.owner = owner
                item.setSelected(node.id == self.selected_id)
                if not rich and item.input is not None and node.kind in (*MOTION_KINDS, "wait"):
                    self.sockets.append((node.id, BLOCKS[node.kind].inputs[0], item.input))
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
                        proxy.setPos(18, item.height - 24)
                        row.resize(row.sizeHint().width(), max(32, row.sizeHint().height()))
                        item.height = proxy.pos().y() + row.height()
                        item.width = max(item.width, row.width() + 18)
                    top = y + item.height
                    body_owner = (node.id, body_name)
                    self.targets.append((body_owner, 0, QPointF(x + 24, top), item.width, node.id))
                    bottom = build(stack, body, body_owner, x + 24, top)
                    item.width = max(item.width, *(self.items[n.id].width + 24 for n in body), 120)
                    bottom = max(bottom, top + 32)
                    openings.append((top - y, bottom - y))
                    item.height = bottom - y + 24
                if node.kind in CONDITIONALS:
                    for offset, symbol, name, tip, handler, attribute in (
                            (0, "+", "Add else branch", "Add else; further clicks insert else if before the final else.",
                             self.add_else_branch, "branch_button"),
                            (26, "-", "Remove else branch", "Remove the last else if, then else. Its blocks detach beside this block.",
                             self.remove_else_branch, "remove_branch_button")):
                        button = QPushButton(symbol)
                        button.setFixedSize(24, 20)
                        button.setAccessibleName(name)
                        button.setToolTip(tip)
                        button.setCursor(Qt.CursorShape.PointingHandCursor)
                        button.setStyleSheet("QPushButton { color: rgba(255,255,255,180); background: transparent; border: none; }"
                                             "QPushButton:hover, QPushButton:focus { color: white; background: rgba(255,255,255,30); }"
                                             "QPushButton:disabled { color: rgba(255,255,255,60); background: transparent; }")
                        button.setEnabled(symbol == "+" or "else" in node.bodies)
                        button.clicked.connect(lambda checked=False, node_id=node.id, change=handler: change(node_id))
                        proxy = QGraphicsProxyWidget(item)
                        proxy.setWidget(button)
                        proxy.setPos(22 + offset, item.height - 22)
                        setattr(item, attribute, button)
                if openings:
                    item.layout_shape(openings)
                    item.setZValue(-1)
                y += item.height
                if node.kind not in REPORTERS:
                    self.targets.append((owner, index + 1, QPointF(x, y), item.width, node.id))
            return y
        for stack in self.program.stacks:
            y = stack.y
            if stack.event:
                kind = "receive" if stack.event.message_id else "event"
                item = (RichBlockItem if kind == "receive" else BlockItem)(self, stack, stack.event, kind, -1)
                self.view.scene().addItem(item)
                item.setPos(stack.x, y)
                item.owner = stack.id
                item.setSelected(stack.event.id == self.selected_id)
                self.items[stack.event.id] = item
                y += item.height
                self.targets.append((stack.id, 0, QPointF(stack.x, y), item.width, stack.event.id))
            build(stack, stack.commands, stack.id, stack.x, y)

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
            if rect.adjusted(-8, -6, 8, 6).contains(point):
                candidates.append((rect.width() * rect.height(), node_id, spec, rect))
        return min(candidates, key=lambda c: c[0])[1:] if candidates else None

    def show_socket_insertion(self, target):
        from .code_ui import socket_path
        self.insertion = self.view.scene().addPath(
            socket_path(target[2], target[1].type == "boolean"), QPen(QColor("#55CC77"), 3))
        self.insertion.setZValue(1001)

    def palette_insertion(self, point, kind):
        if kind in REPORTERS:
            self.hide_insertion()
            target = self.socket_target(point, BLOCKS[kind].result)
            if target:
                self.show_socket_insertion(target)
                self.insertion.setZValue(1000)
        else:
            self.show_insertion(point, kind in ("event", "receive"))

    def default_block(self, kind):
        inputs = {}
        for spec in BLOCKS[kind].inputs:
            if spec.type in ("variable", "list", "message", "costume"):
                options = self.reference_options(spec.type)
                if not options:
                    raise ValueError(f"Create a {spec.type} using Variables, lists and messages first.")
                inputs[spec.name] = options[0][1]
        if kind in ("event", "receive"):
            return EventHat(new_id(), message_id=inputs.get("message_id"))
        if kind in MOTION_KINDS:
            return MotionCommand(new_id(), kind, 10 if kind.startswith("change") else 0)
        if kind == "wait":
            return WaitCommand(new_id(), 30)
        if kind == "switch_costume":
            return CostumeCommand(new_id(), self.window.project.active_track.sprite.active_costume_id)
        if kind in ("show", "hide"):
            return VisibilityCommand(new_id(), kind)
        return make_block(kind, **inputs)

    def detached(self, program, node, point):
        x, y = self.workspace_position(point)
        stack = CodeStack(new_id(), x, y, node if isinstance(node, EventHat) else None,
                          [] if isinstance(node, EventHat) else [node])
        program.stacks.append(stack)
        program.execution_order.append(stack.id)
        return stack

    def replace_input(self, program, node_id, name, replacement, *, keep_old=True):
        node = locate_node(program, node_id)[3]
        old = node_inputs(node)[name]
        if keep_old and isinstance(old, Block):
            self.detached(program, old, QPointF(40, 60 + len(program.stacks) * 45))
        set_input(node, name, replacement)

    def create_block(self, kind, point):
        if kind not in BLOCKS:
            return
        try:
            node = self.default_block(kind)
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

    def edit_input(self, node_id, name, v):
        program = deepcopy(self.program)
        found = locate_node(program, node_id)
        if found is None:
            return
        node = found[3]
        if isinstance(node, EventHat):
            node.message_id = v
        else:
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
        for spec in block_input_specs(node):
            if spec.type in ("number", "boolean", "text", "value"):
                self.reporter_menu(menu, node_id, spec)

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
        parent = next(n for n in program.nodes() if node_inputs(n).get(key) is node)
        default = next(i.default for i in block_input_specs(parent) if i.name == key)
        set_input(parent, key, deepcopy(default))
        return [node]

    def drop_reporter(self, node_id, point):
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
        if target and node_inputs(locate_node(self.program, target[0])[3])[target[1].name] is node:
            return
        program = deepcopy(self.program)
        moved = self.remove_node(program, node_id)[0]
        if target:
            self.replace_input(program, target[0], target[1].name, moved)
        else:
            self.detached(program, moved, point)
        self.commit(program)

    def detach_reporter(self, node_id):
        self.drop_reporter(node_id, QPointF(60, 80 + len(self.program.stacks) * 60))

    def delete_node(self, node_id):
        program = deepcopy(self.program)
        self.remove_node(program, node_id)
        self.commit(program)

    def delete_selected(self, *, whole_stack=False):
        if self.drag:
            self.cancel_move()
            return
        found = locate_node(self.program, self.selected_id)
        if found:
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
        return copied, {c.id: c.name for c in self.window.project.active_track.sprite.costumes}

    def insert_copy(self, copied, point, *, snap=True):
        from .code import Program
        source, costume_names = copied
        sprite = self.window.project.active_track.sprite
        costume_mapping = {ref: next((c.id for c in sprite.costumes if c.id == ref or c.name == name), sprite.active_costume_id)
                           for ref, name in costume_names.items()}
        stack = Program([source], [source.id]).duplicate(costume_mapping).stacks[0]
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

    def begin_move(self, block_id, point):
        self.window.stop_playback()
        stack, container, key, node = locate_node(self.program, block_id)
        nodes = stack.commands if container is None else container[key:] if isinstance(container, list) else [node]
        ids = [n.id for n in walk_nodes(nodes)]
        if container is None:
            ids.insert(0, node.id)
        ids = [n for n in ids if n in self.items]
        self.drag = {"block_id": block_id, "press": point, "index": -1 if container is None else key,
                     "positions": {n: self.items[n].pos() for n in ids}, "moved": False,
                     "inputs": {n: self.items[n].input.grab() for n in ids if self.items[n].input is not None}}

    def begin_reporter_move(self, node_id, point, widget):
        self.window.stop_playback()
        self.cancel_move()
        self.select(node_id)
        self.view.setFocus()
        origin = self.view.mapToScene(self.view.viewport().mapFromGlobal(widget.mapToGlobal(QPoint(0, 0))))
        self.drag = {"reporter": node_id, "press": point, "origin": origin, "position": origin,
                     "pixmap": widget.drag_pixmap(), "preview": None, "positions": {}, "moved": False}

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
            self.view.ensureVisible(QRectF(point.x() - 20, point.y() - 20, 40, 40), 20, 20)

    def cancel_move(self):
        if self.drag is not None and "reporter" in self.drag:
            if self.drag["preview"] is not None:
                self.view.scene().removeItem(self.drag["preview"])
            self.drag = None
        super().cancel_move()

    def finish_move(self, point, screen_position=None):
        if self.drag is None:
            return
        if "reporter" in self.drag:
            self.preview_move(point, screen_position)
            drag = self.drag
            deleting = self.over_palette(point, screen_position)
            self.cancel_move()
            if drag["moved"]:
                if deleting:
                    self.delete_node(drag["reporter"])
                else:
                    self.drop_reporter(drag["reporter"], point)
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
        if reporter and not deleting:
            self.drop_reporter(node.id, position)
            return
        program = deepcopy(self.program)
        source, container, key, _ = locate_node(program, node.id)
        if deleting:
            self.remove_node(program, node.id, suffix=True)
            self.selected_id = None
            for block_id in drag["positions"]:
                self.items[block_id].hide()
        elif container is None:
            source.x, source.y = self.workspace_position(position)
        elif target and target[:2] == (getattr(self.items[node.id], "owner", source.id), key):
            return
        elif not target and container is source.commands and key == 0 and source.event is None:
            source.x, source.y = self.workspace_position(position)
        else:
            moved = self.remove_node(program, node.id, suffix=True)
            if target:
                body = self.body_container(program, target[0])
                body[target[1]:target[1]] = moved
            else:
                detached = self.detached(program, moved[0], position)
                detached.commands = moved
        self.commit(program)
        if deleting and self.program is not program:
            for block_id in drag["positions"]:
                self.items[block_id].show()
