"""Microphone recording dialog with live waveform and a crop/preview review step."""

from array import array
from pathlib import Path
import sys
import tempfile
from threading import Event

from PySide6.QtCore import (QCoreApplication, QEvent, QMicrophonePermission, QObject, QRectF, QSize, Qt,
                            QThreadPool, QTimer, QUrl, Signal, Slot)
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioOutput, QAudioSource, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QPushButton, QVBoxLayout, QWidget)

from .animation import MAX_AUDIO_BYTES
from .appearance import color_from_hex
from .audio_capture import pcm16, recording_clip, recording_peaks
from .media_io import crop_audio
from .project import MAX_PROJECT_AUDIO_BYTES
from .resources import accent_asset_pixmap
from .sound_ui import SoundWaveform, add_sound_range_inputs, update_sound_range_inputs


PREVIEW_CLEANUP_ATTEMPTS = 40
PREVIEW_CLEANUP_INTERVAL_MS = 50


def discard_preview_folder(folder, attempts=PREVIEW_CLEANUP_ATTEMPTS):
    """Delete a take's preview folder, retrying while the media player still holds its WAV.

    QMediaPlayer opens and releases files on its own thread, so on Windows the
    file can stay locked for a moment after setSource(QUrl()). Retries belong to
    the application, so they continue after the dialog closes.
    """
    folder.cleanup()  # Ignores errors; a locked file leaves the folder in place.
    app = QCoreApplication.instance()
    if attempts <= 1 or app is None or not Path(folder.name).exists():
        return
    QTimer.singleShot(PREVIEW_CLEANUP_INTERVAL_MS, app, lambda: discard_preview_folder(folder, attempts - 1))


class _RecordingPreparation(QObject):
    finished = Signal(object, object)

    def __init__(self, pcm, rate, channels):
        super().__init__()
        self._pcm, self._rate, self._channels = pcm, rate, channels
        self.cancelled = Event()

    def run(self):
        folder = None
        try:
            if self.cancelled.is_set():
                return
            clip = recording_clip(self._pcm, self._rate, self._channels)
            peaks = recording_peaks(self._pcm, cancelled=self.cancelled.is_set)
            if peaks is None or self.cancelled.is_set():
                return
            folder = tempfile.TemporaryDirectory(prefix="5graft-recording-", ignore_cleanup_errors=True)
            (Path(folder.name) / "recording.wav").write_bytes(clip.data)
            if self.cancelled.is_set():
                return
        except (OSError, ValueError) as error:
            result = str(error)
        else:
            result = clip, peaks, folder
            folder = None  # The result owns the preview directory from here.
        finally:
            self._pcm = None
            if folder is not None:
                folder.cleanup()
        self.finished.emit(self, result)


