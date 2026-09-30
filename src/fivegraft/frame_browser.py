"""Scrollable thumbnail cards for the selected sprite's costumes."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QSignalBlocker, Signal
from PySide6.QtGui import QDrag, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle

from .canvas import image_for


class CostumeCardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(120, 126)

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect.adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(option.palette.base())
        painter.setPen(QPen(option.palette.highlight().color() if selected
                            else option.palette.mid().color(), 2))
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(option.palette.text().color())
        painter.setFont(option.font)
        painter.drawText(rect.adjusted(6, 4, -6, -4), Qt.AlignmentFlag.AlignLeft
                         | Qt.AlignmentFlag.AlignTop, str(index.row() + 1))
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if icon is not None:
            icon.paint(painter, QRect(rect.center().x() - 36, rect.top() + 8, 72, 72))
        painter.drawText(QRect(rect.left(), rect.top() + 83, rect.width(), 32),
                         Qt.AlignmentFlag.AlignCenter, index.data())
        painter.restore()


class CostumeBrowser(QListWidget):
    costume_selected = Signal(str, str, int)
    costume_menu_requested = Signal(str, str, int, QPoint)
    costume_moved = Signal(str, str, int)
    drag_started = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Costumes in selected sprite")
        self.setMinimumWidth(140)
        self.setItemDelegate(CostumeCardDelegate(self))
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setDragDropMode(self.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)
        self._dragged_costume = None
        self._thumbnails = {}
        self.currentItemChanged.connect(self._select_item)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._request_costume_menu)

    def startDrag(self, supported_actions):
        self.drag_started.emit()
        item = self.currentItem()
        if item is None:
            return
        self._dragged_costume = item.data(Qt.ItemDataRole.UserRole)
        drag = QDrag(self)
        drag.setMimeData(self.mimeData([item]))
        drag.setPixmap(item.icon().pixmap(72, 72))
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._dragged_costume = None
            self.setState(self.State.NoState)
            self.viewport().update()

    def dropEvent(self, event):
        if event.source() is not self or self._dragged_costume is None:
            event.ignore()
            return
        track_id, costume_id, _ = self._dragged_costume
        old_row = next((row for row in range(self.count())
                        if self.item(row).data(Qt.ItemDataRole.UserRole)[:2] == (track_id, costume_id)), None)
        if old_row is None:
            event.ignore()
            return
        position = event.position().toPoint()
        target = self.itemAt(position)
        insertion = self.count() if target is None else self.row(target) + (
            position.y() > self.visualItemRect(target).center().y())
        new_row = insertion - (insertion > old_row)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        if new_row != old_row:
            self.costume_moved.emit(track_id, costume_id, new_row)

    def _request_costume_menu(self, position):
        item = self.itemAt(position)
        if item is not None:
            self.costume_menu_requested.emit(*item.data(Qt.ItemDataRole.UserRole), position)

    def _select_item(self, item, previous):
        if item is not None:
            self.costume_selected.emit(*item.data(Qt.ItemDataRole.UserRole))

    def refresh(self, track):
        sprite = track.sprite
        thumbnails = {}
        with QSignalBlocker(self):
            while self.count() > sprite.costume_count:
                self.takeItem(self.count() - 1)
            for index, costume in enumerate(sprite.costumes):
                if index == self.count():
                    self.addItem(QListWidgetItem())
                item = self.item(index)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
                item.setText(f"{costume.name}\n{sprite.width} x {sprite.height}")
                item.setToolTip(f"{track.name} / {costume.name}; unused until selected by code")
                item.setData(Qt.ItemDataRole.UserRole, (track.id, costume.id, -1))
                drawing = costume.drawing
                cached = self._thumbnails.get(costume.id)
                if cached is None or cached[0] is not drawing or cached[1] != drawing.revision:
                    thumbnail = image_for(drawing).scaled(
                        72, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                    cached = (drawing, drawing.revision, QIcon(QPixmap.fromImage(thumbnail)))
                thumbnails[costume.id] = cached
                item.setIcon(cached[2])
        self._thumbnails = thumbnails
        self.select_costume(sprite.costume_index(sprite.active_costume_id))

    def select_costume(self, index):
        if self.currentRow() != index:
            with QSignalBlocker(self):
                self.setCurrentRow(index)
            self.scrollToItem(self.item(index))
