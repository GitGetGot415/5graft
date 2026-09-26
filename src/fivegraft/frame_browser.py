"""Scrollable thumbnail cards for the selected animation's frames."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QSignalBlocker, Signal
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Frames in selected animation")
        self.setMinimumWidth(140)
        self.setItemDelegate(FrameCardDelegate(self))
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.currentItemChanged.connect(self._select_item)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._request_frame_menu)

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
