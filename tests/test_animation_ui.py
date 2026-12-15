import os
import tempfile
from pathlib import Path
import unittest
from script_helpers import script_costumes
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

from fivegraft.animation import Sprite, new_id
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import CanvasResizeDialog
from fivegraft.project import SpriteTrack, Project
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


class SpriteUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window_for(self, project):
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        window.editor_tabs.setCurrentWidget(window.editor_panel)
        return window

    def close_window(self, window):
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()

    def test_checkerboard_buttons_are_independent_of_each_other_and_app_theme(self):
        project = Project.create(width=4, height=4, initially_saved=True)
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            light_canvas = window.canvas._checker_texture.copy()
            light_stage = window.preview._checker.copy()
            with patch("fivegraft.main_window.save_settings") as save:
                window.canvas_checker_button.click()
                save.assert_called_once()
            self.assertTrue(window.settings.canvas_checker_dark)
            self.assertFalse(window.settings.stage_checker_dark)
            self.assertNotEqual(window.canvas._checker_texture, light_canvas)
            self.assertEqual(window.preview._checker, light_stage)
            dark_canvas = window.canvas._checker_texture.copy()
            window.settings.appearance = "Dark"
            window._apply_appearance()
            self.assertEqual(window.canvas._checker_texture, dark_canvas)
            self.assertEqual(window.preview._checker, light_stage)
            with patch("fivegraft.main_window.save_settings"):
                window.stage_checker_button.click()
                window.canvas_checker_button.click()
            self.assertEqual(window.canvas._checker_texture, light_canvas)
            self.assertTrue(window.preview.checker_dark)
            self.assertFalse(window.canvas_checker_button.isChecked())
            self.assertTrue(window.stage_checker_button.isChecked())
            self.assertFalse(project.dirty)
            self.assertEqual(len(window._sprite_undo), 0)
            for button, zoom in ((window.canvas_checker_button, window.zoom_out_button),
                                  (window.stage_checker_button, window.stage_zoom_out_button)):
                self.assertFalse(button.icon().isNull())
                self.assertLess(button.geometry().right(), zoom.x())
        finally:
            self.close_window(window)

    def test_undo_redo_preserves_canvas_and_stage_views_even_when_sizes_change(self):
        project = Project.create(width=8, height=8)
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            project.active_document.set_pixel(0, 0, (255, 0, 0, 255))
            project.resize_sprite(project.active_visual_track_id, 12, 10)
            project.resize_stage(16, 16)
            window._sprite_edited()
            window.canvas.set_zoom(8)
            window.canvas.pan_x, window.canvas.pan_y = 17, -13
            window.preview.set_zoom(4)
            window.preview.pan_x, window.preview.pan_y = -11, 9

            def views():
                return [(view.zoom, view.pan_x, view.pan_y, view.fit_mode)
                        for view in (window.canvas, window.preview)]

            expected = views()
            window.undo()
            self.assertEqual(views(), expected)
            self.assertEqual((window.document.width, project.width), (8, 8))
            self.assertEqual(window.document.pixel(0, 0), (0, 0, 0, 0))
            window.redo()
            self.assertEqual(views(), expected)
            self.assertEqual((window.document.width, project.width), (12, 16))
            self.assertEqual(window.document.pixel(0, 0), (255, 0, 0, 255))
            self.assertEqual(window.zoom_label.text(), "800%")
            self.assertEqual(window.stage_zoom_label.text(), "400%")
            window.canvas.fit_to_window()
            window.preview.fit_to_window()
            expected = views()
            window.undo()
            self.assertEqual(views(), expected)
            window.redo()
            self.assertEqual(views(), expected)
        finally:
            self.close_window(window)

    def test_costume_navigation_preserves_canvas_view(self):
        project = Project.create(width=32, height=32)
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            window.add_costume()
            track = project.active_track
            window.canvas.set_zoom(8)
            window.canvas.pan_x, window.canvas.pan_y = 17, -13

            def view():
                return (window.canvas.zoom, window.canvas.pan_x,
                        window.canvas.pan_y, window.canvas.fit_mode)

            expected = view()
            window._select_costume(track.id, track.sprite.costumes[0].id, 0)
            self.assertEqual(view(), expected)
            window.seek(project.duration_ticks - 1)
            self.assertIs(window.document, track.sprite.costumes[0].drawing)
            self.assertEqual(view(), expected)
            window.seek(0)
            window._play_base_tick = project.duration_ticks - 1
            with patch.object(window, "_play_clock") as clock:
                clock.elapsed.return_value = 0
                window._play_step()
            self.assertIs(window.document, track.sprite.costumes[0].drawing)
            self.assertEqual(view(), expected)
            window.add_costume()
            self.assertEqual(view(), expected)
        finally:
            self.close_window(window)

    def test_stage_navigation_is_independent_and_dragging_uses_zoomed_coordinates(self):
        project = Project.create(width=16, height=16, initially_saved=True)
        project.active_document.set_pixel(8, 8, (255, 0, 0, 255))
        project.mark_saved()
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        project.mark_saved()
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            stage = window.preview
            for view, controls in ((stage, window.stage_zoom_controls), (window.canvas, window.zoom_controls)):
                self.assertIs(controls.parentWidget(), view)
                self.assertEqual(controls.geometry().right(), view.width() - 9)
                self.assertEqual(controls.geometry().bottom(), view.height() - 9)
            canvas_zoom = window.canvas.zoom
            before = stage.zoom
            window.stage_zoom_in_button.click()
            self.assertGreater(stage.zoom, before)
            self.assertEqual(window.canvas.zoom, canvas_zoom)
            point = QPoint(100, 100)
            for button, space in ((Qt.MouseButton.MiddleButton, False), (Qt.MouseButton.LeftButton, True)):
                stage.setFocus()
                if space:
                    QTest.keyPress(stage, Qt.Key.Key_Space)
                old_pan = stage.pan_x, stage.pan_y
                QTest.mousePress(stage, button, pos=point)
                QTest.mouseMove(stage, point + QPoint(20, 10))
                QTest.mouseRelease(stage, button, pos=point + QPoint(20, 10))
                if space:
                    QTest.keyRelease(stage, Qt.Key.Key_Space)
                self.assertEqual((stage.pan_x, stage.pan_y), (old_pan[0] + 20, old_pan[1] + 10))
            self.assertFalse(project.dirty)
            before = stage.zoom
            wheel = QWheelEvent(QPointF(point), QPointF(stage.mapToGlobal(point)), QPoint(), QPoint(0, -120),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(stage, wheel)
            self.assertLess(stage.zoom, before)
            self.assertEqual(window.stage_zoom_label.text(), f"{round(stage.zoom * 100)}%")
            rect = stage.image_rect()
            start = QPoint(round(rect.x() + 8.5 * stage.zoom), round(rect.y() + 8.5 * stage.zoom))
            end = start + QPoint(round(stage.zoom * 2), round(stage.zoom))
            QTest.mousePress(stage, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(stage, end)
            QTest.mouseRelease(stage, Qt.MouseButton.LeftButton, pos=end)
            self.assertEqual((project.active_track.sprite.x, project.active_track.sprite.y), (2, 1))
            self.assertEqual(len(window._sprite_undo), 1)
            zoom, pan = stage.zoom, (stage.pan_x, stage.pan_y)
            window.seek(project.duration_ticks)
            self.assertEqual((stage.zoom, (stage.pan_x, stage.pan_y)), (zoom, pan))
            window.stage_fit_button.click()
            self.assertTrue(stage.fit_mode)
            self.assertEqual((stage.pan_x, stage.pan_y), (0, 0))
        finally:
            self.close_window(window)

    def test_duplicate_sprite_menu_selects_copy_and_supports_undo_redo_and_save(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        source = project.active_track
        source.sprite.active_costume.drawing.set_pixel(1, 1, (1, 2, 3, 4))
        source.sprite.set_position(-1, 5)
        project.mark_saved()
        window = self.window_for(project)
        try:
            window._sprite_menu(source.id).actions()[1].trigger()
            duplicate_id = project.active_visual_track_id
            self.assertNotEqual(duplicate_id, source.id)
            self.assertEqual(len(project.visual_tracks), 2)
            self.assertIs(window.document, project.active_document)
            self.assertIsNot(window.document, source.sprite.active_costume.drawing)
            self.assertEqual((window.project.active_track.sprite.x, window.project.active_track.sprite.y), (-1, 5))
            self.assertEqual(len(window._sprite_undo), 1)
            window.undo()
            self.assertEqual(project.active_visual_track_id, source.id)
            self.assertEqual(len(project.visual_tracks), 1)
            self.assertFalse(project.dirty)
            window.redo()
            self.assertEqual(project.active_visual_track_id, duplicate_id)
            self.assertEqual(len(project.visual_tracks), 2)
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "duplicated.5graft"
                save_project(path, project)
                loaded = load_project(path)
                self.assertEqual(len(loaded.visual_tracks), 2)
                self.assertEqual(loaded.active_visual_track_id, duplicate_id)
                self.assertEqual(loaded.active_document.pixel(1, 1), (1, 2, 3, 4))
            with patch("fivegraft.project.MAX_VISUAL_TRACKS", 2), patch.object(QMessageBox, "warning") as warning:
                window._sprite_menu(duplicate_id).actions()[1].trigger()
                warning.assert_called_once()
            self.assertEqual(len(project.visual_tracks), 2)
            self.assertEqual(len(window._sprite_undo), 1)
        finally:
            self.close_window(window)

    def test_stage_drag_previews_coordinates_and_commits_once_with_undo(self):
        project = Project.create(width=8, height=8)
        sprite = project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(2, 2, (100, 150, 200, 255))
        sprite.add_costume(duplicate=True)
        project.mark_saved()
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        project.mark_saved()
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            preview = window.preview
            rect = preview.image_rect()
            scale = rect.width() / 8
            start = QPoint(round(rect.x() + 2.5 * scale), round(rect.y() + 2.5 * scale))
            end = start + QPoint(round(-3 * scale), round(2 * scale))
            pixels = [bytes(f.drawing.pixels) for f in sprite.costumes]
            QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(preview, end)
            self.assertEqual((sprite.x, sprite.y), (0, 0))
            self.assertFalse(project.dirty)
            self.assertEqual(window._stage_drag["position"], (-3, 2))
            self.assertEqual(len(window._sprite_undo), 0)
            QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=end)
            self.assertEqual((sprite.x, sprite.y), (-3, 2))
            self.assertEqual(len(window._sprite_undo), 1)
            self.assertEqual([bytes(f.drawing.pixels) for f in sprite.costumes], pixels)
            window.undo()
            self.assertEqual((project.active_track.sprite.x, project.active_track.sprite.y), (0, 0))
            self.assertFalse(project.dirty)
            window.redo()
            self.assertEqual((window.project.active_track.sprite.x, window.project.active_track.sprite.y), (-3, 2))
        finally:
            self.close_window(window)

    def test_stage_picking_includes_transparent_pixels_and_escape_discards_move(self):
        project = Project.create(width=8, height=8)
        bottom = project.active_track
        bottom.sprite.active_costume.drawing.set_pixel(2, 2, (255, 0, 0, 255))
        top = SpriteTrack(new_id(), "Top", Sprite(new_id(), "Top", 3, 3))
        top.sprite.set_position(1, 1)
        project.add_visual_track(top, select=False)
        project.mark_saved()
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        project.mark_saved()
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            preview = window.preview
            rect = preview.image_rect()
            scale = rect.width() / 8
            start = QPoint(round(rect.x() + 2.5 * scale), round(rect.y() + 2.5 * scale))
            end = start + QPoint(round(2 * scale), round(scale))
            QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=start)
            self.assertEqual(project.active_visual_track_id, top.id)
            QTest.mouseMove(preview, end)
            self.assertEqual(window._stage_drag["position"], (3, 2))
            QTest.keyClick(preview, Qt.Key.Key_Escape)
            QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=end)
            self.assertEqual((top.sprite.x, top.sprite.y), (1, 1))
            self.assertEqual((window.project.active_track.sprite.x, window.project.active_track.sprite.y), (1, 1))
            self.assertFalse(project.dirty)
            self.assertEqual(len(window._sprite_undo), 0)
            # Even a fully transparent top sprite owns its entire canvas bounds.
            QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=start)
            self.assertEqual(project.active_visual_track_id, top.id)
            self.assertEqual(len(window._sprite_undo), 0)
            outside = QPoint(round(rect.x() + 4.5 * scale), round(rect.y() + 2.5 * scale))
            QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=outside)
            self.assertEqual(project.active_visual_track_id, bottom.id)
            top.sprite.active_costume.drawing.set_pixel(1, 1, (0, 0, 255, 255))
            top.enabled = False
            QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=start)
            self.assertEqual(project.active_visual_track_id, bottom.id)
            bottom.enabled = False
            QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=start)
            self.assertIsNone(preview._press)
            QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=start)
        finally:
            self.close_window(window)

    def test_sprite_geometry_controls_edit_selected_row_with_undo_redo(self):
        project = Project.create(width=4, height=3, initially_saved=True)
        original = project.active_track
        sprite = Sprite(new_id(), "Small", 2, 2)
        sprite.set_position(1, -1)
        sprite.active_costume.drawing.set_pixel(1, 1, (7, 8, 9, 10))
        sprite.add_costume(duplicate=True)
        project.add_visual_track(SpriteTrack(new_id(), "Small", sprite))
        project.mark_saved()
        window = self.window_for(project)
        try:
            self.assertEqual(window.dimensions.text(), "Canvas 2 x 2")
            self.assertEqual([window.project.active_track.sprite.x, window.project.active_track.sprite.y], [1, -1])

            def resize(dialog):
                self.assertEqual((dialog.width_input.value(), dialog.height_input.value()), (2, 2))
                dialog.width_input.setValue(3)
                dialog.height_input.setValue(1)
                return QDialog.DialogCode.Accepted

            with patch.object(CanvasResizeDialog, "exec", resize):
                window.canvas_resize_button.click()
            sprite.set_position(-5, sprite.y)
            window._sprite_edited()
            sprite.set_position(sprite.x, 6)
            window._sprite_edited()
            self.assertEqual(len(window._sprite_undo), 3)
            self.assertTrue(project.dirty)
            self.assertEqual((project.width, project.height), (4, 3))
            self.assertEqual((original.sprite.width, original.sprite.height), (4, 3))
            self.assertEqual((sprite.width, sprite.height, sprite.x, sprite.y), (3, 1, -5, 6))
            self.assertEqual(window.dimensions.text(), "Canvas 3 x 1")
            for _ in range(3):
                window.undo()
            restored = project.active_track.sprite
            self.assertEqual((restored.width, restored.height, restored.x, restored.y), (2, 2, 1, -1))
            self.assertTrue(all(f.drawing.pixel(1, 1) == (7, 8, 9, 10) for f in restored.costumes))
            self.assertFalse(project.dirty)
            for _ in range(3):
                window.redo()
            self.assertEqual(window.dimensions.text(), "Canvas 3 x 1")
            self.assertEqual([window.project.active_track.sprite.x, window.project.active_track.sprite.y], [-5, 6])
            history = len(window._sprite_undo)
            window._select_costume(original.id, original.sprite.active_costume_id, 0)
            self.assertEqual(window.dimensions.text(), "Canvas 4 x 3")
            self.assertEqual((window.project.active_track.sprite.x, window.project.active_track.sprite.y), (0, 0))
            self.assertEqual(len(window._sprite_undo), history)
        finally:
            self.close_window(window)

    def test_offstage_sprite_remains_editable_in_local_coordinates(self):
        project = Project.create(width=8, height=8)
        sprite = project.active_track.sprite
        sprite.resize_canvas(2, 3)
        sprite.set_position(-20, 30)
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            window.select_tool("brush")
            window.canvas.set_color((12, 34, 56, 255))
            rect = window.canvas._image_rect()
            point = QPoint(round(rect.x() + 1.5 * window.canvas.zoom),
                           round(rect.y() + 2.5 * window.canvas.zoom))
            QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(window.document.pixel(1, 2), (12, 34, 56, 255))
            self.assertIs(window.canvas.display_provider(), window.document)
            self.assertEqual(bytes(project.composite(0).pixels), bytes(8 * 8 * 4))
            self.assertEqual((window.document.width, window.document.height), (2, 3))
            window.undo()
            self.assertEqual(window.document.pixel(1, 2), (0, 0, 0, 0))
        finally:
            self.close_window(window)

    def test_mixed_size_png_import_targets_row_and_failed_resize_keeps_geometry(self):
        project = Project.create(width=5, height=4)
        original = project.active_track
        sprite = Sprite(new_id(), "Small", 2, 1)
        small = SpriteTrack(new_id(), "Small", sprite)
        project.add_visual_track(small, select=False)
        window = self.window_for(project)
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "small.png"
                Image.new("RGBA", (3, 1), (1, 2, 3, 0)).save(path)
                # 80 bytes in the original row plus two 8-byte small costumes.
                with patch("fivegraft.main_window.MAX_PROJECT_RGBA_BYTES", 96), patch(
                        "fivegraft.media_ui.QFileDialog.getOpenFileNames", return_value=([str(path)], "")):
                    window.media.import_costumes(track_id=small.id)
                self.assertEqual(project.active_visual_track_id, original.id)
                self.assertEqual((sprite.costumes[-1].drawing.width, sprite.costumes[-1].drawing.height), (2, 1))
                self.assertEqual(bytes(sprite.costumes[-1].drawing.pixels), bytes((1, 2, 3, 0)) * 2)
                with patch("fivegraft.main_window.MAX_PROJECT_RGBA_BYTES", 96), patch.object(QMessageBox, "warning") as warning:
                    window.add_costume(track_id=small.id)
                    warning.assert_called_once()
                self.assertEqual(sprite.costume_count, 2)
            window._select_costume(small.id, sprite.active_costume_id, 0)
            history = len(window._sprite_undo)
            def resize(dialog):
                dialog.width_input.setValue(3)
                return QDialog.DialogCode.Accepted

            with patch("fivegraft.project.MAX_PROJECT_RGBA_BYTES", 96), patch.object(
                    QMessageBox, "warning") as warning, patch.object(CanvasResizeDialog, "exec", resize):
                window.canvas_resize_button.click()
                warning.assert_called_once()
            self.assertEqual(window.dimensions.text(), "Canvas 2 x 1")
            self.assertEqual(len(window._sprite_undo), history)
        finally:
            self.close_window(window)

    def test_new_rows_use_default_sprite_size_and_mp4_import_keeps_source_size(self):
        project = Project.create(width=2, height=2)
        project.active_track.sprite.resize_canvas(1, 1)
        project.active_track.sprite.set_position(3, 4)
        window = self.window_for(project)
        try:
            window.add_sprite_track()
            sprite = project.active_track.sprite
            self.assertEqual((sprite.width, sprite.height, sprite.x, sprite.y), (256, 256, 0, 0))
            imported = Sprite(new_id(), "Video", 4, 6)
            with patch("fivegraft.media_ui.QFileDialog.getOpenFileName", return_value=("video.mp4", "")), patch(
                    "fivegraft.media_ui.probe_mp4", return_value={"fps": 12, "duration": 1}), patch(
                    "fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)), patch(
                    "fivegraft.media_ui.load_mp4", return_value=(imported, None)) as decode:
                window.media.import_animation("MP4")
            self.assertNotIn("width", decode.call_args.kwargs)
            self.assertNotIn("height", decode.call_args.kwargs)
            self.assertEqual((window.document.width, window.document.height), (4, 6))
            self.assertEqual((imported.x, imported.y), (0, 0))
        finally:
            self.close_window(window)

    def test_new_project_has_one_canvas_and_selectable_timeline_costume(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        window = self.window_for(project)
        try:
            self.assertFalse(hasattr(window, "workspace_tabs"))
            self.assertFalse(hasattr(window, "image_list"))
            self.assertFalse(hasattr(window, "sprite_list"))
            self.assertEqual(len(project.active_track.sprite.costumes), 1)
            self.assertIs(window.document, project.active_track.sprite.active_costume.drawing)
            self.assertEqual(window.dimensions.text(), "Canvas 3 x 2")
            window.add_costume()
            self.assertEqual(len(project.active_track.sprite.costumes), 2)
            window._select_costume(project.active_track.id, project.active_track.sprite.costumes[0].id, 0)
            self.assertIs(window.document, project.active_track.sprite.costumes[0].drawing)
        finally:
            self.close_window(window)

    def test_costume_edits_and_alignment_are_undoable_without_affecting_other_costumes(self):
        project = Project.create(width=3, height=3, initially_saved=True)
        sprite = project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        selected = sprite.add_costume()
        selected.drawing.set_pixel(0, 0, (0, 0, 255, 128))
        window = self.window_for(project)
        try:
            window.image_alignment_buttons[("bottom", "right")].click()
            self.assertEqual(selected.drawing.pixel(2, 2), (0, 0, 255, 128))
            self.assertEqual(sprite.costumes[0].drawing.pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            self.assertEqual(project.active_track.sprite.active_costume.drawing.pixel(0, 0),
                             (0, 0, 255, 128))
            window.redo()
            self.assertEqual(project.active_track.sprite.active_costume.drawing.pixel(2, 2),
                             (0, 0, 255, 128))
        finally:
            self.close_window(window)

    def test_png_import_creates_independent_costumes_and_png_export_uses_active_costume(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        project.resize_stage(4, 4)
        window = self.window_for(project)
        try:
            with tempfile.TemporaryDirectory() as folder:
                a, b = Path(folder) / "a.png", Path(folder) / "b.png"
                Image.new("RGBA", (2, 2), (1, 2, 3, 4)).save(a)
                Image.new("RGBA", (2, 2), (5, 6, 7, 8)).save(b)
                with patch("fivegraft.main_window.QFileDialog.getOpenFileNames",
                           return_value=([str(b), str(a)], "")):
                    window.media.import_costumes()
                self.assertEqual(project.active_track.sprite.costume_count, 3)
                self.assertEqual(project.active_track.sprite.costumes[1].drawing.pixel(0, 0), (1, 2, 3, 4))
                self.assertEqual(project.active_track.sprite.costumes[2].drawing.pixel(0, 0), (5, 6, 7, 8))
                output = Path(folder) / "out.png"
                with patch("fivegraft.main_window.QFileDialog.getSaveFileName",
                           return_value=(str(output), "")):
                    window.export_costume_png()
                with Image.open(output) as image:
                    self.assertEqual(image.size, (2, 2))
                    self.assertEqual(image.convert("RGBA").getpixel((0, 0)), (5, 6, 7, 8))
                self.assertTrue(project.dirty)
        finally:
            self.close_window(window)

    def test_onion_skins_use_neighboring_costumes_and_do_not_change_pixels(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        sprite = project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        sprite.add_costume()
        window = self.window_for(project)
        try:
            before = bytes(sprite.costumes[0].drawing.pixels)
            window.onion_enabled.setChecked(True)
            self.assertEqual(window.canvas.onion_documents, [sprite.costumes[0].drawing])
            window._select_costume(project.active_track.id, sprite.costumes[0].id, 0)
            self.assertEqual(window.canvas.onion_documents, [])
            self.assertEqual(window.canvas.onion_documents_front, [sprite.costumes[1].drawing])
            self.assertEqual(bytes(sprite.costumes[0].drawing.pixels), before)
        finally:
            self.close_window(window)

    def test_sprite_crop_uses_bounds_across_all_costumes_and_undo_restores(self):
        project = Project.create(width=5, height=4, initially_saved=True)
        sprite = project.active_track.sprite
        sprite.costumes[0].drawing.set_pixel(1, 1, (1, 2, 3, 4))
        second = sprite.add_costume()
        second.drawing.set_pixel(3, 2, (5, 6, 7, 8))
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        project.mark_saved()
        window = self.window_for(project)
        try:
            def accept_crop(dialog):
                self.assertEqual(dialog.crop_to_content_checkbox.accessibleName(),
                                 "Crop sprite costumes to visible pixels")
                dialog.crop_to_content_checkbox.setChecked(True)
                self.assertEqual((dialog.width_input.value(), dialog.height_input.value()), (3, 2))
                return QDialog.DialogCode.Accepted
            with patch.object(CanvasResizeDialog, "exec", accept_crop):
                window.resize_sprite_canvas()
            self.assertEqual((project.width, project.height), (5, 4))
            self.assertEqual((sprite.width, sprite.height, sprite.x, sprite.y), (3, 2, 1, 1))
            self.assertEqual(sprite.costumes[0].drawing.pixel(0, 0), (1, 2, 3, 4))
            self.assertEqual(sprite.costumes[1].drawing.pixel(2, 1), (5, 6, 7, 8))
            self.assertIs(window.document, sprite.active_costume.drawing)
            self.assertIs(window.canvas.document, window.document)
            self.assertEqual(project.composite(0).pixel(1, 1), (1, 2, 3, 4))
            window.undo()
            self.assertEqual((project.active_track.sprite.width, project.active_track.sprite.height), (5, 4))
            self.assertEqual((project.active_track.sprite.x, project.active_track.sprite.y), (0, 0))
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "cropped.5graft"
                save_project(path, project)
                self.assertEqual(load_project(path).width, 5)
        finally:
            self.close_window(window)

    def test_import_appends_sprite_and_can_be_undone(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        original = project.active_track.sprite
        imported = Sprite(new_id(), "Imported", 3, 3)
        imported.active_costume.drawing.set_pixel(0, 0, (9, 8, 7, 6))
        imported.active_costume.drawing.set_pixel(2, 2, (1, 2, 3, 0))
        imported.set_position(-50, 70)
        window = self.window_for(project)
        try:
            window.media._append_import(imported, "Imported")
            self.assertIs(project.active_track.sprite, imported)
            self.assertEqual(len(project.visual_tracks), 2)
            self.assertIs(project.visual_tracks[0].sprite, original)
            self.assertEqual(window.document.pixel(0, 0), (9, 8, 7, 6))
            self.assertEqual((imported.width, imported.height, imported.x, imported.y), (3, 3, 0, 0))
            self.assertEqual((window.document.width, window.document.height), (3, 3))
            self.assertEqual(window.document.pixel(2, 2), (1, 2, 3, 0))
            window.undo()
            self.assertEqual(len(project.visual_tracks), 1)
            self.assertEqual((project.active_track.sprite.width, project.active_track.sprite.height), (2, 2))
        finally:
            self.close_window(window)

    def test_failed_import_leaves_the_current_costume_editable(self):
        project = Project.create(width=2, height=2)
        window = self.window_for(project)
        try:
            imported = Sprite(new_id(), "Too large", 3, 3)
            with patch("fivegraft.project.MAX_PROJECT_RGBA_BYTES", 16):
                with self.assertRaises(ValueError):
                    window.media._append_import(imported, "Too large")
            self.assertEqual(len(project.visual_tracks), 1)
            self.assertIs(window.document, project.active_document)
            self.assertIs(window.canvas.document, project.active_document)
            self.assertEqual(len(window._sprite_undo), 0)
        finally:
            self.close_window(window)

    def test_canvas_resize_preview_updates_without_mutating_costumes(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        sprite = project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(1, 1, (255, 0, 0, 255))
        sprite.add_costume(duplicate=True)
        project.mark_saved()
        window = self.window_for(project)
        original = [bytes(costume.drawing.pixels) for costume in sprite.costumes]
        try:
            def cancel_after_preview(dialog):
                def colors():
                    image = dialog.preview_label.pixmap().toImage()
                    return {image.pixelColor(x, y).getRgb()
                            for x in range(image.width()) for y in range(image.height())}

                self.assertIsNotNone(dialog.crop_to_content_checkbox)
                self.assertFalse(dialog.crop_to_content_checkbox.isChecked())
                self.assertIn((255, 0, 0, 255), colors())
                dialog.width_input.setValue(1)
                self.assertNotIn((255, 0, 0, 255), colors())
                dialog.width_input.setValue(4)
                self.assertIn((255, 0, 0, 255), colors())
                self.assertEqual(dialog.preview_label.pixmap().toImage().pixelColor(200, 40).name(), "#d0d0d0")
                dialog.height_input.setValue(1)
                self.assertNotIn((255, 0, 0, 255), colors())
                self.assertEqual((sprite.width, sprite.height), (2, 2))
                self.assertEqual([bytes(costume.drawing.pixels) for costume in sprite.costumes], original)
                return QDialog.DialogCode.Rejected

            with patch.object(CanvasResizeDialog, "exec", cancel_after_preview):
                window.resize_sprite_canvas()
            self.assertFalse(project.dirty)
            self.assertEqual(len(window._sprite_undo), 0)
            self.assertEqual((sprite.width, sprite.height), (2, 2))
        finally:
            self.close_window(window)

    def test_stage_growth_preview_reveals_offstage_pixels_without_mutating_project(self):
        project = Project.create(width=2, height=2)
        sprite = project.active_track.sprite
        sprite.set_position(2, 0)
        sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        project.mark_saved()
        window = self.window_for(project)
        try:
            def cancel_after_preview(dialog):
                dialog.width_input.setValue(4)
                image = dialog.preview_label.pixmap().toImage()
                colors = {image.pixelColor(x, y).getRgb() for x in range(image.width()) for y in range(image.height())}
                self.assertIn((255, 0, 0, 255), colors)
                self.assertEqual((project.width, project.height), (2, 2))
                return QDialog.DialogCode.Rejected
            with patch.object(CanvasResizeDialog, "exec", cancel_after_preview):
                window.resize_sprite_stage()
            self.assertEqual((sprite.x, sprite.y), (2, 0))
            self.assertEqual(len(window._sprite_undo), 0)
        finally:
            self.close_window(window)


if __name__ == "__main__":
    unittest.main()
