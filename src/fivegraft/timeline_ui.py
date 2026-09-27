"""Shared-clock timeline and multitrack editor controls."""

from __future__ import annotations

from copy import copy
from pathlib import Path
import os
import tempfile

from PySide6.QtCore import Qt, QEvent, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea,
                               QSlider, QSpinBox, QSizePolicy, QVBoxLayout, QWidget)

from .animation import (AudioClip, MAX_SPRITE_RGBA_BYTES, MAX_COSTUMES,
                        MIN_POSITION, MAX_POSITION, Sprite, new_id)
from .animation_io import SpriteIoError, load_apng
from .canvas import image_for
from .code import MAX_PROJECT_TICK, clamp_translation, translate_path
from .runtime import pixel_position, RuntimeDiagnostic, EvaluationCancelled
from .media_io import MediaError, load_mp4, probe_mp4, verify_audio
from .model import DEFAULT_SIZE, PixelDocument
from .png_io import PngError, load_png
from .project import (SpriteTrack, AudioTrack, TICKS_PER_SECOND, MAX_PROJECT_AUDIO_BYTES, MAX_PROJECT_RGBA_BYTES,
                      MAX_START_TICK)


TRACK_HEADER_WIDTH = 120
FRAME_TOP = 3
SPRITE_LANE_HEIGHT = 36
FRAME_HEIGHT = SPRITE_LANE_HEIGHT - 2 * FRAME_TOP
AUDIO_TOP = 27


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
            self.setFocus()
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
                    self.editor._refresh_sprite_ui()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._press is not None:
            self._press = None
            self._dragging = False
            self.setDown(False)
            self.releaseMouse()
            self.editor._refresh_sprite_ui()
            event.accept()
        else:
            super().keyPressEvent(event)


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
        color = QColor(self.editor.settings.accent)
        painter.fillRect(4, 0, 3, self.height(), color)
        if self.ruler:
            painter.fillRect(4, 0, self.width() - 4, 19, color)
            painter.setPen(QColor("black" if color.lightness() > 128 else "white"))
            painter.drawText(10, 14, "End")

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.editor.stop_playback()
        self.editor.preview.cancel_drag()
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
        if pointer_x < 20:
            scroll.setValue(scroll.value() - 20)
        elif pointer_x > viewport.width() - 20:
            scroll.setValue(scroll.value() + 20)
        pixels = self._pointer.x() - self._press.x() + editor._timeline_offset - self._scroll_start
        editor._duration_preview_tick = min(MAX_PROJECT_TICK, max(
            1, self._start_tick + round(pixels / editor._tick_scale)))
        needed = min(16_777_215, round(editor._duration_preview_tick * editor._tick_scale) + 180)
        for lane in editor._timeline_lanes:
            lane.setMinimumWidth(max(lane.minimumWidth(), needed))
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
            self.editor._sprite_edited()
        else:
            self.editor._refresh_sprite_ui()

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
                self.editor._sprite_edited()
            event.accept()
        else:
            super().keyPressEvent(event)


class TimeLane(QWidget):
    def __init__(self, editor, length: int, ruler: bool = False, *, height: int = 73,
                 fit_duration: bool = False):
        super().__init__()
        self.editor = editor
        self.ruler = ruler
        self.fit_duration = fit_duration
        self.moving_widgets = []
        height = 29 if ruler else height
        self.setMinimumSize(length, height)
        self.setMaximumHeight(height)
        if ruler:
            self.setAccessibleName("Timeline ruler; click or drag to seek")
            self.setToolTip("Numbers show ticks (120 per second). Zoom in to see individual ticks.")

    def tick_scale(self):
        if self.fit_duration:
            return max(1, self.width() - 1) / self.editor.project.duration_ticks
        return self.editor._tick_scale

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        scale = self.tick_scale()
        if self.fit_duration:
            progress = QColor(self.editor.settings.secondary)
            progress.setAlpha(55)
            painter.fillRect(0, 0, round(self.editor._play_tick * scale), self.height(), progress)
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
        x = round(self.editor._play_tick * scale)
        painter.setPen(QPen(QColor(self.editor.settings.secondary), 2))
        painter.drawLine(x, 0, x, self.height())
        painter.end()

    def mousePressEvent(self, event):
        if self.ruler and event.button() == Qt.MouseButton.LeftButton:
            self.editor.seek(max(0, round(event.position().x() / self.tick_scale())))

    def mouseMoveEvent(self, event):
        if self.ruler and event.buttons() & Qt.MouseButton.LeftButton:
            self.editor.seek(max(0, round(event.position().x() / self.tick_scale())))


