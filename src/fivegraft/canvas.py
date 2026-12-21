"""Nearest-neighbor canvas display and pointer interaction."""

from __future__ import annotations

from collections.abc import Callable
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QImage, QKeyEvent, QMouseEvent, QPainter,
                           QPainterPath, QPen, QPolygonF, QTransform, QWheelEvent)
from PySide6.QtWidgets import QApplication, QWidget

from .loading_ui import run_loading
from .model import (PixelBlock, PixelDocument, RGBA, SHAPE_TOOLS, TRANSPARENT,
                    rotation_quarter_turns, shape_spans)
from .settings import DEFAULT_ROTATION_SNAP_RANGE
from .tools import TOOLS

ZOOM_LEVELS = (0.25, 0.5, 1, 2, 4, 8, 16, 32)
GRID_ZOOM_THRESHOLD = 8
CHECKER_TILE_PIXELS = 8
DEFAULT_DRAW_COLOR: RGBA = QColor("#AA7FFF").getRgb()
HOVER_TOOLS = ("brush", "eraser", *SHAPE_TOOLS)
SIZED_HOVER_TOOLS = ("brush", "eraser", "line")
ROTATION_ICON_SIZE = 26
ROTATION_HANDLE_GAP = 10
ROTATION_HIT_PADDING = 2
EXACT_ROTATION_PREVIEW_SIZE = 128
BACKGROUND_ROTATION_SIZE = 1024
BACKGROUND_RESIZE_SAMPLES = 4 * 1024 * 1024
ROTATION_HANDLE_SIDES = ("top", "right", "bottom", "left")
ROTATION_HANDLE_DIRECTIONS = {
    "top": (0, -1, 0),
    "right": (1, 0, 90),
    "bottom": (0, 1, 180),
    "left": (-1, 0, -90),
}


def image_for(document: PixelDocument) -> QImage:
    raw = bytes(document.pixels)
    return QImage(raw, document.width, document.height, document.width * 4,
                  QImage.Format.Format_RGBA8888).copy()


def image_for_block(block: PixelBlock) -> QImage:
    return QImage(block.pixels, block.width, block.height, block.width * 4,
                  QImage.Format.Format_RGBA8888).copy()


def checker_texture(dark: bool, light: tuple[str, str]) -> QImage:
    colors = ("#34343A", "#505058") if dark else light
    texture = QImage(2, 2, QImage.Format.Format_RGB32)
    for y in range(2):
        for x in range(2):
            texture.setPixelColor(x, y, QColor(colors[(x + y) % 2]))
    return texture


class _ImageView(QWidget):
    zoom_changed = Signal(float)

    zoom_levels = ZOOM_LEVELS
    minimum_fit_zoom = 0.05

    def fit_to_window(self) -> None:
        self.fit_mode = True
        self.pan_x = self.pan_y = 0.0
        width, height = self._image_dimensions()
        if width and height:
            self.zoom = max(self.minimum_fit_zoom, min(self.zoom_levels[-1],
                            (self.width() - 24) / width, (self.height() - 24) / height))
        self.zoom_changed.emit(self.zoom)
        self.update()

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        old_zoom = self.zoom
        image_center = self._image_rect().center()
        self.zoom = max(self.zoom_levels[0], min(self.zoom_levels[-1], zoom))
        ratio = self.zoom / old_zoom
        if anchor is None:
            self.pan_x *= ratio
            self.pan_y *= ratio
        else:
            self.pan_x += (anchor.x() - image_center.x()) * (1 - ratio)
            self.pan_y += (anchor.y() - image_center.y()) * (1 - ratio)
        self.fit_mode = False
        self._clamp_pan()
        self.zoom_changed.emit(self.zoom)
        self.update()

    def zoom_in(self, anchor: QPointF | None = None) -> None:
        levels = self.zoom_levels
        self.set_zoom(next((value for value in levels if value > self.zoom + 0.001), levels[-1]), anchor)

    def zoom_out(self, anchor: QPointF | None = None) -> None:
        levels = self.zoom_levels
        self.set_zoom(next((value for value in reversed(levels) if value < self.zoom - 0.001), levels[0]), anchor)

    def _clamp_pan(self) -> None:
        width, height = self._image_dimensions()
        half_width, half_height = width * self.zoom / 2, height * self.zoom / 2
        self.pan_x = max(-half_width, min(half_width, self.pan_x))
        self.pan_y = max(-half_height, min(half_height, self.pan_y))

    def _image_rect(self) -> QRectF:
        width, height = self._image_dimensions()
        if not width or not height:
            return QRectF()
        width, height = width * self.zoom, height * self.zoom
        return QRectF((self.width() - width) / 2 + self.pan_x,
                      (self.height() - height) / 2 + self.pan_y, width, height)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.fit_mode:
            self.fit_to_window()
        else:
            self._clamp_pan()


