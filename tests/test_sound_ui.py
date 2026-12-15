import math
from qt_helpers import flush
import struct
import time
import wave
from unittest.mock import patch

import pytest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QLabel
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.code import make_block, ALL_SOUNDS
from fivegraft.block_inputs import ReferenceInput
from fivegraft.block_inputs import LiteralInput
from fivegraft.block_rows import StatementLabel
from fivegraft.project import SpriteTrack
from fivegraft.media_io import render_sound_audio
from test_code_ui import window, reset
from test_sound_runtime import add_stack


def test_sound_add_button_is_below_browser_and_play_button_is_wider_with_each_font(window):
    from fivegraft.app import apply_app_font
    from PySide6.QtWidgets import QApplication
    panel = window.sounds_panel
    window.editor_tabs.setCurrentWidget(panel)
    app = QApplication.instance()
    original = app.font()
    try:
        for font in ("W95F.otf", "Roboto-Regular.ttf"):
            apply_app_font(app, font)
            window._apply_appearance(font_changed=True)
            flush()
            assert panel.add_button.y() >= panel.browser.y() + panel.browser.height()
            assert panel.play_button.width() == panel.play_button.sizeHint().width() * 2
            width = panel.play_button.width()
            panel.refresh_play_icon()
            assert panel.play_button.width() == width
    finally:
        app.setFont(original)


def wav_file(tmp_path):
    path = tmp_path / "Chime.wav"
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"".join(struct.pack("<h", round(12000 * math.sin(i * 0.2))) for i in range(2000)))
    return path


def test_sound_browser_uses_pixel_artwork_with_roboto_font(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250)
    window.project.add_sound(sprite, clip)
    window._sprite_edited()
    flush()
    browser = window.sounds_panel.browser
    pixel_image = browser.item(0).icon().pixmap(18, 16).toImage()
    palette_block = window.code_panel.palette_blocks["sound"]
    pixel_block = palette_block.grab().toImage()
    window.settings.font = "Roboto-Regular.ttf"
    window._apply_appearance()
    flush()
    assert browser.item(0).icon().pixmap(18, 16).toImage() == pixel_image
    assert palette_block.grab().toImage() == pixel_block


@pytest.mark.parametrize("kind", ["sound", "sound_effect", "sound_filter"])
def test_sound_icons_match_block_text_in_palette_workspace_and_drag_preview(window, kind):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor
    from fivegraft.appearance import contrast_text
    from fivegraft.block_style import BLOCK_ICONS
    from script_helpers import block_icon_pixmap
    from fivegraft.resources import asset_path

    reset(window)
    editor = window.code_panel
    source = asset_path("Sound.png").read_bytes()
    expected = block_icon_pixmap("sound", "#ffffff").toImage()
    assert (expected.width(), expected.height()) == (BLOCK_ICONS["sound"].width, BLOCK_ICONS["sound"].height)
    pixels = [(x, y) for y in range(expected.height()) for x in range(expected.width())
              if expected.pixelColor(x, y).alpha()]
    assert len(pixels) == 128  # Each original pixel scales to a crisp 2x2 square.
    assert all(expected.pixelColor(x, y) == QColor("white") for x, y in pixels)
    editor.create_block(kind, QPointF(40, 40))
    flush()
    node = next(n for n in editor.program.nodes() if n.kind == kind)
    label = editor.items[node.id].header.findChild(StatementLabel)
    assert label.has_sound_icon
    assert label.accessibleName().startswith("Sound:")
    assert label.text() == {"sound": "sound", "sound_effect": "effect", "sound_filter": "filter"}[kind]
    for accent in ("#654321", "#55CC66", "#F5F5F5"):
        window.settings.appearance = "Custom"
        window.settings.custom_primary = accent
        window.settings.custom_block_text = contrast_text(QColor(accent)).name()
        window._apply_appearance()
        flush()
        foreground = contrast_text(QColor(accent))
        image = label.grab().toImage()
        top = (label.height() - BLOCK_ICONS["sound"].height) // 2
        assert all(image.pixelColor(x, top + y) == foreground for x, y in pixels)
        palette = editor.palette_blocks[kind]
        image = palette.grab().toImage()
        assert all(image.pixelColor(3 + palette.label_padding + x, 3 + 5 + y) == foreground for x, y in pixels)
        preview, offset = editor.palette_drag_pixmap(kind)
        image = preview.toImage()
        ratio = preview.devicePixelRatioF()
        # Before the label text, the Sound.png shape is the only contrasting ink.
        left = round((8 - offset.x()) * ratio)
        top = round((5 - offset.y()) * ratio)
        ink = [(x, y) for y in range(top, top + round(BLOCK_ICONS["sound"].height * ratio))
                 for x in range(left, left + round(BLOCK_ICONS["sound"].width * ratio))
                 if image.pixelColor(x, y) == foreground]
        assert len(ink) >= 100 * ratio * ratio
    # The icon remains part of the label's drag handle, leaving code intact on a click.
    point = label.mapTo(editor.items[node.id].header, label.rect().topLeft()) + QPointF(8, label.height() / 2).toPoint()
    scene_point = editor.items[node.id].header.graphicsProxyWidget().mapToScene(QPointF(point))
    before = editor.program.content()
    QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(scene_point))
    flush()
    assert editor.selected_id == node.id
    assert editor.program.content() == before
    assert asset_path("Sound.png").read_bytes() == source


