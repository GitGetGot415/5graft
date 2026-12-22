from io import BytesIO
from pathlib import Path
from qt_helpers import flush
from threading import Event
from unittest.mock import MagicMock, patch
import sys
import tempfile
import wave

import pytest
from PySide6.QtCore import QByteArray, QDeadlineTimer, QObject, QPoint, Qt, QThreadPool, QTimer, Signal
from PySide6.QtMultimedia import QAudio, QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from fivegraft.animation import AudioClip, new_id
from fivegraft.audio_capture import recording_clip
from fivegraft.code import make_block
from fivegraft.media_io import crop_audio
from fivegraft.project_io import load_project, save_project
from fivegraft.sound_recording import PREVIEW_CLEANUP_ATTEMPTS, PREVIEW_CLEANUP_INTERVAL_MS, RecordSoundDialog, discard_preview_folder
from test_code_ui import window, reset
from test_sound_runtime import add_stack
from test_sound_ui import wav_file


class InputDevice(QObject):
    readyRead = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.data = bytearray()

    def feed(self, data):
        self.data.extend(data)
        self.readyRead.emit()

    def readAll(self):
        data = bytes(self.data)
        self.data.clear()
        return data


class Microphone(QObject):
    stateChanged = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.device = InputDevice(self)
        self.stopped = False

    def start(self):
        return self.device

    def state(self):
        return QAudio.State.StoppedState if self.stopped else QAudio.State.ActiveState

    def error(self):
        return QAudio.Error.NoError

    def stop(self):
        self.stopped = True


@pytest.fixture
def recorder(window):
    device = MagicMock()
    device.id.return_value = QByteArray(b"test")
    device.description.return_value = "Test microphone"
    device.isNull.return_value = False
    device.isFormatSupported.return_value = True
    with patch("fivegraft.sound_recording.QMediaDevices") as devices, \
            patch("fivegraft.sound_recording.QApplication") as app, \
            patch("fivegraft.sound_recording.QAudioSource", side_effect=lambda device, format, parent: Microphone(parent)) as sources:
        devices.audioInputs.return_value = [device]
        devices.defaultAudioInput.return_value = device
        app.instance.return_value.checkPermission.return_value = Qt.PermissionStatus.Granted
        dialog = RecordSoundDialog(window)
        dialog.show()
        flush()
        yield dialog, sources
        dialog.reject()
        dialog.deleteLater()
        flush()


def wait_for_preparation(dialog):
    deadline = QDeadlineTimer(5000)
    while dialog._state == "preparing" and not deadline.hasExpired():
        QTest.qWait(10)
    assert dialog._state != "preparing"


def wait_until_removed(path):
    # The media player may release the preview WAV a moment after Re-record.
    deadline = QDeadlineTimer(PREVIEW_CLEANUP_ATTEMPTS * PREVIEW_CLEANUP_INTERVAL_MS + 1000)
    while Path(path).exists() and not deadline.hasExpired():
        QTest.qWait(10)
    return not Path(path).exists()


