"""Scrollable thumbnail cards for the selected animation's frames."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QSignalBlocker, Signal
from PySide6.QtGui import QDrag, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle

from .canvas import image_for
from .project import frame_start_tick


class FrameCardDelegate(QStyledItemDelegate):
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


class FrameBrowser(QListWidget):
    frame_selected = Signal(str, str, int)
    frame_menu_requested = Signal(str, str, int, QPoint)
    frame_moved = Signal(str, str, int)
    drag_started = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Frames in selected animation")
        self.setMinimumWidth(140)
        self.setItemDelegate(FrameCardDelegate(self))
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setDragDropMode(self.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)
        self._dragged_frame = None
        self.currentItemChanged.connect(self._select_item)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._request_frame_menu)

    def startDrag(self, supported_actions):
        self.drag_started.emit()
        item = self.currentItem()
        if item is None:
            return
        self._dragged_frame = item.data(Qt.ItemDataRole.UserRole)
        drag = QDrag(self)
        drag.setMimeData(self.mimeData([item]))
        drag.setPixmap(item.icon().pixmap(72, 72))
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._dragged_frame = None
            self.setState(self.State.NoState)
            self.viewport().update()

    def dropEvent(self, event):
        if event.source() is not self or self._dragged_frame is None:
            event.ignore()
            return
        track_id, frame_id, _ = self._dragged_frame
        old_row = next((row for row in range(self.count())
                        if self.item(row).data(Qt.ItemDataRole.UserRole)[:2] == (track_id, frame_id)), None)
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
            self.frame_moved.emit(track_id, frame_id, new_row)

    def _request_frame_menu(self, position):
        item = self.itemAt(position)
        if item is not None:
            self.frame_menu_requested.emit(*item.data(Qt.ItemDataRole.UserRole), position)

    def _select_item(self, item, previous):
        if item is not None:
            self.frame_selected.emit(*item.data(Qt.ItemDataRole.UserRole))

    def refresh(self, track):
        animation = track.animation
        with QSignalBlocker(self):
            while self.count() > animation.frame_count:
                self.takeItem(self.count() - 1)
            interval = 0
            for index, frame in enumerate(animation.frames):
                if index == self.count():
                    self.addItem(QListWidgetItem())
                item = self.item(index)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
                item.setText(f"Frame {index + 1}\n{animation.width} x {animation.height}")
                item.setToolTip(f"{track.name} / frame {index + 1}; "
                                f"duration {frame.duration_frames} frame intervals")
                item.setData(Qt.ItemDataRole.UserRole, (track.id, frame.id,
                             track.start_tick + frame_start_tick(interval, animation.fps)))
                thumbnail = image_for(frame.drawing).scaled(
                    72, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                item.setIcon(QIcon(QPixmap.fromImage(thumbnail)))
                interval += frame.duration_frames
        self.select_frame(animation.frame_index(animation.active_frame_id))

    def select_frame(self, index):
        if self.currentRow() != index:
            with QSignalBlocker(self):
                self.setCurrentRow(index)
            self.scrollToItem(self.item(index))
