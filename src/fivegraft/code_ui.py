"""Block workspace, scene cache, incremental layout, and tray controls."""

from __future__ import annotations

from copy import deepcopy
from collections import OrderedDict
import json
import math
from time import perf_counter

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPalette, QPixmap, QPainter, QPen, QRegion
from PySide6.QtGui import QStandardItem, QStandardItemModel
from shiboken6 import isValid
from PySide6.QtWidgets import (
    QApplication, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QListWidget, QMenu, QFrame,
    QLayout, QScrollArea, QSplitter,
    QStyleOptionGraphicsItem, QToolButton, QVBoxLayout, QWidget,
    QPushButton,
)

from .messages import show_error
from .custom_block_ui import CustomPaletteBlock

from .custom_blocks import normalize_calls

from .canvas import image_for
from .appearance import color_from_hex, css_color
from .loading_ui import LoadingOverlay
from .code import operand, MAX_WORKSPACE_COORDINATE, new_id, Block, COSTUME_CHOICES
from .block_registry import CATEGORIES, PALETTE_KINDS
from .block_rows import InputRow
from .block_inputs import CostumeInput, LiteralInput, apply_input_palette
from .block_style import BLOCK_HEIGHT, CODE_ZOOM_LEVELS, MIME_BLOCK, category, category_color
from .block_items import PaletteBlock, ResultBubble


MAX_CACHED_WORKSPACES = 3
MAX_CACHED_BLOCKS = 12000
ASYNC_LAYOUT_BLOCKS = 200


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
        background = self.editor.window.theme.code_background
        painter.fillRect(rect, background)
        color = color_from_hex(self.editor.window.theme.colors["text"])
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
        self.editor.hide_result()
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


class CodeWorkspace(QWidget):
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
        self.result_bubble = None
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
            self.categories.item(index).setForeground(category_color(name, self.window.theme))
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
            heading.setStyleSheet(f"color: {css_color(category_color(name, self.window.theme))}; font-weight: bold;")
            self.palette_headers[name] = heading
            palette_layout.addWidget(heading)
            row = _PaletteFlowLayout(self)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(palette_layout.spacing())
            if name == "Custom":
                self.make_block_button = QPushButton("Make a block")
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
        result_id = self.result_bubble.block_id if self.result_bubble is not None else None
        if font_changed:
            self.hide_result()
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
                if result_id in self.items and self._building is None:
                    self.show_result(result_id)
        else:
            self._clear_workspaces()
        palette = QApplication.palette()
        palette.setColor(QPalette.ColorRole.Base, self.window.theme.code_background)
        self.setPalette(palette)
        for index, name in enumerate(CATEGORIES):
            self.categories.item(index).setForeground(category_color(name, self.window.theme))
            self.palette_headers[name].setStyleSheet(f"color: {css_color(category_color(name, self.window.theme))}; font-weight: bold;")
        for block in self.palette_blocks.values():
            block.update()
        self.view.viewport().update()
        self.view.setPalette(palette)
        self.view.viewport().setPalette(palette)
        self.view.scene().setPalette(palette)
        for asset, button in (("-.png", self.zoom_out_button), ("Fit.png", self.fit_button),
                              ("+.png", self.zoom_in_button)):
            self.window._set_accent_button_icon(button, asset, color_from_hex(self.window.theme.accent), 16)
        for item in self.items.values():
            if item.input is not None:
                apply_input_palette(item.input)
            if getattr(item, "mode_input", None) is not None:
                apply_input_palette(item.mode_input)
            if hasattr(item, "header"):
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
        self.hide_result()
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
                self.name_label.setText(f"Code: {track.name} (loading…)")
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

    def commit(self, program):
        if program.content() == self.program.content():
            self.sync()
            return
        layout_only = self._only_stack_positions_changed(self.program, program)

        def change(project):
            project.active_track.sprite.program = program
            normalize_calls(project)
            project.validate()

        self._commit_project_edit(change, "Code", code_layout_only=layout_only)

    def _commit_project_edit(self, change, subject, *, code_layout_only=False):
        # Evaluating a changed program may pump Qt events. Keep queued
        # refreshes from deleting a dropdown or field inside its own signal.
        self._commit_depth += 1
        try:
            self.window._edit_project(change, code_layout_only=code_layout_only)
        except ValueError as error:
            show_error(self, subject, "changed", error)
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

    @staticmethod
    def workspace_position(point):
        return tuple(max(-MAX_WORKSPACE_COORDINATE, min(MAX_WORKSPACE_COORDINATE, round(v)))
                     for v in (point.x(), point.y()))


    def show_result(self, block_id):
        """Report a clicked standalone reporter's value; the plain workspace has none."""

    def show_result_bubble(self, block_id, text, *, failed=False):
        self.hide_result()
        item = self.items[block_id]
        bubble = ResultBubble(self, text, failed=failed)
        bubble.block_id = block_id
        bounds = item.sceneBoundingRect()
        bubble.setPos(bounds.center().x(), bounds.bottom() + 4)
        self.view.scene().addItem(bubble)
        self.result_bubble = bubble
        self.view.setAccessibleDescription(("Reporter error: " if failed else "Reporter result: ") + text[:200])

    def hide_result(self):
        bubble, self.result_bubble = self.result_bubble, None
        if bubble is None:
            return
        self.view.setAccessibleDescription("")
        # Clearing a scene deletes its items; only remove a bubble that still exists.
        if isValid(bubble) and bubble.scene() is not None:
            bubble.scene().removeItem(bubble)

    def hide_insertion(self):
        if self.insertion is not None:
            self.view.scene().removeItem(self.insertion)
            self.insertion = None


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
