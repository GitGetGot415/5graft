"""Sprite-owned sound browser, asynchronous waveform, and local preview."""

from array import array
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QProcess, QRectF, QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QSpinBox, QStyle, QVBoxLayout, QWidget)

from .values import size_text
from .messages import IMPORT_SOUND, show_error
from .animation import MAX_SOUNDS, new_id
from .appearance import color_from_hex
from .media_io import crop_audio, ffmpeg_executable
from .loading_ui import LoadingOverlay, run_loading
from .project import MAX_PROJECT_AUDIO_BYTES
from .resources import accent_asset_pixmap, qt_standard_icon


WAVEFORM_CACHE_SIZE = 32


def add_waveform_peaks(peaks, samples, first, count):
    """Raise each peak to the loudest of its samples; sample i belongs to bucket i * len(peaks) // count.

    count may be an estimate: later samples all fall into the last bucket.
    """
    buckets = len(peaks)
    position, end = first, first + len(samples)
    while position < end:
        bucket = min(buckets - 1, position * buckets // count)
        # The next bucket starts at the first index that maps to it.
        limit = end if bucket == buckets - 1 else min(end, -(-(bucket + 1) * count // buckets))
        chunk = samples[position - first:limit - first]
        peaks[bucket] = max(peaks[bucket], max(max(chunk), -min(chunk)) / 32768)
        position = limit


def add_sound_range_inputs(layout, changed):
    start, end = QSpinBox(), QSpinBox()
    for control, edge in ((start, "start"), (end, "end")):
        control.setSuffix(" ms")
        control.setKeyboardTracking(False)
        control.setAccessibleName(f"Keep range {edge} in milliseconds")
        control.valueChanged.connect(changed)
    layout.addWidget(QLabel("Keep from"))
    layout.addWidget(start)
    layout.addWidget(QLabel("to"))
    layout.addWidget(end)
    return start, end


def update_sound_range_inputs(start_input, end_input, length, start, end):
    with QSignalBlocker(start_input), QSignalBlocker(end_input):
        start_input.setRange(0, max(0, end - 1))
        end_input.setRange(min(length, start + 1), length)
        start_input.setValue(start)
        end_input.setValue(end)


class SoundWaveform(QWidget):
    rangeChanged = Signal(int, int)

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.peaks = [0.0] * 1024
        self.message = "Add a sound to this sprite"
        self.position = 0.0
        self.selection = (0, 0)
        self.interactive = True
        self._drag_handle = None
        self.setMinimumSize(180, 160)
        self.setAccessibleName("Sound waveform; drag end handles to crop, click to seek")
        self.setToolTip("Drag the start and end handles to select audio to keep; click elsewhere to seek")

    def set_selection(self, start, end):
        self.selection = (start, end)
        self.update()

    def _time_at(self, x):
        fraction = max(0.0, min(1.0, (x - 8) / max(1, self.width() - 16)))
        return round(self.panel.waveform_length * fraction)

    def _seek_at(self, x):
        self.panel._seek(self._time_at(x))

    def _drag_to(self, x):
        start, end = self.selection
        time = self._time_at(x)
        if self._drag_handle == "start":
            start = max(0, min(end - 1, time))
        else:
            end = min(self.panel.waveform_length, max(start + 1, time))
        self.set_selection(start, end)
        self.rangeChanged.emit(start, end)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.interactive and self.panel.waveform_length > 0:
            x = event.position().x()
            start, end = self.selection
            left = 8 + (self.width() - 16) * start / self.panel.waveform_length
            right = 8 + (self.width() - 16) * end / self.panel.waveform_length
            self._drag_handle = ("start" if abs(x - left) <= 10 and abs(x - left) <= abs(x - right)
                                 else "end" if abs(x - right) <= 10 else None)
            if self._drag_handle:
                self._drag_to(x)
            else:
                self._seek_at(x)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and self.interactive and self.panel.waveform_length > 0:
            if self._drag_handle:
                self._drag_to(event.position().x())
            else:
                self._seek_at(event.position().x())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_handle = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().base())
        color = color_from_hex(self.panel.editor.theme.secondary)
        tint = QColor(color)
        tint.setAlpha(35)
        painter.fillRect(self.rect(), tint)
        if self.message:
            painter.setPen(self.palette().text().color())
            painter.drawText(self.rect().adjusted(12, 12, -12, -12), Qt.AlignmentFlag.AlignCenter,
                             self.message)
            return
        rect = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        center = rect.center().y()
        path = QPainterPath()
        path.moveTo(rect.left(), center)
        last = max(1, len(self.peaks) - 1)
        for index, peak in enumerate(self.peaks):
            path.lineTo(rect.left() + rect.width() * index / last, center - peak * rect.height() / 2)
        for index in range(len(self.peaks) - 1, -1, -1):
            path.lineTo(rect.left() + rect.width() * index / last, center + self.peaks[index] * rect.height() / 2)
        path.closeSubpath()
        painter.setPen(QPen(color, 1))
        painter.setBrush(color)
        painter.drawPath(path)
        x = rect.left() + rect.width() * self.position
        painter.setPen(QPen(self.palette().text().color(), 1))
        painter.drawLine(int(x), int(rect.top()), int(x), int(rect.bottom()))
        length = self.panel.waveform_length
        if self.interactive and length > 0:
            start, end = self.selection
            left, right = rect.left() + rect.width() * start / length, rect.left() + rect.width() * end / length
            accent = color_from_hex(self.panel.editor.theme.accent)
            shade = QColor(accent)
            shade.setAlpha(75)
            painter.fillRect(QRectF(rect.left(), rect.top(), left - rect.left(), rect.height()), shade)
            painter.fillRect(QRectF(right, rect.top(), rect.right() - right, rect.height()), shade)
            painter.setPen(QPen(accent, 2))
            painter.setBrush(accent)
            for edge in (left, right):
                painter.drawLine(int(edge), int(rect.top()), int(edge), int(rect.bottom()))
                painter.drawEllipse(QRectF(edge - 5, rect.top() - 5, 10, 10))
                painter.drawEllipse(QRectF(edge - 5, rect.bottom() - 5, 10, 10))


class SoundsPanel(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self._selected = {}
        self._signature = self._source_key = None
        self._folder = None
        self._process = None
        self._clip = None
        self._pending = b""
        self._sample_index = 0
        # Finished waveforms by clip content, so reselecting a sound skips decoding.
        self._waveforms = OrderedDict()
        self._waveform_key = None
        self._sound_menu = None
        self._recording_dialog = None
        self.setAccessibleName("Sprite sounds editor")
        outer = QHBoxLayout(self)
        sidebar = QVBoxLayout()
        self.record_button = QPushButton("Record sound")
        self.record_button.setAccessibleName("Record a sound from your microphone into this sprite")
        self.record_button.clicked.connect(self._record_sound)
        self.add_button = QPushButton(IMPORT_SOUND)
        self.add_button.setAccessibleName("Import sound into this sprite")
        self.add_button.clicked.connect(editor.media.import_audio)
        self.browser = QListWidget()
        self.browser.setFixedWidth(140)
        self.browser.setIconSize(QSize(18, 16))
        self.browser.setAccessibleName("Sounds in selected sprite")
        self.browser.currentItemChanged.connect(self._selection_changed)
        self.browser.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.browser.customContextMenuRequested.connect(self._show_sound_menu)
        sidebar.addWidget(self.browser, 1)
        sidebar.addWidget(self.record_button)
        sidebar.addWidget(self.add_button)
        outer.addLayout(sidebar)
        main = QVBoxLayout()
        self.name = QLineEdit()
        self.name.setAccessibleName("Sound name")
        self.name.setMaxLength(255)
        self.name.editingFinished.connect(self._rename_sound)
        main.addWidget(self.name)
        self.waveform = SoundWaveform(self)
        self.loading_overlay = LoadingOverlay(self.waveform, "Loading waveform…")
        main.addWidget(self.waveform, 1)
        playback = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.setAccessibleName("Play or pause selected sound")
        self.play_button.clicked.connect(self._toggle_play)
        playback.addWidget(self.play_button)
        playback.addWidget(QLabel("Trim start"))
        self.trim = QSpinBox()
        self.trim.setSuffix(" ms")
        self.trim.setAccessibleName("Sound trim from source start in milliseconds")
        self.trim.setKeyboardTracking(False)
        self.trim.valueChanged.connect(lambda value: self._property("trim_ms", value))
        playback.addWidget(self.trim)
        playback.addWidget(QLabel("Volume"))
        self.volume = QSpinBox()
        self.volume.setRange(0, 200)
        self.volume.setSuffix("%")
        self.volume.setAccessibleName("Sound volume")
        self.volume.setKeyboardTracking(False)
        self.volume.valueChanged.connect(lambda value: self._property("volume", value))
        playback.addWidget(self.volume)
        playback.addStretch()
        self.time = QLabel("0.00 / 0.00 s")
        playback.addWidget(self.time)
        main.addLayout(playback)
        cropping = QHBoxLayout()
        self.crop_start, self.crop_end = add_sound_range_inputs(cropping, self._crop_controls_changed)
        self.crop_button = QPushButton("Crop")
        self.crop_button.setToolTip("Keep the selected range and remove audio outside it; Undo restores the original")
        self.crop_button.clicked.connect(self._crop_sound)
        cropping.addWidget(self.crop_button)
        self.reset_crop_button = QPushButton("Reset selection")
        self.reset_crop_button.clicked.connect(self._reset_selection)
        cropping.addWidget(self.reset_crop_button)
        cropping.addStretch()
        main.addLayout(cropping)
        self.waveform.rangeChanged.connect(self._set_selection)
        outer.addLayout(main, 1)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(self._position_changed)
        self.player.playbackStateChanged.connect(self._playback_state_changed)
        self.player.errorOccurred.connect(lambda error, message: self.editor.statusBar().showMessage(
            f"Sound preview: {message}", 8000))

    @property
    def sprite(self):
        return self.editor.project.active_track.sprite

    @property
    def waveform_length(self):
        return max(0, self._clip.duration_ms - self._clip.trim_ms) if self._clip else 0

    def refresh(self):
        sounds = self.sprite.sounds
        palette = self.browser.palette()
        colors = (palette.color(QPalette.ColorRole.Text),
                  palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text))
        signature = (self.sprite.id, tuple((s.id, s.name, s.duration_ms, s.trim_ms, s.volume, id(s.data)) for s in sounds),
                     tuple(color.rgba() for color in colors))
        self.waveform.update()
        if signature == self._signature:
            return
        self._signature = signature
        selected = self._selected.get(self.sprite.id)
        self.browser.blockSignals(True)
        self.browser.clear()
        icon = QIcon()
        source = accent_asset_pixmap("Sound.png", colors[0], self.browser.iconSize())
        if not source.isNull():
            # Selection keeps the normal text color rather than adopting the
            # palette's highlighted-text color or Qt's generated icon tint.
            for mode, color in ((QIcon.Mode.Normal, colors[0]), (QIcon.Mode.Active, colors[0]),
                                (QIcon.Mode.Selected, colors[0]), (QIcon.Mode.Disabled, colors[1])):
                pixmap = accent_asset_pixmap("Sound.png", color, self.browser.iconSize())
                icon.addPixmap(pixmap, mode)
        elif icon.isNull():
            icon = qt_standard_icon(self.browser, QStyle.StandardPixmap.SP_MediaVolume)
        for sound in sounds:
            item = QListWidgetItem(icon,
                                   f"{sound.name}\n{max(0, sound.duration_ms - sound.trim_ms) / 1000:.2f} s")
            item.setData(Qt.ItemDataRole.UserRole, sound.id)
            item.setToolTip(sound.name)
            self.browser.addItem(item)
            if sound.id == selected:
                self.browser.setCurrentItem(item)
        if self.browser.currentRow() < 0 and sounds:
            self.browser.setCurrentRow(0)
        self.browser.blockSignals(False)
        self._selection_changed()

    def select_sound(self, sound_id):
        for index in range(self.browser.count()):
            if self.browser.item(index).data(Qt.ItemDataRole.UserRole) == sound_id:
                self.browser.setCurrentRow(index)
                break

    def _selection_changed(self, *_):
        item = self.browser.currentItem()
        sound_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        self._selected[self.sprite.id] = sound_id
        clip = next((s for s in self.sprite.sounds if s.id == sound_id), None)
        key = (self.sprite.id, clip.id, id(clip.data), clip.trim_ms) if clip else None
        if key != self._source_key:
            self.dispose()
            self._source_key = key
            self._clip = clip
            self._reset_selection()
            self._load_source()
        else:
            self._clip = clip
        for widget in (self.name, self.play_button, self.trim, self.volume):
            widget.setEnabled(clip is not None)
        self.name.setText(clip.name if clip else "")
        for widget, value in ((self.trim, clip.trim_ms if clip else 0), (self.volume, clip.volume if clip else 100)):
            widget.blockSignals(True)
            if widget is self.trim:
                widget.setRange(0, max(clip.duration_ms, clip.trim_ms) if clip else 0)
            widget.setValue(value)
            widget.blockSignals(False)
        self.output.setVolume(clip.volume / 100 if clip else 1)
        self._position_changed(self.player.position())

    def _reset_selection(self):
        self._set_selection(0, self.waveform_length)

    def _set_selection(self, start, end):
        self.stop_preview()
        length = self.waveform_length
        update_sound_range_inputs(self.crop_start, self.crop_end, length, start, end)
        for control in (self.crop_start, self.crop_end):
            control.setEnabled(length > 0)
        self.waveform.set_selection(start, end)
        partial = length > 0 and (start > 0 or end < length)
        self.crop_button.setEnabled(partial)
        self.reset_crop_button.setEnabled(partial)

    def _crop_controls_changed(self, *_):
        self._set_selection(self.crop_start.value(), self.crop_end.value())

    def _crop_sound(self):
        clip, sprite = self._clip, self.sprite
        if clip is None or not self.crop_button.isEnabled():
            return
        start, end = self.waveform.selection
        self.stop_preview()
        self.editor.stop_playback()
        try:
            cropped = run_loading(self, "Cropping sound…", lambda: crop_audio(clip, clip.trim_ms + start, clip.trim_ms + end))
            if self.editor.project.audio_bytes - len(clip.data) + len(cropped.data) > MAX_PROJECT_AUDIO_BYTES:
                raise ValueError(f"Project embedded audio would exceed {size_text(MAX_PROJECT_AUDIO_BYTES)}")
            index = sprite.sounds.index(clip)
            sprite.sounds[index] = cropped
        except (OSError, ValueError) as error:
            show_error(self, "Sound", "cropped", error)
            return
        self.editor._sprite_edited()

    def _record_sound(self):
        from .sound_recording import RecordSoundDialog
        self.stop_preview()
        self.editor.stop_playback()
        sprite = self.sprite
        if len(sprite.sounds) >= MAX_SOUNDS:
            show_error(self, "Sound", "recorded", f"A sprite can contain at most {MAX_SOUNDS} sounds")
            return
        dialog = RecordSoundDialog(self.editor)
        self._recording_dialog = dialog
        try:
            if not dialog.exec():
                return
            clip = dialog.recorded_clip
            if clip is None:
                return
            names = {s.name for s in sprite.sounds}
            index = 1
            while f"Recording {index}" in names:
                index += 1
            clip.name = f"Recording {index}"
            try:
                self.editor.project.add_sound(sprite, clip)
            except ValueError as error:
                show_error(self, "Recording", "saved", error)
                return
            self._selected[sprite.id] = clip.id
            self.editor._sprite_edited()
        finally:
            self._recording_dialog = None
            dialog.dispose()
            dialog.deleteLater()

    def _load_source(self):
        clip = self._clip
        self.waveform.peaks = [0.0] * 1024
        self.waveform.message = "Add a sound to this sprite" if clip is None else "Loading waveform…"
        self.waveform.update()
        if clip is None:
            return
        self.loading_overlay.start()
        try:
            self._folder = tempfile.TemporaryDirectory(prefix="5graft-sound-preview-", ignore_cleanup_errors=True)
            suffix = {"audio/wav": ".wav", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/aac": ".aac"}[clip.media_type]
            path = Path(self._folder.name) / ("sound" + suffix)
            path.write_bytes(clip.data)
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            # The clip's bytes and trim determine its waveform.
            self._waveform_key = (clip.id, clip.media_type, clip.duration_ms, clip.trim_ms,
                                  len(clip.data), hash(clip.data))
            peaks = self._waveforms.get(self._waveform_key)
            if peaks is not None:
                self._waveforms.move_to_end(self._waveform_key)
                self.loading_overlay.hide()
                self.waveform.peaks = list(peaks)
                self.waveform.message = ""
                self.waveform.update()
                return
            self._pending, self._sample_index = b"", 0
            self._sample_count = max(1, (clip.duration_ms - clip.trim_ms) * 8)
            self._process = QProcess(self)
            self._process.readyReadStandardOutput.connect(self._read_samples)
            self._process.finished.connect(self._waveform_finished)
            self._process.errorOccurred.connect(lambda _: self._waveform_error())
            self._process.start(ffmpeg_executable(), ["-hide_banner", "-loglevel", "error", "-ss", str(clip.trim_ms / 1000),
                                "-i", str(path), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"])
        except (OSError, ValueError) as error:
            self.loading_overlay.hide()
            self.waveform.message = f"Waveform unavailable: {error}"
            self.waveform.update()

    def _read_samples(self):
        if self._process is None:
            return
        data = self._pending + bytes(self._process.readAllStandardOutput())
        length = len(data) // 2 * 2
        self._pending = data[length:]
        samples = array("h")
        samples.frombytes(data[:length])
        if sys.byteorder != "little":
            samples.byteswap()
        add_waveform_peaks(self.waveform.peaks, samples, self._sample_index, self._sample_count)
        self._sample_index += len(samples)
        self.waveform.message = ""
        self.waveform.update()

    def _waveform_finished(self, code, status):
        self.loading_overlay.hide()
        self._read_samples()
        self.waveform.message = "" if code == 0 else "Waveform could not be decoded"
        self.waveform.update()
        if code == 0 and status == QProcess.ExitStatus.NormalExit and self._waveform_key is not None:
            self._waveforms[self._waveform_key] = list(self.waveform.peaks)
            while len(self._waveforms) > WAVEFORM_CACHE_SIZE:
                self._waveforms.popitem(last=False)

    def _waveform_error(self):
        self.loading_overlay.hide()
        self.waveform.message = "Waveform could not be decoded"
        self.waveform.update()

    def _toggle_play(self):
        if self._clip:
            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()
                return
            self.editor.stop_playback()
            start, end = self.waveform.selection
            if self.player.position() < self._clip.trim_ms + start or self.player.position() >= self._clip.trim_ms + end:
                self.player.setPosition(self._clip.trim_ms + start)
            self.player.play()

    def _playback_state_changed(self, state):
        self.refresh_play_icon()

    def refresh_play_icon(self):
        if self._recording_dialog is not None:
            self._recording_dialog.refresh_appearance()
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        pixmap = accent_asset_pixmap("Pause.png" if playing else "Play.png",
                                     color_from_hex(self.editor.theme.accent), 16)
        icon = QIcon(pixmap)
        self.play_button.setIcon(icon)
        self.play_button.setIconSize(QSize(16, 16))
        self.play_button.setText(("Pause" if playing else "Play") if icon.isNull() else "")
        self.play_button.setAccessibleName(f"{'Pause' if playing else 'Play'} selected sound")
        self.play_button.setFixedWidth(self.play_button.sizeHint().width() * 2)

    def _seek(self, value):
        if self._clip:
            start, end = self.waveform.selection
            self.player.setPosition(self._clip.trim_ms + max(start, min(end, value)))

    def _position_changed(self, position):
        if (self._clip and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                and position >= self._clip.trim_ms + self.waveform.selection[1]):
            self.player.pause()
            self.player.setPosition(self._clip.trim_ms + self.waveform.selection[0])
            position = self._clip.trim_ms + self.waveform.selection[0]
        length = max(0, self._clip.duration_ms - self._clip.trim_ms) if self._clip else 0
        local = max(0, min(length, position - self._clip.trim_ms)) if self._clip else 0
        self.time.setText(f"{local / 1000:.2f} / {length / 1000:.2f} s")
        self.waveform.position = local / length if length else 0
        self.waveform.update()

    def stop_preview(self):
        self.player.stop()

    def _rename_sound(self):
        name = self.name.text().strip()
        if self._clip and name and name != self._clip.name:
            self._clip.name = name
            self.editor._sprite_edited()
        elif self._clip:
            self.name.setText(self._clip.name)

    def _property(self, field, value):
        if self._clip and getattr(self._clip, field) != value:
            self.stop_preview()
            self.editor.stop_playback()
            setattr(self._clip, field, value)
            self.editor._sprite_edited()

    def _delete_sound(self):
        if self._clip:
            try:
                self.sprite.delete_sound(self._clip.id)
            except ValueError as error:
                show_error(self, "Sound", "deleted", error)
                return
            self.editor.stop_playback()
            self.editor._sprite_edited()

    def _duplicate_sound(self):
        if self._clip is None:
            return
        source = self._clip
        name = (source.name[:250] + " copy") if len(source.name) > 250 else source.name + " copy"
        duplicate = replace(source, id=new_id(), name=name)
        try:
            self.editor.project.add_sound(self.sprite, duplicate)
        except ValueError as error:
            show_error(self, "Sound", "duplicated", error)
            return
        self.sprite.sounds.insert(self.sprite.sounds.index(source) + 1, self.sprite.sounds.pop())
        self._selected[self.sprite.id] = duplicate.id
        self.editor._sprite_edited()

    def _show_sound_menu(self, point):
        item = self.browser.itemAt(point)
        if item is None:
            return
        self.browser.setCurrentItem(item)
        menu = QMenu(self)
        duplicate = menu.addAction("Duplicate sound")
        delete = menu.addAction("Delete sound")
        duplicate.triggered.connect(self._duplicate_sound)
        delete.triggered.connect(self._delete_sound)
        menu.aboutToHide.connect(menu.deleteLater)
        self._sound_menu = menu
        menu.popup(self.browser.viewport().mapToGlobal(point))

    def dispose(self):
        self.loading_overlay.hide()
        self.stop_preview()
        self.player.setSource(QUrl())
        if self._process is not None:
            self._process.blockSignals(True)
            self._process.kill()
            self._process.waitForFinished(1000)
            self._process.deleteLater()
            self._process = None
        if self._folder is not None:
            self._folder.cleanup()
            self._folder = None
        self._source_key = None
