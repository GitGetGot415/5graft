"""Thumbnail card lists: the selected sprite's costumes and the project's sprites."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QSignalBlocker, Signal
from PySide6.QtGui import QDrag, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle

from .canvas import image_for


def cached_thumbnail(previous, current, key, drawing, size):
    """Reuse a thumbnail until its drawing changes, recording it in the current cache."""
    cached = previous.get(key)
    if cached is None or cached[0] is not drawing or cached[1] != drawing.revision:
        thumbnail = image_for(drawing).scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
        cached = (drawing, drawing.revision, QIcon(QPixmap.fromImage(thumbnail)))
    current[key] = cached
    return cached[2]


class CardDelegate(QStyledItemDelegate):
    """A rounded card with a thumbnail above its label lines, optionally numbered."""

    def __init__(self, parent, size, icon_size, *, numbered=False):
        super().__init__(parent)
        self.size, self.icon_size, self.numbered = size, icon_size, numbered

    def sizeHint(self, option, index):
        return self.size

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect.adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(option.palette.base())
        painter.setPen(QPen(option.palette.highlight().color() if selected
                            else option.palette.mid().color(), 2))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setFont(option.font)
        if self.numbered:
            painter.setPen(option.palette.text().color())
            painter.drawText(rect.adjusted(6, 4, -6, -4), Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignTop, str(index.row() + 1))
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if icon is not None:
            icon.paint(painter, QRect(rect.center().x() - self.icon_size // 2, rect.top() + 4,
                                      self.icon_size, self.icon_size))
        label = QRect(rect.left() + 2, rect.top() + self.icon_size + 6,
                      rect.width() - 4, rect.bottom() - rect.top() - self.icon_size - 7)
        if selected:
            painter.fillRect(label, option.palette.highlight())
        painter.setPen(option.palette.highlightedText().color() if selected
                       else option.palette.text().color())
        text = "\n".join(option.fontMetrics.elidedText(line, Qt.TextElideMode.ElideRight, label.width() - 8)
                         for line in index.data().split("\n"))
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(option.palette.text().color(), 1, Qt.PenStyle.DotLine))
            painter.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 5, 5)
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
        self.setItemDelegate(CardDelegate(self, QSize(120, 126), 72, numbered=True))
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
                item.setIcon(cached_thumbnail(self._thumbnails, thumbnails, costume.id, costume.drawing, 72))
        self._thumbnails = thumbnails
        self.select_costume(sprite.costume_index(sprite.active_costume_id))

    def select_costume(self, index):
        if self.currentRow() != index:
            with QSignalBlocker(self):
                self.setCurrentRow(index)
            self.scrollToItem(self.item(index))


class SpriteBrowser(QListWidget):
    sprite_selected = Signal(str)
    sprite_menu_requested = Signal(str, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Sprites in project")
        self.setViewMode(self.ViewMode.IconMode)
        self.setMovement(self.Movement.Static)
        self.setResizeMode(self.ResizeMode.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setGridSize(QSize(112, 104))
        self.setItemDelegate(CardDelegate(self, QSize(112, 104), 64))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setMinimumWidth(130)
        self.setMinimumHeight(104)
        self._query = ""
        self._thumbnails = {}
        self.currentItemChanged.connect(self._select_item)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._request_sprite_menu)

    def _request_sprite_menu(self, position):
        item = self.itemAt(position)
        if item is not None:
            self.sprite_menu_requested.emit(item.data(Qt.ItemDataRole.UserRole), position)

    def _select_item(self, item, previous):
        if item is not None:
            self.sprite_selected.emit(item.data(Qt.ItemDataRole.UserRole))

    def set_search(self, text):
        self._query = text.strip().casefold()
        with QSignalBlocker(self):
            for row in range(self.count()):
                item = self.item(row)
                item.setHidden(self._query not in item.text().casefold())

    def refresh(self, project):
        previous_id = (self.currentItem().data(Qt.ItemDataRole.UserRole)
                       if self.currentItem() is not None else None)
        selected_item = None
        thumbnails = {}
        with QSignalBlocker(self):
            while self.count() > len(project.visual_tracks):
                self.takeItem(self.count() - 1)
            for row, track in enumerate(reversed(project.visual_tracks)):
                if row == self.count():
                    self.addItem(QListWidgetItem())
                item = self.item(row)
                item.setText(track.name)
                item.setData(Qt.ItemDataRole.UserRole, track.id)
                item.setToolTip(track.name + (" (disabled)" if not track.enabled else ""))
                item.setIcon(cached_thumbnail(self._thumbnails, thumbnails, track.id,
                                              track.sprite.active_costume.drawing, 64))
                item.setHidden(self._query not in track.name.casefold())
                if track.id == project.active_visual_track_id:
                    selected_item = item
            self.setCurrentItem(selected_item)
        self._thumbnails = thumbnails
        if selected_item is not None and previous_id != project.active_visual_track_id:
            self.scrollToItem(selected_item)