def test_sound_import_waveform_and_undo_are_sprite_local(window, tmp_path):
    path = wav_file(tmp_path)
    panel = window.sounds_panel
    assert [window.editor_tabs.tabText(i) for i in range(window.editor_tabs.count())] == ["Code", "Costumes", "Sound", "Variables"]
    assert "Audio" not in [a.text() for a in window.add_sprite_button.menu().actions()]
    window.editor_tabs.setCurrentWidget(panel)
    with patch("fivegraft.media_ui.QFileDialog.getOpenFileName", return_value=(str(path), "")):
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
    assert len(window.timeline._timeline_lanes) == len(window.project.visual_tracks) + 1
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
    start = make_block("sound", sound_id=clip.id)
    add_stack(sprite, start, make_block("wait", ticks=10), make_block("sound", sound_id=clip.id))
    window._sprite_edited()
    flush()
    panel = window.sounds_panel
    selector = next(w for w in window.code_panel.items[start.id].header.findChildren(ReferenceInput)
                    if w.input_name == "sound_id")
    assert selector.currentData() == clip.id
    panel.name.setText("Bell")
    panel.name.editingFinished.emit()
    flush()
    selector = next(w for w in window.code_panel.items[start.id].header.findChildren(ReferenceInput)
                    if w.input_name == "sound_id")
    assert selector.currentText() == "Bell"
    cells = [b for b in window.timeline.track_scroll.findChildren(QPushButton) if ": sound Bell," in b.accessibleName()]
    assert len(cells) == 2
    assert cells[0].parentWidget() is cells[1].parentWidget()
    assert cells[0].y() != cells[1].y()
    assert len(window.timeline._timeline_lanes) == 2
    cells[0].click()
    assert window.editor_tabs.currentWidget() is panel
    point = panel.browser.visualItemRect(panel.browser.currentItem()).center()
    with patch("fivegraft.messages.QMessageBox.warning") as warning:
        panel._show_sound_menu(point)
        panel._sound_menu.actions()[1].trigger()
    assert warning.called
    assert len(sprite.sounds) == 1
    panel.volume.setValue(55)
    assert clip.volume == 55
    window.undo()
    flush()
    assert window.project.active_track.sprite.sounds[0].volume == 100


