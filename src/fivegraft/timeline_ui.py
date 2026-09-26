"""Shared-clock timeline and multitrack editor controls."""

from __future__ import annotations

from copy import copy
from pathlib import Path
import os
import tempfile

from PySide6.QtCore import Qt, QEvent, QUrl
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea,
                               QSlider, QSpinBox, QSizePolicy, QVBoxLayout, QWidget)

from .animation import (AudioClip, MAX_ANIMATION_RGBA_BYTES, MAX_FRAMES, MAX_FRAME_DURATION,
                        MIN_POSITION, MAX_POSITION, ProjectAnimation, new_id)
from .animation_io import AnimationIoError, load_apng
from .canvas import image_for
from .media_io import MediaError, load_mp4, probe_mp4, verify_audio
from .model import DEFAULT_SIZE, PixelDocument
from .menu_button import MenuButton
from .png_io import PngError, load_png
from .project import (AnimationTrack, AudioTrack, CLOCK_FPS, MAX_PROJECT_AUDIO_BYTES, MAX_PROJECT_RGBA_BYTES,
                      MAX_START_TICK, frame_start_tick)


TRACK_HEADER_WIDTH = 280
FRAME_TOP = 27
ANIMATION_LANE_HEIGHT = 54
FRAME_HEIGHT = 24


class TrackButton(QPushButton):
    """A click selects a cell; a drag previews and then moves its entire row."""

    def __init__(self, text, lane, track_id):
        super().__init__(text, lane)
        self.editor = lane.editor
        self.track_id = track_id
        self._press = None
        self._dragging = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.stop_playback()
            self._press = event.globalPosition().toPoint()
            self._start_tick = self.editor.project.track(self.track_id).start_tick
            self._preview_tick = self._start_tick
            self._scroll_start = self.editor._timeline_offset
            self._positions = [(widget, widget.pos()) for widget in self.parentWidget().moving_widgets]
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.globalPosition().toPoint() - self._press
            if self._dragging or delta.manhattanLength() >= QApplication.startDragDistance():
                self._dragging = True
                self.setDown(False)
                self.editor._hover_tick = None
                self.editor.canvas.update()
                lane = self.parentWidget()
                viewport = lane.parentWidget()
                pointer_x = viewport.mapFromGlobal(event.globalPosition().toPoint()).x()
                scroll = self.editor._timeline_scrolls[0].horizontalScrollBar()
                if pointer_x < 20:
                    scroll.setValue(scroll.value() - 20)
                elif pointer_x > viewport.width() - 20:
                    scroll.setValue(scroll.value() + 20)
                pixels = delta.x() + self.editor._timeline_offset - self._scroll_start
                scale = self.editor._tick_scale
                self._preview_tick = min(MAX_START_TICK, max(0, self._start_tick + round(pixels / scale)))
                shift = round(self._preview_tick * scale) - round(self._start_tick * scale)
                for widget, position in self._positions:
                    widget.move(position.x() + shift, position.y())
                needed = max(widget.geometry().right() for widget, _ in self._positions) + 180
                for other in self.editor._timeline_lanes:
                    other.setMinimumWidth(max(other.minimumWidth(), needed))
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            if self._dragging:
                self._dragging = False
                self.setDown(False)
                if self._preview_tick != self._start_tick:
                    self.editor._set_track_start(self.track_id, self._preview_tick)
                else:
                    self.editor._refresh_animation_ui()
                event.accept()
                return
        super().mouseReleaseEvent(event)


