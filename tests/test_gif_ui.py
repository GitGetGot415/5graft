from unittest.mock import patch
from qt_helpers import flush

from PIL import Image
from PySide6.QtWidgets import QDialog

from fivegraft.media_ui import ExportDialog
from test_code_ui import window, reset


def test_gif_import_and_both_export_actions_use_evaluated_animation_and_undo(window, tmp_path):
    reset(window)
    source = tmp_path / "source.gif"
    Image.new("RGB", (2, 1), "red").save(source, save_all=True,
        append_images=[Image.new("RGB", (2, 1), "blue")], duration=[100, 200], loop=0)
    count = len(window.project.visual_tracks)
    before = window.project._content()
    window._play_tick = 7
    with patch("fivegraft.media_ui.QFileDialog.getOpenFileName", return_value=(str(source), "")), \
            patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)):
        next(action for action in window.add_sprite_button.menu().actions() if action.text() == "GIF").trigger()
    flush()
    assert len(window.project.visual_tracks) == count + 1
    imported = window.project.active_track
    assert imported.sprite.costume_count == 3
    assert imported.sprite.program.stacks[0].event.tick == 7
    after = window.project._content()
    window.undo()
    flush()
    assert window.project._content() == before
    window.redo()
    flush()
    assert window.project._content() == after
    imported = window.project.active_track
    window.project.set_duration_ticks(60)
    timeline = tmp_path / "timeline.gif"
    with patch.object(ExportDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
            patch.object(window, "_choose_export_path", return_value=timeline):
        next(action for action in window.export_button.menu().actions() if action.text() == "GIF").trigger()
    assert timeline.is_file()
    with Image.open(timeline) as image:
        assert image.size == (window.project.width, window.project.height)
    sprite = tmp_path / "sprite.gif"
    with patch.object(ExportDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
            patch.object(window, "_choose_export_path", return_value=sprite):
        next(action for action in window._sprite_menu(imported.id).actions() if action.text() == "Export GIF").trigger()
    assert sprite.is_file()
    with Image.open(sprite) as image:
        assert image.size == (2, 1)


def test_invalid_gif_import_adds_no_rows(window, tmp_path):
    reset(window)
    source = tmp_path / "broken.gif"
    source.write_bytes(b"invalid")
    before = window.project._content()
    with patch("fivegraft.media_ui.QFileDialog.getOpenFileName", return_value=(str(source), "")), \
            patch("fivegraft.main_window.QMessageBox.warning") as warning:
        window.media.import_animation("GIF")
    assert warning.called
    assert window.project._content() == before