def test_sound_context_menu_duplicates_and_waveform_seeks(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, trim_ms=25,
                     volume=75, name="Chime")
    window.project.add_sound(sprite, clip)
    window._sprite_edited()
    flush()
    panel = window.sounds_panel
    window.editor_tabs.setCurrentWidget(panel)
    point = panel.browser.visualItemRect(panel.browser.currentItem()).center()
    panel._show_sound_menu(point)
    panel._sound_menu.actions()[0].trigger()
    assert len(sprite.sounds) == 2
    copy = sprite.sounds[1]
    assert copy.id != clip.id
    assert (copy.data, copy.trim_ms, copy.volume, copy.name) == (clip.data, 25, 75, "Chime copy")
    assert panel.browser.currentItem().data(Qt.ItemDataRole.UserRole) == copy.id
    with patch.object(panel, "_seek") as seek:
        panel.waveform.resize(200, 160)
        QTest.mouseClick(panel.waveform, Qt.MouseButton.LeftButton,
                         pos=panel.waveform.rect().center())
        seek.assert_called_once()
        assert abs(seek.call_args.args[0] - 112) <= 2
    window.undo()
    flush()
    assert len(window.project.active_track.sprite.sounds) == 1


def test_sound_players_seek_overlap_stop_at_end_and_cleanup(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, 25)
    window.project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound", start_time=.05, sound_id=clip.id), tick=10)
    add_stack(sprite, make_block("sound", sound_id=clip.id), tick=20)
    add_stack(sprite, make_block("sound", mode="stop", sound_id=clip.id), tick=30)
    window.project.set_duration_ticks(50)
    with patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        window._sprite_edited()
        window.seek(15)
        assert len(window.audio.players) == 1
        players.return_value.setPosition.assert_called_with(25 + 50 + 5 * 1000 // 120)
        window.seek(25)
        assert len(window.audio.players) == 2
        paths = [entry[2] for entry in window.audio.players.values()]
        assert all(p.exists() for p in paths)
        window.seek(30)
        assert window.audio.players == {}
        assert all(not p.exists() for p in paths)
        window.seek(25)
        assert len(window.audio.players) == 2
        window.seek(50)
        assert window.audio.players == {}


def test_sound_copy_between_sprites_retargets_by_name_or_becomes_unselected(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Bell")
    window.project.add_sound(sprite, clip)
    block = make_block("sound", sound_id=clip.id)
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


def test_unified_sound_inputs_edit_seconds_and_wait_mode_with_undo(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Chime")
    window.project.add_sound(sprite, clip)
    node = window.code_panel.default_block("sound")
    add_stack(sprite, node, make_block("set_x", value=9))
    window._sprite_edited()
    flush()
    header = window.code_panel.items[node.id].header
    field = header.findChild(LiteralInput)
    assert field.text() == "0"
    field.setText("0.1")
    field.editingFinished.emit()
    flush()
    header = window.code_panel.items[node.id].header
    mode = next(w for w in header.findChildren(ReferenceInput) if w.input_name == "mode")
    mode.setCurrentIndex(mode.findData("play until done"))
    mode.activated.emit(mode.currentIndex())
    flush()
    assert window.project.sound_schedule()[0].duration_ticks == 18
    assert window.project.state_at(sprite, 17).x == 0
    assert window.project.state_at(sprite, 18).x == 9
    window.undo()
    flush()
    sprite = window.project.active_track.sprite
    assert window.project.sound_schedule()[0].source_offset == .1
    assert window.project.state_at(sprite, 0).x == 9


def test_sound_effect_controls_edit_filter_values_with_undo_and_default_target(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Chime")
    window.project.add_sound(sprite, clip)
    editor = window.code_panel
    assert editor.palette_blocks["sound_filter"].label == "filter"
    assert editor.palette_blocks["sound_effect"].label == "effect"
    for kind in ("sound", "sound_effect", "sound_filter"):
        assert editor.default_block(kind).inputs["sound_id"] == clip.id
    node = editor.default_block("sound_filter")
    add_stack(sprite, node, make_block("sound", sound_id=clip.id), tick=10)
    window._sprite_edited()
    flush()
    header = editor.items[node.id].header
    field = next(w for w in header.findChildren(LiteralInput) if w.spec.name == "frequency")
    assert "Hz" in field.accessibleName()
    field.setText("1200")
    field.editingFinished.emit()
    flush()
    header = editor.items[node.id].header
    kind = next(w for w in header.findChildren(ReferenceInput) if w.input_name == "filter")
    kind.setCurrentIndex(kind.findData("lowpass"))
    kind.activated.emit(kind.currentIndex())
    flush()
    assert window.project.sound_schedule()[0].changes[0].effects.lowpass == 1200
    window.undo()
    flush()
    assert window.project.sound_schedule()[0].changes[0].effects.highpass == 1200
    window.undo()
    flush()
    assert window.project.sound_schedule()[0].changes[0].effects.highpass == 400


@pytest.mark.parametrize("kind", ["sound_effect", "sound_filter"])
def test_sound_tween_controls_toggle_retain_values_and_support_undo_save(window, tmp_path, kind):
    from fivegraft.code import locate_node
    from fivegraft.project_io import load_project, save_project

    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Chime")
    window.project.add_sound(sprite, clip)
    node = make_block(kind, sound_id=clip.id, ticks=8, curve="quad", easing="in")
    add_stack(sprite, node)
    window._sprite_edited()
    flush()
    editor = window.code_panel
    before = editor.program.content()
    width = editor.items[node.id].width
    for mode in ("tween", "change", "set"):
        header = editor.items[node.id].header
        selector = next(w for w in header.findChildren(ReferenceInput) if w.input_name == "mode")
        assert [selector.itemText(i) for i in range(selector.count())] == ["set", "change", "tween"]
        history = len(window._sprite_undo)
        selector.setCurrentIndex(selector.findData(mode))
        selector.activated.emit(selector.currentIndex())
        flush()
        assert len(window._sprite_undo) == history + 1
        header = editor.items[node.id].header
        labels = [w.text() for w in header.findChildren(QLabel)]
        assert labels[0] == ("effect" if kind == "sound_effect" else "filter")
        assert ("ticks" in labels) == (mode == "tween")
        assert ("type" in labels) == (mode == "tween")
        assert ("easing" in labels) == (mode == "tween")
        if mode == "tween":
            expanded_width = editor.items[node.id].width
            assert expanded_width > width
        else:
            assert editor.items[node.id].width < expanded_width
        if kind == "sound_effect":
            assert ("by" if mode == "change" else "to") in labels
        else:
            assert ("by frequency" if mode == "change" else "to frequency") in labels
        if mode == "tween":
            duration = next(w for w in header.findChildren(LiteralInput) if w.spec.name == "ticks")
            assert duration.text() == "8"
            for name, choice in (("curve", "quad"), ("easing", "in")):
                control = next(w for w in header.findChildren(ReferenceInput) if w.input_name == name)
                assert control.currentData() == choice
        assert locate_node(editor.program, node.id)[3].inputs == {**node.inputs, "mode": mode}
    assert editor.program.content() == before
    window.undo()
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["mode"] == "change"
    window.undo()
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["mode"] == "tween"
    after = editor.program.content()
    window.redo()
    window.redo()
    flush()
    assert editor.program.content() == before
    editor.edit_input(node.id, "mode", "tween")
    flush()
    assert editor.program.content() == after
    path = tmp_path / (kind + ".5graft")
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == after
    assert loaded.sound_schedule() == window.project.sound_schedule()


def test_processed_timeline_audio_seeks_caches_prepares_future_voices_and_cleans_up(window, tmp_path):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, trim_ms=25)
    window.project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound_effect", sound_id=clip.id, value=150),
              make_block("sound_filter", sound_id=clip.id, frequency=400),
              make_block("sound", sound_id=clip.id, start_time=.05), tick=10)
    add_stack(sprite, make_block("sound", sound_id=clip.id), tick=40)
    window.project.set_duration_ticks(80)
    with patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput") as outputs:
        players.PlaybackState = QMediaPlayer.PlaybackState
        players.return_value.position.return_value = 0
        window._sprite_edited()
        window.seek(15)
        players.return_value.setPosition.assert_called_with(5 * 1000 // 120)
        outputs.return_value.setVolume.assert_called_with(1)
        assert len(window.audio.processed) == 1
        path = next(iter(window.audio.processed.values()))[1]
        assert path.exists()
        window.seek(31)
        assert not window.audio.players
        assert path.exists()  # Reuse across scrubs.
        window.seek(15)
        assert window.audio.players[next(iter(window.audio.players))][2] == path
        window.seek(0)
        with patch("fivegraft.playback_audio.render_sound_audio", wraps=render_sound_audio) as render:
            window.toggle_play()
            window._play_timer.stop()
            assert render.call_count == 1  # Future voice prepared before starting the clock.
            window._play_tick = 45
            window.audio.seek(play=True, drift_only=True)
            assert render.call_count == 1
        paths = [entry[1] for entry in window.audio.processed.values()]
        window.stop_playback()
        window._replace_project(window.project, None)
        assert window.audio.processed == {}
        assert all(not path.exists() for path in paths)


@pytest.mark.parametrize("processed", [False, True])
def test_running_timeline_does_not_seek_or_restart_for_delayed_player_position(window, tmp_path, processed):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250)
    window.project.add_sound(sprite, clip)
    if processed:
        add_stack(sprite, make_block("sound_effect", sound_id=clip.id, value=75))
    add_stack(sprite, make_block("sound", sound_id=clip.id))
    window.project.set_duration_ticks(40)
    with patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        player = players.return_value
        player.position.return_value = 0
        player.playbackState.return_value = QMediaPlayer.PlaybackState.StoppedState
        window._sprite_edited()
        window.toggle_play()
        window._play_timer.stop()
        player.setPosition.reset_mock()
        player.play.reset_mock()
        # Media positions update asynchronously. Even a stalled report must not
        # make the timer repeatedly flush the audio buffer or replay the clip.
        for tick in range(14, 30):
            window._play_tick = tick
            window.audio.seek(play=True, drift_only=True)
        player.setPosition.assert_not_called()
        player.play.assert_not_called()
        assert len(window.audio.players) == 1
        # Explicit scrubbing and resuming still position the voice precisely.
        window.seek(18)
        player.setPosition.assert_called_once_with(150)
        player.setPosition.reset_mock()
        window.toggle_play()
        window._play_timer.stop()
        player.setPosition.assert_called_once_with(150)
        player.play.assert_called_once()
        window._play_tick = 30
        window.audio.seek(play=True, drift_only=True)
        assert not window.audio.players


@pytest.mark.parametrize("processed", [False, True])
def test_new_voice_on_timer_is_positioned_once_even_with_small_source_offset(window, tmp_path, processed):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, trim_ms=10)
    window.project.add_sound(sprite, clip)
    if processed:
        add_stack(sprite, make_block("sound_effect", sound_id=clip.id, value=75))
    add_stack(sprite, make_block("sound", sound_id=clip.id, start_time=.01), tick=10)
    with patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        player = players.return_value
        player.playbackState.return_value = QMediaPlayer.PlaybackState.StoppedState
        window._sprite_edited()
        window.toggle_play()
        window._play_timer.stop()
        window._play_tick = 12
        window.audio.seek(play=True, drift_only=True)
        player.setPosition.assert_called_once_with(16 if processed else 36)
        player.play.assert_called_once()
        for tick in range(13, 20):
            window._play_tick = tick
            window.audio.seek(play=True, drift_only=True)
        assert player.setPosition.call_count == player.play.call_count == 1


def test_timeline_clock_starts_after_initial_audio_setup(window):
    calls = []
    with patch.object(window.audio, "seek", side_effect=lambda **kwargs: calls.append("audio")), \
            patch.object(window, "_play_clock") as clock:
        clock.start.side_effect = lambda: calls.append("clock")
        window.toggle_play()
        window._play_timer.stop()
        assert calls == ["audio", "clock"]


@pytest.mark.parametrize("processed", [False, True])
def test_loading_audio_applies_latest_seek_once_when_ready(window, tmp_path, processed):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250)
    window.project.add_sound(sprite, clip)
    if processed:
        add_stack(sprite, make_block("sound_effect", sound_id=clip.id, value=75))
    add_stack(sprite, make_block("sound", sound_id=clip.id))
    with patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        players.MediaStatus = QMediaPlayer.MediaStatus
        player = players.return_value
        player.mediaStatus.return_value = QMediaPlayer.MediaStatus.LoadingMedia
        player.playbackState.return_value = QMediaPlayer.PlaybackState.StoppedState
        window._sprite_edited()
        window.seek(12)
        window.toggle_play()
        window._play_timer.stop()
        player.setPosition.assert_not_called()
        player.play.assert_not_called()
        voice_id, = window.audio.players
        assert window.audio.pending[voice_id] == (100, 12, True)
        # Catch up once when the decoder is ready, then allow uninterrupted playback.
        window._play_tick = 18
        player.mediaStatus.return_value = QMediaPlayer.MediaStatus.LoadedMedia
        callback = player.mediaStatusChanged.connect.call_args.args[0]
        callback(QMediaPlayer.MediaStatus.LoadedMedia)
        player.setPosition.assert_not_called()
        flush()
        player.setPosition.assert_called_once_with(150)
        player.play.assert_called_once()
        assert window.audio.pending == {}
        callback(QMediaPlayer.MediaStatus.LoadedMedia)
        window._play_tick = 25
        window.audio.seek(play=True, drift_only=True)
        assert player.setPosition.call_count == player.play.call_count == 1


