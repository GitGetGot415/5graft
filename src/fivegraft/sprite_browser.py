"""Searchable sprite cards for the panel beneath the stage."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QSignalBlocker, Signal
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle

from .canvas import image_for


class SpriteCardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(112, 104)

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect.adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(option.palette.base())
        painter.setPen(QPen(option.palette.highlight().color() if selected
                            else option.palette.mid().color(), 2))
        painter.drawRoundedRect(rect, 8, 8)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if icon is not None:
            icon.paint(painter, QRect(rect.center().x() - 32, rect.top() + 4, 64, 64))
        label = QRect(rect.left() + 2, rect.bottom() - 25, rect.width() - 4, 24)
        if selected:
            painter.fillRect(label, option.palette.highlight())
        painter.setPen(option.palette.highlightedText().color() if selected
                       else option.palette.text().color())
        painter.setFont(option.font)
        text = option.fontMetrics.elidedText(index.data(), Qt.TextElideMode.ElideRight,
                                            label.width() - 8)
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(option.palette.text().color(), 1, Qt.PenStyle.DotLine))
            painter.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 5, 5)
        painter.restore()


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
        self.setItemDelegate(SpriteCardDelegate(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setMinimumWidth(130)
        self.setFixedHeight(self.gridSize().height() + 2 * self.frameWidth())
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
                drawing = track.sprite.active_costume.drawing
                cached = self._thumbnails.get(track.id)
                if cached is None or cached[0] is not drawing or cached[1] != drawing.revision:
                    thumbnail = image_for(drawing).scaled(
                        64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.FastTransformation)
                    cached = (drawing, drawing.revision, QIcon(QPixmap.fromImage(thumbnail)))
                thumbnails[track.id] = cached
                item.setIcon(cached[2])
                item.setHidden(self._query not in track.name.casefold())
                if track.id == project.active_visual_track_id:
                    selected_item = item
            self.setCurrentItem(selected_item)
        self._thumbnails = thumbnails
        if selected_item is not None and previous_id != project.active_visual_track_id:
            self.scrollToItem(selected_item)