class FrameDurationHandle(QWidget):
    """Resize a selected frame's hold; only the widget geometry changes during a drag."""

    def __init__(self, lane, cell, track, index):
        super().__init__(lane)
        self.editor = lane.editor
        self.cell = cell
        self.track_id = track.id
        self.frame_id = track.animation.frames[index].id
        self.index = index
        self._press = None
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"Resize duration of {track.name} frame {index + 1}")
        self.setToolTip("Drag to change this frame's duration in whole frame intervals; Escape cancels")
        self.setGeometry(cell.geometry().right() - 4, FRAME_TOP, 9, cell.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QPen(QColor(self.editor.settings.accent), 1))
        painter.drawLine(4, 4, 4, self.height() - 5)
        painter.setPen(QPen(QColor("#111111"), 1))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRect(0, self.height() // 2 - 4, 8, 8)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.editor.stop_playback()
        self.setFocus()
        track = self.editor._visual_track(self.track_id)
        self._original_duration = track.animation.frames[self.index].duration_frames
        self._preview_duration = self._original_duration
        self._start_interval = track.animation.frame_start(self.index)
        self._fps = track.animation.fps
        self._start_tick = track.start_tick
        self._press = event.globalPosition().toPoint()
        self._scroll_start = self.editor._timeline_offset
        self._geometry = self.cell.geometry()
        self._positions = [(widget, widget.pos()) for widget in self.parentWidget().moving_widgets
                           if widget not in (self, self.cell)]
        self.editor._hover_tick = None
        self.editor.canvas.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._press is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        lane = self.parentWidget()
        viewport = lane.parentWidget()
        pointer_x = viewport.mapFromGlobal(event.globalPosition().toPoint()).x()
        scroll = self.editor._timeline_scrolls[0].horizontalScrollBar()
        if pointer_x < 20:
            scroll.setValue(scroll.value() - 20)
        elif pointer_x > viewport.width() - 20:
            scroll.setValue(scroll.value() + 20)
        pixels = (event.globalPosition().toPoint().x() - self._press.x()
                  + self.editor._timeline_offset - self._scroll_start)
        scale = self.editor._tick_scale
        intervals = round(pixels * self._fps / (scale * CLOCK_FPS))
        self._preview_duration = max(1, min(MAX_FRAME_DURATION, self._original_duration + intervals))
        end_tick = self._start_tick + frame_start_tick(self._start_interval + self._preview_duration, self._fps)
        width = max(1, round(end_tick * scale) - self._geometry.x())
        shift = width - self._geometry.width()
        self.cell.resize(width, self.cell.height())
        self.move(self.cell.geometry().right() - 4, FRAME_TOP)
        for widget, position in self._positions:
            if position.x() > self._geometry.right():
                widget.move(position.x() + shift, position.y())
            elif position.y() < FRAME_TOP:
                widget.move(max(0, self._geometry.x() + (width - widget.width()) // 2), position.y())
        needed = max(widget.geometry().right() for widget in lane.moving_widgets) + 180
        for other in self.editor._timeline_lanes:
            other.setMinimumWidth(max(other.minimumWidth(), needed))
        self.editor.statusBar().showMessage(f"Frame duration: {self._preview_duration} frame intervals")
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            self._press = None
            if self._preview_duration != self._original_duration:
                self.editor._set_frame_duration(self.track_id, self.frame_id, self._preview_duration)
            else:
                self.editor._refresh_animation_ui()
            event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._press is not None:
            self._press = None
            self.releaseMouse()
            self.editor._refresh_animation_ui()
            self.editor.statusBar().clearMessage()
            event.accept()
        else:
            super().keyPressEvent(event)


class TimeLane(QWidget):
    def __init__(self, editor, length: int, ruler: bool = False, *, height: int = 73):
        super().__init__()
        self.editor = editor
        self.ruler = ruler
        self.moving_widgets = []
        height = 29 if ruler else height
        self.setMinimumSize(length, height)
        self.setMaximumHeight(height)
        if ruler:
            self.setAccessibleName("Timeline ruler; click or drag to seek")
            self.setToolTip("Numbers show ticks (120 per second). Zoom in to see individual ticks.")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        scale = self.editor._tick_scale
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
                    painter.drawText(x + 3, 15, str(tick))
        x = round(self.editor._play_tick * scale)
        painter.setPen(QPen(QColor(self.editor.settings.secondary), 2))
        painter.drawLine(x, 0, x, self.height())
        painter.end()

    def mousePressEvent(self, event):
        if self.ruler and event.button() == Qt.MouseButton.LeftButton:
            self.editor.seek(max(0, round(event.position().x() / self.editor._tick_scale)))

    def mouseMoveEvent(self, event):
        if self.ruler and event.buttons() & Qt.MouseButton.LeftButton:
            self.editor.seek(max(0, round(event.position().x() / self.editor._tick_scale)))


class TimelineMixin:
    """Overrides the former single-animation editor path."""

    def _build_animation_sections(self, root):
        layout = self._add_section(root, "animation_stage", "Selected row and stage").content_layout
        geometry_controls = QWidget()
        geometry_controls.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        form = QFormLayout(geometry_controls)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(5)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.animation_fps = QSpinBox()
        self.animation_fps.setRange(1, 120)
        self.animation_fps.setKeyboardTracking(False)
        self.animation_fps.setAccessibleName("Selected animation FPS")
        self.animation_fps.setToolTip("Frames per second for the selected animation")
        self.animation_fps.valueChanged.connect(
            lambda value: self._set_track_fps(self.project.active_visual_track_id, value))
        form.addRow("FPS", self.animation_fps)
        for field, label, low, high, tooltip in (
                ("x", "X", MIN_POSITION, MAX_POSITION, "Top-left X on the stage; negative and offstage positions are allowed"),
                ("y", "Y", MIN_POSITION, MAX_POSITION, "Top-left Y on the stage; negative and offstage positions are allowed")):
            control = QSpinBox()
            control.setRange(low, high)
            control.setKeyboardTracking(False)
            control.setAccessibleName(f"Selected animation {label}")
            control.setToolTip(tooltip)
            control.valueChanged.connect(lambda value, field=field: self._animation_geometry_changed(field, value))
            setattr(self, f"animation_{field}", control)
            form.addRow(label, control)
        self.animation_loop = QSpinBox()
        self.animation_loop.setRange(0, 65535)
        self.animation_loop.setToolTip("APNG export metadata; timeline rows play once")
        self.animation_loop.valueChanged.connect(self._loop_changed)
        layout.addWidget(geometry_controls)
        loop_row = QHBoxLayout()
        loop_row.addWidget(QLabel("APNG loops"))
        loop_row.addWidget(self.animation_loop, 1)
        layout.addLayout(loop_row)
        self.duplicate_animation_button = QPushButton("Duplicate animation")
        self.duplicate_animation_button.setAccessibleName("Duplicate selected animation")
        self.duplicate_animation_button.setToolTip("Copy this animation and all its frames into a new row")
        self.duplicate_animation_button.clicked.connect(self.duplicate_animation)
        layout.addWidget(self.duplicate_animation_button)
        self._build_onion_section(root)
        exchange = self._add_section(root, "animation_exchange", "Export").content_layout
        for label, callback in (("Export selected frame PNG", self.export_frame_png),
                                ("Export selected row APNG", self.export_apng),
                                ("Export selected row MP4", self.export_mp4),
                                ("Export entire timeline APNG", self.export_timeline_apng),
                                ("Export entire timeline MP4", self.export_timeline_mp4)):
            button = QPushButton(label)
            button.setAccessibleName(label)
            button.clicked.connect(callback)
            exchange.addWidget(button)

    def _build_timeline(self, outer):
        self.timeline_section = self._add_section(outer, "timeline", "Timeline")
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
        commands.setSpacing(6)
        self.play_button = QPushButton("Play")
        self.play_button.setFixedWidth(64)
        self.play_button.clicked.connect(self.toggle_play)
        commands.addWidget(self.play_button)
        commands.addWidget(QLabel("Time zoom"))
        self.timeline_zoom = QSlider(Qt.Orientation.Horizontal)
        self.timeline_zoom.setAccessibleName("Time zoom")
        self.timeline_zoom.setToolTip("Zoom the timeline ruler and frames")
        self.timeline_zoom.setRange(1, 16)
        self.timeline_zoom.setValue(4)
        self.timeline_zoom.valueChanged.connect(self._timeline_zoom_changed)
        commands.addWidget(self.timeline_zoom, 1)
        controls_layout.addWidget(command_row)
        controls_layout.addWidget(QLabel(f"Time / {CLOCK_FPS} ticks per second"))
        self._zoom_requested = 4
        self._tick_scale = 4.0
        self._timeline_scrolls = []
        self._timeline_lanes = []
        self._playhead_markers = []
        self._timeline_offset = 0
        self.ruler_container = QWidget()
        self.ruler_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.ruler_layout = QHBoxLayout(self.ruler_container)
        self.ruler_layout.setContentsMargins(0, 0, 0, 0)
        self.ruler_layout.addWidget(self.timeline_controls, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.ruler_container)
        self.track_scroll = QScrollArea()
        self.track_scroll.setWidgetResizable(True)
        self.track_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.track_scroll.setMinimumHeight(60)
        self.timeline_controls.setFixedWidth(TRACK_HEADER_WIDTH + self.track_scroll.frameWidth())
        layout.addWidget(self.track_scroll, 1)
        self.time_label = QLabel("0 / 0")
        layout.addWidget(self.time_label)
        self.timeline_section.content_layout.addWidget(self.timeline_panel, 1)

    def _timeline_zoom_changed(self, scale):
        self._zoom_requested = scale
        self._refresh_animation_ui()

    def _make_scroll(self, lane):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(lane.height() + (20 if lane.ruler else 2))
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn if lane.ruler
                                            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(lane)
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
        marker.setStyleSheet(f"background: {self.settings.secondary}")
        marker.move(round(self._play_tick * self._tick_scale), 0)
        marker.show()
        marker.raise_()
        self._playhead_markers.append(marker)

    def _position_playhead(self):
        x = round(self._play_tick * self._tick_scale)
        for marker in self._playhead_markers:
            marker.move(x, 0)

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
        dark = QApplication.palette().window().color().lightness() < 128
        border = "#55555F" if dark else "#BFC0C9"
        background = "#35353C" if dark else "#E8E8EE"
        hover = "#464650" if dark else "#F5F5F8"
        pressed = "#25252B" if dark else "#D5D5DE"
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
            edges += f"border: 2px solid {self.settings.accent};"
        button.setStyleSheet(
            f"QPushButton {{ padding: 0; border: 1px solid {border}; border-radius: 0;"
            f"background: {background}; {edges} }}"
            f"QPushButton:hover {{ background: {hover}; }}"
            f"QPushButton:pressed {{ background: {pressed}; }}"
        )

    def _row_order_controls(self, track):
        controls = QWidget()
        visual = isinstance(track, AnimationTrack)
        button_height = 18 if visual else 20
        controls.setFixedSize(24, button_height * 3)
        layout = QVBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        remove = self._remove_visual if visual else self._remove_audio
        kind = "visual" if visual else "audio"
        for index, (label, action, callback) in enumerate((
            ("↑", f"Raise {track.name}", lambda: self._step_track(track.id, 1)),
            ("×", f"Remove {kind} row {track.name}", lambda: remove(track.id)),
            ("↓", f"Lower {track.name}", lambda: self._step_track(track.id, -1)),
        )):
            button = self._button(label, callback, action)
            button.setFixedSize(24, button_height)
            if index != 1:
                edge = "top" if index == 0 else "bottom"
                button.setToolTip(f"{action}; Shift-click to move to {edge}")
            self._style_segment(button, index, 3, vertical=True)
            layout.addWidget(button)
        return controls

    def _refresh_animation_ui(self):
        if not hasattr(self, "track_scroll") or self._refreshing_animations:
            return
        self._refreshing_animations = True
        try:
            animation = self.project.active_track.animation
            self.frame_browser.refresh(self.project.active_track)
            for field in ("fps", "x", "y"):
                control = getattr(self, f"animation_{field}")
                control.blockSignals(True)
                control.setValue(getattr(animation, field))
                control.blockSignals(False)
            self.animation_loop.blockSignals(True)
            self.animation_loop.setValue(animation.loop)
            self.animation_loop.blockSignals(False)
            old = self.track_scroll.takeWidget()
            if old is not None:
                old.deleteLater()
            content = QWidget()
            rows = QVBoxLayout(content)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(2)
            # Seeking across frames refreshes the row controls. Keep the ruler and
            # its scroll area alive so Qt retains the mouse grab throughout a drag.
            self._timeline_scrolls = self._timeline_scrolls[:1]
            self._timeline_lanes = self._timeline_lanes[:1]
            self._playhead_markers = []
            self._frame_hover_ticks = {}
            self._tick_scale = min(self._zoom_requested,
                                   16_000_000 / max(1, self.project.duration_ticks + CLOCK_FPS))
            length = max(600, self.track_scroll.viewport().width() - TRACK_HEADER_WIDTH,
                         round((self.project.duration_ticks + CLOCK_FPS) * self._tick_scale),
                         round(self.project.duration_ticks * self._tick_scale) + 180)
            if not self._timeline_lanes:
                self.ruler_layout.addWidget(self._make_scroll(TimeLane(self, length, True)), 1)
                spacer = QWidget()
                spacer.setFixedWidth(self.track_scroll.verticalScrollBar().sizeHint().width()
                                     + self.track_scroll.frameWidth())
                self.ruler_layout.addWidget(spacer)
            else:
                self._timeline_lanes[0].setMinimumWidth(length)
                self._timeline_lanes[0].update()
            track_rows = {}
            for track in reversed(self.project.visual_tracks):
                row = QWidget()
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                header = QWidget()
                header.setFixedWidth(TRACK_HEADER_WIDTH)
                if track.id == self.project.active_visual_track_id:
                    header.setObjectName("selectedTrackHeader")
                    header.setStyleSheet(f"QWidget#selectedTrackHeader {{ border-left: 3px solid {self.settings.accent}; }}")
                h = QHBoxLayout(header)
                h.setContentsMargins(2, 0, 2, 0)
                h.setSpacing(4)
                enabled = QCheckBox()
                enabled.setChecked(track.enabled)
                enabled.setAccessibleName(f"Enable visual row {track.name}")
                enabled.toggled.connect(lambda value, tid=track.id: self._set_track_enabled(tid, value))
                h.addWidget(enabled)
                name = QLineEdit(track.name)
                name.setMinimumWidth(60)
                name.setAccessibleName(f"Visual row name {track.name}")
                name.editingFinished.connect(lambda edit=name, tid=track.id: self._rename_track(tid, edit.text()))
                h.addWidget(name, 1)
                h.addWidget(QLabel(f"{track.duration_ticks / CLOCK_FPS:.1f}s"))
                h.addWidget(self._row_order_controls(track))
                line.addWidget(header)
                lane = TimeLane(self, length, height=ANIMATION_LANE_HEIGHT)
                lane.setAccessibleName(f"Frames for {track.name}")
                frame_end = round(track.start_tick * self._tick_scale)
                interval = 0
                selected_cell = None
                for index, frame in enumerate(track.animation.frames):
                    start = track.start_tick + frame_start_tick(interval, track.animation.fps)
                    end = track.start_tick + frame_start_tick(interval + frame.duration_frames, track.animation.fps)
                    x = round(start * self._tick_scale)
                    if x > length:
                        break
                    width = max(1, round(end * self._tick_scale) - x)
                    button = TrackButton(str(index + 1) if width >= 24 else "", lane, track.id)
                    lane.moving_widgets.append(button)
                    button.setGeometry(x, FRAME_TOP, width, FRAME_HEIGHT)
                    frame_end = max(frame_end, x + width)
                    button.setAccessibleName(f"{track.name} frame {index + 1} at {start / CLOCK_FPS:.3f} seconds")
                    button.setToolTip(f"{button.accessibleName()}; duration {frame.duration_frames} frame intervals")
                    button.setMouseTracking(True)
                    button.installEventFilter(self)
                    button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                    button.customContextMenuRequested.connect(
                        lambda position, cell=button, tid=track.id, fid=frame.id, tick=start:
                        self._show_frame_menu(cell, tid, fid, tick, position))
                    first_visible = track.start_tick + (interval * CLOCK_FPS + track.animation.fps - 1) // track.animation.fps
                    interval += frame.duration_frames
                    self._frame_hover_ticks[button] = first_visible
                    selected = (frame.id == track.animation.active_frame_id
                                and track.id == self.project.active_visual_track_id)
                    self._style_segment(button, index, track.animation.frame_count + 1, selected=selected)
                    if selected:
                        selected_cell = (button, index)
                        self._add_frame_order_controls(lane, x, width, index, track.animation.frame_count)
                    if width >= 35:
                        image = image_for(frame.drawing).scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatio,
                                                                Qt.TransformationMode.FastTransformation)
                        button.setIcon(QIcon(QPixmap.fromImage(image)))
                    button.clicked.connect(lambda checked=False, tid=track.id, fid=frame.id,
                                           tick=start: self._select_frame(tid, fid, tick))
                new_frame = QPushButton("+", lane)
                new_frame.setAccessibleName(f"Append new frame to {track.name}")
                new_frame.setToolTip("Append a blank frame to this animation")
                new_frame.setGeometry(frame_end, FRAME_TOP, 28, FRAME_HEIGHT)
                self._style_segment(new_frame, track.animation.frame_count, track.animation.frame_count + 1)
                new_frame.clicked.connect(
                    lambda checked=False, tid=track.id: self.add_frame(track_id=tid, at_end=True))
                lane.moving_widgets.append(new_frame)
                add_png = QPushButton("Add PNG", lane)
                add_png.setAccessibleName(f"Add PNG to {track.name}")
                add_png.setToolTip("Import PNG frames into this animation")
                add_png.setGeometry(frame_end + 40, FRAME_TOP, 100, FRAME_HEIGHT)
                add_png.clicked.connect(
                    lambda checked=False, tid=track.id: self.import_png_frames(track_id=tid))
                lane.moving_widgets.append(add_png)
                if selected_cell is not None:
                    cell, index = selected_cell
                    handle = FrameDurationHandle(lane, cell, track, index)
                    lane.moving_widgets.append(handle)
                    handle.raise_()
                self._mark_playhead(lane)
                line.addWidget(self._make_scroll(lane), 1)
                track_rows[track.id] = row
            for track in self.project.audio_tracks:
                row = QWidget()
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                header = QWidget()
                header.setFixedWidth(TRACK_HEADER_WIDTH)
                if track.id == getattr(self, "_selected_audio_track_id", None):
                    header.setObjectName("selectedTrackHeader")
                    header.setStyleSheet(f"QWidget#selectedTrackHeader {{ border-left: 3px solid {self.settings.accent}; }}")
                h = QHBoxLayout(header)
                h.setContentsMargins(2, 24, 2, 0)
                h.setSpacing(4)
                enabled = QCheckBox()
                enabled.setChecked(track.enabled)
                enabled.setAccessibleName(f"Enable audio row {track.name}")
                enabled.toggled.connect(lambda value, tid=track.id: self._set_track_enabled(tid, value))
                h.addWidget(enabled)
                name = QLineEdit(track.name)
                name.setMinimumWidth(60)
                name.setAccessibleName(f"Audio row name {track.name}")
                name.editingFinished.connect(lambda edit=name, tid=track.id: self._rename_track(tid, edit.text()))
                h.addWidget(name, 1)
                h.addWidget(QLabel(f"{track.duration_ticks / CLOCK_FPS:.1f}s"))
                h.addWidget(self._row_order_controls(track))
                line.addWidget(header)
                lane = TimeLane(self, length)
                block = TrackButton(f"{track.name} ({track.duration_ticks / CLOCK_FPS:.2f}s)", lane, track.id)
                lane.moving_widgets.append(block)
                block.setGeometry(round(track.start_tick * self._tick_scale), FRAME_TOP,
                                  max(1, round(track.duration_ticks * self._tick_scale)), 42)
                block.setAccessibleName(f"Audio {track.name} from {track.start_tick / CLOCK_FPS:.3f} seconds")
                block.clicked.connect(lambda checked=False, tid=track.id: self._select_audio(tid))
                self._mark_playhead(lane)
                line.addWidget(self._make_scroll(lane), 1)
                track_rows[track.id] = row
            dark = QApplication.palette().window().color().lightness() < 128
            divider = "#55555F" if dark else "#BFC0C9"
            for index, track_id in enumerate(self.project.timeline_order):
                row = track_rows[track_id]
                if index < len(self.project.timeline_order) - 1:
                    row.setObjectName("timelineTrackRow")
                    row.setStyleSheet(f"QWidget#timelineTrackRow {{ border-bottom: 1px solid {divider}; }}")
                    row.layout().setContentsMargins(0, 0, 0, 3)
                rows.addWidget(row)
            add_row = MenuButton("Add row")
            add_row.setAccessibleName("Add row")
            add_row.setFixedWidth(140)
            add_menu = QMenu(add_row)
            for label, callback in (("Animation", self.add_animation_track),
                                    ("Audio", self.import_audio),
                                    ("APNG", self.import_apng),
                                    ("MP4", self.import_mp4)):
                add_menu.addAction(label).triggered.connect(callback)
            add_row.setMenu(add_menu)
            rows.addWidget(add_row)
            rows.addStretch()
            self.track_scroll.setWidget(content)
            self._update_time_label()
        finally:
            self._refreshing_animations = False

    def _add_frame_order_controls(self, lane, x, width, index, count):
        controls = QWidget(lane)
        lane.moving_widgets.append(controls)
        controls.setGeometry(max(0, x + (width - 48) // 2), 2, 48, 22)
        layout = QHBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for label, offset, action in (("←", -1, "Move frame left"), ("→", 1, "Move frame right")):
            button = self._button(label, lambda checked=False, step=offset: self.move_frame(step), action)
            button.setFixedSize(24, 22)
            self._style_segment(button, 0 if offset < 0 else 1, 2)
            button.setEnabled(0 <= index + offset < count)
            layout.addWidget(button)

    def _animation_state(self):
        return self.project.snapshot()

    def _animation_edited(self):
        self.preview.cancel_drag()
        self._animation_undo.append(self._animation_checkpoint)
        self._animation_undo = self._animation_undo[-12:]
        self._animation_redo.clear()
        self._play_tick = min(self._play_tick, self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._animation_checkpoint = self._animation_state()
        self._hover_tick = None
        self._sync_audio()
        self._refresh()

    def _canvas_edited(self):
        self._animation_edited()

    def _before_canvas_edit(self):
        self.stop_playback()
        track = self.project.active_track
        visible = track.frame_at_tick(self._play_tick)
        if visible is None or visible.id != track.animation.active_frame_id:
            index = track.animation.frame_index(track.animation.active_frame_id)
            first_visible_tick = (track.animation.frame_start(index) * CLOCK_FPS + track.animation.fps - 1) // track.animation.fps
            self.seek(track.start_tick + first_visible_tick, keep_frame=True)

    def _adopt_workspace_document(self):
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self.canvas.set_display_provider(self._animation_display)
        self._animation_checkpoint = self._animation_state()
        self._sync_audio()
        self._refresh()

    def _visible_timeline_tick(self, tick):
        """The end boundary displays the final interval without extending any row."""
        return min(tick, max(0, self.project.duration_ticks - 1))

    def _stage_preview_tick(self):
        tick = self._hover_tick if self._hover_tick is not None else self._play_tick
        if self._showing_previous_frame:
            tick = max(0, tick - 1)
        return self._visible_timeline_tick(tick)

    def _stage_display(self, width=None, height=None):
        tick = self._stage_preview_tick()
        project = self.project
        if width is not None and height is not None:
            # A resize preview shares read-only animations without changing the project.
            project = copy(project)
            project.resize_stage(width, height)
        drag = getattr(self, "_stage_drag", None)
        if drag is not None:
            project = copy(project)
            project.visual_tracks = list(project.visual_tracks)
            for index, track in enumerate(project.visual_tracks):
                if track.id == drag["track_id"]:
                    track = copy(track)
                    track.animation = copy(track.animation)
                    track.animation.set_position(*drag["position"])
                    project.visual_tracks[index] = track
                    break
        return project.composite(tick)

    def _pick_stage_animation(self, x, y):
        self.stop_playback()
        self.canvas.commit_floating()
        self._hover_tick = None
        self._showing_previous_frame = False
        for track in reversed(self.project.visual_tracks):
            frame = track.frame_at_tick(self._visible_timeline_tick(self._play_tick)) if track.enabled else None
            if frame is None:
                continue
            animation = track.animation
            local_x, local_y = x - animation.x, y - animation.y
            if frame.drawing.in_bounds(local_x, local_y):
                self._select_frame(track.id, frame.id, self._play_tick)
                self._stage_drag = {"track_id": track.id, "origin": (animation.x, animation.y),
                                    "position": (animation.x, animation.y)}
                return True
        self._refresh_stage_preview()
        return False

    def _preview_stage_move(self, dx, dy):
        drag = getattr(self, "_stage_drag", None)
        if drag is None:
            return
        x, y = drag["origin"]
        drag["position"] = (max(MIN_POSITION, min(MAX_POSITION, x + dx)),
                            max(MIN_POSITION, min(MAX_POSITION, y + dy)))
        for control, value in zip((self.animation_x, self.animation_y), drag["position"]):
            control.blockSignals(True)
            control.setValue(value)
            control.blockSignals(False)
        self._refresh_stage_preview()

    def _finish_stage_move(self, commit):
        drag = getattr(self, "_stage_drag", None)
        self._stage_drag = None
        if drag is None:
            return
        if commit and drag["position"] != drag["origin"]:
            animation = self._visual_track(drag["track_id"]).animation
            animation.set_position(*drag["position"])
            self._animation_edited()
        else:
            self._refresh()

    def _animation_display(self):
        """Keep editing and temporal previews in the selected animation's coordinates."""
        if self._hover_tick is None and not self._showing_previous_frame:
            return self.document
        tick = self._stage_preview_tick()
        track = self.project.active_track
        frame = track.frame_at_tick(tick)
        return frame.drawing if frame is not None else PixelDocument(track.animation.width, track.animation.height)

    def _hover_frame(self, item):
        self._hover_tick = item.data(Qt.ItemDataRole.UserRole)
        self._refresh_stage_preview()
        self.canvas.update()

    def eventFilter(self, watched, event):
        if (watched in getattr(self, "_frame_hover_ticks", {}) and event.type() == QEvent.Type.Enter
                and not QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._hover_tick = self._frame_hover_ticks[watched]
            self.canvas.update()
        elif watched in getattr(self, "_frame_hover_ticks", {}) and event.type() == QEvent.Type.Leave:
            self._hover_tick = None
            self.canvas.update()
        if watched in getattr(self, "_frame_hover_ticks", {}) and event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self._refresh_stage_preview()
        return super().eventFilter(watched, event)

    def _select_frame(self, track_id, frame_id, tick):
        self.stop_playback()
        self.canvas.commit_floating()
        same_animation = track_id == self.project.active_visual_track_id
        self.project.select_visual_track(track_id, frame_id)
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=same_animation)
        self.seek(tick, keep_frame=True)
        self._refresh()
        track = self.project.active_track
        self.statusBar().showMessage(
            f"Editing {track.name} / frame {track.animation.frame_index(frame_id) + 1}", 4000)

    def _show_frame_menu(self, cell, track_id, frame_id, tick, position):
        menu = self._frame_menu(track_id, frame_id, tick)
        menu.exec(cell.mapToGlobal(position))
        menu.deleteLater()

    def _frame_menu(self, track_id, frame_id, tick):
        menu = QMenu(self)
        duplicate = menu.addAction("Duplicate frame")
        delete = menu.addAction("Delete frame")
        track = next(track for track in self.project.visual_tracks if track.id == track_id)
        delete.setEnabled(track.animation.frame_count > 1)
        duplicate.triggered.connect(
            lambda: self._apply_frame_menu_action(track_id, frame_id, tick, self.duplicate_frame))
        delete.triggered.connect(
            lambda: self._apply_frame_menu_action(track_id, frame_id, tick, self.delete_frame))
        return menu

    def _apply_frame_menu_action(self, track_id, frame_id, tick, action):
        self._select_frame(track_id, frame_id, tick)
        action()

    def seek(self, tick, *, keep_frame=False):
        self.preview.cancel_drag()
        self.stop_playback()
        self._play_tick = min(max(0, tick), self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._hover_tick = None
        frame_changed = False
        if not keep_frame:
            frame = self.project.active_track.frame_at_tick(self._visible_timeline_tick(self._play_tick))
            if frame is not None and frame.id != self.project.active_track.animation.active_frame_id:
                self.project.active_track.animation.active_frame_id = frame.id
                self.document = frame.drawing
                self.canvas.set_document(self.document, preserve_view=True)
                frame_changed = True
        self._seek_audio()
        if frame_changed:
            self._refresh_animation_ui()
        for lane in self._timeline_lanes:
            lane.update()
        self._position_playhead()
        self._update_time_label()
        self._refresh_stage_preview()
        self.canvas.update()

    def _select_audio(self, track_id):
        self._selected_audio_track_id = track_id
        self._refresh_animation_ui()
        self.statusBar().showMessage(f"Selected audio row {self._audio_track(track_id).name}", 3000)

    def _visual_track(self, track_id):
        return next(track for track in self.project.visual_tracks if track.id == track_id)

    def _audio_track(self, track_id):
        return next(track for track in self.project.audio_tracks if track.id == track_id)

    def _set_track_enabled(self, track_id, enabled):
        track = self.project.track(track_id)
        if track.enabled != enabled:
            self.project.set_enabled(track_id, enabled)
            self._animation_edited()

    def _set_track_start(self, track_id, value):
        track = self.project.track(track_id)
        if track.start_tick != value:
            self.project.set_start_tick(track_id, value)
            self._animation_edited()

    def _set_audio_trim(self, track_id, value):
        track = self._audio_track(track_id)
        if track.clip.trim_ms != value:
            self.project.set_audio_trim(track_id, value)
            self._animation_edited()

    def _rename_track(self, track_id, name):
        track = self.project.track(track_id)
        if name.strip() == track.name:
            return
        if not name.strip() or len(name.strip()) > 255:
            QMessageBox.warning(self, "Invalid row name", "Use a name of 1–255 characters.")
            self._refresh_animation_ui()
            return
        self.project.rename_track(track_id, name)
        self._animation_edited()

    def _step_track(self, track_id, direction):
        order = self.project.timeline_order
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            destination = 0 if direction > 0 else len(order) - 1
        else:
            destination = order.index(track_id) - direction
        destination = max(0, min(len(order) - 1, destination))
        if self.project.move_track(track_id, destination):
            self._animation_edited()

    def _move_track(self, track_id, destination):
        destination = max(0, min(len(self.project.visual_tracks) - 1, destination))
        if self.project.move_visual_track(track_id, destination):
            self._animation_edited()

    def _remove_visual(self, track_id):
        self.stop_playback()
        if len(self.project.visual_tracks) == 1:
            QMessageBox.information(self, "Cannot remove row", "The final visual row cannot be removed.")
            return
        track = self._visual_track(track_id)
        if self.project.dirty and QMessageBox.question(
                self, "Remove visual row?", f"Remove {track.name} and its frames? Unsaved work in this row will be lost.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.project.remove_visual_track(track_id)
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._animation_edited()

    def _remove_audio(self, track_id):
        self.stop_playback()
        track = self._audio_track(track_id)
        if self.project.dirty and QMessageBox.question(
                self, "Remove audio row?", f"Remove {track.name}? Unsaved work in this row will be lost.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.project.remove_audio_track(track_id)
        if getattr(self, "_selected_audio_track_id", None) == track_id:
            self._selected_audio_track_id = None
        self._animation_edited()

    def duplicate_animation(self):
        self.stop_playback()
        self.preview.cancel_drag()
        self.canvas.commit_floating()
        try:
            self.project.duplicate_animation(self.project.active_visual_track_id)
        except ValueError as error:
            QMessageBox.warning(self, "Cannot duplicate animation", str(error))
            return
        self._selected_audio_track_id = None
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._animation_edited()

    def add_animation_track(self):
        self.stop_playback()
        animation = ProjectAnimation(new_id(), "Animation", DEFAULT_SIZE, DEFAULT_SIZE)
        track = AnimationTrack(new_id(), "Animation", animation, start_tick=self._play_tick)
        try:
            self.project.add_visual_track(track)
        except ValueError as error:
            QMessageBox.warning(self, "Cannot add row", str(error))
            return
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._animation_edited()

    def _frame_list_changed(self):
        track = self.project.active_track
        index = track.animation.frame_index(track.animation.active_frame_id)
        tick = track.start_tick + frame_start_tick(track.animation.frame_start(index), track.animation.fps)
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=True)
        self._play_tick = tick
        self.project.playhead_tick = tick
        self._animation_edited()

    def _check_new_frames(self, count, animation=None):
        animation = animation or self.project.active_track.animation
        if self.project.rgba_bytes + count * animation.width * animation.height * 4 > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Project RGBA frames would exceed 512 MiB")

    def add_frame(self, *, track_id=None, at_end=False):
        self.stop_playback()
        self.canvas.commit_floating()
        track = self.project.active_track if track_id is None else self._visual_track(track_id)
        try:
            self._check_new_frames(1, track.animation)
            track.animation.add_frame(index=track.animation.frame_count if at_end else None)
        except ValueError as error:
            QMessageBox.information(self, "Cannot add frame", str(error))
            return
        if track.id == self.project.active_visual_track_id:
            self._frame_list_changed()
        else:
            self._animation_edited()

    def duplicate_frame(self):
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            self._check_new_frames(1)
            self.project.active_track.animation.add_frame(duplicate=True)
        except ValueError as error:
            QMessageBox.information(self, "Cannot duplicate frame", str(error))
            return
        self._frame_list_changed()

    def _set_track_fps(self, track_id, value):
        animation = self._visual_track(track_id).animation
        if animation.fps != value:
            self.stop_playback()
            animation.fps = value
            self._animation_edited()

    def _set_frame_duration(self, track_id, frame_id, duration):
        self.stop_playback()
        animation = self._visual_track(track_id).animation
        if animation.set_frame_duration(frame_id, duration):
            self._animation_edited()

    def _loop_changed(self, value):
        animation = self.project.active_track.animation
        if animation.loop != value:
            animation.loop = value
            self._animation_edited()

    def _animation_geometry_changed(self, field, value):
        animation = self.project.active_track.animation
        if getattr(animation, field) == value:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            animation.set_position(value if field == "x" else animation.x,
                                   value if field == "y" else animation.y)
        except ValueError as error:
            QMessageBox.warning(self, "Animation could not be changed", str(error))
            self._refresh_animation_ui()
            return
        self._animation_edited()

    def _update_time_label(self):
        track = self.project.active_track
        frame = track.animation.frame_index(track.animation.active_frame_id) + 1
        self.time_label.setText(f"{track.name} / frame {frame}/{track.animation.frame_count} · "
                                f"{self._play_tick / CLOCK_FPS:.3f}/{self.project.duration_ticks / CLOCK_FPS:.3f}s")

    def _refresh(self, *, preserve_view=False):
        self._play_tick = min(self._play_tick, self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        track = self.project.active_track
        self.setWindowTitle(f"{'*' if self.project.dirty else ''}{self.project.name} · "
                            f"{track.name} / frame {track.animation.frame_index(track.animation.active_frame_id) + 1} - 5graft")
        self.dimensions.setText(f"Canvas {self.document.width} x {self.document.height}")
        self.dimensions.setToolTip(f"Selected animation; project stage: {self.project.width} x {self.project.height}")
        self.undo_button.setEnabled(bool(self._animation_undo))
        self.redo_button.setEnabled(bool(self._animation_redo))
        self._update_zoom_label(self.canvas.zoom)
        self._refresh_color_button()
        self._refresh_stage_preview(preserve_view=preserve_view)
        self._refresh_animation_ui()
        self._update_onion_documents()
        self.canvas.update()
        self._refresh_selection_actions()
        self._refresh_alignment_actions()

    def _refresh_stage_preview(self, *, preserve_view=False):
        self.stage_dimensions.setText(f"Stage {self.project.width} x {self.project.height}")
        self.preview.set_image(image_for(self._stage_display()), preserve_view=preserve_view)
        track = self.project.active_track
        animation = track.animation
        drag = getattr(self, "_stage_drag", None)
        position = drag["position"] if drag is not None else (animation.x, animation.y)
        self.preview.selection_bounds = ((*position, animation.width, animation.height)
                                         if track.enabled and track.frame_at_tick(self._stage_preview_tick()) is not None else None)
        self.preview.setToolTip("Drag anywhere inside an animation's bounds to move it, including transparent pixels; Escape cancels. "
                               f"Project stage: {self.project.width} x {self.project.height}")

    def _restore_animation_history(self, source, destination):
        self.preview.cancel_drag()
        if not source:
            return
        self.stop_playback()
        destination.append(self._animation_state())
        self.project.restore(source.pop())
        self._play_tick = self.project.playhead_tick
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=True)
        self._animation_checkpoint = self._animation_state()
        self._sync_audio()
        self._refresh(preserve_view=True)

    def resize_animation_canvas(self):
        from .main_window import CanvasResizeDialog
        self.stop_playback()
        self.canvas.commit_floating()
        animation = self.project.active_track.animation
        dialog = CanvasResizeDialog(
            animation.width, animation.height, self,
            canvas_document=animation.active_frame.drawing,
            explanation="Resize every frame of the selected animation without scaling. "
                        "Growing adds transparency; shrinking crops the right or bottom edge.")
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            changed = self.project.resize_animation(
                self.project.active_visual_track_id, dialog.width_input.value(), dialog.height_input.value())
        except ValueError as error:
            QMessageBox.warning(self, "Animation could not be resized", str(error))
            return
        if changed:
            self.canvas.document_resized()
            self._animation_edited()

    def resize_animation_stage(self):
        from .main_window import CanvasResizeDialog
        self.stop_playback()
        self.canvas.commit_floating()
        crop_bounds = self.project.visible_bounds()
        dialog = CanvasResizeDialog(self.project.width, self.project.height, self,
                                    crop_document=self._stage_display(), crop_bounds=crop_bounds,
                                    explanation="Change the project output area without resizing animation frames. "
                                    "Manual resizing keeps row positions. Cropping trims stage borders and shifts "
                                    "row positions together; animation pixels are preserved.",
                                    preview_document=self._stage_display)
        dialog.setWindowTitle("Resize project stage")
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            crop = dialog.crop_to_content_checkbox
            if crop is not None and crop.isChecked():
                changed = self.project.crop_to_content()
            else:
                changed = self.project.resize_stage(dialog.width_input.value(), dialog.height_input.value())
        except ValueError as error:
            QMessageBox.warning(self, "Stage could not be resized", str(error))
            return
        if changed:
            self._animation_edited()

    def toggle_play(self):
        self.preview.cancel_drag()
        if self._play_timer.isActive():
            self.stop_playback()
            return
        self.canvas.commit_floating()
        if self._play_tick >= self.project.duration_ticks:
            self.seek(0)
        self._play_base_tick = self._play_tick
        self._play_clock.start()
        self._seek_audio(play=True)
        self._play_timer.start(16)
        self.play_button.setText("Pause")

    def stop_playback(self):
        self._play_timer.stop()
        for player, output, path, signature in self._audio_players.values():
            player.stop()
        self.play_button.setText("Play")

    def _play_step(self):
        tick = min(self.project.duration_ticks,
                   self._play_base_tick + self._play_clock.elapsed() * CLOCK_FPS // 1000)
        if tick == self._play_tick:
            return
        self._play_tick = tick
        self.project.playhead_tick = tick
        frame = self.project.active_track.frame_at_tick(self._visible_timeline_tick(tick))
        if frame is not None and frame.id != self.project.active_track.animation.active_frame_id:
            self.project.active_track.animation.active_frame_id = frame.id
            self.document = frame.drawing
            self.canvas.set_document(self.document, preserve_view=True)
            self._update_onion_documents()
            self.frame_browser.select_frame(self.project.active_track.animation.frame_index(frame.id))
        self._seek_audio(play=True, drift_only=True)
        for lane in self._timeline_lanes:
            lane.update()
        self._position_playhead()
        self._update_time_label()
        self._refresh_stage_preview()
        self.canvas.update()
        if tick >= self.project.duration_ticks:
            self.stop_playback()

    def _dispose_audio_player(self, track_id):
        player, output, path, signature = self._audio_players.pop(track_id)
        self._audio_failed.discard(track_id)
        player.stop()
        player.setSource(QUrl())
        player.deleteLater()
        output.deleteLater()
        try:
            path.unlink()
        except OSError:
            pass

    def _sync_audio(self):
        wanted = {track.id: track for track in self.project.audio_tracks}
        for track_id in list(self._audio_players):
            track = wanted.get(track_id)
            signature = (track.clip.id, track.clip.data) if track else None
            if track is None or self._audio_players[track_id][3] != signature:
                self._dispose_audio_player(track_id)
        for track in self.project.audio_tracks:
            if track.id in self._audio_players:
                continue
            self._audio_failed.discard(track.id)
            extension = {"audio/wav": ".wav", "audio/mpeg": ".mp3",
                         "audio/mp4": ".m4a", "audio/aac": ".aac"}[track.clip.media_type]
            path = None
            try:
                descriptor, path = tempfile.mkstemp(prefix="5graft-audio-", suffix=extension)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(track.clip.data)
            except OSError as error:
                if path is not None:
                    try:
                        Path(path).unlink()
                    except OSError:
                        pass
                self._audio_failed.add(track.id)
                self.statusBar().showMessage(f"Audio row {track.name}: {error}", 8000)
                continue
            player = QMediaPlayer(self)
            output = QAudioOutput(self)
            player.setAudioOutput(output)
            player.errorOccurred.connect(lambda error, message, tid=track.id:
                                         self._audio_error(tid, message))
            player.setSource(QUrl.fromLocalFile(path))
            self._audio_players[track.id] = (player, output, Path(path),
                                              (track.clip.id, track.clip.data))
        self._seek_audio(play=self._play_timer.isActive())

    def _seek_audio(self, *, play=False, drift_only=False):
        for track in self.project.audio_tracks:
            if track.id not in self._audio_players:
                continue
            player, output, path, signature = self._audio_players[track.id]
            if track.id in self._audio_failed:
                continue
            output.setVolume(track.clip.volume / 100)
            local_tick = self._play_tick - track.start_tick
            if not track.enabled or local_tick < 0 or local_tick >= track.duration_ticks:
                player.pause()
                continue
            position = track.clip.trim_ms + local_tick * 1000 // CLOCK_FPS
            if not drift_only or abs(player.position() - position) > 100:
                player.setPosition(position)
            if play and player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                player.play()
            elif not play:
                player.pause()

    def _audio_error(self, track_id, message):
        self._audio_failed.add(track_id)
        if track_id in self._audio_players:
            self._audio_players[track_id][0].stop()
        name = next((track.name for track in self.project.audio_tracks if track.id == track_id), track_id)
        self.statusBar().showMessage(f"Audio row {name}: {message}", 8000)

    def _set_audio_volume(self, track_id, value):
        track = self._audio_track(track_id)
        if track.clip.volume != value:
            self.project.set_audio_volume(track_id, value)
            self._animation_edited()

    def import_audio(self):
        self.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self, "Import audio", self.last_folder,
                                              "Audio (*.wav *.mp3 *.m4a *.aac)")
        if not path:
            return
        source = Path(path)
        media_type = {".wav": "audio/wav", ".mp3": "audio/mpeg",
                      ".m4a": "audio/mp4", ".aac": "audio/aac"}.get(source.suffix.lower())
        try:
            if media_type is None:
                raise ValueError("Choose a supported audio file")
            remaining = MAX_PROJECT_AUDIO_BYTES - sum(len(track.clip.data)
                                                       for track in self.project.audio_tracks)
            if source.stat().st_size > remaining:
                raise ValueError("Project embedded audio would exceed 64 MiB")
            duration = verify_audio(source)
            clip = AudioClip(new_id(), media_type, source.read_bytes(), duration)
            self.project.add_audio_track(AudioTrack(new_id(), source.stem[:255], clip,
                                                   start_tick=self._play_tick))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Audio could not be imported", str(error))
            return
        self.last_folder = str(source.parent)
        self._animation_edited()

    def remove_audio(self):
        if self.project.audio_tracks:
            selected = getattr(self, "_selected_audio_track_id", None)
            if selected not in {track.id for track in self.project.audio_tracks}:
                selected = self.project.audio_tracks[-1].id
            self._remove_audio(selected)

    def _append_import(self, animation, name, clip=None):
        self.stop_playback()
        self.canvas.commit_floating()
        animation.set_position(0, 0)
        name = name[:255]
        track = AnimationTrack(new_id(), name, animation, start_tick=self._play_tick)
        audio = (AudioTrack(new_id(), name.replace(" video", " audio")[:255], clip,
                            start_tick=self._play_tick) if clip else None)
        snapshot = self.project.snapshot()
        try:
            self.project.add_visual_track(track)
            if audio is not None:
                self.project.add_audio_track(audio)
        except ValueError:
            self.project.restore(snapshot)
            self._adopt_workspace_document()
            raise
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._animation_edited()

    def import_apng(self):
        self.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self, "Import APNG", self.last_folder, "Animated PNG (*.png)")
        if not path:
            return
        try:
            animation, error_ms = load_apng(path)
            self._append_import(animation, Path(path).stem or "Imported APNG")
        except (AnimationIoError, ValueError) as error:
            QMessageBox.warning(self, "APNG could not be imported", str(error))
            return
        self.last_folder = str(Path(path).parent)
        self.statusBar().showMessage(f"APNG imported at {animation.fps} FPS; delay error {error_ms:.2f} ms", 6000)

    def import_mp4(self):
        self.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self, "Import MP4", self.last_folder, "MP4 video (*.mp4)")
        if not path:
            return
        try:
            info = probe_mp4(path)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        fps, accepted = QInputDialog.getInt(self, "MP4 sampling", "Output FPS (1–120)",
                                             max(1, min(120, round(info["fps"]))), 1, 120)
        if not accepted:
            return
        progress, update = self._progress_callback("Decoding MP4", min(4096, round(info["duration"] * fps)))
        try:
            animation, clip = load_mp4(path, fps=fps, progress=update)
            self._append_import(animation, f"{Path(path).stem} video", clip)
        except (MediaError, ValueError) as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        finally:
            progress.close()
        self.last_folder = str(Path(path).parent)

    def import_png_frames(self, *, track_id=None):
        from .main_window import _fit_frame
        track = self.project.active_track if track_id is None else self._visual_track(track_id)
        animation = track.animation
        paths, _ = QFileDialog.getOpenFileNames(self, "Import PNG frames", self.last_folder,
                                                 "PNG images (*.png)")
        if not paths:
            return
        try:
            count = animation.frame_count + len(paths)
            if count > MAX_FRAMES or count * animation.width * animation.height * 4 > MAX_ANIMATION_RGBA_BYTES:
                raise ValueError("Selected PNGs exceed the animation frame or 512 MiB limit")
            self._check_new_frames(len(paths), animation)
            documents = [_fit_frame(load_png(path), animation.width, animation.height)
                         for path in sorted(paths, key=str.lower)]
        except (PngError, ValueError) as error:
            QMessageBox.warning(self, "Cannot import PNG frames", str(error))
            return
        self.stop_playback()
        self.canvas.commit_floating()
        insert = animation.frame_index(animation.active_frame_id) + 1
        for document in documents:
            animation.add_frame(document, index=insert)
            insert += 1
        self.last_folder = str(Path(paths[0]).parent)
        self._animation_edited()
        if track.id == self.project.active_visual_track_id:
            self._select_frame(track.id, animation.active_frame_id,
                               track.start_tick + frame_start_tick(animation.frame_start(insert - 1), animation.fps))

    def export_mp4(self):
        from .main_window import QColorDialog
        from .media_io import save_mp4
        animation = self.project.active_track.animation
        enlarge, accepted = QInputDialog.getInt(self, "Selected-row MP4 enlargement",
                                                 "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        color = QColorDialog.getColor(QColor("#FFFFFF"), self, "Opaque video background")
        if not color.isValid():
            return
        destination = self._choose_animation_export("Export selected row MP4", ".mp4")
        if destination is None:
            return
        progress, update = self._progress_callback("Encoding selected row MP4", animation.duration_frames)
        try:
            save_mp4(destination, animation, background=(color.red(), color.green(), color.blue()),
                     enlarge=enlarge, progress=update)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
        finally:
            progress.close()

    def export_timeline_apng(self):
        from .timeline_export import save_timeline_apng
        destination = self._choose_animation_export("Export entire timeline APNG", ".png",
                                                     name=self.project.name)
        if destination is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        progress, update = self._progress_callback("Encoding entire timeline APNG", 0)
        try:
            save_timeline_apng(destination, self.project, progress=update)
            self.last_folder = str(destination.parent)
        except AnimationIoError as error:
            QMessageBox.warning(self, "APNG could not be exported", str(error))
        finally:
            progress.close()

    def export_timeline_mp4(self):
        from .main_window import QColorDialog
        from .timeline_export import save_timeline_mp4, timeline_mp4_frame_count
        fps, accepted = QInputDialog.getInt(self, "Timeline MP4 frame rate",
                                           "Export FPS (120 preserves every timeline tick)", 120, 1, 120)
        if not accepted:
            return
        try:
            count = timeline_mp4_frame_count(self.project, fps)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
            return
        enlarge, accepted = QInputDialog.getInt(self, "Timeline MP4 enlargement",
                                                "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        color = QColorDialog.getColor(QColor("#FFFFFF"), self, "Opaque video background")
        if not color.isValid():
            return
        destination = self._choose_animation_export("Export entire timeline MP4", ".mp4",
                                                     name=self.project.name)
        if destination is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        progress, update = self._progress_callback("Encoding entire timeline MP4", count)
        try:
            save_timeline_mp4(destination, self.project, fps=fps,
                              background=(color.red(), color.green(), color.blue()),
                              enlarge=enlarge, progress=update)
            self.last_folder = str(destination.parent)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
        finally:
            progress.close()

    def _replace_project(self, project, path):
        self.preview.cancel_drag()
        self.stop_playback()
        for track_id in list(self._audio_players):
            self._dispose_audio_player(track_id)
        self.project = project
        self.project_path = path
        self._selected_audio_track_id = None
        self._play_tick = project.playhead_tick
        self._animation_undo.clear()
        self._animation_redo.clear()
        self._animation_checkpoint = self._animation_state()
        if path is not None:
            self.last_folder = str(path.parent)
            self.settings.project_folder = str(path.parent)
            self._save_settings_quietly()
        self._adopt_workspace_document()

    def closeEvent(self, event):
        if self._closing_to_browser or self._confirm_unsaved():
            event.accept()
            self.stop_playback()
            for track_id in list(self._audio_players):
                self._dispose_audio_player(track_id)
            if self.project_browser is not None:
                self.project_browser.editor_closed()
        else:
            event.ignore()