@pytest.mark.parametrize("action", ["stop", "dispose", "error"])
def test_loading_audio_cannot_start_after_stop_disposal_or_error(window, tmp_path, action):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250)
    window.project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound", sound_id=clip.id))
    with patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        players.MediaStatus = QMediaPlayer.MediaStatus
        player = players.return_value
        player.mediaStatus.return_value = QMediaPlayer.MediaStatus.LoadingMedia
        window._sprite_edited()
        window.toggle_play()
        window._play_timer.stop()
        voice_id, = window.audio.players
        assert window.audio.pending[voice_id][2]
        if action == "stop":
            window.stop_playback()
        elif action == "dispose":
            window._play_tick = 30
            window.audio.seek(play=True, drift_only=True)
        else:
            window.audio.error(voice_id, "Decoder failed")
        assert window.audio.pending == {}
        player.mediaStatus.return_value = QMediaPlayer.MediaStatus.LoadedMedia
        player.mediaStatusChanged.connect.call_args.args[0](QMediaPlayer.MediaStatus.LoadedMedia)
        player.setPosition.assert_not_called()
        player.play.assert_not_called()


@pytest.mark.parametrize("action", ["stop", "reset"])
def test_sound_dropdown_hides_start_time_for_non_playing_actions(window, tmp_path, action):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250, name="Chime")
    window.project.add_sound(sprite, clip)
    node = make_block("sound", start_time=.1, sound_id=clip.id)
    add_stack(sprite, node, make_block("set_x", value=9))
    window._sprite_edited()
    flush()
    editor = window.code_panel
    assert "stop_sounds" not in editor.palette_blocks
    assert "reset_sound_effects" not in editor.palette_blocks
    header = editor.items[node.id].header
    mode = next(w for w in header.findChildren(ReferenceInput) if w.input_name == "mode")
    assert header.layout().itemAt(1).widget() is mode
    assert header.layout().itemAt(2).widget().text() == "from"
    assert header.layout().itemAt(3).widget().text() == "0.1"
    assert header.layout().itemAt(4).widget().input_name == "sound_id"
    assert [mode.itemData(i) for i in range(mode.count())] == ["start", "play until done", "stop", "reset"]
    assert [mode.itemText(i) for i in range(mode.count())] == ["start", "play", "stop", "reset"]
    mode.setCurrentIndex(mode.findData(action))
    mode.activated.emit(mode.currentIndex())
    flush()
    header = editor.items[node.id].header
    assert header.findChild(LiteralInput) is None
    assert "from" not in [label.text() for label in header.findChildren(QLabel)]
    assert not any(node_id == node.id and spec.name == "start_time" for node_id, spec, _ in editor.sockets)
    assert sprite.program.stacks[0].commands[0].inputs["start_time"] == .1
    assert window.project.sound_schedule() == []
    assert window.project.state_at(sprite, 0).x == 9
    window.undo()
    flush()
    assert window.project.sound_schedule()[0].source_offset == .1
    header = editor.items[node.id].header
    assert header.findChild(LiteralInput).text() == "0.1"
    assert "from" in [label.text() for label in header.findChildren(QLabel)]