class StagePreviewWidget(_ImageView):
    """Fitted stage display with pixel-snapped sprite placement drags."""

    move_preview = Signal(int, int)
    move_finished = Signal(bool)
    zoom_levels = (0.01, 0.025, 0.05, 0.1, *ZOOM_LEVELS)
    minimum_fit_zoom = zoom_levels[0]

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(280, 250)
        self.setAccessibleName("Project stage preview")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pick_sprite = None
        self._press = None
        self.selection_bounds = None
        self.image = QImage()
        self.zoom = 1.0
        self.fit_mode = True
        self.pan_x = self.pan_y = 0.0
        self._pan_press = None
        self._space_pressed = False
        self.checker_dark = False
        self._checker = checker_texture(False, ("#DBDBDF", "#F3F3F5"))

    def set_checker_dark(self, dark: bool) -> None:
        self.checker_dark = dark
        self._checker = checker_texture(dark, ("#DBDBDF", "#F3F3F5"))
        self.update()

    def set_image(self, image: QImage, *, preserve_view: bool = False) -> None:
        resized = self.image.size() != image.size()
        self.image = image
        if resized and not preserve_view:
            self.fit_to_window()
        self.update()

    def fit_to_window(self) -> None:
        self.cancel_drag()
        super().fit_to_window()

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        self.cancel_drag()
        super().set_zoom(zoom, anchor)

    def _image_dimensions(self) -> tuple[int, int]:
        return self.image.width(), self.image.height()

    def wheelEvent(self, event) -> None:
        if event.angleDelta().y() > 0:
            self.zoom_in()
        elif event.angleDelta().y() < 0:
            self.zoom_out()
        event.accept()

    def image_rect(self) -> QRectF:
        return self._image_rect()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.LeftButton and self._space_pressed):
            self.cancel_drag()
            self.setFocus()
            self.fit_mode = False
            self._pan_press = event.position()
            self._pan_origin = (self.pan_x, self.pan_y)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton or self.image.isNull():
            return
        rect = self.image_rect()
        if not rect.contains(event.position()) or self.pick_sprite is None:
            return
        scale = rect.width() / self.image.width()
        x = math.floor((event.position().x() - rect.x()) / scale)
        y = math.floor((event.position().y() - rect.y()) / scale)
        if self.pick_sprite(x, y):
            self._press = event.position()
            self._drag_scale = scale
            self.setFocus()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._pan_press is not None:
            delta = event.position() - self._pan_press
            self.pan_x, self.pan_y = self._pan_origin[0] + delta.x(), self._pan_origin[1] + delta.y()
            self._clamp_pan()
            self.update()
            event.accept()
            return
        if self._press is not None:
            delta = event.position() - self._press
            self.move_preview.emit(round(delta.x() / self._drag_scale),
                                   round(delta.y() / self._drag_scale))
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._pan_press is not None:
            self.mouseMoveEvent(event)
            self._pan_press = None
            self.unsetCursor()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            self.mouseMoveEvent(event)
            self._press = None
            self.unsetCursor()
            self.move_finished.emit(True)
            event.accept()

    def cancel_drag(self) -> None:
        if self._press is not None:
            self._press = None
            self.unsetCursor()
            self.move_finished.emit(False)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._press is not None:
            self.cancel_drag()
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = False
            if self._pan_press is None:
                self.unsetCursor()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        self.cancel_drag()
        self._space_pressed = False
        self._pan_press = None
        self.unsetCursor()
        super().focusOutEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        if self.image.isNull():
            return
        rect = self.image_rect()
        checker = QBrush(self._checker)
        checker.setTransform(QTransform.fromScale(8, 8))
        painter.setBrushOrigin(rect.topLeft())
        painter.fillRect(rect, checker)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawImage(rect, self.image)
        painter.setPen(self.palette().mid().color())
        painter.drawRect(rect)
        if self.selection_bounds is not None:
            x, y, width, height = self.selection_bounds
            scale = rect.width() / self.image.width()
            painter.setClipRect(rect)
            bounds = QRectF(rect.x() + x * scale, rect.y() + y * scale, width * scale, height * scale)
            for color, style in (("#FFFFFF", Qt.PenStyle.SolidLine), ("#111111", Qt.PenStyle.DashLine)):
                painter.setPen(QPen(QColor(color), 1, style))
                painter.drawRect(bounds)