class InputLevel(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.level = 0
        self.setFixedWidth(28)
        self.setAccessibleName("Microphone input level")

    def paintEvent(self, event):
        painter = QPainter(self)
        color = color_from_hex(self.dialog.editor.theme.accent)
        for index in range(20):
            bar = QColor(color)
            bar.setAlpha(255 if self.level * 20 > index else 45)
            painter.fillRect(QRectF(4, self.height() - (index + 1) * self.height() / 20 + 2,
                                    20, max(1, self.height() / 20 - 4)), bar)


class RecordSoundDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("Record sound")
        self.setMinimumSize(560, 390)
        self.resize(720, 440)
        self._state = "ready"
        self._closed = self._permission_pending = False
        self._audio = self._io = self._format = None
        self._folder = self._clip = None
        self._preparation = None
        self.recorded_clip = None
        self._pcm = bytearray()
        self._pending = b""
        self._live_peaks = []
        self._limit_reached = False
        remaining = MAX_PROJECT_AUDIO_BYTES - editor.project.audio_bytes
        self._max_pcm = max(0, min(MAX_AUDIO_BYTES, remaining) - 44)
        layout = QVBoxLayout(self)
        microphone = QHBoxLayout()
        microphone.addWidget(QLabel("Microphone"))
        self.microphone = QComboBox()
        self.microphone.setAccessibleName("Recording microphone")
        microphone.addWidget(self.microphone, 1)
        layout.addLayout(microphone)
        self.devices = QMediaDevices(self)
        self.devices.audioInputsChanged.connect(self._refresh_devices)
        self._refresh_devices()
        display = QHBoxLayout()
        self.meter = InputLevel(self)
        display.addWidget(self.meter)
        self.waveform = SoundWaveform(self)
        self.waveform.interactive = False
        self.waveform.message = "Begin recording by clicking Record below"
        self.waveform.rangeChanged.connect(self._set_selection)
        display.addWidget(self.waveform, 1)
        layout.addLayout(display, 1)
        self.status = QLabel("Ready to record")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.status)
        selection = QHBoxLayout()
        self.selection_widget = QWidget()
        self.selection_widget.setLayout(selection)
        self.crop_start, self.crop_end = add_sound_range_inputs(selection, self._selection_controls_changed)
        self.reset_button = QPushButton("Reset selection")
        self.reset_button.clicked.connect(lambda: self._set_selection(0, self.waveform_length))
        selection.addWidget(self.reset_button)
        layout.addWidget(self.selection_widget)
        action = QHBoxLayout()
        action.addStretch()
        self.record_button = QPushButton("Record")
        self.record_button.setAccessibleName("Start microphone recording")
        self.record_button.clicked.connect(self._record_clicked)
        action.addWidget(self.record_button)
        self.play_button = QPushButton("Play")
        self.play_button.setAccessibleName("Play or pause recording selection")
        self.play_button.clicked.connect(self._toggle_play)
        action.addWidget(self.play_button)
        action.addStretch()
        layout.addLayout(action)
        footer = QHBoxLayout()
        self.rerecord_button = QPushButton("Re-record")
        self.rerecord_button.setToolTip("Discard this take and return to the Record screen")
        self.rerecord_button.clicked.connect(self._rerecord)
        footer.addWidget(self.rerecord_button)
        footer.addStretch()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)
        footer.addWidget(self.buttons)
        layout.addLayout(footer)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(self._position_changed)
        self.player.playbackStateChanged.connect(lambda _: self._refresh_icons())
        self.player.errorOccurred.connect(lambda _, message: self.status.setText(f"Playback unavailable: {message}"))
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self._update_state()

    @property
    def waveform_length(self):
        if self._clip is not None:
            return self._clip.duration_ms
        if self._format is not None:
            return len(self._pcm) // (self._format.channelCount() * 2) * 1000 // self._format.sampleRate()
        return 0

    def _refresh_devices(self):
        if self._state == "recording":
            return
        selected = self.microphone.currentData()
        selected_id = selected.id() if selected is not None else QMediaDevices.defaultAudioInput().id()
        self.microphone.clear()
        for device in QMediaDevices.audioInputs():
            self.microphone.addItem(device.description(), device)
            if device.id() == selected_id:
                self.microphone.setCurrentIndex(self.microphone.count() - 1)

    def _record_clicked(self):
        if self._state == "recording":
            self._stop_capture()
            return
        if self._state != "ready" or self._permission_pending:
            return
        app = QApplication.instance()
        permission = QMicrophonePermission()
        status = app.checkPermission(permission)
        if status == Qt.PermissionStatus.Undetermined:
            self._permission_pending = True
            self.record_button.setEnabled(False)
            app.requestPermission(permission, self, self._permission_result)
        elif status == Qt.PermissionStatus.Denied:
            self.status.setText("Microphone access is denied. Enable it in your system settings to record.")
        else:
            self._start_capture()

    def _permission_result(self, permission):
        self._permission_pending = False
        if self._closed:
            return
        self.record_button.setEnabled(True)
        if permission.status() == Qt.PermissionStatus.Granted:
            self._start_capture()
        else:
            self.status.setText("Microphone access is denied. Enable it in your system settings to record.")

    def _start_capture(self):
        device = self.microphone.currentData()
        if device is None or device.isNull():
            self.status.setText("No microphone is available. Connect one, then click Record.")
            return
        if self._max_pcm < 2:
            self.status.setText("The project has no space for another recording.")
            return
        format = QAudioFormat()
        format.setSampleRate(48000)
        format.setChannelCount(1)
        format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(format):
            format = device.preferredFormat()
        if not format.isValid() or format.sampleFormat() == QAudioFormat.SampleFormat.Unknown:
            self.status.setText("This microphone does not provide a supported audio format.")
            return
        self._format = format
        self._pcm.clear()
        self._pending = b""
        self._live_peaks = []
        self._limit_reached = False
        self._state = "recording"
        self.waveform.message = ""
        self.waveform.peaks = [0.0, 0.0]
        self.status.setText("Recording… 0.00 s")
        self._update_state()
        self._audio = QAudioSource(device, format, self)
        audio = self._audio
        audio.stateChanged.connect(lambda state: self._source_state(audio, state))
        self._io = audio.start()
        if self._io is None or audio.error() != QAudio.Error.NoError:
            self._capture_error(audio)
            return
        self._io.readyRead.connect(self._drain)
        self.timer.start()

    def _source_state(self, source, state):
        if source is self._audio and state == QAudio.State.StoppedState and source.error() != QAudio.Error.NoError:
            QTimer.singleShot(0, lambda: self._capture_error(source))

    def _capture_error(self, source):
        if source is not self._audio:
            return
        self._stop_capture(microphone_error="Recording stopped because the microphone could not be read. "
                                            "Check its connection and access settings.")

    def _drain(self):
        if self._io is None or self._audio is None or self._audio.state() == QAudio.State.StoppedState:
            return
        data = self._pending + bytes(self._io.readAll())
        frame_size = self._format.bytesPerFrame()
        length = len(data) // frame_size * frame_size
        self._pending = data[length:]
        if not length:
            return
        chunk = pcm16(data[:length], self._format.sampleFormat().name)
        available = max(0, self._max_pcm - len(self._pcm))
        available = available // (2 * self._format.channelCount()) * (2 * self._format.channelCount())
        if len(chunk) > available:
            chunk = chunk[:available]
            if not self._limit_reached:
                self._limit_reached = True
                source = self._audio
                QTimer.singleShot(0, lambda: self._stop_capture() if source is self._audio else None)
        self._pcm.extend(chunk)
        samples = array("h")
        samples.frombytes(chunk)
        if sys.byteorder != "little":
            samples.byteswap()
        level = max((abs(sample) / 32768 for sample in samples), default=0)
        self.meter.level = level
        self.meter.update()
        self._live_peaks.append(level)
        if len(self._live_peaks) > 2048:
            self._live_peaks = [max(self._live_peaks[i:i + 2]) for i in range(0, len(self._live_peaks), 2)]
        self.waveform.peaks = self._live_peaks
        self.waveform.update()

    def _tick(self):
        if self._state != "recording":
            return
        self._drain()
        self.status.setText(f"Recording… {self.waveform_length / 1000:.2f} s")

    def _release_microphone(self):
        self.timer.stop()
        self._io = None
        if self._audio is not None:
            self._audio.blockSignals(True)
            self._audio.stop()
            self._audio.deleteLater()
            self._audio = None
        self.meter.level = 0
        self.meter.update()

    def _stop_capture(self, *, microphone_error=None):
        if self._state != "recording":
            return
        self._drain()
        self._release_microphone()
        self._microphone_error = microphone_error
        self._state = "preparing"
        self.status.setText("Preparing recording…")
        self._update_state()
        pcm, self._pcm = self._pcm, bytearray()
        preparation = _RecordingPreparation(pcm, self._format.sampleRate(), self._format.channelCount())
        self._preparation = preparation
        preparation.finished.connect(self._preparation_finished, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(preparation.run)

    @Slot(object, object)
    def _preparation_finished(self, preparation, result):
        if self._preparation is not preparation:
            if not isinstance(result, str):
                _, _, folder = result
                folder.cleanup()
            return
        self._preparation = None
        if isinstance(result, str):
            message = self._microphone_error or result
            self._rerecord()
            self.status.setText(message)
            return
        clip, peaks, folder = result
        self._clip, self._folder = clip, folder
        self._state = "review"
        self.waveform.peaks = peaks
        self.waveform.message = ""
        self.waveform.interactive = True
        self._set_selection(0, clip.duration_ms)
        self.player.setSource(QUrl.fromLocalFile(str(Path(folder.name) / "recording.wav")))
        self.status.setText(self._microphone_error or (
            "Recording limit reached; trim, play, or save this take." if self._limit_reached
            else "Drag the handles to trim, then Play, Save, or Re-record."))
        self._update_state()

    def _set_selection(self, start, end):
        self.player.stop()
        update_sound_range_inputs(self.crop_start, self.crop_end, self.waveform_length, start, end)
        self.waveform.set_selection(start, end)
        self.reset_button.setEnabled((start, end) != (0, self.waveform_length))

    def _selection_controls_changed(self, *_):
        self._set_selection(self.crop_start.value(), self.crop_end.value())

    def _toggle_play(self):
        if self._state != "review":
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            start, end = self.waveform.selection
            if not start <= self.player.position() < end:
                self.player.setPosition(start)
            self.player.play()

    def _seek(self, position):
        if self._state == "review":
            start, end = self.waveform.selection
            self.player.setPosition(max(start, min(end, position)))

    def _position_changed(self, position):
        if self._state != "review":
            return
        start, end = self.waveform.selection
        if position >= end and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            self.player.setPosition(start)
            position = start
        self.waveform.position = position / max(1, self.waveform_length)
        self.waveform.update()

    def _save(self):
        if self._state != "review":
            return
        start, end = self.waveform.selection
        try:
            self.recorded_clip = (self._clip if (start, end) == (0, self._clip.duration_ms)
                                  else crop_audio(self._clip, start, end))
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.accept()

    def _rerecord(self):
        self.dispose()
        self._clip = self.recorded_clip = self._format = None
        self._pcm.clear()
        self._pending = b""
        self._live_peaks = []
        self._state = "ready"
        self.waveform.interactive = False
        self.waveform.peaks = [0.0, 0.0]
        self.waveform.position = 0
        self.waveform.message = "Begin recording by clicking Record below"
        self.status.setText("Ready to record")
        self._refresh_devices()
        self._update_state()

    def _update_state(self):
        review = self._state == "review"
        self.selection_widget.setVisible(review)
        self.play_button.setVisible(review)
        self.rerecord_button.setVisible(review)
        self.record_button.setVisible(self._state in ("ready", "recording"))
        self.microphone.setEnabled(self._state == "ready")
        self.save_button.setEnabled(review)
        # Enter must never save an unfinished recording or begin a new take implicitly.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)
        self._refresh_icons()
        self.waveform.update()

    def _refresh_icons(self):
        recording = self._state == "recording"
        self.record_button.setText("Stop recording" if recording else "Record")
        self.record_button.setAccessibleName("Stop microphone recording" if recording else "Start microphone recording")
        icon = QPixmap(32, 32)
        icon.fill(Qt.GlobalColor.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color_from_hex(self.editor.theme.accent))
        if recording:
            painter.drawRoundedRect(QRectF(4, 4, 24, 24), 3, 3)
        else:
            painter.drawEllipse(QRectF(3, 3, 26, 26))
        painter.end()
        self.record_button.setIcon(QIcon(icon))
        self.record_button.setIconSize(QSize(32, 32))
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText("Pause" if playing else "Play")
        self.play_button.setIcon(QIcon(accent_asset_pixmap("Pause.png" if playing else "Play.png",
                                                         color_from_hex(self.editor.theme.accent), 24)))
        self.play_button.setIconSize(QSize(24, 24))

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, "player") and event.type() in (QEvent.Type.PaletteChange,
                QEvent.Type.ApplicationPaletteChange, QEvent.Type.FontChange):
            self.refresh_appearance()

    def refresh_appearance(self):
        self._refresh_icons()
        self.waveform.update()
        self.meter.update()

    def done(self, result):
        self._closed = True
        self.dispose()
        super().done(result)

    def dispose(self):
        self._release_microphone()
        if self._preparation is not None:
            self._preparation.cancelled.set()
            self._preparation = None
        self.player.stop()
        self.player.setSource(QUrl())
        if self._folder is not None:
            discard_preview_folder(self._folder)
            self._folder = None