@pytest.mark.parametrize("kind", ["sound", "sound_effect", "sound_filter"])
def test_all_sounds_selector_edit_undo_and_copy_to_empty_sprite(window, kind):
    from PySide6.QtCore import QPointF
    reset(window)
    sprite = window.project.active_track.sprite
    node = make_block(kind)
    add_stack(sprite, node)
    window._sprite_edited()
    flush()
    editor = window.code_panel
    header = editor.items[node.id].header
    selector = next(w for w in header.findChildren(ReferenceInput) if w.input_name == "sound_id")
    assert selector.itemText(selector.findData(ALL_SOUNDS)) == "All sounds"
    selector.setCurrentIndex(selector.findData(ALL_SOUNDS))
    selector.activated.emit(selector.currentIndex())
    flush()
    assert sprite.program.stacks[0].commands[0].inputs["sound_id"] == ALL_SOUNDS
    editor.select(node.id)
    copied = editor.selected_blocks()
    window.undo()
    flush()
    assert window.project.active_track.sprite.program.stacks[0].commands[0].inputs["sound_id"] == ""
    other = SpriteTrack(new_id(), "Other", Sprite(new_id(), "Other", 1, 1))
    window.project.add_visual_track(other)
    window._sprite_edited()
    flush()
    editor.insert_copy(copied, QPointF(30, 30), snap=False)
    assert other.sprite.program.stacks[0].commands[0].inputs["sound_id"] == ALL_SOUNDS
    window.project.validate()


