import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import pytest

from fivegraft.code import MAX_PROJECT_TICK
from fivegraft.main_window import MainWindow
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings
from fivegraft.timeline_export import save_timeline_apng, save_timeline_mp4
from script_helpers import script_costumes


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    project = Project.create(width=1, height=1)
    project.set_duration_ticks(60)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
    script_costumes(sprite, [20])
    project.mark_saved()
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        editor = MainWindow(project)
    editor.resize(1400, 900)
    editor.show()
    app.processEvents()
    yield editor
    with patch.object(editor, "_confirm_unsaved", return_value=True):
        editor.close()
    editor.deleteLater()
    app.processEvents()


def start_drag(marker, pixels):
    local = QPoint(5, 10)
    end = marker.mapToGlobal(local) + QPoint(pixels, 0)
    QTest.mousePress(marker, Qt.MouseButton.LeftButton, pos=local)
    QApplication.sendEvent(marker, QMouseEvent(
        QEvent.Type.MouseMove, marker.mapFromGlobal(end), end,
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    return end


@pytest.mark.parametrize("lane", [0, 1])
def test_end_drag_previews_then_commits_once_clamps_and_undoes(window, lane, tmp_path):
    project = window.project
    window.seek(55)
    before = project._content()
    history = len(window._sprite_undo)
    marker = window._end_markers[lane]
    end = start_drag(marker, -20 * window._tick_scale)
    assert project._content() == before
    assert project.playhead_tick == 55
    assert len(window._sprite_undo) == history
    assert window._duration_preview_tick == 40
    assert all(m.x() == 40 * window._tick_scale - 5 for m in window._end_markers)
    QTest.mouseRelease(marker, Qt.MouseButton.LeftButton, pos=marker.mapFromGlobal(end))
    QApplication.processEvents()
    assert project.duration_ticks == project.playhead_tick == window._play_tick == 40
    assert project.dirty
    assert len(window._sprite_undo) == history + 1
    assert window._stage_display().pixel(0, 0) == (255, 0, 0, 255)
    path = tmp_path / "endpoint.5graft"
    save_project(path, project)
    assert load_project(path).duration_ticks == 40
    window.undo()
    assert project.duration_ticks == 60
    window.redo()
    assert project.duration_ticks == 40


def test_end_escape_cancels_and_minimum_is_one_tick(window):
    marker = window._end_markers[0]
    before = window.project._content()
    history = len(window._sprite_undo)
    end = start_drag(marker, -1000)
    assert window._duration_preview_tick == 1
    QTest.keyClick(marker, Qt.Key.Key_Escape)
    QTest.mouseRelease(marker, Qt.MouseButton.LeftButton, pos=marker.mapFromGlobal(end))
    assert window.project._content() == before
    assert len(window._sprite_undo) == history
    assert window._duration_preview_tick is None
    end = start_drag(marker, -1000)
    QTest.mouseRelease(marker, Qt.MouseButton.LeftButton, pos=marker.mapFromGlobal(end))
    assert window.project.duration_ticks == 1


def test_clicking_end_does_not_change_duration_or_seek(window):
    window.seek(10)
    marker = window._end_markers[0]
    window._timeline_scrolls[0].horizontalScrollBar().setValue(240)
    QTest.mousePress(marker, Qt.MouseButton.LeftButton, pos=QPoint(5, 10))
    QTest.qWait(70)
    QTest.mouseRelease(marker, Qt.MouseButton.LeftButton, pos=QPoint(5, 10))
    assert window.project.duration_ticks == 60
    assert window.project.playhead_tick == 10
    assert not window.project.dirty
    assert not window._sprite_undo


def test_end_drag_extends_and_scrolls_all_lanes(window):
    marker = window._end_markers[0]
    scroll = window._timeline_scrolls[0]
    before = window.project.duration_ticks
    end = start_drag(marker, scroll.viewport().width())
    QApplication.processEvents()
    QTest.qWait(100)
    assert window._timeline_offset > 0
    assert all(s.horizontalScrollBar().value() == window._timeline_offset
               for s in window._timeline_scrolls)
    assert window._duration_preview_tick > before
    assert window.project.duration_ticks == before
    QTest.mouseRelease(marker, Qt.MouseButton.LeftButton, pos=marker.mapFromGlobal(end))
    assert window.project.duration_ticks > before
    assert len(window._sprite_undo) == 1
    window.timeline_zoom.setValue(8)
    assert all(m.x() == round(window.project.duration_ticks * window._tick_scale) - 5
               for m in window._end_markers)
    window.timeline_end_button.click()
    marker = window._end_markers[0]
    assert 0 <= marker.x() - window._timeline_offset < scroll.viewport().width()


def test_end_keyboard_and_playback_use_manual_endpoint(window):
    marker = window._end_markers[0]
    QTest.keyClick(marker, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert window.project.duration_ticks == 180
    with patch.object(window, "_play_clock") as clock:
        window.toggle_play()
        clock.elapsed.return_value = 1000
        window._play_step()
        assert window._play_tick == 120  # Code finished at tick 20.
        assert window._play_timer.isActive()
        clock.elapsed.return_value = 2000
        window._play_step()
        assert window._play_tick == 180
        assert not window._play_timer.isActive()


@pytest.mark.parametrize("end", [1, 15, 20, 45])
def test_exports_trim_or_hold_to_endpoint(tmp_path, monkeypatch, end):
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
    sprite.add_costume().drawing.set_pixel(0, 0, (0, 0, 255, 255))
    script_costumes(sprite, [10, 10])
    project.set_duration_ticks(end)
    expected = [bytes(project.composite(t).pixels) for t in range(end)]
    path = tmp_path / "out.png"
    save_timeline_apng(path, project)
    decoded = []
    with Image.open(path) as image:
        for i in range(image.n_frames):
            image.seek(i)
            decoded.extend([image.convert("RGBA").tobytes()] * round(image.info["duration"] * 120 / 1000))
    assert decoded == expected

    def capture(path, width, height, fps, count, frames, duration, **kwargs):
        assert count == end
        assert duration == end / 120
        assert [bytes(frame.pixels) for frame in frames] == expected

    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames", capture)
    save_timeline_mp4(tmp_path / "out.mp4", project)


@pytest.mark.parametrize("value", [0, -1, True, 1.5, None, MAX_PROJECT_TICK + 1])
def test_invalid_duration_is_atomic(value):
    project = Project.create(width=1, height=1, initially_saved=True)
    with pytest.raises(ValueError, match="duration"):
        project.set_duration_ticks(value)
    assert project.duration_ticks == 600
    assert not project.dirty