def test_record_stop_trim_preview_rerecord_waits_for_next_record_click_and_save(recorder):
    dialog, sources = recorder
    assert dialog._state == "ready"
    assert not dialog.save_button.isEnabled()
    assert not sources.called
    dialog.record_button.click()
    source = dialog._audio
    assert dialog._state == "recording"
    # Preserve frames split across incoming buffers.
    pcm = b"\x00\x40" * 48000
    source.device.feed(pcm[:1])
    source.device.feed(pcm[1:])
    assert dialog.waveform_length == 1000
    assert max(dialog.waveform.peaks) == .5
    dialog.record_button.click()
    assert source.stopped
    assert dialog._audio is None and not dialog.timer.isActive()
    assert dialog._state == "preparing" and not dialog.save_button.isEnabled()
    wait_for_preparation(dialog)
    assert dialog._state == "review" and dialog.save_button.isEnabled()
    assert dialog.waveform.peaks == [.5] * 1024
    folder = dialog._folder.name
    dialog._set_selection(100, 700)
    with patch.object(dialog.player, "position", return_value=0), \
            patch.object(dialog.player, "setPosition") as seek, patch.object(dialog.player, "play") as play:
        dialog.play_button.click()
        seek.assert_called_once_with(100)
        play.assert_called_once()
    with patch.object(dialog.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
            patch.object(dialog.player, "pause") as pause, patch.object(dialog.player, "setPosition") as seek:
        dialog._position_changed(700)
        pause.assert_called_once()
        seek.assert_called_once_with(100)
    dialog.rerecord_button.click()
    assert dialog._state == "ready" and dialog._clip is None
    assert not dialog.save_button.isEnabled()
    assert sources.call_count == 1  # Re-record never opens the mic by itself.
    assert wait_until_removed(folder)
    dialog.record_button.click()
    assert sources.call_count == 2
    dialog._audio.device.feed(pcm)
    dialog.record_button.click()
    wait_for_preparation(dialog)
    dialog._set_selection(250, 500)
    dialog.save_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    clip = dialog.recorded_clip
    assert clip.duration_ms == 250
    with wave.open(BytesIO(clip.data), "rb") as audio:
        assert audio.getnframes() == 12000
        assert audio.readframes(12000) == pcm[24000:48000]


def test_preview_folder_is_removed_once_its_file_is_released(tmp_path):
    folder = tempfile.TemporaryDirectory(dir=tmp_path, ignore_cleanup_errors=True)
    preview = Path(folder.name) / "recording.wav"
    preview.write_bytes(b"take")
    # Python opens files without delete sharing, as a media player can on Windows.
    with preview.open("rb"):
        discard_preview_folder(folder)
        if sys.platform == "win32":
            QTest.qWait(PREVIEW_CLEANUP_INTERVAL_MS * 3)
            assert preview.exists()
    assert wait_until_removed(folder.name)


def test_preview_folder_cleanup_stops_retrying(tmp_path):
    folder = MagicMock()
    folder.name = str(tmp_path)  # Never removed, as if the file stayed locked.
    discard_preview_folder(folder, attempts=3)
    QTest.qWait(PREVIEW_CLEANUP_INTERVAL_MS * 8)
    assert folder.cleanup.call_count == 3


def test_cancel_releases_active_microphone_and_empty_take_returns_to_ready(recorder):
    dialog, sources = recorder
    dialog.record_button.click()
    source = dialog._audio
    dialog.record_button.click()
    wait_for_preparation(dialog)
    assert dialog._state == "ready" and not dialog.save_button.isEnabled()
    assert source.stopped
    dialog.record_button.click()
    source = dialog._audio
    dialog.reject()
    assert source.stopped and dialog._audio is None
    assert not dialog.timer.isActive()
    assert dialog.recorded_clip is None


@pytest.mark.parametrize("preview_finished", [False, True])
def test_cancel_during_preparation_discards_the_take(recorder, preview_finished):
    dialog, _ = recorder
    file_written, finish_write = Event(), Event()
    preview_paths = []
    write_bytes = Path.write_bytes

    def hold_preview_write(path, data):
        preview_paths.append(path)
        written = write_bytes(path, data)
        file_written.set()
        if not finish_write.wait(5):
            raise OSError("Preview write timed out in test")
        return written

    dialog.record_button.click()
    source = dialog._audio
    source.device.feed(b"\x00\x40" * 4800)
    with patch.object(Path, "write_bytes", hold_preview_write):
        try:
            dialog.record_button.click()
            assert source.stopped and not dialog.timer.isActive()
            assert file_written.wait(5)
            assert dialog._state == "preparing" and not dialog.save_button.isEnabled()
            assert not dialog.waveform.interactive
            assert preview_paths[0].is_file()
            cancel = dialog.buttons.button(dialog.buttons.StandardButton.Cancel)
            if preview_finished:
                finish_write.set()
                assert QThreadPool.globalInstance().waitForDone(5000)
                cancel.click()  # Reject before the queued result reaches the dialog.
            else:
                QTimer.singleShot(0, cancel.click)
                flush()
            assert not dialog.isVisible()
            assert dialog.recorded_clip is None
            assert preview_paths[0].is_file()
        finally:
            finish_write.set()
            assert QThreadPool.globalInstance().waitForDone(5000)
    flush()
    assert not preview_paths[0].parent.exists()
    assert dialog._clip is None and dialog.player.source().isEmpty()


def test_preview_write_failure_clears_preparation_and_allows_retry(recorder):
    dialog, _ = recorder
    preview_paths = []

    def fail_preview_write(path, _data):
        preview_paths.append(path)
        raise OSError("Preview storage unavailable")

    pcm = b"\x00\x40" * 4800
    dialog.record_button.click()
    dialog._audio.device.feed(pcm)
    with patch.object(Path, "write_bytes", fail_preview_write):
        dialog.record_button.click()
        wait_for_preparation(dialog)
    assert "Preview storage unavailable" in dialog.status.text()
    assert dialog.record_button.isVisible() and dialog.record_button.isEnabled()
    assert not dialog.save_button.isEnabled()
    assert not preview_paths[0].parent.exists()

    dialog.record_button.click()
    dialog._audio.device.feed(pcm)
    dialog.record_button.click()
    wait_for_preparation(dialog)
    assert dialog.save_button.isEnabled()


def test_missing_microphone_reports_error_without_starting_capture(recorder):
    dialog, sources = recorder
    dialog.microphone.clear()
    dialog.record_button.click()
    assert "No microphone" in dialog.status.text()
    assert not sources.called


def test_microphone_failure_keeps_partial_take_for_review(recorder):
    dialog, _ = recorder
    dialog.record_button.click()
    source = dialog._audio
    source.device.feed(b"\x00\x40" * 4800)
    with patch.object(source, "error", return_value=QAudio.Error.IOError):
        source.stateChanged.emit(QAudio.State.StoppedState)
        flush()
    wait_for_preparation(dialog)
    assert dialog._state == "review" and dialog.save_button.isEnabled()
    assert source.stopped and dialog._audio is None
    assert "microphone could not be read" in dialog.status.text()


def test_recording_limit_stops_capture_and_preserves_take(recorder):
    dialog, _ = recorder
    dialog._max_pcm = 9600
    dialog.record_button.click()
    source = dialog._audio
    source.device.feed(b"\x00\x40" * 10000)
    flush()
    wait_for_preparation(dialog)
    assert source.stopped and dialog._state == "review"
    assert dialog._clip.duration_ms == 100
    assert "limit reached" in dialog.status.text()
    dialog.rerecord_button.click()
    dialog.record_button.click()
    with patch.object(QTimer, "singleShot") as schedule:
        dialog._audio.device.feed(b"\x00\x40" * 10000)
    _, stop_limited_take = schedule.call_args.args
    dialog.record_button.click()
    wait_for_preparation(dialog)
    dialog.rerecord_button.click()
    dialog.record_button.click()
    stop_limited_take()
    assert dialog._state == "recording"  # The previous take cannot stop this one.


def test_permission_denied_or_cancelled_never_starts_the_microphone(recorder):
    dialog, sources = recorder
    with patch("fivegraft.sound_recording.QApplication") as app:
        app.instance.return_value.checkPermission.return_value = Qt.PermissionStatus.Denied
        dialog.record_button.click()
        assert "access is denied" in dialog.status.text()
        assert not sources.called
        app.instance.return_value.checkPermission.return_value = Qt.PermissionStatus.Undetermined
        dialog.record_button.click()
        assert app.instance.return_value.requestPermission.called
        assert not sources.called
        dialog.reject()
        permission = MagicMock()
        permission.status.return_value = Qt.PermissionStatus.Granted
        dialog._permission_result(permission)
        assert not sources.called


def test_compressed_sound_crops_to_portable_wav(tmp_path):
    import subprocess
    from fivegraft.media_io import ffmpeg_executable
    source = wav_file(tmp_path)
    target = tmp_path / "compressed.mp3"
    subprocess.run([ffmpeg_executable(), "-loglevel", "error", "-i", str(source), str(target)],
                   check=True, capture_output=True, timeout=10)
    clip = AudioClip(new_id(), "audio/mpeg", target.read_bytes(), 300, volume=80, name="Compressed")
    cropped = crop_audio(clip, 50, 150)
    assert (cropped.id, cropped.name, cropped.volume, cropped.trim_ms) == (clip.id, clip.name, 80, 0)
    assert cropped.media_type == "audio/wav" and cropped.duration_ms == 100
    with wave.open(BytesIO(cropped.data), "rb") as audio:
        assert audio.getnframes() == audio.getframerate() // 10
    assert clip.data == target.read_bytes()


def test_saved_take_is_undoable(window):
    reset(window)
    panel = window.sounds_panel
    window.editor_tabs.setCurrentWidget(panel)
    flush()
    clip = recording_clip(b"\x00\x40" * 4800, 48000, 1)
    with patch("fivegraft.sound_recording.RecordSoundDialog") as dialog:
        dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
        dialog.return_value.recorded_clip = clip
        panel.record_button.click()
    assert len(window.project.active_track.sprite.sounds) == 1
    assert panel._clip.name == "Recording 1"
    assert window.project.sound_schedule() == []
    window.undo()
    flush()
    assert not window.project.active_track.sprite.sounds
    window.redo()
    flush()
    assert window.project.active_track.sprite.sounds[0].data == clip.data


def test_waveform_crop_preserves_id_volume_references_and_undo_archive(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    original = wav_file(tmp_path).read_bytes()
    clip = AudioClip(new_id(), "audio/wav", original, 250, trim_ms=25, volume=75, name="Chime")
    window.project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound", sound_id=clip.id, mode="play until done"), make_block("set_x", value=7))
    window._sprite_edited()
    panel = window.sounds_panel
    window.editor_tabs.setCurrentWidget(panel)
    flush()
    history = len(window._sprite_undo)
    panel._set_selection(50, 150)
    assert len(window._sprite_undo) == history  # Selecting is display-only.
    panel.crop_button.click()
    flush()
    cropped = sprite.sounds[0]
    assert (cropped.id, cropped.name, cropped.volume, cropped.trim_ms, cropped.duration_ms) == (clip.id, "Chime", 75, 0, 100)
    with wave.open(BytesIO(original), "rb") as source, wave.open(BytesIO(cropped.data), "rb") as saved:
        source.setpos(600)
        assert saved.readframes(800) == source.readframes(800)
        assert saved.getnframes() == 800
    assert window.project.state_at(sprite, 11).x == 0
    assert window.project.state_at(sprite, 12).x == 7
    path = tmp_path / "cropped.5graft"
    save_project(path, window.project)
    assert load_project(path).active_track.sprite.sounds[0].data == cropped.data
    window.undo()
    flush()
    restored = window.project.active_track.sprite.sounds[0]
    assert restored.data == original and restored.trim_ms == 25
    window.redo()
    flush()
    assert window.project.active_track.sprite.sounds[0].data == cropped.data


def test_drag_crop_handles_keeps_nonempty_range_and_preview_stops_at_end(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    window.project.add_sound(sprite, AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250))
    window._sprite_edited()
    panel = window.sounds_panel
    window.editor_tabs.setCurrentWidget(panel)
    flush()
    waveform = panel.waveform
    left = QPoint(8, waveform.height() // 2)
    QTest.mousePress(waveform, Qt.MouseButton.LeftButton, pos=left)
    QTest.mouseMove(waveform, QPoint(waveform.width() // 4, left.y()))
    QTest.mouseRelease(waveform, Qt.MouseButton.LeftButton)
    assert 0 < waveform.selection[0] < waveform.selection[1] == 250
    assert panel.crop_button.isEnabled()
    panel.crop_end.setValue(panel.crop_start.value() + 1)
    assert waveform.selection[1] - waveform.selection[0] == 1
    with patch.object(panel.player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState), \
            patch.object(panel.player, "pause") as pause, patch.object(panel.player, "setPosition") as seek:
        panel._position_changed(waveform.selection[1])
        pause.assert_called_once()
        seek.assert_called_once_with(waveform.selection[0])
    panel.reset_crop_button.click()
    assert waveform.selection == (0, 250) and not panel.crop_button.isEnabled()