@pytest.mark.parametrize("mode", ["start", "play until done"])
def test_sound_mode_edits_defer_effect_processing_until_playback(window, tmp_path, mode):
    reset(window)
    sprite = window.project.active_track.sprite
    clip = AudioClip(new_id(), "audio/wav", wav_file(tmp_path).read_bytes(), 250)
    window.project.add_sound(sprite, clip)
    node = make_block("sound", mode="stop", sound_id=clip.id)
    add_stack(sprite, make_block("sound_filter", sound_id=clip.id, frequency=400), node)
    window._sprite_edited()
    flush()
    header = window.code_panel.items[node.id].header
    selector = next(w for w in header.findChildren(ReferenceInput) if w.input_name == "mode")
    with patch("fivegraft.playback_audio.render_sound_audio", wraps=render_sound_audio) as render, \
            patch("fivegraft.playback_audio.run_loading", side_effect=lambda parent, message, operation: operation()) as loading, \
            patch("fivegraft.playback_audio.QMediaPlayer") as players, patch("fivegraft.playback_audio.QAudioOutput"):
        players.PlaybackState = QMediaPlayer.PlaybackState
        selector.setCurrentIndex(selector.findData(mode))
        selector.activated.emit(selector.currentIndex())
        flush()
        render.assert_not_called()
        loading.assert_not_called()
        assert window.audio.processed == {}
        assert window.audio.players == {}
        # The work is still performed before the playback clock starts.
        window.toggle_play()
        window._play_timer.stop()
        render.assert_called_once()
        assert len(window.audio.players) == 1
        path = next(iter(window.audio.processed.values()))[1]
        assert path.exists()
        # Cached voices remain usable through further edits and undo.
        window.code_panel.edit_input(node.id, "start_time", .05)
        flush()
        assert not path.exists()
        assert window.audio.players == {}
        assert render.call_count == 1
        window.undo()
        flush()
        assert render.call_count == 1