class CanvasWidget(_ImageView):
    edited = Signal()
    color_picked = Signal(tuple)
    selection_changed = Signal()
    operation_rejected = Signal(str)
    previous_costume = Signal(bool)
    will_edit = Signal()
    text_requested = Signal(int, int)

    def __init__(self, document: PixelDocument, parent: QWidget | None = None):
        super().__init__(parent)
        self.document = document
        self.tool = "brush"
        self.color: RGBA = DEFAULT_DRAW_COLOR
        self.stroke_size = 1
        self.grid_enabled = True
        self.rotation_snap_enabled = True
        self.rotation_snap_range = DEFAULT_ROTATION_SNAP_RANGE
        self.rotation_handle_placement = "bottom"
        self.onion_documents: list[PixelDocument] = []
        self.onion_documents_front: list[PixelDocument] = []
        self.onion_opacity = 0.35
        self.onion_front_opacity = 0.35
        self.onion_past_tint: QColor | None = None
        self.onion_future_tint: QColor | None = None
        self.onion_alignment = "top left"
        self.display_provider = None
        self._display_image_cache = None
        self._onion_images: dict[int, tuple[PixelDocument, tuple, QImage]] = {}
        self._grid_cache: tuple[tuple, QImage] | None = None
        self.zoom = 16.0
        self.fit_mode = False
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.checker_dark = False
        self._checker_texture = checker_texture(False, ("#F1F1F3", "#CBCBD0"))
        self._space_pressed = False
        self._shift_pressed = False
        self._panning = False
        self._drawing = False
        self._hover_pixel: tuple[int, int] | None = None
        self._start: tuple[int, int] | None = None
        self._last: tuple[int, int] | None = None
        self._end: tuple[int, int] | None = None
        self.selection: tuple[int, int, int, int] | None = None
        self._selection_handle_placement: str | None = None
        self._selecting = False
        self._moving_selection = False
        self._selection_drag_start: tuple[int, int] | None = None
        self._selection_offset = (0, 0)
        self._selection_image: QImage | None = None
        self._selection_source: PixelBlock | None = None
        self._resizing_selection: str | None = None
        self._resize_bounds: tuple[int, int, int, int] | None = None
        self._clipboard: tuple[PixelBlock, tuple[int, int], str | None] | None = None
        self._floating_block: PixelBlock | None = None
        self._rotating_selection = False
        self._rotation_start_angle = 0.0
        self._rotation_angle = 0.0
        self._rotation_pointer: QPointF | None = None
        self._rotation_preview_block: PixelBlock | None = None
        self._rotation_bounds: tuple[int, int, int, int] | None = None
        self._rotation_fits = True
        self._pan_mouse = QPointF()
        self._pan_before = (0.0, 0.0)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(260, 250)
        self.setAccessibleName("Pixel canvas")

    def set_checker_dark(self, dark: bool) -> None:
        self.checker_dark = dark
        self._checker_texture = checker_texture(dark, ("#F1F1F3", "#CBCBD0"))
        self.update()

    def set_document(self, document: PixelDocument, *, preserve_view: bool = False) -> None:
        self.document = document
        self._hover_pixel = None
        self._drawing = False
        self._start = self._last = self._end = None
        self.clear_selection(commit_floating=False)
        if preserve_view:
            self.update()
        else:
            self.fit_to_window()

    def set_display_provider(self, provider) -> None:
        """Preview a timeline costume without changing the selected drawing document."""
        self.display_provider = provider
        self.update()

    def set_onion_documents(self, documents: list[PixelDocument], opacity: float,
                            front_documents: list[PixelDocument] | None = None,
                            alignment: str = "top left", front_opacity: float | None = None,
                            past_tint: QColor | None = None,
                            future_tint: QColor | None = None) -> None:
        """Set translucent reference images; they are only used while painting."""
        self.onion_documents = list(documents)
        self.onion_documents_front = list(front_documents or [])
        shown = {id(document) for document in (*self.onion_documents, *self.onion_documents_front)}
        self._onion_images = {key: value for key, value in self._onion_images.items() if key in shown}
        self.onion_opacity = max(0.0, min(1.0, opacity))
        self.onion_front_opacity = (self.onion_opacity if front_opacity is None else
                                    max(0.0, min(1.0, front_opacity)))
        self.onion_past_tint = past_tint
        self.onion_future_tint = future_tint
        if alignment not in ("top left", "top right", "bottom left", "bottom right"):
            raise ValueError("Invalid onion alignment")
        self.onion_alignment = alignment
        self.update()

    def _onion_rect(self, canvas_rect: QRectF, document: PixelDocument) -> QRectF:
        x = canvas_rect.x()
        y = canvas_rect.y()
        if self.onion_alignment.endswith("right"):
            x += (self.document.width - document.width) * self.zoom
        if self.onion_alignment.startswith("bottom"):
            y += (self.document.height - document.height) * self.zoom
        return QRectF(x, y, document.width * self.zoom, document.height * self.zoom)

    def _onion_image(self, document: PixelDocument, tint: QColor | None) -> QImage:
        """A tinted reference image, rebuilt only when its costume or tint changes."""
        key = (document.revision, document.width, document.height, tint.rgba() if tint is not None else None)
        cached = self._onion_images.get(id(document))
        if cached is not None and cached[0] is document and cached[1] == key:
            return cached[2]
        result = image_for(document)
        if tint is not None:
            painter = QPainter(result)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            painter.fillRect(result.rect(), tint)
            painter.end()
        self._onion_images[id(document)] = (document, key, result)
        return result

    def document_resized(self) -> None:
        """Refresh geometry after the current document changes dimensions."""
        self._hover_pixel = None
        self._drawing = False
        self._start = self._last = self._end = None
        self.clear_selection(commit_floating=False)
        if self.fit_mode:
            self.fit_to_window()
        else:
            self._clamp_pan()
            self.update()

    def set_tool(self, tool: str) -> None:
        if tool not in TOOLS:
            raise ValueError(tool)
        if self._drawing:
            self.document.cancel_action()
            self._drawing = False
            self._start = self._last = self._end = None
        if self.tool == "select" and tool != "select":
            self.clear_selection()
        self.tool = tool
        self._hover_pixel = None
        self.update()

    def clear_selection(self, commit_floating: bool = True) -> None:
        if commit_floating:
            self.commit_floating()
        else:
            self._floating_block = None
        self.selection = None
        self._selection_handle_placement = None
        self._selecting = False
        self._moving_selection = False
        self._selection_drag_start = None
        self._selection_offset = (0, 0)
        self._selection_image = None
        self._selection_source = None
        self._resizing_selection = None
        self._resize_bounds = None
        self._rotating_selection = False
        self._rotation_angle = 0.0
        self._rotation_preview_block = None
        self._rotation_bounds = None
        self._rotation_pointer = None
        self.update()
        self.selection_changed.emit()

    @property
    def has_floating_selection(self) -> bool:
        return self._floating_block is not None

    def commit_floating(self) -> bool:
        if self._floating_block is None or self.selection is None:
            return False
        block = self._floating_block
        left, top, _, _ = self.selection
        changed = self.document.paste_region(block, left, top)
        self._floating_block = None
        if changed:
            self.edited.emit()
        self.update()
        self.selection_changed.emit()
        return True

    def set_color(self, color: RGBA) -> None:
        self.color = color
        self.update()

    def _image_dimensions(self) -> tuple[int, int]:
        return self.document.width, self.document.height

    def _pixel_at(self, position: QPointF, clamp: bool = False) -> tuple[int, int] | None:
        rect = self._image_rect()
        x = math.floor((position.x() - rect.x()) / self.zoom)
        y = math.floor((position.y() - rect.y()) / self.zoom)
        if clamp:
            return max(0, min(self.document.width - 1, x)), max(0, min(self.document.height - 1, y))
        return (x, y) if self.document.in_bounds(x, y) else None

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt method
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        rect = self._image_rect()
        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        tile = CHECKER_TILE_PIXELS * self.zoom
        checker_brush = QBrush(self._checker_texture)
        checker_brush.setTransform(QTransform.fromScale(tile, tile))
        painter.setBrushOrigin(rect.center())
        painter.fillRect(rect, checker_brush)
        document = self.display_provider() if self.display_provider is not None else self.document
        cached = self._display_image_cache
        key = (document.revision, document.width, document.height)
        if cached is None or cached[0] is not document or cached[1] != key:
            cached = self._display_image_cache = (document, key, image_for(document))
        if self.onion_documents and self.onion_opacity > 0:
            painter.save()
            for index, onion_document in enumerate(self.onion_documents):
                painter.setOpacity(self.onion_opacity / (index + 1))
                painter.drawImage(self._onion_rect(rect, onion_document),
                                  self._onion_image(onion_document, self.onion_past_tint))
            painter.restore()
        self._paint_document(painter, rect, cached[2])
        if self.onion_documents_front and self.onion_front_opacity > 0:
            painter.save()
            for index, onion_document in enumerate(self.onion_documents_front):
                painter.setOpacity(self.onion_front_opacity / (index + 1))
                painter.drawImage(self._onion_rect(rect, onion_document),
                                  self._onion_image(onion_document, self.onion_future_tint))
            painter.restore()
        if self._drawing and self.tool in SHAPE_TOOLS and self._start and self._end:
            self._paint_preview(painter, rect)
        if self.grid_enabled and self.zoom >= GRID_ZOOM_THRESHOLD:
            painter.drawImage(QPointF(0, 0), self._grid_overlay(rect))
        for color, width, style in ((QColor(255, 255, 255, 170), 2, Qt.PenStyle.SolidLine),
                                    (QColor(17, 17, 17, 190), 1, Qt.PenStyle.DashLine)):
            guide_pen = QPen(color, width, style)
            guide_pen.setCosmetic(True)
            painter.setPen(guide_pen)
            painter.drawLine(QPointF(rect.center().x(), rect.top()),
                             QPointF(rect.center().x(), rect.bottom()))
            painter.drawLine(QPointF(rect.left(), rect.center().y()),
                             QPointF(rect.right(), rect.center().y()))
        if self._hover_pixel is not None and self.tool in HOVER_TOOLS and not self._drawing:
            self._paint_hover_footprint(painter, rect)
        painter.setClipping(False)
        selection = self._visible_selection()
        if selection is not None:
            selection_rect = self._screen_rect(rect, selection)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rotated_outline = None
            handle_rect = selection_rect
            if self._rotating_selection and self.selection is not None:
                handle_rect = self._screen_rect(rect, self.selection)
                if self._selection_image is not None:
                    handle_rect = self._rotation_preview_rect(rect, handle_rect)
                rotated_outline = self._rotated_selection_polygon(handle_rect, self._rotation_angle)
            for color, width, style in (("#FFFFFF", 2, Qt.PenStyle.SolidLine),
                                        ("#111111", 1, Qt.PenStyle.DashLine)):
                pen = QPen(QColor(color), width, style)
                pen.setCosmetic(True)
                painter.setPen(pen)
                if rotated_outline is not None:
                    painter.drawPolygon(rotated_outline)
                else:
                    painter.drawRect(selection_rect)
            if self.selection is not None and not self._selecting:
                if not self._rotating_selection:
                    painter.setPen(QPen(QColor("#111111"), 1))
                    painter.setBrush(QColor("#FFFFFF"))
                    for position in self._handle_positions(selection_rect).values():
                        painter.drawRect(QRectF(position.x() - 4, position.y() - 4, 8, 8))
                self._draw_rotation_handle(painter, handle_rect,
                                           self._rotation_angle if self._rotating_selection else 0.0)
        painter.restore()
        painter.setPen(QPen(self.palette().mid().color(), 1))
        painter.drawRect(rect)

    def _grid_overlay(self, rect: QRectF) -> QImage:
        """The pixel grid over the visible canvas, redrawn only when the view changes.

        Blending hundreds of translucent lines is slow in Qt's software renderer,
        while compositing one prepared image is fast.
        """
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio, rect.x(), rect.y(), self.zoom,
               self.document.width, self.document.height)
        if self._grid_cache is not None and self._grid_cache[0] == key:
            return self._grid_cache[1]
        image = QImage(round(self.width() * ratio), round(self.height() * ratio),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setClipRect(rect)
        grid_pen = QPen(QColor(90, 90, 90, 105))
        grid_pen.setWidth(1)
        painter.setPen(grid_pen)
        # Only lines inside the widget can show.
        area = rect.intersected(QRectF(self.rect())).adjusted(-1, -1, 1, 1)
        first_x = max(0, math.floor((area.left() - rect.x()) / self.zoom))
        last_x = min(self.document.width, math.ceil((area.right() - rect.x()) / self.zoom))
        first_y = max(0, math.floor((area.top() - rect.y()) / self.zoom))
        last_y = min(self.document.height, math.ceil((area.bottom() - rect.y()) / self.zoom))
        for x in range(first_x, last_x + 1):
            px = rect.x() + x * self.zoom
            painter.drawLine(QPointF(px, rect.top()), QPointF(px, rect.bottom()))
        for y in range(first_y, last_y + 1):
            py = rect.y() + y * self.zoom
            painter.drawLine(QPointF(rect.left(), py), QPointF(rect.right(), py))
        painter.end()
        self._grid_cache = (key, image)
        return image

    def _paint_document(self, painter: QPainter, rect: QRectF, image: QImage) -> None:
        transforming = self._moving_selection or self._resizing_selection or self._rotating_selection
        if self.selection is None or (not transforming and self._floating_block is None):
            painter.drawImage(rect, image)
            return

        selection_rect = self._screen_rect(rect, self.selection)
        if self._floating_block is None:
            # Exclude the original pixels without making a writable copy of the costume.
            outside_selection = QPainterPath()
            outside_selection.addRect(rect)
            outside_selection.addRect(selection_rect)
            painter.save()
            painter.setClipPath(outside_selection, Qt.ClipOperation.IntersectClip)
            painter.drawImage(rect, image)
            painter.restore()
        else:
            painter.drawImage(rect, image)

        painter.save()
        if self._floating_block is not None:
            painter.setOpacity(0.8)
        if self._rotating_selection and self._selection_image is not None:
            preview_rect = self._rotation_preview_rect(rect, selection_rect)
            center = preview_rect.center()
            painter.translate(center)
            painter.rotate(self._rotation_angle)
            painter.drawImage(preview_rect.translated(-center), self._selection_image)
        elif (self._rotating_selection and self._rotation_preview_block is not None
              and self._rotation_bounds is not None):
            painter.drawImage(self._screen_rect(rect, self._rotation_bounds),
                              image_for_block(self._rotation_preview_block))
        elif transforming and self._selection_image is not None:
            bounds = self._visible_selection()
            assert bounds is not None
            painter.drawImage(self._screen_rect(rect, bounds), self._selection_image)
        elif self._floating_block is not None:
            painter.drawImage(selection_rect, image_for_block(self._floating_block))
        painter.restore()

    def _rotation_preview_rect(self, canvas_rect: QRectF, selection_rect: QRectF) -> QRectF:
        bounds = self._rotated_selection_polygon(selection_rect, self._rotation_angle).boundingRect()
        if bounds.width() <= canvas_rect.width() and bounds.height() <= canvas_rect.height():
            dx = max(0.0, canvas_rect.left() - bounds.left()) + min(0.0, canvas_rect.right() - bounds.right())
            dy = max(0.0, canvas_rect.top() - bounds.top()) + min(0.0, canvas_rect.bottom() - bounds.bottom())
            return selection_rect.translated(dx, dy)
        return selection_rect

    def _visible_selection(self) -> tuple[int, int, int, int] | None:
        if self._selecting and self._start is not None and self._end is not None:
            left, right = sorted((self._start[0], self._end[0]))
            top, bottom = sorted((self._start[1], self._end[1]))
            return left, top, right, bottom
        if self.selection is not None:
            if self._rotating_selection and self._rotation_bounds:
                return self._rotation_bounds
            if self._resizing_selection and self._resize_bounds:
                return self._resize_bounds
            left, top, right, bottom = self.selection
            dx, dy = self._selection_offset if self._moving_selection else (0, 0)
            return left + dx, top + dy, right + dx, bottom + dy
        return None

    @staticmethod
    def _handle_positions(rect: QRectF) -> dict[str, QPointF]:
        return {"left": QPointF(rect.left(), rect.center().y()),
                "right": QPointF(rect.right(), rect.center().y()),
                "top": QPointF(rect.center().x(), rect.top()),
                "bottom": QPointF(rect.center().x(), rect.bottom()),
                "top_left": rect.topLeft(), "top_right": rect.topRight(),
                "bottom_left": rect.bottomLeft(), "bottom_right": rect.bottomRight()}

    def _rotation_handle_position(self, rect: QRectF, placement: str | None = None) -> QPointF:
        placement = placement or self._selection_handle_placement or "bottom"
        edge = self._handle_positions(rect)[placement]
        dx, dy, _ = ROTATION_HANDLE_DIRECTIONS[placement]
        offset = ROTATION_ICON_SIZE / 2 + ROTATION_HANDLE_GAP
        return QPointF(edge.x() + dx * offset, edge.y() + dy * offset)

    def _nearest_rotation_handle_placement(self, rect: QRectF, pointer: QPointF) -> str:
        def distance_squared(side: str) -> float:
            handle = self._rotation_handle_position(rect, side)
            return (handle.x() - pointer.x()) ** 2 + (handle.y() - pointer.y()) ** 2

        return min(ROTATION_HANDLE_SIDES, key=distance_squared)

    def _initial_rotation_handle_placement(self, rect: QRectF, pointer: QPointF) -> str:
        if self.rotation_handle_placement == "closest":
            return self._nearest_rotation_handle_placement(rect, pointer)
        return self.rotation_handle_placement

    @staticmethod
    def _rotated_point(point: QPointF, center: QPointF, degrees: float) -> QPointF:
        radians = math.radians(degrees)
        cosine, sine = math.cos(radians), math.sin(radians)
        x, y = point.x() - center.x(), point.y() - center.y()
        return QPointF(center.x() + x * cosine - y * sine,
                       center.y() + x * sine + y * cosine)

    @staticmethod
    def _rotated_selection_polygon(rect: QRectF, degrees: float) -> QPolygonF:
        center = rect.center()
        return QPolygonF([CanvasWidget._rotated_point(point, center, degrees) for point in
                          (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft())])

    def _draw_rotation_handle(self, painter: QPainter, rect: QRectF, degrees: float) -> None:
        center = rect.center()
        handle = self._rotation_handle_position(rect)
        placement = self._selection_handle_placement or "bottom"
        dx, dy, start_angle = ROTATION_HANDLE_DIRECTIONS[placement]
        edge = self._handle_positions(rect)[placement]
        icon_edge = QPointF(handle.x() - dx * ROTATION_ICON_SIZE / 2,
                            handle.y() - dy * ROTATION_ICON_SIZE / 2)
        handle = self._rotated_point(handle, center, degrees)
        edge = self._rotated_point(edge, center, degrees)
        icon_edge = self._rotated_point(icon_edge, center, degrees)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#111111"), 1))
        painter.drawLine(edge, icon_edge)
        painter.save()
        painter.translate(handle)
        painter.rotate(start_angle + degrees)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#111111"), 1))
        painter.drawEllipse(QRectF(-12, -12, 24, 24))
        arrow_pen = QPen(QColor("#111111"), 2.2)
        arrow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arrow_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(-7, -7, 14, 14), -70 * 16, -300 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#111111"))
        painter.drawPolygon(QPolygonF([QPointF(7, 4), QPointF(3, -2), QPointF(10, -2)]))
        painter.restore()

    def _selection_screen_rect(self) -> QRectF | None:
        if self.selection is None:
            return None
        return self._screen_rect(self._image_rect(), self.selection)

    def _screen_rect(self, image: QRectF, bounds: tuple[int, int, int, int]) -> QRectF:
        left, top, right, bottom = bounds
        return QRectF(image.x() + left * self.zoom, image.y() + top * self.zoom,
                      (right - left + 1) * self.zoom, (bottom - top + 1) * self.zoom)

    def _handle_at(self, position: QPointF) -> str | None:
        if self.selection is None:
            return None
        rect = self._selection_screen_rect()
        assert rect is not None
        handle = self._rotation_handle_position(rect)
        if (abs(position.x() - handle.x()) <= ROTATION_ICON_SIZE / 2 + ROTATION_HIT_PADDING and
                abs(position.y() - handle.y()) <= ROTATION_ICON_SIZE / 2 + ROTATION_HIT_PADDING):
            return "rotate"
        candidates = [(name, (position.x() - center.x()) ** 2 + (position.y() - center.y()) ** 2)
                      for name, center in self._handle_positions(rect).items()
                      if abs(position.x() - center.x()) <= 5 and abs(position.y() - center.y()) <= 5]
        return min(candidates, key=lambda item: item[1])[0] if candidates else None

    @staticmethod
    def _contains(selection: tuple[int, int, int, int], point: tuple[int, int]) -> bool:
        left, top, right, bottom = selection
        return left <= point[0] <= right and top <= point[1] <= bottom

    def _trim_selection_to_pixels(self, bounds: tuple[int, int, int, int]
                                  ) -> tuple[int, int, int, int] | None:
        """Tighten a new marquee around nontransparent pixels, or discard it."""
        return self.document.visible_bounds(bounds)

    def _start_selection_action(self, point: tuple[int, int], position: QPointF) -> None:
        handle = self._handle_at(position)
        if handle == "rotate":
            self._start_rotation(position)
            return
        if (self._floating_block is not None and self.selection is not None
                and self._contains(self.selection, point)
                and handle not in ("top_left", "top_right", "bottom_left", "bottom_right")):
            handle = None  # The floating block must remain draggable even when handles overlap it.
        if self.selection is not None and (handle or self._contains(self.selection, point)):
            self._moving_selection = True
            self._selection_drag_start = point
            self._selection_offset = (0, 0)
            block = self._floating_block or self.document.copy_region(*self.selection)
            self._selection_image = image_for_block(block)
            if handle:
                self._selection_source = block
                self._moving_selection = False
                self._resizing_selection = handle
                self._resize_bounds = self.selection
        else:
            self.commit_floating()
            self.selection = None
            self._selection_handle_placement = None
            self._selecting = True
            self._start = self._end = point
            self.selection_changed.emit()
        self.update()

    def _start_rotation(self, position: QPointF) -> None:
        assert self.selection is not None
        rect = self._selection_screen_rect()
        assert rect is not None
        center = rect.center()
        self._rotating_selection = True
        source = self._floating_block or self.document.copy_region(*self.selection)
        self._selection_source = source
        if max(source.width, source.height) <= EXACT_ROTATION_PREVIEW_SIZE:
            self._selection_image = None
            self._rotation_preview_block, self._rotation_bounds, self._rotation_fits = self._rotation_result(source)
        else:
            self._rotation_preview_block = self._rotation_bounds = None
            self._selection_image = image_for_block(source)
        self._rotation_angle = 0.0
        self._rotation_start_angle = math.atan2(position.y() - center.y(), position.x() - center.x())
        self._rotation_pointer = position
        self.update()

    def _snapped_rotation_angle(self, angle: float, force_snap: bool = False) -> float:
        nearest = round(angle / 45) * 45
        if force_snap or (self.rotation_snap_enabled and abs(angle - nearest) <= self.rotation_snap_range):
            return nearest
        return angle

    def _rotation_angle_at(self, position: QPointF, force_snap: bool) -> float:
        rect = self._selection_screen_rect()
        assert rect is not None
        center = rect.center()
        angle = math.degrees(math.atan2(position.y() - center.y(), position.x() - center.x()) -
                             self._rotation_start_angle)
        return self._snapped_rotation_angle(angle, force_snap)

    def _rotate_selection_preview(self, position: QPointF, force_snap: bool = False) -> None:
        assert self._selection_source is not None
        self._rotation_pointer = position
        angle = self._rotation_angle_at(position, force_snap)
        if angle != self._rotation_angle:
            self._rotation_angle = angle
            if self._selection_image is None:
                full_block = self._selection_source.rotated_degrees(angle)
                self._rotation_preview_block, self._rotation_bounds, self._rotation_fits = self._rotation_result(full_block)
            self.update()

    def _rotation_result(self, full_block: PixelBlock) -> tuple[PixelBlock, tuple[int, int, int, int], bool]:
        assert self.selection is not None
        block, crop_x, crop_y = full_block.trim_transparent_edges()
        left, top, right, bottom = self.selection
        center_x = (left + right + 1) / 2
        center_y = (top + bottom + 1) / 2
        new_left = math.floor(center_x - full_block.width / 2 + 0.5) + crop_x
        new_top = math.floor(center_y - full_block.height / 2 + 0.5) + crop_y
        fits = block.width <= self.document.width and block.height <= self.document.height
        if fits:
            new_left = max(0, min(self.document.width - block.width, new_left))
            new_top = max(0, min(self.document.height - block.height, new_top))
        return block, (new_left, new_top, new_left + block.width - 1, new_top + block.height - 1), fits

    def _run_selection_transform(self, message: str, transform: Callable[[], PixelBlock]) -> PixelBlock | None:
        source = self._selection_source
        result = run_loading(self.window(), message, transform)
        self._shift_pressed = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        return result if self._selection_source is source else None

    def _resize_selection_preview(self, point: tuple[int, int]) -> None:
        assert self.selection is not None and self._resizing_selection is not None
        left, top, right, bottom = self.selection
        sides = self._resizing_selection.split("_")
        if "left" in sides:
            left = min(point[0], right)
        elif "right" in sides:
            right = max(point[0], left)
        if "top" in sides:
            top = min(point[1], bottom)
        elif "bottom" in sides:
            bottom = max(point[1], top)
        bounds = left, top, right, bottom
        if bounds != self._resize_bounds:
            self._resize_bounds = bounds
            self.update()

    def copy_selection(self, *, costume_id: str | None = None) -> bool:
        if self.selection is None:
            return False
        block = self._floating_block or self.document.copy_region(*self.selection)
        self._clipboard = block, self.selection[:2], costume_id
        return True

    def delete_selection(self) -> bool:
        if self.selection is None:
            return False
        if self._floating_block is None:
            changed = self.document.delete_region(self.selection)
            if changed:
                self.edited.emit()
        else:
            self._floating_block = None
        self.clear_selection(commit_floating=False)
        return True

    def flip_selection(self, horizontal: bool) -> bool:
        if self.selection is None:
            return False
        if self._floating_block is not None:
            self._floating_block = self._floating_block.flipped(horizontal)
        elif self.document.flip_region(self.selection, horizontal):
            self.edited.emit()
        self.update()
        return True

    def paste_selection(self, *, costume_id: str | None = None) -> bool:
        if self._clipboard is None:
            return False
        block, (left, top), source_costume_id = self._clipboard
        if costume_id == source_costume_id:
            left, top = (self.selection[0] + 1, self.selection[1] + 1) if self.selection else (0, 0)
        return self.place_floating(block, left, top)

    def place_floating(self, block: PixelBlock, left: int, top: int) -> bool:
        if block.width > self.document.width or block.height > self.document.height:
            return False
        self.commit_floating()
        left = max(0, min(left, self.document.width - block.width))
        top = max(0, min(top, self.document.height - block.height))
        self._floating_block = block
        self._selection_handle_placement = ("bottom" if self.rotation_handle_placement == "closest"
                                            else self.rotation_handle_placement)
        self.selection = left, top, left + block.width - 1, top + block.height - 1
        self.selection_changed.emit()
        self.update()
        return True

    def _move_selection_preview(self, point: tuple[int, int]) -> None:
        assert self.selection is not None and self._selection_drag_start is not None
        left, top, right, bottom = self.selection
        dx = point[0] - self._selection_drag_start[0]
        dy = point[1] - self._selection_drag_start[1]
        dx = max(-left, min(self.document.width - 1 - right, dx))
        dy = max(-top, min(self.document.height - 1 - bottom, dy))
        self._selection_offset = dx, dy
        self.update()

    def _paint_preview(self, painter: QPainter, rect: QRectF) -> None:
        assert self._start is not None and self._end is not None
        preview = QColor(*self.color)
        preview.setAlpha(max(90, self.color[3] // 2))
        painter.setPen(Qt.PenStyle.NoPen)
        if self.tool == "rectangle":
            x0, x1 = sorted((self._start[0], self._end[0]))
            y0, y1 = sorted((self._start[1], self._end[1]))
            painter.fillRect(QRectF(rect.x() + x0 * self.zoom, rect.y() + y0 * self.zoom,
                                    (x1 - x0 + 1) * self.zoom, (y1 - y0 + 1) * self.zoom), preview)
            return
        end = self._end
        if self.tool in ("filled_ellipse", "outlined_ellipse"):
            end = self._ellipse_end(end, self._shift_pressed)
        width, height = self.document.width, self.document.height
        for y, left, right in shape_spans(self.tool, self._start, end, self.stroke_size):
            left, right = max(0, left), min(width - 1, right)
            if 0 <= y < height and left <= right:
                painter.fillRect(QRectF(rect.x() + left * self.zoom, rect.y() + y * self.zoom,
                                        (right - left + 1) * self.zoom, self.zoom), preview)

    def _paint_hover_footprint(self, painter: QPainter, image_rect: QRectF) -> None:
        assert self._hover_pixel is not None
        size = self.stroke_size if self.tool in SIZED_HOVER_TOOLS else 1
        before = (size - 1) // 2
        left = max(0, self._hover_pixel[0] - before)
        top = max(0, self._hover_pixel[1] - before)
        right = min(self.document.width, self._hover_pixel[0] - before + size)
        bottom = min(self.document.height, self._hover_pixel[1] - before + size)
        footprint = QRectF(image_rect.x() + left * self.zoom, image_rect.y() + top * self.zoom,
                           (right - left) * self.zoom, (bottom - top) * self.zoom)
        if self.tool != "eraser":
            fill = QColor(*self.color)
            fill.setAlpha(55)
            painter.fillRect(footprint, fill)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 175), 2, Qt.PenStyle.DashLine if self.tool == "eraser"
                            else Qt.PenStyle.SolidLine))
        painter.drawRect(footprint)
        border = QColor(255, 255, 255, 220) if self.tool == "eraser" else QColor(*self.color)
        border.setAlpha(220)
        painter.setPen(QPen(border, 1, Qt.PenStyle.DashLine if self.tool == "eraser"
                            else Qt.PenStyle.SolidLine))
        painter.drawRect(footprint)

    def _set_hover_pixel(self, point: tuple[int, int] | None) -> None:
        if point != self._hover_pixel:
            self._hover_pixel = point
            self.update()

    def _draw_stroke(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        """Draw a brush or eraser segment, then copy only its rows into the displayed image."""
        document = self.document
        before = (document.revision, document.width, document.height)
        document.draw_line(start, end, TRANSPARENT if self.tool == "eraser" else self.color, self.stroke_size)
        cached = self._display_image_cache
        stride = document.width * 4
        if cached is None or cached[0] is not document or cached[1] != before or cached[2].bytesPerLine() != stride:
            return  # The next paint rebuilds the whole image.
        reach = (self.stroke_size - 1) // 2
        top = max(0, min(start[1], end[1]) - reach)
        bottom = min(document.height, max(start[1], end[1]) - reach + self.stroke_size)
        image = cached[2]
        if top < bottom:
            image.bits()[top * stride:bottom * stride] = document.pixels[top * stride:bottom * stride]
        self._display_image_cache = (document, (document.revision, document.width, document.height), image)

    def _ellipse_end(self, end: tuple[int, int], constrain: bool) -> tuple[int, int]:
        if not constrain:
            return end
        assert self._start is not None
        start_x, start_y = self._start
        dx, dy = end[0] - start_x, end[1] - start_y
        direction_x = (1 if dx > 0 else -1) if dx else (1 if start_x < self.document.width / 2 else -1)
        direction_y = (1 if dy > 0 else -1) if dy else (1 if start_y < self.document.height / 2 else -1)
        max_x = self.document.width - 1 - start_x if direction_x > 0 else start_x
        max_y = self.document.height - 1 - start_y if direction_y > 0 else start_y
        radius = min(max(abs(dx), abs(dy)), max_x, max_y)
        return start_x + direction_x * radius, start_y + direction_y * radius

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt method
        self.setFocus()
        self._shift_pressed = self._shift_pressed or bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if event.button() == Qt.MouseButton.MiddleButton or (self._space_pressed and event.button() == Qt.MouseButton.LeftButton):
            self._set_hover_pixel(None)
            self._panning = True
            self._pan_mouse = event.position()
            self._pan_before = (self.pan_x, self.pan_y)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = self._pixel_at(event.position(), clamp=self.tool == "select" and
                               self._handle_at(event.position()) is not None)
        if point is None:
            if self.tool == "select":
                self.commit_floating()
            return
        if self.tool != "eyedropper":
            self.will_edit.emit()
        if self.tool == "select":
            self._start_selection_action(point, event.position())
        elif self.tool == "eyedropper":
            self.color_picked.emit(self.document.pixel(*point))
        elif self.tool == "text":
            self.text_requested.emit(*point)
        elif self.tool == "fill":
            if self.document.fill(*point, self.color):
                self.edited.emit()
                self.update()
        else:
            self._set_hover_pixel(None)
            self._drawing = True
            self._start = self._last = self._end = point
            self.document.begin_action()
            if self.tool in ("brush", "eraser"):
                self._draw_stroke(point, point)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt method
        hover = (self._pixel_at(event.position()) if self.tool in HOVER_TOOLS and
                 not self._drawing and not self._panning and not self._space_pressed else None)
        self._set_hover_pixel(hover)
        if self._panning:
            delta = event.position() - self._pan_mouse
            self.pan_x = self._pan_before[0] + delta.x()
            self.pan_y = self._pan_before[1] + delta.y()
            self._clamp_pan()
            self.update()
        elif self._selecting:
            point = self._pixel_at(event.position(), clamp=True)
            assert point is not None
            self._end = point
            self.update()
        elif self._moving_selection:
            point = self._pixel_at(event.position(), clamp=True)
            assert point is not None
            self._move_selection_preview(point)
        elif self._resizing_selection:
            point = self._pixel_at(event.position(), clamp=True)
            assert point is not None
            self._resize_selection_preview(point)
        elif self._rotating_selection:
            self._rotate_selection_preview(event.position(), self._shift_pressed or bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        elif self._drawing:
            point = self._pixel_at(event.position(), clamp=True)
            assert point is not None
            if self.tool in ("brush", "eraser") and self._last is not None:
                self._draw_stroke(self._last, point)
                self._last = point
            else:
                self._end = point
            self.update()
        elif self.tool == "select" and not self._space_pressed:
            handle = self._handle_at(event.position())
            if handle == "rotate":
                self.setCursor(Qt.CursorShape.CrossCursor)
            elif handle in ("left", "right"):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            elif handle in ("top", "bottom"):
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif handle in ("top_left", "bottom_right"):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            elif handle in ("top_right", "bottom_left"):
                self.setCursor(Qt.CursorShape.SizeBDiagCursor)
            elif self.selection and (point := self._pixel_at(event.position())) and self._contains(self.selection, point):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.unsetCursor()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt method
        if self._panning:
            self._panning = False
            self.unsetCursor()
            self._set_hover_pixel(self._pixel_at(event.position()) if self.tool in HOVER_TOOLS else None)
            return
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            assert self._start is not None
            end = self._pixel_at(event.position(), clamp=True)
            assert end is not None
            left, right = sorted((self._start[0], end[0]))
            top, bottom = sorted((self._start[1], end[1]))
            self.selection = self._trim_selection_to_pixels((left, top, right, bottom))
            rect = self._selection_screen_rect()
            self._selection_handle_placement = (
                self._initial_rotation_handle_placement(rect, event.position()) if rect is not None else None)
            self._selecting = False
            self._start = self._end = None
            self.update()
            self.selection_changed.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._resizing_selection:
            source = self._selection_source
            assert self.selection is not None and source is not None
            point = self._pixel_at(event.position(), clamp=True)
            assert point is not None
            self._resize_selection_preview(point)
            assert self._resize_bounds is not None
            left, top, right, bottom = self._resize_bounds
            changed = False
            if self._resize_bounds != self.selection:
                width, height = right - left + 1, bottom - top + 1
                if width != source.width and width * min(height, source.height) >= BACKGROUND_RESIZE_SAMPLES:
                    resized = self._run_selection_transform("Resizing selection…", lambda: source.resized(width, height))
                    if resized is None:
                        return
                else:
                    resized = source.resized(width, height)
                if self._floating_block is not None:
                    self._floating_block = resized
                else:
                    changed = self.document.replace_region(self.selection, resized, left, top)
            self.selection = self._resize_bounds
            self._resizing_selection = None
            self._resize_bounds = None
            self._selection_image = None
            self._selection_source = None
            self._selection_drag_start = None
            if changed:
                self.edited.emit()
            self.selection_changed.emit()
            self.update()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._rotating_selection:
            source = self._selection_source
            assert self.selection is not None and source is not None
            angle = self._rotation_angle_at(event.position(), self._shift_pressed or bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            if (angle == self._rotation_angle and self._rotation_preview_block is not None
                    and self._rotation_bounds is not None):
                block, bounds, fits = self._rotation_preview_block, self._rotation_bounds, self._rotation_fits
            else:
                if max(source.width, source.height) >= BACKGROUND_ROTATION_SIZE and rotation_quarter_turns(angle) is None:
                    self._rotation_angle = angle
                    full_block = self._run_selection_transform("Rotating selection…", lambda: source.rotated_degrees(angle))
                    if full_block is None:
                        return
                else:
                    full_block = source.rotated_degrees(angle)
                block, bounds, fits = self._rotation_result(full_block)
            if fits:
                if self._floating_block is not None:
                    self._floating_block = block
                    changed = False
                else:
                    changed = self.document.replace_region(self.selection, block, bounds[0], bounds[1])
                self.selection = bounds
                rect = self._selection_screen_rect()
                assert rect is not None
                self._selection_handle_placement = self._nearest_rotation_handle_placement(
                    rect, event.position())
                if changed:
                    self.edited.emit()
                self.selection_changed.emit()
            else:
                self.operation_rejected.emit("Rotated selection does not fit on this canvas")
            self._rotating_selection = False
            self._selection_source = None
            self._selection_image = None
            self._rotation_angle = 0.0
            self._rotation_preview_block = None
            self._rotation_bounds = None
            self._rotation_pointer = None
            self.unsetCursor()
            self.update()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._moving_selection:
            assert self.selection is not None
            point = self._pixel_at(event.position(), clamp=True)
            assert point is not None
            self._move_selection_preview(point)
            left, top, right, bottom = self.selection
            dx, dy = self._selection_offset
            changed = False if self._floating_block is not None else self.document.move_region(
                left, top, right, bottom, dx, dy)
            self.selection = left + dx, top + dy, right + dx, bottom + dy
            self._moving_selection = False
            self._selection_drag_start = None
            self._selection_offset = (0, 0)
            self._selection_image = None
            if self._floating_block is not None:
                self.commit_floating()
            if changed:
                self.edited.emit()
            self.selection_changed.emit()
            self.update()
            return
        if not self._drawing or event.button() != Qt.MouseButton.LeftButton:
            return
        end = self._pixel_at(event.position(), clamp=True)
        assert end is not None and self._start is not None
        if self.tool in ("brush", "eraser") and self._last is not None:
            self._draw_stroke(self._last, end)
        elif self.tool in SHAPE_TOOLS:
            if self.tool in ("filled_ellipse", "outlined_ellipse"):
                end = self._ellipse_end(end, self._shift_pressed or bool(
                    event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            self.document.draw_shape(self.tool, self._start, end, self.color, self.stroke_size)
        self._drawing = False
        self._start = self._last = self._end = None
        document, cached = self.document, self._display_image_cache
        current = (cached is not None and cached[0] is document
                   and cached[1] == (document.revision, document.width, document.height))
        if document.commit_action():
            if current:
                # Committing records the action without changing pixels already displayed.
                self._display_image_cache = (document, (document.revision, document.width, document.height),
                                             cached[2])
            self.edited.emit()
        self._set_hover_pixel(self._pixel_at(event.position()) if self.tool in HOVER_TOOLS else None)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt method
        self._set_hover_pixel(None)
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt method
        if event.key() == Qt.Key.Key_H and not event.isAutoRepeat():
            self.previous_costume.emit(True)
            return
        if event.key() == Qt.Key.Key_Shift and not event.isAutoRepeat():
            self._shift_pressed = True
            if self._rotating_selection and self._rotation_pointer is not None:
                self._rotate_selection_preview(self._rotation_pointer, force_snap=True)
            elif self._drawing and self.tool in ("filled_ellipse", "outlined_ellipse"):
                self.update()
            return
        if event.key() == Qt.Key.Key_Escape and self.tool == "select":
            self.clear_selection(commit_floating=False)
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.tool == "select":
            self.will_edit.emit()
            self.delete_selection()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.has_floating_selection:
            self.commit_floating()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt method
        if event.key() == Qt.Key.Key_H and not event.isAutoRepeat():
            self.previous_costume.emit(False)
            return
        if event.key() == Qt.Key.Key_Shift and not event.isAutoRepeat():
            self._shift_pressed = False
            if self._rotating_selection and self._rotation_pointer is not None:
                self._rotate_selection_preview(self._rotation_pointer)
            elif self._drawing and self.tool in ("filled_ellipse", "outlined_ellipse"):
                self.update()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = False
            if not self._panning:
                self.unsetCursor()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt method
        self.previous_costume.emit(False)
        self._space_pressed = False
        self._shift_pressed = False
        super().focusOutEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt method
        if event.angleDelta().y() > 0:
            self.zoom_in()
        elif event.angleDelta().y() < 0:
            self.zoom_out()
        event.accept()
