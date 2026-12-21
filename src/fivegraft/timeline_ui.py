"""Shared-clock timeline and multitrack editor controls."""

from __future__ import annotations

from bisect import bisect_left, bisect_right

from PySide6.QtCore import QObject, Signal, Qt, QEvent, QPoint, QSize, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QHBoxLayout, QInputDialog,
    QLabel, QPushButton, QScrollArea, QSlider,
    QSplitter, QSizePolicy, QToolTip, QVBoxLayout, QWidget,
)

from .canvas import image_for
from .appearance import color_from_hex, contrast_text, css_color
from .code import MAX_PROJECT_TICK
from .project import TICKS_PER_SECOND
from .resources import accent_asset_pixmap


TRACK_HEADER_WIDTH = 120
TIMELINE_DISPLAY_MIN_WIDTH = 160
FRAME_TOP = 3
SPRITE_LANE_HEIGHT = 36
FRAME_HEIGHT = SPRITE_LANE_HEIGHT - 2 * FRAME_TOP


class TimelineColumnSplitter(QSplitter):
    """Keep each row at the shared column width as the window changes size."""

    def __init__(self, editor, offset=0):
        super().__init__(Qt.Orientation.Horizontal)
        self.editor = editor
        self._header_offset = offset

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.count() == 2:
            self.editor._size_timeline_splitter(self)


class TimelineEndMarker(QWidget):
    """Preview the project endpoint while dragging; commit once on release."""

    def __init__(self, lane):
        super().__init__(lane)
        self.editor = lane.editor
        self.ruler = lane.ruler
        self._press = None
        self.setFixedSize(48 if self.ruler else 10, lane.height())
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Timeline end")
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(30)
        self._scroll_timer.timeout.connect(self._drag_step)

    def paintEvent(self, event):
        painter = QPainter(self)
        color = color_from_hex(self.editor.theme.accent)
        painter.fillRect(4, 0, 3, self.height(), color)
        if self.ruler:
            painter.fillRect(4, 0, self.width() - 4, 19, color)
            painter.setPen(QColor("black" if color.lightness() > 128 else "white"))
            painter.drawText(10, 14, "End")

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.editor.stop_playback()
        self.editor.window.preview.cancel_drag()
        self.setFocus()
        self._press = event.globalPosition().toPoint()
        self._pointer = self._press
        self._dragging = False
        self._start_tick = self.editor.project.duration_ticks
        self._scroll_start = self.editor._timeline_offset
        self.editor._duration_preview_tick = self._start_tick
        event.accept()

    def mouseMoveEvent(self, event):
        if self._press is not None:
            self._pointer = event.globalPosition().toPoint()
            if not self._dragging:
                if (self._pointer - self._press).manhattanLength() < QApplication.startDragDistance():
                    return
                self._dragging = True
                self._scroll_timer.start()
            self._drag_step()
            event.accept()

    def _drag_step(self):
        if self._press is None:
            return
        editor = self.editor
        viewport = self.parentWidget().parentWidget()
        pointer_x = viewport.mapFromGlobal(self._pointer).x()
        scroll = editor._timeline_scrolls[0].horizontalScrollBar()
        pixels = self._pointer.x() - self._press.x() + editor._timeline_offset - self._scroll_start
        editor._duration_preview_tick = min(MAX_PROJECT_TICK, max(
            1, self._start_tick + round(pixels / editor._tick_scale)))
        needed = min(16_777_215, round(editor._duration_preview_tick * editor._tick_scale) + 180)
        for lane in editor._timeline_lanes:
            lane.setMinimumWidth(max(lane.minimumWidth(), needed))
        if pointer_x < 20:
            scroll.setValue(scroll.value() - 20)
        elif pointer_x > viewport.width() - 20:
            scroll.setValue(scroll.value() + 20)
        editor._position_end_markers()
        editor._update_time_label()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            self._pointer = event.globalPosition().toPoint()
            if self._dragging:
                self._drag_step()
            self._finish(True)
            event.accept()

    def _finish(self, commit):
        self._scroll_timer.stop()
        self._press = None
        tick = self.editor._duration_preview_tick
        self.editor._duration_preview_tick = None
        self.releaseMouse()
        if commit and self.editor.project.set_duration_ticks(tick):
            self.editor.notify_project_changed()
        else:
            self.editor.refresh()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._press is not None:
            self._finish(False)
            event.accept()
        elif self._press is None and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            step = TICKS_PER_SECOND if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            if event.key() == Qt.Key.Key_Left:
                step = -step
            self.editor.stop_playback()
            tick = min(MAX_PROJECT_TICK, max(1, self.editor.project.duration_ticks + step))
            if self.editor.project.set_duration_ticks(tick):
                self.editor.notify_project_changed()
            event.accept()
        else:
            super().keyPressEvent(event)