class TimelineMixin:
    """Shared timeline and sprite editor controls."""

    def _build_sprite_sections(self, root):
        layout = self._add_section(root, "sprite_stage", "Selected row and stage").content_layout
        geometry_controls = QWidget()
        geometry_controls.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        form = QFormLayout(geometry_controls)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(5)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for field, label, low, high, tooltip in (
                ("x", "Start X", MIN_POSITION, MAX_POSITION, "Starting top-left X, increasing rightward. Edits only the start; stage dragging translates the whole motion path."),
                ("y", "Start Y", MIN_POSITION, MAX_POSITION, "Starting top-left Y, increasing downward. Edits only the start; stage dragging translates the whole motion path.")):
            control = QSpinBox()
            control.setRange(low, high)
            control.setKeyboardTracking(False)
            control.setAccessibleName(f"Selected sprite {label}")
            control.setToolTip(tooltip)
            control.valueChanged.connect(lambda value, field=field: self._sprite_geometry_changed(field, value))
            setattr(self, f"sprite_{field}", control)
            form.addRow(label, control)
        layout.addWidget(geometry_controls)
        self._build_onion_section(root)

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
        self.stage_play_button.clicked.connect(self.toggle_play)
        commands.addWidget(self.stage_play_button, 0, Qt.AlignmentFlag.AlignTop)
        self.stage_timeline_ruler = TimeLane(self, 1, True, fit_duration=True)
        self.stage_timeline_ruler.setAccessibleName("Stage playback bar; click or drag to seek")
        self.stage_timeline_ruler.setToolTip(
            "Entire project from start to end. Click or drag to seek; numbers show ticks (120 per second).")
        commands.addWidget(self.stage_timeline_ruler, 1)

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
        commands.setSpacing(4)
        self.play_button = QPushButton("Play")
        self.play_button.setFixedWidth(64)
        self.play_button.clicked.connect(self.toggle_play)
        commands.addWidget(self.play_button)
        zoom_row = QWidget()
        zoom_controls = QHBoxLayout(zoom_row)
        zoom_controls.setContentsMargins(0, 0, 0, 0)
        zoom_controls.setSpacing(6)
        zoom_controls.addWidget(QLabel("Zoom"))
        self.timeline_zoom = QSlider(Qt.Orientation.Horizontal)
        self.timeline_zoom.setFixedWidth(56)
        self.timeline_zoom.setAccessibleName("Time zoom")
        self.timeline_zoom.setToolTip("Zoom the timeline ruler and costumes")
        self.timeline_zoom.setRange(1, 16)
        self.timeline_zoom.setValue(4)
        self.timeline_zoom.valueChanged.connect(self._timeline_zoom_changed)
        zoom_controls.addWidget(self.timeline_zoom)
        zoom_controls.addStretch()
        self.timeline_end_button = QPushButton("End")
        self.timeline_end_button.setFixedWidth(44)
        self.timeline_end_button.setAccessibleName("Scroll to timeline end")
        self.timeline_end_button.setToolTip("Scroll to the draggable project End bar")
        self.timeline_end_button.clicked.connect(self._reveal_timeline_end)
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
        self._refresh_sprite_ui()

    def _reveal_timeline_end(self):
        self._timeline_scrolls[0].ensureVisible(
            round(self.project.duration_ticks * self._tick_scale), 0, 80, 0)
        self._end_markers[0].setFocus()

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
        x = round(self._play_tick * self._tick_scale)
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
        visual = isinstance(track, SpriteTrack)
        button_height = 18 if visual else 20
        layout = QVBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        actions = [
            ("↑", f"Raise {track.name}", lambda: self._step_track(track.id, 1)),
            ("↓", f"Lower {track.name}", lambda: self._step_track(track.id, -1)),
        ]
        if not visual:
            actions.insert(1, ("×", f"Remove audio row {track.name}", lambda: self._remove_audio(track.id)))
        controls.setFixedSize(24, button_height * len(actions))
        for index, (label, action, callback) in enumerate(actions):
            button = self._button(label, callback, action)
            button.setFixedSize(24, button_height)
            if index in (0, len(actions) - 1):
                edge = "top" if index == 0 else "bottom"
                button.setToolTip(f"{action}; Shift-click to move to {edge}")
            self._style_segment(button, index, len(actions), vertical=True)
            layout.addWidget(button)
        return controls

    def _refresh_sprite_ui(self):
        if not hasattr(self, "track_scroll") or self._refreshing_sprites:
            return
        self._refreshing_sprites = True
        try:
            sprite = self.project.active_track.sprite
            self.code_panel.sync()
            self.costume_browser.refresh(self.project.active_track)
            self.sprite_browser.refresh(self.project)
            for field in ("x", "y"):
                control = getattr(self, f"sprite_{field}")
                control.blockSignals(True)
                control.setValue(getattr(sprite, field))
                control.blockSignals(False)
            old = self.track_scroll.takeWidget()
            if old is not None:
                old.deleteLater()
            content = QWidget()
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
            self._tick_scale = min(self._zoom_requested,
                                   16_000_000 / max(1, self.project.duration_ticks + TICKS_PER_SECOND))
            length = max(600, self.track_scroll.viewport().width() - TRACK_HEADER_WIDTH,
                         round((self.project.duration_ticks + TICKS_PER_SECOND) * self._tick_scale),
                         round(self.project.duration_ticks * self._tick_scale) + 180)
            self._position_stage_playhead()
            if not self._timeline_lanes:
                self.ruler_layout.addWidget(self._make_scroll(TimeLane(self, length, True)), 1)
                self._mark_end(self._timeline_lanes[0])
                spacer = QWidget()
                spacer.setFixedWidth(self.track_scroll.verticalScrollBar().sizeHint().width()
                                     + self.track_scroll.frameWidth())
                self.ruler_layout.addWidget(spacer)
            else:
                self._timeline_lanes[0].setMinimumWidth(length)
                self._timeline_lanes[0].update()
            track_rows = {}
            try:
                timeline_data = self.project.timeline_data()
            except ValueError as error:
                timeline_data = {}
                self.statusBar().showMessage(str(error))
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
                name = QLabel(track.name)
                name.setTextFormat(Qt.TextFormat.PlainText)
                name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                name.setMinimumWidth(60)
                name.setAccessibleName(f"Visual row name {track.name}")
                name.setToolTip(f"{track.name}; right-click its sprite card to rename")
                details = QVBoxLayout()
                details.setSpacing(0)
                details.addWidget(name)
                duration = QLabel(f"{(track.duration_ticks if track.sprite.program.is_static else self.project.duration_ticks) / TICKS_PER_SECOND:.1f}s")
                duration.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                duration.setToolTip(duration.text())
                details.addWidget(duration)
                h.addLayout(details, 1)
                h.addWidget(self._row_order_controls(track))
                line.addWidget(header)
                lane = TimeLane(self, length, height=SPRITE_LANE_HEIGHT)
                lane.setAccessibleName(f"Code output for {track.name}")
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
                    self._style_segment(button, index, len(spans), selected=selected)
                    if width >= 35 and costume is not None and visible:
                        image = image_for(costume.drawing).scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatio,
                                                                Qt.TransformationMode.FastTransformation)
                        button.setIcon(QIcon(QPixmap.fromImage(image)))
                    button.clicked.connect(lambda checked=False, tid=track.id, cid=costume_id,
                                           tick=start: self._select_costume(tid, cid, tick))
                marker_ticks = track.sprite.program.event_ticks() if track.sprite.program.is_static else evaluated_markers
                marker_columns = set()
                for tick in marker_ticks:
                    if tick >= self.project.duration_ticks:
                        continue
                    column = round(tick * self._tick_scale)
                    if column in marker_columns:
                        continue
                    marker_columns.add(column)
                    marker = QWidget(lane)
                    marker.setGeometry(column, 0, 2, 6)
                    marker.setStyleSheet(f"background: {self.settings.accent}")
                    marker.setToolTip(f"Code action at tick {tick}")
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
                name.setToolTip(track.name)
                name.editingFinished.connect(lambda edit=name, tid=track.id: self._rename_track(tid, edit.text()))
                details = QVBoxLayout()
                details.setSpacing(0)
                details.addWidget(name)
                duration = QLabel(f"{track.duration_ticks / TICKS_PER_SECOND:.1f}s")
                duration.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                duration.setToolTip(duration.text())
                details.addWidget(duration)
                h.addLayout(details, 1)
                h.addWidget(self._row_order_controls(track))
                line.addWidget(header)
                lane = TimeLane(self, length)
                block = TrackButton(f"{track.name} ({track.duration_ticks / TICKS_PER_SECOND:.2f}s)", lane, track.id)
                lane.moving_widgets.append(block)
                block.setGeometry(round(track.start_tick * self._tick_scale), AUDIO_TOP,
                                  max(1, round(track.duration_ticks * self._tick_scale)), 42)
                block.setAccessibleName(f"Audio {track.name} from {track.start_tick / TICKS_PER_SECOND:.3f} seconds")
                block.setToolTip("Drag to change start tick; Escape cancels. Right-click for trim and volume.")
                block.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                block.customContextMenuRequested.connect(
                    lambda position, cell=block, tid=track.id: self._audio_menu(cell, tid, position))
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
            rows.addStretch()
            self.track_scroll.setWidget(content)
            self._position_end_markers()
            self._update_time_label()
        finally:
            self._refreshing_sprites = False

    def _sprite_state(self):
        return self.project.snapshot()

    def _sprite_edited(self):
        self.preview.cancel_drag()
        self._sprite_undo.append(self._sprite_checkpoint)
        self._sprite_undo = self._sprite_undo[-12:]
        self._sprite_redo.clear()
        self._play_tick = min(self._play_tick, self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._sprite_checkpoint = self._sprite_state()
        self._hover_tick = None
        self._sync_audio()
        self._refresh()

    def _canvas_edited(self):
        self._sprite_edited()

    def _before_canvas_edit(self):
        self.stop_playback()

    def _adopt_workspace_document(self):
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self.canvas.set_display_provider(self._sprite_display)
        self._sprite_checkpoint = self._sprite_state()
        self._sync_audio()
        self._refresh()

    def _visible_timeline_tick(self, tick):
        """The end boundary displays the final interval without extending any row."""
        return min(tick, max(0, self.project.duration_ticks - 1))

    def _stage_preview_tick(self):
        drag = getattr(self, "_stage_drag", None)
        if drag is not None:
            return drag["tick"]
        tick = self._hover_tick if self._hover_tick is not None else self._play_tick
        if self._showing_previous_costume:
            tick = max(0, tick - 1)
        return self._visible_timeline_tick(tick)

    def _stage_display(self, width=None, height=None):
        tick = self._stage_preview_tick()
        project = self.project
        if width is not None and height is not None:
            # A resize preview shares read-only sprites without changing the project.
            project = copy(project)
            project.resize_stage(width, height)
        drag = getattr(self, "_stage_drag", None)
        overrides = {drag["track_id"]: drag["position"]} if drag is not None else None
        try:
            return project.composite(tick, position_overrides=overrides)
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.stop_playback()
            self.statusBar().showMessage(str(error))
            return PixelDocument(project.width, project.height)

    def _pick_stage_sprite(self, x, y):
        self.stop_playback()
        self.canvas.commit_floating()
        self._hover_tick = None
        self._showing_previous_costume = False
        tick = self._visible_timeline_tick(self._play_tick)
        try:
            self.project.evaluator().evaluate(tick)
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.statusBar().showMessage(str(error))
            return False
        for track in reversed(self.project.visual_tracks):
            costume = track.costume_at_tick(tick, self.project) if track.enabled else None
            if costume is None:
                continue
            sprite = track.sprite
            displayed = pixel_position(self.project.state_at(sprite, tick))
            local_x, local_y = x - displayed[0], y - displayed[1]
            if costume.drawing.in_bounds(local_x, local_y):
                self._select_costume(track.id, costume.id, self._play_tick)
                try:
                    clamp_translation(sprite, 0, 0)
                except ValueError as error:
                    self.statusBar().showMessage(str(error))
                    return False
                self._stage_drag = {"track_id": track.id, "origin": (sprite.x, sprite.y),
                                    "display_origin": displayed, "tick": tick, "delta": (0, 0),
                                    "position": displayed}
                return True
        self._refresh_stage_preview()
        return False

    def _preview_stage_move(self, dx, dy):
        drag = getattr(self, "_stage_drag", None)
        if drag is None:
            return
        sprite = self._visual_track(drag["track_id"]).sprite
        dx, dy = clamp_translation(sprite, dx, dy)
        drag["delta"] = (dx, dy)
        x, y = drag["display_origin"]
        drag["position"] = (x + dx, y + dy)
        start_x, start_y = drag["origin"]
        for control, value in zip((self.sprite_x, self.sprite_y), (start_x + dx, start_y + dy)):
            control.blockSignals(True)
            control.setValue(value)
            control.blockSignals(False)
        self._refresh_stage_preview()

    def _finish_stage_move(self, commit):
        drag = getattr(self, "_stage_drag", None)
        self._stage_drag = None
        if drag is None:
            return
        if commit and drag["delta"] != (0, 0):
            sprite = self._visual_track(drag["track_id"]).sprite
            translate_path(sprite, *drag["delta"])
            self._sprite_edited()
        else:
            self._refresh()

    def _sprite_display(self):
        """Keep editing and temporal previews in the selected sprite's coordinates."""
        if self._hover_tick is None and not self._showing_previous_costume:
            return self.document
        tick = self._stage_preview_tick()
        track = self.project.active_track
        try:
            costume = track.costume_at_tick(tick, self.project)
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.statusBar().showMessage(str(error))
            return PixelDocument(track.sprite.width, track.sprite.height)
        return costume.drawing if costume is not None else PixelDocument(track.sprite.width, track.sprite.height)

    def _hover_costume(self, item):
        self._hover_tick = item.data(Qt.ItemDataRole.UserRole)
        self._refresh_stage_preview()
        self.canvas.update()

    def eventFilter(self, watched, event):
        if (watched in getattr(self, "_costume_hover_ticks", {}) and event.type() == QEvent.Type.Enter
                and not QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._hover_tick = self._costume_hover_ticks[watched]
            self.canvas.update()
        elif watched in getattr(self, "_costume_hover_ticks", {}) and event.type() == QEvent.Type.Leave:
            self._hover_tick = None
            self.canvas.update()
        if watched in getattr(self, "_costume_hover_ticks", {}) and event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self._refresh_stage_preview()
        return super().eventFilter(watched, event)

    def _select_sprite(self, track_id):
        track = self._visual_track(track_id)
        self._selected_audio_track_id = None
        self._select_costume(track_id, track.sprite.active_costume_id)

    def _select_costume(self, track_id, costume_id, tick=-1):
        self.stop_playback()
        self.canvas.commit_floating()
        same_sprite = track_id == self.project.active_visual_track_id
        self.project.select_visual_track(track_id, costume_id)
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=same_sprite)
        if tick >= 0:
            self.seek(tick)
        self._refresh()
        track = self.project.active_track
        self.statusBar().showMessage(
            f"Editing {track.name} / costume {track.sprite.costume_index(track.sprite.active_costume_id) + 1}", 4000)

    def _show_costume_menu(self, cell, track_id, costume_id, tick, position):
        menu = self._costume_menu(track_id, costume_id, tick)
        menu.exec(cell.mapToGlobal(position))
        menu.deleteLater()

    def _costume_menu(self, track_id, costume_id, tick):
        menu = QMenu(self)
        rename = menu.addAction("Rename costume")
        rename.triggered.connect(lambda: self._rename_costume(track_id, costume_id))
        duplicate = menu.addAction("Duplicate costume")
        delete = menu.addAction("Delete costume")
        track = next(track for track in self.project.visual_tracks if track.id == track_id)
        delete.setEnabled(track.sprite.costume_count > 1)
        duplicate.triggered.connect(
            lambda: self._apply_costume_menu_action(track_id, costume_id, tick, self.duplicate_costume))
        delete.triggered.connect(
            lambda: self._apply_costume_menu_action(track_id, costume_id, tick, self.delete_costume))
        export = menu.addAction("Export PNG")
        export.triggered.connect(lambda: self.export_costume_png(track_id=track_id, costume_id=costume_id))
        return menu

    def _rename_costume(self, track_id, costume_id):
        sprite = self._visual_track(track_id).sprite
        costume = sprite.costumes[sprite.costume_index(costume_id)]
        name, accepted = QInputDialog.getText(self, "Rename costume", "Name", text=costume.name)
        if accepted:
            try:
                if sprite.rename_costume(costume_id, name):
                    self._sprite_edited()
            except ValueError as error:
                QMessageBox.warning(self, "Cannot rename costume", str(error))

    def _apply_costume_menu_action(self, track_id, costume_id, tick, action):
        self._select_costume(track_id, costume_id, tick)
        action()

    def seek(self, tick):
        self.preview.cancel_drag()
        self.stop_playback()
        self._play_tick = min(max(0, tick), self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._hover_tick = None
        self._seek_audio()
        for lane in self._timeline_lanes:
            lane.update()
        self._position_playhead()
        self._update_time_label()
        self._refresh_stage_preview()
        self.canvas.update()

    def _select_audio(self, track_id):
        self._selected_audio_track_id = track_id
        self._refresh_sprite_ui()
        self.statusBar().showMessage(f"Selected audio row {self._audio_track(track_id).name}", 3000)

    def _visual_track(self, track_id):
        return next(track for track in self.project.visual_tracks if track.id == track_id)

    def _audio_track(self, track_id):
        return next(track for track in self.project.audio_tracks if track.id == track_id)

    def _set_track_enabled(self, track_id, enabled):
        track = self.project.track(track_id)
        if track.enabled != enabled:
            self.project.set_enabled(track_id, enabled)
            self._sprite_edited()

    def _set_track_start(self, track_id, value):
        track = self.project.track(track_id)
        if track.start_tick != value:
            self.project.set_start_tick(track_id, value)
            self._sprite_edited()

    def _set_audio_trim(self, track_id, value):
        track = self._audio_track(track_id)
        if track.clip.trim_ms != value:
            self.project.set_audio_trim(track_id, value)
            self._sprite_edited()

    def _audio_menu(self, cell, track_id, position):
        menu = QMenu(self)
        menu.addAction("Trim audio…", lambda: self._edit_audio_property(track_id, "trim"))
        menu.addAction("Audio volume…", lambda: self._edit_audio_property(track_id, "volume"))
        menu.exec(cell.mapToGlobal(position))
        menu.deleteLater()

    def _edit_audio_property(self, track_id, field):
        self.stop_playback()
        clip = self._audio_track(track_id).clip
        if field == "trim":
            value, accepted = QInputDialog.getInt(self, "Trim audio", "Trim from source start (milliseconds)",
                                                 clip.trim_ms, 0, max(clip.duration_ms, clip.trim_ms))
            if accepted:
                self._set_audio_trim(track_id, value)
        else:
            value, accepted = QInputDialog.getInt(self, "Audio volume", "Volume (%)", clip.volume, 0, 200)
            if accepted:
                self._set_audio_volume(track_id, value)

    def _show_sprite_menu(self, track_id, position):
        menu = self._sprite_menu(track_id)
        menu.exec(self.sprite_browser.viewport().mapToGlobal(position))
        menu.deleteLater()

    def _sprite_menu(self, track_id):
        menu = QMenu(self)
        menu.addAction("Rename").triggered.connect(lambda: self._rename_sprite(track_id))
        menu.addAction("Duplicate").triggered.connect(lambda: self.duplicate_sprite(track_id=track_id))
        delete = menu.addAction("Delete")
        delete.setEnabled(len(self.project.visual_tracks) > 1)
        delete.triggered.connect(lambda: self._remove_visual(track_id))
        return menu

    def _rename_sprite(self, track_id):
        track = self._visual_track(track_id)
        name, accepted = QInputDialog.getText(self, "Rename sprite", "Sprite name:", text=track.name)
        if accepted:
            self._rename_track(track_id, name)

    def _rename_track(self, track_id, name):
        track = self.project.track(track_id)
        if name.strip() == track.name:
            return
        if not name.strip() or len(name.strip()) > 255:
            QMessageBox.warning(self, "Invalid row name", "Use a name of 1–255 characters.")
            self._refresh_sprite_ui()
            return
        self.project.rename_track(track_id, name)
        self._sprite_edited()

    def _step_track(self, track_id, direction):
        order = self.project.timeline_order
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            destination = 0 if direction > 0 else len(order) - 1
        else:
            destination = order.index(track_id) - direction
        destination = max(0, min(len(order) - 1, destination))
        if self.project.move_track(track_id, destination):
            self._sprite_edited()

    def _move_track(self, track_id, destination):
        destination = max(0, min(len(self.project.visual_tracks) - 1, destination))
        if self.project.move_visual_track(track_id, destination):
            self._sprite_edited()

    def _remove_visual(self, track_id):
        self.stop_playback()
        if len(self.project.visual_tracks) == 1:
            QMessageBox.information(self, "Cannot remove row", "The final visual row cannot be removed.")
            return
        track = self._visual_track(track_id)
        if self.project.dirty and QMessageBox.question(
                self, "Remove visual row?", f"Remove {track.name} and its costumes? Unsaved work in this row will be lost.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.project.remove_visual_track(track_id)
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._sprite_edited()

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
        self._sprite_edited()

    def duplicate_sprite(self, *, track_id=None):
        self.stop_playback()
        self.preview.cancel_drag()
        self.canvas.commit_floating()
        try:
            self.project.duplicate_sprite(self.project.active_visual_track_id if track_id is None else track_id)
        except ValueError as error:
            QMessageBox.warning(self, "Cannot duplicate sprite", str(error))
            return
        self._selected_audio_track_id = None
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._sprite_edited()

    def add_sprite_track(self):
        self.stop_playback()
        sprite = Sprite(new_id(), "Sprite", DEFAULT_SIZE, DEFAULT_SIZE)
        track = SpriteTrack(new_id(), "Sprite", sprite)
        try:
            self.project.add_visual_track(track)
        except ValueError as error:
            QMessageBox.warning(self, "Cannot add row", str(error))
            return
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._sprite_edited()

    def _costume_list_changed(self):
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=True)
        self._sprite_edited()

    def _check_new_costumes(self, count, sprite=None):
        sprite = sprite or self.project.active_track.sprite
        if self.project.rgba_bytes + count * sprite.width * sprite.height * 4 > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Project RGBA costumes would exceed 512 MiB")

    def add_costume(self, *, track_id=None, at_end=False):
        self.stop_playback()
        self.canvas.commit_floating()
        track = self.project.active_track if track_id is None else self._visual_track(track_id)
        try:
            self._check_new_costumes(1, track.sprite)
            track.sprite.add_costume(index=track.sprite.costume_count if at_end else None)
        except ValueError as error:
            QMessageBox.information(self, "Cannot add costume", str(error))
            return
        if track.id == self.project.active_visual_track_id:
            self._costume_list_changed()
        else:
            self._sprite_edited()

    def duplicate_costume(self):
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            self._check_new_costumes(1)
            self.project.active_track.sprite.add_costume(duplicate=True)
        except ValueError as error:
            QMessageBox.information(self, "Cannot duplicate costume", str(error))
            return
        self._costume_list_changed()

    def _sprite_geometry_changed(self, field, value):
        sprite = self.project.active_track.sprite
        if getattr(sprite, field) == value:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            sprite.set_position(value if field == "x" else sprite.x,
                                   value if field == "y" else sprite.y)
        except ValueError as error:
            QMessageBox.warning(self, "Sprite could not be changed", str(error))
            self._refresh_sprite_ui()
            return
        self._sprite_edited()

    def _update_time_label(self):
        track = self.project.active_track
        costume = track.sprite.costume_index(track.sprite.active_costume_id) + 1
        end = (self.project.duration_ticks if self._duration_preview_tick is None
               else self._duration_preview_tick)
        self.time_label.setText(f"{track.name} / costume {costume}/{track.sprite.costume_count} · "
                                f"tick {self._play_tick}/{end} · End {end / TICKS_PER_SECOND:.3f}s · "
                                f"{TICKS_PER_SECOND} ticks/second")

    def _refresh(self, *, preserve_view=False):
        self._play_tick = min(self._play_tick, self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        track = self.project.active_track
        self.setWindowTitle(f"{'*' if self.project.dirty else ''}{self.project.name} · "
                            f"{track.name} / costume {track.sprite.costume_index(track.sprite.active_costume_id) + 1} - 5graft")
        self.dimensions.setText(f"Canvas {self.document.width} x {self.document.height}")
        self.dimensions.setToolTip(f"Selected sprite; project stage: {self.project.width} x {self.project.height}")
        self.undo_button.setEnabled(bool(self._sprite_undo))
        self.redo_button.setEnabled(bool(self._sprite_redo))
        self._update_zoom_label(self.canvas.zoom)
        self._refresh_color_button()
        self._refresh_stage_preview(preserve_view=preserve_view)
        self._refresh_sprite_ui()
        self._update_onion_documents()
        self.canvas.update()
        self._refresh_selection_actions()
        self._refresh_alignment_actions()

    def _refresh_stage_preview(self, *, preserve_view=False):
        self.stage_dimensions.setText(f"Stage {self.project.width} x {self.project.height}")
        self.preview.set_image(image_for(self._stage_display()), preserve_view=preserve_view)
        track = self.project.active_track
        sprite = track.sprite
        drag = getattr(self, "_stage_drag", None)
        try:
            position = drag["position"] if drag is not None else pixel_position(self.project.state_at(sprite, self._stage_preview_tick()))
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.preview.selection_bounds = None
            self.statusBar().showMessage(str(error))
            return
        self.preview.selection_bounds = ((*position, sprite.width, sprite.height)
                                         if track.enabled and track.costume_at_tick(self._stage_preview_tick(), self.project) is not None else None)
        self.preview.setToolTip("Drag anywhere inside an sprite's bounds to move it, including transparent pixels; Escape cancels. "
                               f"Project stage: {self.project.width} x {self.project.height}")

    def _restore_sprite_history(self, source, destination):
        self.preview.cancel_drag()
        if not source:
            return
        self.stop_playback()
        destination.append(self._sprite_state())
        self.project.restore(source.pop())
        self._play_tick = self.project.playhead_tick
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=True)
        self._sprite_checkpoint = self._sprite_state()
        self._sync_audio()
        self._refresh(preserve_view=True)

    def resize_sprite_canvas(self):
        from .main_window import CanvasResizeDialog
        self.stop_playback()
        self.canvas.commit_floating()
        sprite = self.project.active_track.sprite
        dialog = CanvasResizeDialog(
            sprite.width, sprite.height, self,
            canvas_document=sprite.active_costume.drawing,
            explanation="Resize every costume of the selected sprite without scaling. "
                        "Growing adds transparency; shrinking crops the right or bottom edge.")
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            changed = self.project.resize_sprite(
                self.project.active_visual_track_id, dialog.width_input.value(), dialog.height_input.value())
        except ValueError as error:
            QMessageBox.warning(self, "Sprite could not be resized", str(error))
            return
        if changed:
            self.canvas.document_resized()
            self._sprite_edited()

    def resize_sprite_stage(self):
        from .main_window import CanvasResizeDialog
        self.stop_playback()
        self.canvas.commit_floating()
        crop_bounds = self.project.visible_bounds()
        dialog = CanvasResizeDialog(self.project.width, self.project.height, self,
                                    crop_document=self._stage_display(), crop_bounds=crop_bounds,
                                    explanation="Change the project output area without resizing sprite costumes. "
                                    "Manual resizing keeps row positions. Cropping trims stage borders and shifts "
                                    "row positions together; sprite pixels are preserved.",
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
            self._sprite_edited()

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
        self.stage_play_button.setText("Pause")

    def stop_playback(self):
        self._play_timer.stop()
        for player, output, path, signature in self._audio_players.values():
            player.stop()
        self.play_button.setText("Play")
        self.stage_play_button.setText("Play")

    def _play_step(self):
        tick = min(self.project.duration_ticks,
                   self._play_base_tick + self._play_clock.elapsed() * TICKS_PER_SECOND // 1000)
        if tick == self._play_tick:
            return
        self._play_tick = tick
        self.project.playhead_tick = tick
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
            position = track.clip.trim_ms + local_tick * 1000 // TICKS_PER_SECOND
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
            self._sprite_edited()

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
        self._sprite_edited()

    def remove_audio(self):
        if self.project.audio_tracks:
            selected = getattr(self, "_selected_audio_track_id", None)
            if selected not in {track.id for track in self.project.audio_tracks}:
                selected = self.project.audio_tracks[-1].id
            self._remove_audio(selected)

    def _append_import(self, sprite, name, clip=None):
        self.stop_playback()
        self.canvas.commit_floating()
        sprite.set_position(0, 0)
        name = name[:255]
        track = SpriteTrack(new_id(), name, sprite)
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
        self._sprite_edited()

    def import_apng(self):
        self.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self, "Import APNG", self.last_folder, "Animated PNG (*.png)")
        if not path:
            return
        try:
            sprite, error_ms = load_apng(path, start_tick=self._play_tick)
            self._append_import(sprite, Path(path).stem or "Imported APNG")
        except (SpriteIoError, ValueError) as error:
            QMessageBox.warning(self, "APNG could not be imported", str(error))
            return
        self.last_folder = str(Path(path).parent)
        self.statusBar().showMessage(f"APNG imported at 120 ticks/second; boundary approximation {error_ms:.2f} ms; final hide adds one blank tick", 6000)

    def import_mp4(self):
        self.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self, "Import MP4", self.last_folder, "MP4 video (*.mp4)")
        if not path:
            return
        try:
            info = probe_mp4(path)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        sample_ticks, accepted = QInputDialog.getInt(self, "MP4 sampling", "Sample every N ticks (120 ticks/second)",
                                                      max(1, min(120, round(120 / info["fps"]))), 1, 120)
        if not accepted:
            return
        progress, update = self._progress_callback("Decoding MP4", min(4096, round(info["duration"] * 120 / sample_ticks)))
        try:
            sprite, clip = load_mp4(path, sample_ticks=sample_ticks, start_tick=self._play_tick, progress=update)
            self._append_import(sprite, f"{Path(path).stem} video", clip)
        except (MediaError, ValueError) as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        finally:
            progress.close()
        self.last_folder = str(Path(path).parent)
        self.statusBar().showMessage(f"MP4 sampled every {sample_ticks} ticks; source changes are approximated to that grid; final hide adds one blank tick", 8000)

    def import_png_costumes(self, *, track_id=None):
        from .main_window import _fit_costume
        track = self.project.active_track if track_id is None else self._visual_track(track_id)
        sprite = track.sprite
        paths, _ = QFileDialog.getOpenFileNames(self, "Import PNG costumes", self.last_folder,
                                                 "PNG images (*.png)")
        if not paths:
            return
        try:
            count = sprite.costume_count + len(paths)
            if count > MAX_COSTUMES or count * sprite.width * sprite.height * 4 > MAX_SPRITE_RGBA_BYTES:
                raise ValueError("Selected PNGs exceed the sprite costume or 512 MiB limit")
            self._check_new_costumes(len(paths), sprite)
            documents = [_fit_costume(load_png(path), sprite.width, sprite.height)
                         for path in sorted(paths, key=str.lower)]
        except (PngError, ValueError) as error:
            QMessageBox.warning(self, "Cannot import PNG costumes", str(error))
            return
        self.stop_playback()
        self.canvas.commit_floating()
        insert = sprite.costume_index(sprite.active_costume_id) + 1
        for document in documents:
            sprite.add_costume(document, index=insert)
            insert += 1
        self.last_folder = str(Path(paths[0]).parent)
        self._sprite_edited()
        if track.id == self.project.active_visual_track_id:
            self._select_costume(track.id, sprite.active_costume_id)

    def export_mp4(self):
        from .main_window import QColorDialog
        from .media_io import save_mp4
        sprite = self.project.active_track.sprite
        enlarge, accepted = QInputDialog.getInt(self, "Selected-row MP4 enlargement",
                                                 "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        color = QColorDialog.getColor(QColor("#FFFFFF"), self, "Opaque video background")
        if not color.isValid():
            return
        destination = self._choose_sprite_export("Export selected row MP4", ".mp4")
        if destination is None:
            return
        progress, update = self._progress_callback("Encoding selected row MP4", self.project.duration_ticks)
        try:
            save_mp4(destination, sprite, project=self.project, duration_ticks=self.project.duration_ticks, background=(color.red(), color.green(), color.blue()),
                     enlarge=enlarge, progress=update)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
        finally:
            progress.close()

    def export_timeline_apng(self):
        from .timeline_export import save_timeline_apng
        destination = self._choose_sprite_export("Export entire timeline APNG", ".png",
                                                     name=self.project.name)
        if destination is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        progress, update = self._progress_callback("Encoding entire timeline APNG", 0)
        try:
            save_timeline_apng(destination, self.project, progress=update)
            self.last_folder = str(destination.parent)
        except (SpriteIoError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self, "APNG could not be exported", str(error))
        finally:
            progress.close()

    def export_timeline_mp4(self):
        from .main_window import QColorDialog
        from .timeline_export import save_timeline_mp4, timeline_mp4_frame_count
        try:
            count = timeline_mp4_frame_count(self.project)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
            return
        enlarge, accepted = QInputDialog.getInt(self, "Timeline MP4 enlargement",
                                                "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        color = QColorDialog.getColor(QColor("#FFFFFF"), self, "Opaque video background")
        if not color.isValid():
            return
        destination = self._choose_sprite_export("Export entire timeline MP4", ".mp4",
                                                     name=self.project.name)
        if destination is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        progress, update = self._progress_callback("Encoding entire timeline MP4", count)
        try:
            save_timeline_mp4(destination, self.project,
                              background=(color.red(), color.green(), color.blue()),
                              enlarge=enlarge, progress=update)
            self.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
        finally:
            progress.close()

    def _replace_project(self, project, path):
        self.preview.cancel_drag()
        self.stop_playback()
        for track_id in list(self._audio_players):
            self._dispose_audio_player(track_id)
        self.project = project
        from .evaluation_ui import EvaluationProgress
        self.project.evaluation_progress = EvaluationProgress(self)
        self.project_path = path
        self._selected_audio_track_id = None
        self._play_tick = project.playhead_tick
        self._sprite_undo.clear()
        self._sprite_redo.clear()
        self._sprite_checkpoint = self._sprite_state()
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
