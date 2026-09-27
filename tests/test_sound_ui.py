import math
import struct
import time
import wave
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.code import make_block
from fivegraft.code_ui import ReferenceInput
from fivegraft.project import SpriteTrack
from test_code_ui import window, flush, reset
from test_sound_runtime import add_stack


def wav_file(tmp_path):
    path = tmp_path / "Chime.wav"
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"".join(struct.pack("<h", round(12000 * math.sin(i * 0.2))) for i in range(2000)))
    return path


def test_sound_import_waveform_and_undo_are_sprite_local(window, tmp_path):
    path = wav_file(tmp_path)
    panel = window.sounds_panel
    assert [window.editor_tabs.tabText(i) for i in range(window.editor_tabs.count())] == ["Code", "Costumes", "Sounds"]
    assert "Audio" not in [a.text() for a in window.add_row_button.menu().actions()]
    window.editor_tabs.setCurrentWidget(panel)
    with patch("fivegraft.timeline_ui.QFileDialog.getOpenFileName", return_value=(str(path), "")):
        panel.add_button.click()
    flush()
    sprite = window.project.active_track.sprite
    assert len(sprite.sounds) == 1
    assert sprite.sounds[0].name == "Chime"
    assert window.project.sound_schedule() == []
    assert panel.browser.count() == 1
    deadline = time.monotonic() + 5
    while panel.waveform.message and time.monotonic() < deadline:
        QTest.qWait(10)
    assert panel.waveform.message == ""
    assert max(panel.waveform.peaks) > 0.3
    assert len(window._timeline_lanes) == len(window.project.visual_tracks) + 1
    window.undo()
    flush()
    assert window.project.active_track.sprite.sounds == []
    assert panel.browser.count() == 0
    window.redo()
    flush()
    assert panel.browser.count() == 1
    original_id = window.project.active_track.id
    window.add_sprite_track()
    flush()
    assert panel.browser.count() == 0
    window._select_sprite(original_id)
    flush()
    assert panel.browser.count() == 1


def test_sound_dropdown_rename_refresh_timeline_locality_and_referenced_delete(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Chime")
    window.project.add_sound(sprite, clip)
    start = make_block("start_sound", sound_id=clip.id)
    add_stack(sprite, start, make_block("wait", ticks=10), make_block("start_sound", sound_id=clip.id))
    window._sprite_edited()
    flush()
    panel = window.sounds_panel
    selector = window.code_panel.items[start.id].header.findChild(ReferenceInput)
    assert selector.currentData() == clip.id
    panel.name.setText("Bell")
    panel.name.editingFinished.emit()
    flush()
    selector = window.code_panel.items[start.id].header.findChild(ReferenceInput)
    assert selector.currentText() == "Bell"
    cells = [b for b in window.track_scroll.findChildren(QPushButton) if ": sound Bell," in b.accessibleName()]
    assert len(cells) == 2
    assert cells[0].parentWidget() is cells[1].parentWidget()
    assert cells[0].y() != cells[1].y()
    assert len(window._timeline_lanes) == 2
    cells[0].click()
    assert window.editor_tabs.currentWidget() is panel
    with patch("fivegraft.sound_ui.QMessageBox.warning") as warning:
        panel.delete_button.click()
    assert warning.called
    assert len(sprite.sounds) == 1
    panel.volume.setValue(55)
    assert clip.volume == 55
    window.undo()
    flush()
    assert window.project.active_track.sprite.sounds[0].volume == 100


def test_sound_players_seek_overlap_stop_at_end_and_cleanup(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, 25)
    window.project.add_sound(sprite, clip)
    add_stack(sprite, make_block("start_sound", sound_id=clip.id), tick=10)
    add_stack(sprite, make_block("start_sound", sound_id=clip.id), tick=20)
    add_stack(sprite, make_block("stop_sounds"), tick=30)
    window.project.set_duration_ticks(50)
    with patch("fivegraft.timeline_ui.QMediaPlayer") as players, patch("fivegraft.timeline_ui.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        window._sprite_edited()
        window.seek(15)
        assert len(window._audio_players) == 1
        players.return_value.setPosition.assert_called_with(25 + 5 * 1000 // 120)
        window.seek(25)
        assert len(window._audio_players) == 2
        paths = [entry[2] for entry in window._audio_players.values()]
        assert all(p.exists() for p in paths)
        window.seek(30)
        assert window._audio_players == {}
        assert all(not p.exists() for p in paths)
        window.seek(25)
        assert len(window._audio_players) == 2
        window.seek(50)
        assert window._audio_players == {}


def test_sound_copy_between_sprites_retargets_by_name_or_becomes_unselected(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Bell")
    window.project.add_sound(sprite, clip)
    block = make_block("start_sound", sound_id=clip.id)
    add_stack(sprite, block)
    window._sprite_edited()
    flush()
    editor = window.code_panel
    editor.select(block.id)
    copied = editor.selected_blocks()
    other = SpriteTrack(new_id(), "Other", Sprite(new_id(), "Other", 1, 1))
    window.project.add_visual_track(other)
    window._sprite_edited()
    flush()
    from PySide6.QtCore import QPointF
    editor.insert_copy(copied, QPointF(30, 30), snap=False)
    assert other.sprite.program.stacks[0].commands[0].inputs["sound_id"] == ""
    window.project.validate()