class LayerKeyframe(QPushButton):
    """A compact, seekable diamond for a sprite's evaluated layer change."""

    def __init__(self, lane, track, tick, before, after):
        super().__init__(lane)
        self.editor = lane.editor
        self.track_id, self.tick = track.id, tick
        self.before, self.after = before, after
        self.setFixedSize(13, 13)
        self.move(max(0, round(tick * lane.tick_scale()) - 6), SPRITE_LANE_HEIGHT - 14)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{track.name}: layer {before} to {after} at tick {tick}")
        self.setToolTip(f"Layer {before} to {after} at tick {tick}; click to seek. Controlled by Layering blocks.")
        self.clicked.connect(lambda: self.editor._select_costume(track.id, None, tick))

    def paintEvent(self, event):
        painter = QPainter(self)
        colors = self.editor.theme.surfaces
        painter.setPen(QPen(colors["border"], 1))
        painter.setBrush(color_from_hex(self.editor.theme.accent))
        painter.drawPolygon(QPolygon([QPoint(6, 1), QPoint(11, 6), QPoint(6, 11), QPoint(1, 6)]))
        if self.hasFocus():
            painter.setPen(QPen(self.palette().text().color(), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(0, 0, 12, 12)


class CodeMarkers(QWidget):
    """A lane's code-action ticks, painted by one widget that passes the mouse through.

    The editor shows each marker's tooltip, since this widget ignores the mouse.
    """

    HEIGHT = 6
    WIDTH = 2

    def __init__(self, lane, markers):
        super().__init__(lane)
        self.editor = lane.editor
        # One marker per pixel column, keeping the first tick that lands there.
        self.columns = sorted(markers)
        self.ticks = [markers[column] for column in self.columns]
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(0, 0, lane.width(), self.HEIGHT)

    def tick_at(self, x):
        index = bisect_right(self.columns, x) - 1
        if index >= 0 and x < self.columns[index] + self.WIDTH:
            return self.ticks[index]
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        color = color_from_hex(self.editor.theme.accent)
        first = bisect_left(self.columns, event.rect().left() - self.WIDTH + 1)
        last = bisect_right(self.columns, event.rect().right())
        for column in self.columns[first:last]:
            painter.fillRect(column, 0, self.WIDTH, self.HEIGHT, color)


class TimeLane(QWidget):
    def __init__(self, editor, length: int, ruler: bool = False, *, height: int = 73,
                 fit_duration: bool = False):
        super().__init__()
        self.editor = editor
        self.ruler = ruler
        self.fit_duration = fit_duration
        self.code_markers = None
        height = 29 if ruler else height
        self.setMinimumSize(length, height)
        self.setMaximumHeight(height)
        if ruler:
            self.setAccessibleName("Timeline ruler; click or drag to seek")
            self.setToolTip("Numbers show ticks (120 per second). Zoom in to see individual ticks.")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.code_markers is not None:
            self.code_markers.resize(self.width(), CodeMarkers.HEIGHT)

    def tick_scale(self):
        if self.fit_duration:
            return max(1, self.width() - 1) / self.editor.project.duration_ticks
        return self.editor._tick_scale

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        scale = self.tick_scale()
        if self.fit_duration:
            progress = color_from_hex(self.editor.theme.secondary)
            progress.setAlpha(55)
            painter.fillRect(0, 0, round(self.editor.window._play_tick * scale), self.height(), progress)
        if self.ruler:
            # Keep minor divisions at least three pixels apart, even on very long projects.
            decade = 1
            while decade * 10 * scale < 3:
                decade *= 10
            minor = next(decade * step for step in (1, 2, 5, 10)
                         if decade * step * scale >= 3)
            medium, major = minor * 5, minor * 10
            metrics = painter.fontMetrics()
            digits = len(str(int(self.width() / scale)))
            label_width = max(metrics.horizontalAdvance(str(n)) for n in range(10)) * digits
            label_step = major
            while label_step * scale < label_width + 12:
                label_step *= 2
            # Include labels whose tick lies just left of the repaint area.
            first_tick = max(0, int((event.rect().left() - label_width - 3) / scale))
            last_tick = int(event.rect().right() / scale) + 1
            bottom = self.height() - 1
            painter.setPen(self.palette().text().color())
            painter.drawLine(event.rect().left(), bottom, event.rect().right(), bottom)
            for tick in range(first_tick // minor * minor, last_tick + 1, minor):
                x = round(tick * scale)
                height = 12 if tick % major == 0 else 8 if tick % medium == 0 else 4
                painter.drawLine(x, bottom - height, x, bottom)
                if tick % label_step == 0:
                    label = str(tick)
                    if not self.fit_duration or x + 3 + metrics.horizontalAdvance(label) <= self.width():
                        painter.drawText(x + 3, 15, label)
        x = round(self.editor.window._play_tick * scale)
        painter.setPen(QPen(color_from_hex(self.editor.theme.secondary), 2))
        painter.drawLine(x, 0, x, self.height())
        painter.end()

    def mousePressEvent(self, event):
        if self.ruler and event.button() == Qt.MouseButton.LeftButton:
            self.editor.seek(max(0, round(event.position().x() / self.tick_scale())))

    def mouseMoveEvent(self, event):
        if self.ruler and event.buttons() & Qt.MouseButton.LeftButton:
            self.editor.seek(max(0, round(event.position().x() / self.tick_scale())))


class TimelineController(QObject):
    """Own timeline widgets and display state; request editor actions through signals."""

    playback_toggle_requested = Signal()
    playback_stop_requested = Signal()
    seek_requested = Signal(int)
    project_changed = Signal()
    selection_requested = Signal(str, object, int)
    track_enabled_requested = Signal(str, bool)
    track_step_requested = Signal(str, int)
    sound_requested = Signal(str, str)
    hover_requested = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._refreshing_sprites = False
        self._timeline_signature = None
        self._timeline_thumbnails = {}
        self._timeline_ruler_viewport = None
        self._costume_hover_ticks = {}

    @property
    def project(self):
        return self.window.project

    @property
    def settings(self):
        return self.window.settings

    @property
    def theme(self):
        return self.window.theme

    def seek(self, tick):
        self.seek_requested.emit(tick)

    def stop_playback(self):
        self.playback_stop_requested.emit()

    def _select_costume(self, track_id, costume_id, tick=-1):
        self.selection_requested.emit(track_id, costume_id, tick)

    def notify_project_changed(self):
        self.project_changed.emit()

    def eventFilter(self, watched, event):
        # Rebuilding the rows sends thousands of events here; read the type once.
        kind = event.type()
        if (kind == QEvent.Type.Resize and watched is self._timeline_ruler_viewport
                and self._zoom_requested == 1 and self._timeline_scale() != self._tick_scale):
            QTimer.singleShot(0, self.refresh)
        elif kind == QEvent.Type.ToolTip and self._show_code_marker_tooltip(watched, event):
            return True
        elif kind == QEvent.Type.Enter and watched in self._costume_hover_ticks:
            if not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
                self.hover_requested.emit(self._costume_hover_ticks[watched])
        elif kind == QEvent.Type.Leave and watched in self._costume_hover_ticks:
            self.hover_requested.emit(None)
        return super().eventFilter(watched, event)

    def _show_code_marker_tooltip(self, watched, event):
        """Show a code marker's tooltip over its lane or the costume span beneath it."""
        lane = watched if isinstance(watched, TimeLane) else watched.parentWidget()
        markers = getattr(lane, "code_markers", None) if isinstance(lane, TimeLane) else None
        if markers is None:
            return False
        position = watched.mapTo(lane, event.pos())
        tick = markers.tick_at(position.x()) if 0 <= position.y() < CodeMarkers.HEIGHT else None
        if tick is None:
            return False
        QToolTip.showText(event.globalPos(), f"Code action at tick {tick}", watched)
        return True

    def _build_stage_timeline(self, outer):
        self.stage_timeline_panel = QWidget()
        self.stage_timeline_panel.setAccessibleName("Stage timeline controls")
        self.stage_timeline_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        outer.addWidget(self.stage_timeline_panel)
        commands = QHBoxLayout(self.stage_timeline_panel)
        commands.setContentsMargins(0, 0, 0, 0)
        commands.setSpacing(4)
        self.stage_play_button = QPushButton("Play")
        self.stage_play_button.setFixedSize(44, 29)
        self.stage_play_button.setAccessibleName("Stage playback")
        self.stage_play_button.clicked.connect(self.playback_toggle_requested.emit)
        commands.addWidget(self.stage_play_button, 0, Qt.AlignmentFlag.AlignTop)
        self.stage_timeline_ruler = TimeLane(self, 1, True, fit_duration=True)
        self.stage_timeline_ruler.setAccessibleName("Stage playback bar; click or drag to seek")
        self.stage_timeline_ruler.setToolTip(
            "Entire project from start to end. Click or drag to seek; numbers show ticks (120 per second).")
        commands.addWidget(self.stage_timeline_ruler, 1)


    def _build_timeline(self, outer):
        self.timeline_section = self.window._add_section(outer, "timeline", "Timeline")
        self.timeline_section.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.timeline_panel = QWidget()
        layout = QVBoxLayout(self.timeline_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.timeline_controls = QWidget()
        self.timeline_controls.setFixedHeight(49)
        controls_layout = QVBoxLayout(self.timeline_controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(0)
        command_row = QWidget()
        command_row.setFixedHeight(29)
        commands = QHBoxLayout(command_row)
        commands.setContentsMargins(0, 0, 0, 0)
        commands.setSpacing(4)
        self.play_button = QPushButton("Play")
        self.play_button.setFixedWidth(64)
        self.play_button.setAccessibleName("Timeline playback")
        self.play_button.clicked.connect(self.playback_toggle_requested.emit)
        commands.addWidget(self.play_button)
        zoom_row = QWidget()
        zoom_controls = QHBoxLayout(zoom_row)
        zoom_controls.setContentsMargins(0, 0, 0, 0)
        zoom_controls.setSpacing(6)
        zoom_controls.addWidget(QLabel("Zoom"))
        self.timeline_zoom = QSlider(Qt.Orientation.Horizontal)
        self.timeline_zoom.setAccessibleName("Time zoom")
        self.timeline_zoom.setToolTip("Zoom the timeline ruler and costumes; the left end shows the whole timeline")
        self.timeline_zoom.setRange(1, 16)
        self.timeline_zoom.setValue(4)
        self.timeline_zoom.valueChanged.connect(self._timeline_zoom_changed)
        zoom_controls.addWidget(self.timeline_zoom, 1)
        self.timeline_end_button = QPushButton("End")
        self.timeline_end_button.setFixedWidth(44)
        self.timeline_end_button.setAccessibleName("Set timeline end tick")
        self.timeline_end_button.setToolTip("Enter the project End tick")
        self.timeline_end_button.clicked.connect(self._set_timeline_end)
        commands.addWidget(self.timeline_end_button)
        commands.addStretch()
        controls_layout.addWidget(command_row)
        controls_layout.addWidget(zoom_row)
        self._zoom_requested = 4
        self._tick_scale = 4.0
        self._timeline_scrolls = []
        self._timeline_lanes = []
        self._playhead_markers = []
        self._end_markers = []
        self._duration_preview_tick = None
        self._timeline_offset = 0
        self._timeline_header_width = TRACK_HEADER_WIDTH
        self._timeline_column_splitters = []
        self.ruler_container = QWidget()
        self.ruler_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.ruler_layout = QHBoxLayout(self.ruler_container)
        self.ruler_layout.setContentsMargins(0, 0, 0, 0)
        self.ruler_layout.setSpacing(0)
        layout.addWidget(self.ruler_container)
        self.track_scroll = QScrollArea()
        self.track_scroll.setWidgetResizable(True)
        self.track_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.track_scroll.setMinimumHeight(60)
        self.timeline_controls.setMinimumWidth(TRACK_HEADER_WIDTH + self.track_scroll.frameWidth())
        layout.addWidget(self.track_scroll, 1)
        self.time_label = QLabel("0 / 0")
        layout.addWidget(self.time_label)
        self.timeline_section.content_layout.addWidget(self.timeline_panel, 1)


    def _make_timeline_splitter(self, controls, display, *, offset=0):
        splitter = TimelineColumnSplitter(self, offset)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)
        display.setMinimumWidth(TIMELINE_DISPLAY_MIN_WIDTH)
        splitter.addWidget(controls)
        splitter.addWidget(display)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        handle = splitter.handle(1)
        handle.setAccessibleName("Resize timeline row controls")
        handle.setToolTip("Drag to resize row controls and animation display")
        splitter.splitterMoved.connect(
            lambda position, index: self._resize_timeline_columns(splitter.sizes()[0] - offset))
        self._timeline_column_splitters.append(splitter)
        self._size_timeline_splitter(splitter)
        return splitter


    def _size_timeline_splitter(self, splitter):
        minimum = TRACK_HEADER_WIDTH + splitter._header_offset
        width = max(minimum, min(self._timeline_header_width + splitter._header_offset,
                                splitter.width() - splitter.handleWidth() - TIMELINE_DISPLAY_MIN_WIDTH))
        splitter.setSizes([width, max(TIMELINE_DISPLAY_MIN_WIDTH,
                                     splitter.width() - width - splitter.handleWidth())])


    def _resize_timeline_columns(self, width):
        self._timeline_header_width = max(TRACK_HEADER_WIDTH, width)
        for splitter in self._timeline_column_splitters:
            self._size_timeline_splitter(splitter)


    def _timeline_zoom_changed(self, scale):
        self._zoom_requested = scale
        if scale == 1:
            self._timeline_offset = 0
            if self._timeline_scrolls:
                self._timeline_scrolls[0].horizontalScrollBar().setValue(0)
        self.refresh()


    def _set_timeline_end(self):
        self.stop_playback()
        tick, accepted = QInputDialog.getInt(
            self.window, "Set timeline End", "End tick:", self.project.duration_ticks, 1, MAX_PROJECT_TICK, 1)
        if accepted and self.project.set_duration_ticks(tick):
            self.notify_project_changed()


    def _timeline_scale(self):
        scale = min(self._zoom_requested,
                    16_000_000 / max(1, self.project.duration_ticks + TICKS_PER_SECOND))
        if self._zoom_requested == 1:
            viewport = getattr(self, "_timeline_ruler_viewport", None)
            width = (viewport.width() if viewport is not None else
                     self.track_scroll.viewport().width() - self._timeline_header_width)
            scale = min(scale, max(1, width - 50) / self.project.duration_ticks)
        return scale


    def _make_scroll(self, lane):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(lane.height() + (20 if lane.ruler else 2))
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn if lane.ruler
                                            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(lane)
        if lane.ruler:
            self._timeline_ruler_viewport = scroll.viewport()
            self._timeline_ruler_viewport.installEventFilter(self)
        scroll.horizontalScrollBar().setValue(self._timeline_offset)
        scroll.horizontalScrollBar().valueChanged.connect(
            lambda value, source=scroll: self._sync_timeline_scroll(source, value))
        self._timeline_scrolls.append(scroll)
        self._timeline_lanes.append(lane)
        return scroll


    def _mark_playhead(self, lane):
        marker = QWidget(lane)
        marker.setFixedSize(2, lane.height())
        marker.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        marker.setStyleSheet(f"background: {css_color(self.theme.secondary)}")
        marker.move(round(self.window._play_tick * self._tick_scale), 0)
        marker.show()
        marker.raise_()
        self._playhead_markers.append(marker)
        self._mark_end(lane)


    def _mark_end(self, lane):
        marker = TimelineEndMarker(lane)
        self._end_markers.append(marker)
        marker.show()
        marker.raise_()


    def _position_end_markers(self):
        tick = (self.project.duration_ticks if self._duration_preview_tick is None
                else self._duration_preview_tick)
        for marker in self._end_markers:
            marker.move(round(tick * self._tick_scale) - 5, 0)
            marker.setToolTip(f"End: {tick} ticks ({tick / TICKS_PER_SECOND:.3f}s). "
                              "Drag to set playback/export length; Escape cancels. "
                              "Arrow keys adjust one tick; Shift adjusts one second.")
            marker.update()


    def _position_playhead(self):
        x = round(self.window._play_tick * self._tick_scale)
        for marker in self._playhead_markers:
            marker.move(x, 0)
        self._position_stage_playhead()


    def _position_stage_playhead(self):
        self.stage_timeline_ruler.update()


    def _sync_timeline_scroll(self, source, value):
        self._timeline_offset = value
        for scroll in self._timeline_scrolls:
            if scroll is not source:
                scroll.horizontalScrollBar().setValue(value)


    def _button(self, label, callback, accessible):
        button = QPushButton(label)
        button.setAccessibleName(accessible)
        button.setToolTip(accessible)
        button.clicked.connect(callback)
        return button


    def _style_segment(self, button, index, count, *, vertical=False, selected=False):
        surfaces = self.theme.surfaces
        border, background, hover, pressed = (css_color(surfaces[name]) for name in
                                              ("border", "button", "hover", "pressed"))
        edges = ""
        if index > 0:
            edges += "border-top: 0;" if vertical else "border-left: 0;"
        if index == 0:
            edges += "border-top-left-radius: 5px;"
            edges += "border-top-right-radius: 5px;" if vertical else "border-bottom-left-radius: 5px;"
        if index == count - 1:
            edges += "border-bottom-right-radius: 5px;"
            edges += "border-bottom-left-radius: 5px;" if vertical else "border-top-right-radius: 5px;"
        if selected:
            edges += f"border: 2px solid {css_color(self.theme.accent)};"
        button.setStyleSheet(
            f"QPushButton {{ padding: 0; border: 1px solid {border}; border-radius: 0;"
            f"background: {background}; {edges} }}"
            f"QPushButton:hover {{ background: {hover}; }}"
            f"QPushButton:pressed {{ background: {pressed}; }}"
        )


    def _span_style_sheet(self):
        """One lane style for every costume span; spans choose rules through properties."""
        surfaces = self.theme.surfaces
        border, background, hover, pressed = (css_color(surfaces[name]) for name in
                                              ("border", "button", "hover", "pressed"))
        span = 'QPushButton[costumeSpan="true"]'
        return (
            f"{span} {{ padding: 0; border: 1px solid {border}; border-radius: 0;"
            f"background: {background}; border-left: 0; }}"
            f'{span}[edge="first"], {span}[edge="only"] {{ border-left: 1px solid {border};'
            "border-top-left-radius: 5px; border-bottom-left-radius: 5px; }"
            f'{span}[edge="last"], {span}[edge="only"] {{'
            "border-bottom-right-radius: 5px; border-top-right-radius: 5px; }"
            f'{span}[selected="true"] {{ border: 2px solid {css_color(self.theme.accent)}; }}'
            f"{span}:hover {{ background: {hover}; }}"
            f"{span}:pressed {{ background: {pressed}; }}"
        )

    @staticmethod
    def _set_span_selected(button, selected):
        button._costume_selected = selected
        button.setProperty("selected", selected)
        # Qt applies property selectors when a widget is polished.
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()

    def _row_order_controls(self, track):
        controls = QWidget()
        button_height = 18
        layout = QVBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        actions = [
            ("↑", f"Raise {track.name}", lambda: self.track_step_requested.emit(track.id, 1)),
            ("↓", f"Lower {track.name}", lambda: self.track_step_requested.emit(track.id, -1)),
        ]
        controls.setFixedSize(24, button_height * len(actions))
        for index, (label, action, callback) in enumerate(actions):
            button = self._button(label, callback, action)
            button.setFixedSize(24, button_height)
            if index in (0, len(actions) - 1):
                edge = "top" if index == 0 else "bottom"
                button.setToolTip(f"{action} in the initial layer order; Shift-click to move to {edge}")
            self._style_segment(button, index, len(actions), vertical=True)
            layout.addWidget(button)
        return controls


    def refresh(self):
        if not hasattr(self, "track_scroll") or self._refreshing_sprites:
            return
        self._refreshing_sprites = True
        try:
            self._tick_scale = self._timeline_scale()
            length = max(600, self.track_scroll.viewport().width() - self._timeline_header_width,
                         round((self.project.duration_ticks + TICKS_PER_SECOND) * self._tick_scale),
                         round(self.project.duration_ticks * self._tick_scale) + 180)
            colors, dark = self.theme.colors, self.theme.dark
            signature = (
                id(self.project), self.project.evaluation_key(), length, self._tick_scale,
                tuple((t.id, t.name, t.enabled, t.sprite.width, t.sprite.height, t.sprite.program.is_static)
                      for t in self.project.visual_tracks),
                dark, colors["background"], colors["text"],
                self.theme.accent, self.theme.secondary, self.settings.font,
            )
            if signature == self._timeline_signature:
                # Selection, painting, and seeking do not change the row layout.
                # Also reset widths after a cancelled End bar drag.
                for lane in self._timeline_lanes:
                    lane.setMinimumWidth(length)
                    lane.update()
                self._refresh_timeline_appearance()
                self._position_playhead()
                self._position_end_markers()
                self._update_time_label()
                return
            self._timeline_signature = None
            old = self.track_scroll.takeWidget()
            if old is not None:
                old.deleteLater()
            content = QWidget()
            content.setFont(QApplication.font())
            rows = QVBoxLayout(content)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(2)
            # Seeking across costumes refreshes the row controls. Keep the ruler and
            # its scroll area alive so Qt retains the mouse grab throughout a drag.
            self._timeline_scrolls = self._timeline_scrolls[:1]
            self._timeline_lanes = self._timeline_lanes[:1]
            self._playhead_markers = []
            self._end_markers = self._end_markers[:1]
            self._costume_hover_ticks = {}
            self._timeline_headers = {}
            self._timeline_spans = []
            self._timeline_column_splitters = self._timeline_column_splitters[:1]
            self._position_stage_playhead()
            if not self._timeline_lanes:
                self.timeline_ruler_splitter = self._make_timeline_splitter(
                    self.timeline_controls, self._make_scroll(TimeLane(self, length, True)),
                    offset=self.track_scroll.frameWidth())
                self.ruler_layout.addWidget(self.timeline_ruler_splitter, 1)
                self._mark_end(self._timeline_lanes[0])
                spacer = QWidget()
                spacer.setFixedWidth(self.track_scroll.verticalScrollBar().sizeHint().width()
                                     + self.track_scroll.frameWidth())
                self.ruler_layout.addWidget(spacer)
            else:
                self._timeline_lanes[0].setMinimumWidth(length)
                self._timeline_lanes[0].update()
            track_rows = {}
            span_style = self._span_style_sheet()
            try:
                timeline_data = self.project.timeline_data()
                layer_keyframes = self.project.layer_keyframes()
                sound_schedule = self.project.sound_schedule()
            except ValueError as error:
                timeline_data = {}
                layer_keyframes = {}
                sound_schedule = []
                signature = None
                self.window.statusBar().showMessage(str(error))
            for track in reversed(self.project.visual_tracks):
                row = QWidget()
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(0)
                header = QWidget()
                header.setMinimumWidth(TRACK_HEADER_WIDTH)
                self._timeline_headers[track.id] = header
                h = QHBoxLayout(header)
                h.setContentsMargins(8, 0, 2, 0)
                h.setSpacing(4)
                enabled = QCheckBox()
                enabled.setChecked(track.enabled)
                enabled.setAccessibleName(f"Enable sprite {track.name}")
                enabled.toggled.connect(lambda value, tid=track.id: self.track_enabled_requested.emit(tid, value))
                h.addWidget(enabled)
                name = QLabel(track.name)
                name.setTextFormat(Qt.TextFormat.PlainText)
                name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                name.setMinimumWidth(60)
                name.setAccessibleName(f"Sprite name {track.name}")
                name.setToolTip(f"{track.name}; right-click its sprite card to rename")
                h.addWidget(name, 1)
                h.addWidget(self._row_order_controls(track))
                sounds = [sound for sound in sound_schedule if sound.sprite_id == track.sprite.id]
                sound_rows, row_ends = [], []
                for sound in sounds:
                    slot = next((i for i, end in enumerate(row_ends) if end <= sound.start_tick), len(row_ends))
                    if slot == len(row_ends):
                        row_ends.append(sound.end_tick)
                    else:
                        row_ends[slot] = sound.end_tick
                    sound_rows.append((sound, slot))
                lane = TimeLane(self, length, height=SPRITE_LANE_HEIGHT + 20 * len(row_ends))
                lane.setAccessibleName(f"Code output for {track.name}")
                lane.setStyleSheet(span_style)
                lane.installEventFilter(self)
                spans, evaluated_markers = timeline_data.get(track.sprite.id, ([], []))
                for index, (start, end, costume_id, visible) in enumerate(spans):
                    costume = (track.sprite.costumes[track.sprite.costume_index(costume_id)]
                               if costume_id is not None else None)
                    label = "Hidden" if not visible else costume.name if costume else "No costume selected"
                    x = round(start * self._tick_scale)
                    width = max(1, round(end * self._tick_scale) - x)
                    button = QPushButton(label if width >= 45 else "", lane)
                    button.setGeometry(x, FRAME_TOP, width, FRAME_HEIGHT)
                    button.setAccessibleName(f"{track.name}: {label}, ticks {start} to {end}")
                    button.setToolTip(f"{label}; start tick {start}, end tick {end} (exclusive); {end - start} ticks")
                    button.setMouseTracking(True)
                    button.installEventFilter(self)
                    self._costume_hover_ticks[button] = start
                    selected = (costume_id == track.sprite.active_costume_id
                                and track.id == self.project.active_visual_track_id)
                    button.setProperty("costumeSpan", True)
                    button.setProperty("edge", "only" if len(spans) == 1 else "first" if index == 0
                                       else "last" if index == len(spans) - 1 else "middle")
                    button.setProperty("selected", selected)
                    button._costume_selected = selected
                    self._timeline_spans.append((button, track.id, costume_id,
                                                 width >= 35 and costume is not None and visible))
                    button.clicked.connect(lambda checked=False, tid=track.id, cid=costume_id,
                                           tick=start: self._select_costume(tid, cid, tick))
                marker_ticks = track.sprite.program.event_ticks() if track.sprite.program.is_static else evaluated_markers
                marker_columns = {}
                for tick in marker_ticks:
                    if tick < self.project.duration_ticks:
                        marker_columns.setdefault(round(tick * self._tick_scale), tick)
                if marker_columns:
                    lane.code_markers = CodeMarkers(lane, marker_columns)
                layer_columns = set()
                for tick, before, after in layer_keyframes.get(track.sprite.id, ()):
                    column = round(tick * self._tick_scale)
                    if column in layer_columns:
                        continue
                    layer_columns.add(column)
                    LayerKeyframe(lane, track, tick, before, after)
                for sound, slot in sound_rows:
                    block = QPushButton(sound.name, lane)
                    x = round(sound.start_tick * self._tick_scale)
                    block.setGeometry(x, SPRITE_LANE_HEIGHT + slot * 20,
                                      max(1, round(sound.end_tick * self._tick_scale) - x), 18)
                    block.setAccessibleName(f"{track.name}: sound {sound.name}, ticks {sound.start_tick} to {sound.end_tick}")
                    block.setToolTip(f"{sound.name}; ticks {sound.start_tick} to {sound.end_tick}. Timing is controlled by Sound blocks.")
                    label_color = (css_color(colors["text"]) if self.settings.appearance not in ("Light", "Dark", "System")
                                   else contrast_text(color_from_hex(self.theme.secondary)).name())
                    block.setStyleSheet(f"background: {css_color(self.theme.secondary)}; "
                                        f"color: {label_color}; padding: 0;")
                    block.clicked.connect(lambda checked=False, tid=track.id, sid=sound.clip.id: self.sound_requested.emit(tid, sid))
                self._mark_playhead(lane)
                line.addWidget(self._make_timeline_splitter(header, self._make_scroll(lane)), 1)
                track_rows[track.id] = row
            divider = css_color(self.theme.surfaces["border"])
            for index, track_id in enumerate(self.project.timeline_order):
                row = track_rows[track_id]
                if index < len(self.project.timeline_order) - 1:
                    row.setObjectName("timelineTrackRow")
                    row.setStyleSheet(f"QWidget#timelineTrackRow {{ border-bottom: 1px solid {divider}; }}")
                    row.layout().setContentsMargins(0, 0, 0, 3)
                rows.addWidget(row)
            rows.addStretch()
            self.track_scroll.setWidget(content)
            self._refresh_timeline_appearance()
            self._timeline_signature = signature
            self._position_end_markers()
            self._update_time_label()
        finally:
            self._refreshing_sprites = False


    def _refresh_timeline_appearance(self):
        selected_track = self.project.active_visual_track_id
        tracks = {track.id: track for track in self.project.visual_tracks}
        costumes = {c.id: c for track in tracks.values() for c in track.sprite.costumes}
        for track_id, header in self._timeline_headers.items():
            name = "selectedTrackHeader" if track_id == selected_track else ""
            if header.objectName() != name:
                header.setObjectName(name)
                header.setStyleSheet(
                    f"QWidget#selectedTrackHeader {{ border-left: 3px solid {css_color(self.theme.accent)}; }}"
                    if name else "")
        span_style = self._span_style_sheet()
        for lane in self._timeline_lanes:
            if not lane.ruler and lane.styleSheet() != span_style:
                lane.setStyleSheet(span_style)
        thumbnails = {}
        for button, track_id, costume_id, show_thumbnail in self._timeline_spans:
            selected = (track_id == selected_track
                        and costume_id == tracks[track_id].sprite.active_costume_id)
            if button._costume_selected != selected:
                self._set_span_selected(button, selected)
            if show_thumbnail:
                drawing = costumes[costume_id].drawing
                cached = thumbnails.get(costume_id) or self._timeline_thumbnails.get(costume_id)
                if cached is None or cached[0] is not drawing or cached[1] != drawing.revision:
                    image = image_for(drawing).scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatio,
                                                      Qt.TransformationMode.FastTransformation)
                    cached = (drawing, drawing.revision, QIcon(QPixmap.fromImage(image)))
                thumbnails[costume_id] = cached
                if button.icon().cacheKey() != cached[2].cacheKey():
                    button.setIcon(cached[2])
        self._timeline_thumbnails = thumbnails


    def _update_time_label(self):
        track = self.project.active_track
        costume = track.sprite.costume_index(track.sprite.active_costume_id) + 1
        end = (self.project.duration_ticks if self._duration_preview_tick is None
               else self._duration_preview_tick)
        self.time_label.setText(f"{track.name} / costume {costume}/{track.sprite.costume_count} · "
                                f"tick {self.window._play_tick}/{end} · End {end / TICKS_PER_SECOND:.3f}s · "
                                f"{TICKS_PER_SECOND} ticks/second")


    def _refresh_play_icons(self):
        playing = self.window._play_timer.isActive()
        for button in (self.play_button, self.stage_play_button):
            pixmap = accent_asset_pixmap("Pause.png" if playing else "Play.png",
                                         color_from_hex(self.theme.accent), 16)
            icon = QIcon(pixmap)
            button.setIcon(icon)
            button.setIconSize(QSize(16, 16))
            button.setText(("Pause" if playing else "Play") if icon.isNull() else "")
            button.setAccessibleName(f"{'Pause' if playing else 'Play'} "
                                     f"{'timeline' if button is self.play_button else 'stage'} playback")
