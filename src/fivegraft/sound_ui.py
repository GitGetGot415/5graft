"""Sprite-owned sound browser, asynchronous waveform, and local preview."""

from array import array
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QProcess, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSlider, QSpinBox, QStyle, QVBoxLayout, QWidget)

from .media_io import ffmpeg_executable


class SoundWaveform(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.peaks = [0.0] * 1024
        self.message = "Add a sound to this sprite"
        self.position = 0.0
        self.setMinimumSize(180, 160)
        self.setAccessibleName("Selected sound waveform")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().base())
        color = QColor(self.panel.editor.settings.block_colors["Sound"])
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
        for index, peak in enumerate(self.peaks):
            path.lineTo(rect.left() + rect.width() * index / 1023, center - peak * rect.height() / 2)
        for index in range(1023, -1, -1):
            path.lineTo(rect.left() + rect.width() * index / 1023, center + self.peaks[index] * rect.height() / 2)
        path.closeSubpath()
        painter.setPen(QPen(color, 1))
        painter.setBrush(color)
        painter.drawPath(path)
        x = rect.left() + rect.width() * self.position
        painter.setPen(QPen(self.palette().text().color(), 1))
        painter.drawLine(int(x), int(rect.top()), int(x), int(rect.bottom()))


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
        self.setAccessibleName("Sprite sounds editor")
        outer = QHBoxLayout(self)
        sidebar = QVBoxLayout()
        self.add_button = QPushButton("Add sound")
        self.add_button.setAccessibleName("Import sound into this sprite")
        self.add_button.clicked.connect(editor.import_audio)
        sidebar.addWidget(self.add_button)
        self.browser = QListWidget()
        self.browser.setFixedWidth(140)
        self.browser.setAccessibleName("Sounds in selected sprite")
        self.browser.currentItemChanged.connect(self._selection_changed)
        sidebar.addWidget(self.browser, 1)
        self.delete_button = QPushButton("Delete sound")
        self.delete_button.clicked.connect(self._delete_sound)
        sidebar.addWidget(self.delete_button)
        outer.addLayout(sidebar)
        main = QVBoxLayout()
        self.name = QLineEdit()
        self.name.setAccessibleName("Sound name")
        self.name.setMaxLength(255)
        self.name.editingFinished.connect(self._rename_sound)
        main.addWidget(self.name)
        self.waveform = SoundWaveform(self)
        main.addWidget(self.waveform, 1)
        playback = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.setAccessibleName("Preview selected sound")
        self.play_button.clicked.connect(self._play)
        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self.stop_preview)
        playback.addWidget(self.play_button)
        playback.addWidget(self.stop_button)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("Sound preview position")
        self.seek.sliderMoved.connect(self._seek)
        playback.addWidget(self.seek, 1)
        self.time = QLabel("0.00 / 0.00 s")
        playback.addWidget(self.time)
        main.addLayout(playback)
        properties = QHBoxLayout()
        properties.addWidget(QLabel("Trim start"))
        self.trim = QSpinBox()
        self.trim.setSuffix(" ms")
        self.trim.setAccessibleName("Sound trim from source start in milliseconds")
        self.trim.setKeyboardTracking(False)
        self.trim.valueChanged.connect(lambda value: self._property("trim_ms", value))
        properties.addWidget(self.trim)
        properties.addWidget(QLabel("Volume"))
        self.volume = QSpinBox()
        self.volume.setRange(0, 200)
        self.volume.setSuffix("%")
        self.volume.setAccessibleName("Sound volume")
        self.volume.setKeyboardTracking(False)
        self.volume.valueChanged.connect(lambda value: self._property("volume", value))
        properties.addWidget(self.volume)
        properties.addStretch()
        main.addLayout(properties)
        self.help = QLabel("Add sounds here, then use Sound blocks in Code to play them.")
        self.help.setWordWrap(True)
        main.addWidget(self.help)
        outer.addLayout(main, 1)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(self._position_changed)
        self.player.errorOccurred.connect(lambda error, message: self.editor.statusBar().showMessage(
            f"Sound preview: {message}", 8000))

    @property
    def sprite(self):
        return self.editor.project.active_track.sprite

    def refresh(self):
        sounds = self.sprite.sounds
        signature = (self.sprite.id, tuple((s.id, s.name, s.duration_ms, s.trim_ms, s.volume, id(s.data)) for s in sounds))
        self.waveform.update()
        if signature == self._signature:
            return
        self._signature = signature
        selected = self._selected.get(self.sprite.id)
        self.browser.blockSignals(True)
        self.browser.clear()
        for sound in sounds:
            item = QListWidgetItem(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaVolume),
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
            self._load_source()
        else:
            self._clip = clip
        for widget in (self.name, self.play_button, self.stop_button, self.seek, self.trim, self.volume, self.delete_button):
            widget.setEnabled(clip is not None)
        self.name.setText(clip.name if clip else "")
        for widget, value in ((self.trim, clip.trim_ms if clip else 0), (self.volume, clip.volume if clip else 100)):
            widget.blockSignals(True)
            if widget is self.trim:
                widget.setRange(0, max(clip.duration_ms, clip.trim_ms) if clip else 0)
            widget.setValue(value)
            widget.blockSignals(False)
        self.output.setVolume(clip.volume / 100 if clip else 1)
        self.seek.setRange(0, max(0, clip.duration_ms - clip.trim_ms) if clip else 0)
        self._position_changed(self.player.position())

    def _load_source(self):
        clip = self._clip
        self.waveform.peaks = [0.0] * 1024
        self.waveform.message = "Add a sound to this sprite" if clip is None else "Loading waveform…"
        self.waveform.update()
        if clip is None:
            return
        try:
            self._folder = tempfile.TemporaryDirectory(prefix="5graft-sound-preview-", ignore_cleanup_errors=True)
            suffix = {"audio/wav": ".wav", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/aac": ".aac"}[clip.media_type]
            path = Path(self._folder.name) / ("sound" + suffix)
            path.write_bytes(clip.data)
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self._pending, self._sample_index = b"", 0
            self._sample_count = max(1, (clip.duration_ms - clip.trim_ms) * 8)
            self._process = QProcess(self)
            self._process.readyReadStandardOutput.connect(self._read_samples)
            self._process.finished.connect(self._waveform_finished)
            self._process.errorOccurred.connect(lambda _: self._waveform_error())
            self._process.start(ffmpeg_executable(), ["-hide_banner", "-loglevel", "error", "-ss", str(clip.trim_ms / 1000),
                                "-i", str(path), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"])
        except (OSError, ValueError) as error:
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
        for sample in samples:
            index = min(1023, self._sample_index * 1024 // self._sample_count)
            self.waveform.peaks[index] = max(self.waveform.peaks[index], abs(sample) / 32768)
            self._sample_index += 1
        self.waveform.message = ""
        self.waveform.update()

    def _waveform_finished(self, code, status):
        self._read_samples()
        self.waveform.message = "" if code == 0 else "Waveform could not be decoded"
        self.waveform.update()

    def _waveform_error(self):
        self.waveform.message = "Waveform could not be decoded"
        self.waveform.update()

    def _play(self):
        if self._clip:
            self.editor.stop_playback()
            if self.player.position() < self._clip.trim_ms or self.player.position() >= self._clip.duration_ms:
                self.player.setPosition(self._clip.trim_ms)
            self.player.play()

    def _seek(self, value):
        if self._clip:
            self.player.setPosition(self._clip.trim_ms + value)

    def _position_changed(self, position):
        length = max(0, self._clip.duration_ms - self._clip.trim_ms) if self._clip else 0
        local = max(0, min(length, position - self._clip.trim_ms)) if self._clip else 0
        if not self.seek.isSliderDown():
            self.seek.setValue(local)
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
                QMessageBox.warning(self, "Cannot delete sound", str(error))
                return
            self.editor.stop_playback()
            self.editor._sprite_edited()

    def dispose(self):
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
