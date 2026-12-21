import pytest
from qt_helpers import close_window, make_window, qt_app
import math
import json
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QKeySequence, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox
from PIL import Image

from fivegraft.app import apply_app_font, available_fonts
from fivegraft.canvas import CanvasWidget
from fivegraft.color_picker import ColorPicker
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import CanvasResizeDialog, CanvasSizeDialog, CustomAppearanceDialog, SettingsDialog
from fivegraft.model import DEFAULT_SIZE, MAX_SIZE, PixelDocument, TRANSPARENT
from fivegraft.png_io import load_png
from fivegraft.project import Project


class TestEditorSmoke:
    @classmethod
    def setup_class(cls):
        cls.app = qt_app()
        cls.app.setApplicationName("5graft-test")

    def setup_method(self):
        self.window = make_window(Project.create(width=32, height=32, initially_saved=True))
        self.window.editor_tabs.setCurrentWidget(self.window.editor_panel)
        self.window.show()
        self.app.processEvents()
        self.edits = []
        self.window.canvas.edited.connect(lambda: self.edits.append(1))
        self.mark_document()

    def mark_document(self, document=None):
        """Start counting committed canvas actions from the current pixels."""
        self.edits.clear()
        self._marked_document = (document or self.window.document)._snapshot()

    def document_changed(self, document=None):
        return (document or self.window.document)._snapshot() != self._marked_document

    def teardown_method(self):
        self.window.project.mark_saved()
        close_window(self.window)

    def test_canvas_size_dialogs_share_document_limits(self):
        for dialog in (CanvasSizeDialog("New canvas", DEFAULT_SIZE, DEFAULT_SIZE, self.window),
                       CanvasResizeDialog(self.window.document.width, self.window.document.height, self.window)):
            assert dialog.width_input.maximum() == MAX_SIZE
            assert dialog.height_input.maximum() == MAX_SIZE
            assert dialog.width_input.minimum() == 1
            assert dialog.height_input.minimum() == 1
            dialog.close()

    def test_canvas_stroke_and_save_always_asks_for_path(self):
        canvas = self.window.canvas
        rect = canvas._image_rect()
        first = QPoint(int(rect.x() + canvas.zoom / 2), int(rect.y() + canvas.zoom / 2))
        last = QPoint(int(rect.x() + canvas.zoom * 5.5), int(rect.y() + canvas.zoom / 2))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseMove(canvas, last)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=last)
        for x in range(6):
            assert self.window.document.pixel(x, 0) == self.window.active_color
        assert self.document_changed()
        with tempfile.TemporaryDirectory() as folder:
            first_path = str(Path(folder) / "first.png")
            second_path = str(Path(folder) / "second.png")
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName",
                       side_effect=[(first_path, ""), (second_path, "")]) as choose:
                assert self.window.export_costume_png()
                assert self.window.export_costume_png()
                assert choose.call_count == 2
            # PNG export is not a native project save.
            assert self.document_changed()
            assert bytes(load_png(second_path).pixels) == bytes(self.window.document.pixels)

    def test_unsaved_cancel_keeps_image(self):
        self.window.document.begin_action()
        self.window.document.set_pixel(0, 0, (1, 2, 3, 4))
        self.window.document.commit_action()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Cancel):
            # A canceled message box has no selected Save or Discard button.
            assert not self.window._confirm_unsaved()
        assert self.document_changed()

    def test_declined_overwrite_does_not_replace_png(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keep.png"
            path.write_bytes(b"existing file")
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")), \
                 patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                assert not self.window.export_costume_png()
            assert path.read_bytes() == b"existing file"

    def test_deleted_recent_color_persists_when_picker_is_canceled(self):
        self.window.settings.recent_colors = ["#AABBCCFF", "#11223380"]

        def delete_then_cancel(picker):
            picker.recent_colors.pop(0)
            return QDialog.DialogCode.Rejected

        with patch.object(ColorPicker, "exec", delete_then_cancel), \
             patch("fivegraft.main_window.save_settings") as save:
            self.window.choose_color()

        assert self.window.settings.recent_colors == ["#11223380"]
        save.assert_called_once_with(self.window.settings)

    def test_theme_change_does_not_change_pixels(self):
        self.window.document.begin_action()
        self.window.document.set_pixel(1, 1, (8, 9, 10, 11))
        self.window.document.commit_action()
        before = bytes(self.window.document.pixels)
        self.window.settings.appearance = "Custom"
        self.window.settings.custom_primary = "#00FF00"
        self.window.settings.custom_secondary = "#E877AD"
        self.window._apply_appearance()
        assert bytes(self.window.document.pixels) == before

    def test_secondary_color_can_be_chosen_and_restored(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.appearance.setCurrentText("Custom")
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        assert editor.color_buttons["primary"].text() == "#AA7FFF"
        assert editor.color_buttons["secondary"].text() == "#D47FFF"

        def choose_color(picker):
            picker.current = (18, 52, 86, 128)
            return QDialog.DialogCode.Accepted

        with patch.object(ColorPicker, "exec", choose_color):
            editor.color_buttons["secondary"].click()
        assert editor.draft.custom_secondary == "#12345680"
        assert editor.color_buttons["secondary"].text() == "#12345680"
        assert dialog.draft.custom_secondary == "#D47FFF"
        dialog._restore_defaults()
        assert dialog.draft.custom_primary == "#AA7FFF"
        assert dialog.draft.custom_secondary == "#D47FFF"
        assert not dialog.edit_custom_button.isVisible()
        editor.close()
        dialog.close()

    def test_custom_colors_open_in_separate_dialog(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.app.processEvents()
        assert not hasattr(dialog, "color_buttons")
        for appearance in ("System", "Light", "Dark", "Midnight"):
            dialog.appearance.setCurrentText(appearance)
            assert not dialog.edit_custom_button.isVisible()
        dialog.appearance.setCurrentText("Custom")
        assert dialog.edit_custom_button.isVisible()
        with patch.object(CustomAppearanceDialog, "exec", return_value=QDialog.DialogCode.Rejected) as opened:
            dialog.appearance.activated.emit(dialog.appearance.currentIndex())
            dialog.edit_custom_button.click()
        assert opened.call_count == 2
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        assert set(editor.color_buttons) == {"background", "primary", "secondary", "text", "block_text"}
        assert editor.import_colors.isEnabled()
        assert editor.export_colors.isEnabled()
        editor.close()
        dialog.appearance.setCurrentText("Dark")
        assert not dialog.edit_custom_button.isVisible()
        dialog.close()

    def test_custom_editor_accepts_only_saved_changes(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.appearance.setCurrentText("Custom")

        def edit(editor):
            editor.draft.custom_primary = "#12345678"
            editor.draft.custom_block_colors["Sound"] = {"source": "custom", "color": "#FEDCBA80"}
            return QDialog.DialogCode.Accepted

        with patch.object(CustomAppearanceDialog, "exec", edit):
            dialog._edit_custom_colors()
        assert dialog.draft.custom_primary == "#12345678"
        assert dialog.draft.custom_block_colors["Sound"] == {"source": "custom", "color": "#FEDCBA80"}

        def cancel(editor):
            editor.draft.custom_block_colors["Sound"]["color"] = "#000000"
            return QDialog.DialogCode.Rejected

        with patch.object(CustomAppearanceDialog, "exec", cancel):
            dialog._edit_custom_colors()
        assert dialog.draft.custom_primary == "#12345678"
        assert dialog.draft.custom_block_colors["Sound"]["color"] == "#FEDCBA80"
        dialog.close()

    def test_category_color_rows_select_one_source_and_preserve_custom_color(self):
        from fivegraft.block_registry import CATEGORIES
        editor = CustomAppearanceDialog(self.window.settings, self.window)
        editor.show()
        self.app.processEvents()
        assert tuple(editor.category_groups) == CATEGORIES
        for name, group in editor.category_groups.items():
            options = {button.property("color_source"): button for button in group.buttons()}
            assert set(options) == {"primary", "secondary", "custom"}
            assert group.checkedButton() == options[self.window.settings.custom_block_colors[name]["source"]]
            color_button = editor.category_color_buttons[name]
            assert color_button.isHidden() == (self.window.settings.custom_block_colors[name]["source"] != "custom")
            options["custom"].click()
            assert not color_button.isHidden()
            assert sum(button.isChecked() for button in options.values()) == 1

            def choose_color(picker):
                picker.current = (18, 52, 86, 128)
                return QDialog.DialogCode.Accepted

            with patch.object(ColorPicker, "exec", choose_color):
                color_button.click()
            assert color_button.text() == "#12345680"
            options["primary"].click()
            assert color_button.isHidden()
            options["secondary"].click()
            assert color_button.isHidden()
            options["custom"].click()
            assert not color_button.isHidden()
            assert color_button.text() == "#12345680"
            assert self.window.settings.custom_block_colors[name] != editor.draft.custom_block_colors[name]
        original_font = self.app.font()
        original_palette = self.app.palette()
        try:
            for appearance, filename in (("Dark", "Roboto-Regular.ttf"), ("Light", "W95F.otf")):
                self.window.settings.appearance = appearance
                self.window.settings.font = filename
                apply_app_font(self.app, filename)
                self.window._apply_appearance(font_changed=True)
                self.app.processEvents()
                # Font changes post another layout request after the first pass.
                self.app.processEvents()
                for name, group in editor.category_groups.items():
                    assert group.checkedButton().property("color_source") == "custom"
        finally:
            self.app.setFont(original_font)
            self.app.setPalette(original_palette)
        editor.close()

    def test_custom_starts_with_selected_theme_colors(self):
        for appearance in ("Light", "Dark", "Midnight"):
            self.window.settings.appearance = appearance
            self.window._apply_appearance()
            expected = self.window.theme.colors
            dialog = SettingsDialog(self.window.settings, self.window)
            dialog.appearance.setCurrentText("Custom")
            editor = CustomAppearanceDialog(dialog.draft, dialog)
            assert {name: button.text() for name, button in editor.color_buttons.items()} == {name: expected[name] for name, _ in CustomAppearanceDialog.COLOR_LABELS}
            editor.close()
            dialog.close()

    def test_appearance_menu_lists_available_presets(self):
        from fivegraft.appearance import appearance_options
        dialog = SettingsDialog(self.window.settings, self.window)
        assert [dialog.appearance.itemText(i) for i in range(dialog.appearance.count())] == list(appearance_options())
        dialog.close()

    def test_custom_colors_round_trip_with_transparency(self):
        from fivegraft.settings import load_settings, save_settings
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.appearance.setCurrentText("Custom")
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        colors = {"background": "#10203000", "primary": "#00FF0080",
                  "secondary": "#11223300", "text": "#ABCDEF80",
                  "block_text": "#DEADBE00"}
        editor.draft.custom_block_colors["Control"] = {"source": "custom", "color": "#65432180"}
        editor.draft.custom_block_colors["Sound"]["source"] = "secondary"
        from copy import deepcopy
        block_colors = deepcopy(editor.draft.custom_block_colors)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "colors.json"
            for name, value in colors.items():
                setattr(editor.draft, f"custom_{name}", value)
            editor._refresh_colors()
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                editor._export_custom_colors()
            assert json.loads(path.read_text(encoding="utf-8")) == colors | {"block_colors": block_colors}
            for name in colors:
                setattr(editor.draft, f"custom_{name}", "#FFFFFF")
            editor.draft.custom_block_colors["Control"]["color"] = "#000000"
            with patch("fivegraft.main_window.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                editor._import_custom_colors()
            assert {name: getattr(editor.draft, f"custom_{name}") for name in colors} == colors
            assert editor.draft.custom_block_colors == block_colors
            assert editor.category_groups["Control"].checkedButton().property("color_source") == "custom"
            assert not editor.category_color_buttons["Control"].isHidden()
            settings_path = Path(folder) / "settings.json"
            save_settings(editor.draft, settings_path)
            loaded = load_settings(settings_path)
            assert {name: getattr(loaded, f"custom_{name}") for name in colors} == colors
            assert loaded.custom_block_colors == block_colors
        editor.close()
        dialog.close()

    def test_transparent_primary_recolors_icon_markers(self):
        from PySide6.QtGui import QImage, QPixmap
        from fivegraft.resources import recolor_accent_pixels
        image = QImage(2, 1, QImage.Format.Format_RGBA8888)
        image.setPixelColor(0, 0, QColor(255, 0, 0, 128))
        image.setPixelColor(1, 0, QColor(10, 20, 30, 128))
        result = recolor_accent_pixels(QPixmap.fromImage(image), QColor(50, 60, 70, 128)).toImage()
        marker = result.pixelColor(0, 0)
        assert marker.alpha() == 64
        assert (all(abs(actual - expected) <= 2 for actual, expected in
                            zip(marker.getRgb()[:3], (50, 60, 70))))
        untouched = result.pixelColor(1, 0)
        assert untouched.alpha() == 128
        assert (all(abs(actual - expected) <= 2 for actual, expected in
                            zip(untouched.getRgb()[:3], (10, 20, 30))))

    def test_invalid_custom_color_import_keeps_existing_values(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.appearance.setCurrentText("Custom")
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        original = editor.draft.custom_primary
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "colors.json"
            path.write_text('{"primary": "#123456"}', encoding="utf-8")
            with patch("fivegraft.main_window.QFileDialog.getOpenFileName", return_value=(str(path), "")), \
                    patch.object(QMessageBox, "warning") as warning:
                editor._import_custom_colors()
            warning.assert_called_once()
            assert editor.draft.custom_primary == original
        editor.close()
        dialog.close()

    def test_font_setting_can_be_changed_and_reset(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        assert [dialog.font.itemText(i) for i in range(dialog.font.count())] == ["W95F", "Roboto"]
        assert dialog.font.currentData() == "W95F.otf"
        dialog.font.setCurrentIndex(dialog.font.findData("Roboto-Regular.ttf"))
        with patch("fivegraft.main_window.save_settings"):
            dialog._save()
        assert dialog.draft.font == "Roboto-Regular.ttf"
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.font.setCurrentIndex(dialog.font.findData("Roboto-Regular.ttf"))
        dialog._restore_defaults()
        assert dialog.font.currentData() == "W95F.otf"
        dialog.close()

    def test_playback_updates_accessible_action_name(self):
        button = self.window.timeline.play_button
        idle_name = button.accessibleName()
        assert idle_name
        self.window._play_timer.start(100000)
        try:
            self.window.timeline._refresh_play_icons()
            assert button.accessibleName()
            assert button.accessibleName() != idle_name
        finally:
            self.window._play_timer.stop()
            self.window.timeline._refresh_play_icons()
        assert button.accessibleName() == idle_name

    def test_pixelated_playback_falls_back_to_text_when_assets_are_missing(self):
        self.window.settings.font = "W95F.otf"
        with patch("fivegraft.resources.asset_path", return_value=Path("missing.png")):
            self.window._apply_appearance()
        for button in (self.window.timeline.play_button, self.window.timeline.stage_play_button,
                       self.window.sounds_panel.play_button):
            assert button.icon().isNull()
            assert button.text() == "Play"

    def test_zoom_and_settings_controls_have_accessible_names(self):
        controls = (self.window.zoom_out_button, self.window.fit_button,
                    self.window.zoom_in_button, self.window.settings_button)
        for button in controls:
            assert button.accessibleName()

    def test_oversized_open_keeps_current_document(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "too-large.png"
            Image.new("RGBA", (MAX_SIZE + 1, 1)).save(path)
            before = self.window.document
            with patch("fivegraft.main_window.QFileDialog.getOpenFileNames", return_value=([str(path)], "")), \
                 patch("fivegraft.main_window.QMessageBox.warning"):
                self.window.media.import_costumes()
            assert self.window.document is before

    def test_outlined_rectangle_tool_preview_and_commit(self):
        assert self.window.canvas.tool == "brush"
        assert list(self.window.tool_buttons)[-4:] == ["rectangle", "outlined_rectangle", "filled_ellipse", "outlined_ellipse"]
        for button in self.window.tool_buttons.values():
            assert button.accessibleName()
        self.window.select_tool("outlined_rectangle")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        first = QPoint(int(rect.x() + canvas.zoom * 1.5), int(rect.y() + canvas.zoom * 1.5))
        last = QPoint(int(rect.x() + canvas.zoom * 4.5), int(rect.y() + canvas.zoom * 4.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseMove(canvas, last)
        assert self.window.document.pixel(1, 1) == TRANSPARENT
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=last)
        assert self.window.document.pixel(1, 1) == self.window.active_color
        assert self.window.document.pixel(4, 4) == self.window.active_color
        assert self.window.document.pixel(2, 2) == TRANSPARENT
        assert len(self.edits) == 1

    def test_select_tool_previews_then_moves_rectangular_pixels_once(self):
        document = self.window.document
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 128)
        document.set_pixel(1, 1, red)
        document.set_pixel(2, 2, blue)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        canvas = self.window.canvas
        # Keep drag points inside pixels, away from the selection's resize handles.
        canvas.set_zoom(32)
        canvas.pan_x = 20 - (canvas.width() - document.width * canvas.zoom) / 2
        canvas.pan_y = 20 - (canvas.height() - document.height * canvas.zoom) / 2
        rect = canvas._image_rect()

        def point(x, y):
            return QPoint(int(rect.x() + canvas.zoom * (x + 0.5)),
                          int(rect.y() + canvas.zoom * (y + 0.5)))

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(1, 1))
        QTest.mouseMove(canvas, point(2, 2))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(2, 2))
        assert canvas.selection == (1, 1, 2, 2)
        assert len(self.edits) == 0

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(1, 1))
        QTest.mouseMove(canvas, point(4, 3))
        assert document.pixel(1, 1) == red
        assert document.pixel(4, 3) == TRANSPARENT
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(4, 3))

        assert canvas.selection == (4, 3, 5, 4)
        assert document.pixel(1, 1) == TRANSPARENT
        assert document.pixel(4, 3) == red
        assert document.pixel(5, 4) == blue
        assert len(self.edits) == 1
        self.window.undo()
        assert canvas.selection is None
        assert self.window.document.pixel(1, 1) == red
        assert self.window.document.pixel(2, 2) == blue
        assert self.window.document.pixel(4, 3) == TRANSPARENT

    def test_blank_marquee_clears_selection_without_editing_pixels(self):
        document = self.window.document
        document.set_pixel(1, 1, (0, 0, 0, 1))
        document.set_pixel(5, 5, (123, 45, 67, 0))
        self.mark_document(document)
        before = bytes(document.pixels)
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()

        def point(x, y):
            return QPoint(round(rect.x() + canvas.zoom * (x + 0.5)),
                          round(rect.y() + canvas.zoom * (y + 0.5)))

        for start, end in (((4, 4), (6, 6)), ((6, 6), (4, 4)), ((5, 5), (5, 5))):
            canvas.clear_selection()
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(0, 0))
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(2, 2))
            assert canvas.selection == (1, 1, 1, 1)
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(*start))
            QTest.mouseMove(canvas, point(*end))
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(*end))
            assert canvas.selection is None
            assert canvas._visible_selection() is None
            assert canvas._selection_handle_placement is None
            assert not self.window.copy_selection_button.isEnabled()
            assert bytes(document.pixels) == before
            assert len(self.edits) == 0
            assert not self.document_changed(document)

    def test_selection_edge_stretch_rotate_copy_and_paste(self):
        document = self.window.document
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 255)
        document.set_pixel(1, 1, red)
        document.set_pixel(2, 1, blue)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()

        def point(x, y):
            return QPoint(int(rect.x() + canvas.zoom * (x + 0.5)),
                          int(rect.y() + canvas.zoom * (y + 0.5)))

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(1, 1))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(2, 1))
        assert self.window.copy_selection_button.isEnabled()
        # The configured default is below; selecting a wide row must not
        # silently override that explicit placement preference.
        assert canvas._selection_handle_placement == "bottom"
        right_handle = QPoint(int(rect.x() + 3 * canvas.zoom),
                              int(rect.y() + 1.5 * canvas.zoom))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=right_handle)
        QTest.mouseMove(canvas, point(4, 1))
        assert document.pixel(3, 1) == TRANSPARENT
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(4, 1))
        assert canvas.selection == (1, 1, 4, 1)
        assert [document.pixel(x, 1) for x in range(1, 5)] == [red, red, blue, blue]
        assert len(self.edits) == 1

        self.window.copy_selection()
        canvas._selection_handle_placement = "bottom"
        selection_rect = canvas._selection_screen_rect()
        rotation_handle = canvas._rotation_handle_position(selection_rect)
        center = selection_rect.center()
        distance = rotation_handle.y() - center.y()
        end_rotation = QPoint(round(center.x() - distance), round(center.y()))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=rotation_handle.toPoint())
        QTest.mouseMove(canvas, end_rotation)
        assert document.pixel(1, 1) == red
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end_rotation)
        assert canvas.selection == (3, 0, 3, 3)
        assert [document.pixel(3, y) for y in range(4)] == [red, red, blue, blue]
        assert len(self.edits) == 2
        self.window.paste_selection()
        assert canvas.selection == (4, 1, 7, 1)
        assert canvas.has_floating_selection
        assert len(self.edits) == 2
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(4, 1))
        QTest.mouseMove(canvas, point(6, 3))
        assert document.pixel(6, 3) == TRANSPARENT
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(6, 3))
        assert canvas.selection == (6, 3, 9, 3)
        assert [document.pixel(x, 3) for x in range(6, 10)] == [red, red, blue, blue]
        assert len(self.edits) == 3
        self.window.undo()
        assert canvas.selection is None
        assert self.window.document.pixel(6, 3) == TRANSPARENT
        assert self.window.paste_selection_button.isEnabled()

    def test_selection_action_buttons_work_when_clicked(self):
        canvas = self.window.canvas
        document = self.window.document
        selection_buttons = (self.window.copy_selection_button, self.window.delete_selection_button,
                             self.window.flip_horizontal_button, self.window.flip_vertical_button)
        for appearance in ("Light", "Dark"):
            self.window.settings.appearance = appearance
            self.window._apply_appearance()
            for button in (*selection_buttons, self.window.paste_selection_button):
                assert not button.isEnabled()
        colors = [(255, 0, 0, 255), (0, 255, 0, 255),
                  (0, 0, 255, 255), (255, 255, 0, 255)]
        for (x, y), color in zip(((2, 2), (3, 2), (2, 3), (3, 3)), colors):
            document.set_pixel(x, y, color)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        rect = canvas._image_rect()
        def point(x, y):
            return QPoint(round(rect.x() + canvas.zoom * (x + .5)),
                          round(rect.y() + canvas.zoom * (y + .5)))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(2, 2))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(3, 3))
        assert canvas.selection == (2, 2, 3, 3)
        assert all(button.isEnabled() for button in selection_buttons)

        def click(button):
            canvas.setFocus()
            self.app.processEvents()
            assert button.isEnabled()
            assert self.window.childAt(button.mapTo(self.window, button.rect().center())) is button
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.app.processEvents()

        click(self.window.copy_selection_button)
        assert canvas._clipboard is not None
        click(self.window.flip_horizontal_button)
        assert [document.pixel(x, y) for y in (2, 3) for x in (2, 3)] == [colors[1], colors[0], colors[3], colors[2]]
        click(self.window.flip_vertical_button)
        assert [document.pixel(x, y) for y in (2, 3) for x in (2, 3)] == list(reversed(colors))
        click(self.window.delete_selection_button)
        assert all(document.pixel(x, y) == TRANSPARENT for y in (2, 3) for x in (2, 3))
        assert all(not button.isEnabled() for button in selection_buttons)
        click(self.window.paste_selection_button)
        assert canvas.has_floating_selection
        assert canvas.selection == (0, 0, 1, 1)
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        assert [document.pixel(x, y) for y in (0, 1) for x in (0, 1)] == colors

    def test_selection_corner_handles_resize_both_axes_and_commit_once(self):
        cases = (("top_left", (0, 0), (0, 0, 2, 2)),
                 ("top_right", (3, 0), (1, 0, 3, 2)),
                 ("bottom_left", (0, 3), (0, 1, 2, 3)),
                 ("bottom_right", (3, 3), (1, 1, 3, 3)),
                 ("bottom_right", (1, 1), (1, 1, 1, 1)))
        for corner, target_pixel, expected in cases:
            document = PixelDocument(4, 4)
            color = (12, 34, 56, 78)
            for y in (1, 2):
                for x in (1, 2):
                    document.set_pixel(x, y, color)
            before = bytes(document.pixels)
            canvas = CanvasWidget(document)
            edits = []
            canvas.edited.connect(lambda: edits.append(1))
            canvas.resize(400, 400)
            canvas.set_zoom(32)
            canvas.set_tool("select")
            canvas.selection = (1, 1, 2, 2)
            canvas.show()
            self.app.processEvents()
            try:
                handle = canvas._handle_positions(canvas._selection_screen_rect())[corner]
                assert canvas._handle_at(handle) == corner
                image = canvas._image_rect()
                target = QPointF(image.x() + (target_pixel[0] + 0.5) * canvas.zoom,
                                 image.y() + (target_pixel[1] + 0.5) * canvas.zoom)
                QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
                move = QMouseEvent(QMouseEvent.Type.MouseMove, target, canvas.mapToGlobal(target.toPoint()),
                                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                   Qt.KeyboardModifier.NoModifier)
                self.app.sendEvent(canvas, move)
                assert bytes(document.pixels) == before
                assert canvas._resize_bounds == expected
                QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target.toPoint())
                assert canvas.selection == expected
                assert len(edits) == 1
                left, top, right, bottom = expected
                for y in range(top, bottom + 1):
                    for x in range(left, right + 1):
                        assert document.pixel(x, y) == color
            finally:
                canvas.close()

    def test_selection_bottom_handle_stretches_at_canvas_edge(self):
        document = self.window.document
        color = (12, 34, 56, 78)
        document.set_pixel(0, 0, color)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        center = QPoint(int(rect.x() + canvas.zoom * 0.5),
                        int(rect.y() + canvas.zoom * 0.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=center)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=center)
        bottom_handle = QPoint(center.x(), int(rect.y() + canvas.zoom))
        target = QPoint(center.x(), int(rect.y() + canvas.zoom * 3.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=bottom_handle)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert canvas.selection == (0, 0, 0, 3)
        assert [document.pixel(0, y) for y in range(4)] == [color] * 4
        assert len(self.edits) == 1

    def test_paste_floats_until_placed_and_preserves_pixels_underneath(self):
        document = self.window.document
        source = (255, 20, 30, 255)
        underneath = (20, 255, 30, 255)
        document.set_pixel(1, 1, source)
        document.set_pixel(5, 4, underneath)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        before = bytes(document.pixels)
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()

        def point(x, y):
            return QPoint(int(rect.x() + canvas.zoom * (x + 0.5)),
                          int(rect.y() + canvas.zoom * (y + 0.5)))

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(1, 1))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(1, 1))
        self.window.copy_selection()
        self.window.paste_selection()
        assert canvas.has_floating_selection
        assert bytes(document.pixels) == before
        assert not self.document_changed(document)
        assert len(self.edits) == 0
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(2, 2))
        QTest.mouseMove(canvas, point(5, 4))
        assert bytes(document.pixels) == before
        assert document.pixel(5, 4) == underneath
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(5, 4))
        assert not canvas.has_floating_selection
        assert document.pixel(5, 4) == source
        assert document.pixel(1, 1) == source
        assert len(self.edits) == 1
        self.window.undo()
        assert bytes(self.window.document.pixels) == before

    @pytest.mark.parametrize("select_destination", [False, True])
    def test_paste_into_another_costume_keeps_copied_position(self, select_destination):
        source = self.window.document
        red, blue, green = (255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255)
        source.set_pixel(6, 9, red)
        source.set_pixel(7, 9, blue)
        self.window.add_preview_costume_button.click()
        destination = self.window.document
        destination.set_pixel(2, 3, green)
        before = bytes(destination.pixels)
        self.window._sprite_checkpoint = self.window._sprite_state()
        canvas = self.window.canvas
        browser = self.window.costume_browser
        self.window.select_tool("select")

        def point(x, y):
            rect = canvas._image_rect()
            return QPoint(round(rect.x() + canvas.zoom * (x + 0.5)),
                          round(rect.y() + canvas.zoom * (y + 0.5)))

        browser.setCurrentRow(0)
        assert self.window.document is source
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(6, 9))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(7, 9))
        self.window.copy_selection_button.click()
        browser.setCurrentRow(1)
        assert self.window.document is destination
        if select_destination:
            QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point(2, 3))
            assert canvas.selection == (2, 3, 2, 3)

        self.window.paste_selection_button.click()
        assert canvas.has_floating_selection
        assert canvas.selection == (6, 9, 7, 9)
        assert bytes(destination.pixels) == before
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        assert destination.pixel(6, 9) == red
        assert destination.pixel(7, 9) == blue
        assert destination.pixel(2, 3) == green
        assert len(self.edits) == 1
        self.window.undo()
        assert bytes(self.window.document.pixels) == before

    def test_floating_paste_can_be_canceled_or_confirmed(self):
        document = self.window.document
        color = (31, 41, 59, 128)
        document.set_pixel(3, 3, color)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        point = QPoint(int(rect.x() + canvas.zoom * 3.5),
                       int(rect.y() + canvas.zoom * 3.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point)
        self.window.copy_selection()
        self.window.paste_selection()
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        assert not canvas.has_floating_selection
        assert len(self.edits) == 0
        self.window.select_tool("brush")
        self.window.paste_selection()
        assert canvas.tool == "select"
        assert canvas.has_floating_selection
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        assert not canvas.has_floating_selection
        assert document.pixel(0, 0) == color
        assert len(self.edits) == 1

    @pytest.mark.parametrize(("use_paste_button", "key"), [
        (True, Qt.Key.Key_Delete),
        (False, Qt.Key.Key_Backspace),
    ])
    def test_keyboard_discards_unmoved_paste(self, use_paste_button, key):
        self.window.document.set_pixel(3, 3, (220, 40, 60, 255))
        self.window.add_preview_costume_button.click()
        destination = self.window.document
        destination.set_pixel(3, 3, (40, 220, 60, 255))
        self.mark_document(destination)

        browser = self.window.costume_browser
        browser.setCurrentRow(0)
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        point = QPoint(round(rect.x() + canvas.zoom * 3.5),
                       round(rect.y() + canvas.zoom * 3.5))
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseClick(self.window.copy_selection_button, Qt.MouseButton.LeftButton)
        QTest.mouseClick(browser.viewport(), Qt.MouseButton.LeftButton,
                         pos=browser.visualItemRect(browser.item(1)).center())
        assert self.window.document is destination

        if use_paste_button:
            QTest.mouseClick(self.window.paste_selection_button, Qt.MouseButton.LeftButton)
        else:
            paste_shortcut = QKeySequence(self.window.settings.shortcuts["paste_selection"])
            QTest.keySequence(self.app.focusWidget(), paste_shortcut)
        assert canvas.has_floating_selection
        QTest.keyClick(self.app.focusWidget(), key)
        assert not canvas.has_floating_selection
        assert canvas.selection is None
        assert not self.document_changed(destination)
        assert not self.edits

    def test_rotation_handle_previews_arbitrary_angle_then_commits(self):
        document = self.window.document
        for x in range(3):
            document.set_pixel(5 + x, 5, (100 + x, 20, 30, 255))
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        before = bytes(document.pixels)
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        first = QPoint(int(rect.x() + canvas.zoom * 5.5),
                       int(rect.y() + canvas.zoom * 5.5))
        last = QPoint(int(rect.x() + canvas.zoom * 7.5), first.y())
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=last)
        selection_rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(selection_rect)
        center = selection_rect.center()
        distance = handle.y() - center.y()
        target = QPoint(round(center.x() - distance * 0.7071),
                        round(center.y() + distance * 0.7071))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseMove(canvas, target)
        assert bytes(document.pixels) == before
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert bytes(document.pixels) != before
        assert len(self.edits) == 1
        left, top, right, bottom = canvas.selection
        assert (right - left + 1, bottom - top + 1) == (3, 3)
        self.window.undo()
        assert bytes(self.window.document.pixels) == before

    def test_rotation_trims_transparent_padding_from_selection(self):
        self.window.select_tool("select")
        canvas = self.window.canvas
        document = self.window.document
        for y in range(8, 11):
            for x in range(8, 11):
                document.set_pixel(x, y, (x, y, 100, 255))
        before = bytes(document.pixels)
        canvas.selection = (8, 8, 10, 10)
        rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(rect)
        center = rect.center()
        radius = handle.y() - center.y()
        target = QPoint(round(center.x() - radius * 0.5),
                        round(center.y() + radius * math.sqrt(3) / 2))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseMove(canvas, target)
        assert bytes(document.pixels) == before
        assert ((canvas._rotation_preview_block.width,
                          canvas._rotation_preview_block.height) == (3, 3))
        assert canvas._rotation_bounds == (8, 8, 10, 10)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert canvas.selection == (8, 8, 10, 10)
        assert len(self.edits) == 1

    def test_rotation_handle_stays_near_release_side_until_new_selection(self):
        self.window.select_tool("select")
        canvas = self.window.canvas
        document = self.window.document
        document.set_pixel(8, 8, (255, 0, 0, 255))
        document.set_pixel(9, 8, (0, 0, 255, 255))
        canvas.selection = (8, 8, 9, 8)
        rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(rect)
        center = rect.center()
        radius = handle.y() - center.y()
        target = QPoint(round(center.x() + radius * math.cos(math.radians(-70))),
                        round(center.y() + radius * math.sin(math.radians(-70))))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseMove(canvas, target)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert canvas._selection_handle_placement == "top"
        rect = canvas._selection_screen_rect()
        assert canvas._rotation_handle_position(rect).y() < rect.top()

        document.set_pixel(20, 20, (0, 255, 0, 255))
        image = canvas._image_rect()
        point = QPoint(round(image.x() + canvas.zoom * 20.5),
                       round(image.y() + canvas.zoom * 20.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point)
        assert canvas.selection == (20, 20, 20, 20)
        assert canvas._selection_handle_placement == "bottom"
        rect = canvas._selection_screen_rect()
        assert canvas._rotation_handle_position(rect).y() > rect.bottom()

    def test_save_places_floating_paste_in_png(self):
        document = self.window.document
        color = (11, 22, 33, 128)
        document.set_pixel(1, 1, color)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        point = QPoint(int(rect.x() + canvas.zoom * 1.5),
                       int(rect.y() + canvas.zoom * 1.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point)
        self.window.copy_selection()
        self.window.paste_selection()
        assert document.pixel(2, 2) == TRANSPARENT
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "floating.png"
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                assert self.window.export_costume_png()
            assert load_png(path).pixel(2, 2) == color
        assert not canvas.has_floating_selection
        assert len(self.edits) == 1

    def test_rotating_floating_paste_keeps_document_unchanged_until_confirmed(self):
        document = self.window.document
        red, blue, green = (255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255)
        document.set_pixel(1, 1, red)
        document.set_pixel(2, 1, blue)
        document.set_pixel(3, 2, green)
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        before = bytes(document.pixels)
        self.window.select_tool("select")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        first = QPoint(int(rect.x() + canvas.zoom * 1.5),
                       int(rect.y() + canvas.zoom * 1.5))
        last = QPoint(int(rect.x() + canvas.zoom * 2.5), first.y())
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=last)
        self.window.copy_selection()
        self.window.paste_selection()
        selection_rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(selection_rect)
        center = selection_rect.center()
        distance = handle.y() - center.y()
        target = QPoint(round(center.x() - distance), round(center.y()))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert canvas.has_floating_selection
        assert canvas.selection == (3, 2, 3, 3)
        assert bytes(document.pixels) == before
        assert document.pixel(3, 2) == green
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        assert document.pixel(3, 2) == red
        assert document.pixel(3, 3) == blue
        assert len(self.edits) == 1
        self.window.undo()
        assert bytes(self.window.document.pixels) == before

    def test_rotation_that_cannot_fit_keeps_selection_and_pixels(self):
        self.window.document = document = PixelDocument(4, 4)
        self.window.canvas.set_document(document)
        for y in range(4):
            for x in range(4):
                document.set_pixel(x, y, (255, 0, 0, 255))
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        self.window.select_tool("select")
        canvas = self.window.canvas
        canvas.selection = (0, 0, 3, 3)
        before = bytes(document.pixels)
        selection_rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(selection_rect)
        center = selection_rect.center()
        distance = handle.y() - center.y()
        target = QPoint(round(center.x() - distance * 0.5),
                        round(center.y() + distance * math.sqrt(3) / 2))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert canvas.selection == (0, 0, 3, 3)
        assert bytes(document.pixels) == before
        assert len(self.edits) == 0

    def test_rotation_trimming_allows_visible_pixels_to_fit_small_canvas(self):
        self.window.document = document = PixelDocument(4, 4)
        self.window.canvas.set_document(document)
        for y in (1, 2):
            for x in (1, 2):
                document.set_pixel(x, y, (x * 40, y * 40, 100, 255))
        self.window.select_tool("select")
        canvas = self.window.canvas
        canvas.selection = (0, 0, 3, 3)
        rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(rect)
        center = rect.center()
        distance = handle.y() - center.y()
        target = QPoint(round(center.x() - distance * 0.7071),
                        round(center.y() + distance * 0.7071))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseMove(canvas, target)
        assert canvas._rotation_fits
        assert ((canvas._rotation_preview_block.width,
                          canvas._rotation_preview_block.height) == (2, 2))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        assert canvas.selection == (1, 1, 2, 2)

    def test_rotation_snapping_range_and_settings_controls(self):
        canvas = self.window.canvas
        assert canvas._snapped_rotation_angle(43) == 45
        assert canvas._snapped_rotation_angle(87) == 90
        assert canvas._snapped_rotation_angle(40) == 40
        canvas.rotation_snap_range = 6.0
        assert canvas._snapped_rotation_angle(40) == 45
        canvas.rotation_snap_enabled = False
        assert canvas._snapped_rotation_angle(44) == 44
        assert canvas._snapped_rotation_angle(40, force_snap=True) == 45
        assert canvas._snapped_rotation_angle(-133, force_snap=True) == -135

        dialog = SettingsDialog(self.window.settings, self.window)
        assert dialog.rotation_snap_enabled.isChecked()
        assert dialog.rotation_snap_range.value() == 3.0
        dialog.rotation_snap_enabled.setChecked(False)
        assert not dialog.rotation_snap_range.isEnabled()
        dialog.rotation_snap_range.setValue(10.5)
        with patch("fivegraft.main_window.save_settings"):
            dialog._save()
        assert not dialog.draft.rotation_snap_enabled
        assert dialog.draft.rotation_snap_range == 10.5
        dialog._restore_defaults()
        assert dialog.rotation_snap_enabled.isChecked()
        assert dialog.rotation_snap_range.isEnabled()
        assert dialog.rotation_snap_range.value() == 3.0
        dialog.close()

        def accept_with_snap(settings_dialog):
            settings_dialog.draft.rotation_snap_enabled = False
            settings_dialog.draft.rotation_snap_range = 10.5
            return QDialog.DialogCode.Accepted

        with patch.object(SettingsDialog, "exec", accept_with_snap):
            self.window.open_settings()
        assert not canvas.rotation_snap_enabled
        assert canvas.rotation_snap_range == 10.5
        canvas.selection = (2, 2, 3, 3)
        selection_rect = canvas._selection_screen_rect()
        assert canvas._rotation_handle_position(selection_rect).y() > selection_rect.bottom()

    def test_rotation_handle_can_start_from_either_side(self):
        self.window.select_tool("select")
        canvas = self.window.canvas
        self.window.document.set_pixel(8, 8, (255, 0, 0, 255))
        for side in ("left", "right"):
            canvas.clear_selection(commit_floating=False)
            canvas._selection_handle_placement = side
            canvas.selection = (8, 8, 10, 9)
            rect = canvas._selection_screen_rect()
            handle = canvas._rotation_handle_position(rect)
            if side == "left":
                assert handle.x() < rect.left()
            else:
                assert handle.x() > rect.right()
            assert canvas._handle_at(handle) == "rotate"
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
            assert canvas._rotating_selection
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
            assert not canvas._rotating_selection

    def test_shift_forces_rotation_steps_when_normal_snapping_is_off(self):
        canvas = self.window.canvas
        canvas.rotation_snap_enabled = False
        self.window.select_tool("select")
        document = self.window.document
        for y in range(8, 11):
            for x in range(8, 17):
                document.set_pixel(x, y, (x, y, 50, 255))
        self.mark_document(document)
        self.window._sprite_checkpoint = self.window._sprite_state()
        canvas.selection = (8, 8, 16, 10)
        block = document.copy_region(*canvas.selection)
        selection_rect = canvas._selection_screen_rect()
        handle = canvas._rotation_handle_position(selection_rect)
        center = selection_rect.center()
        distance = handle.y() - center.y()
        target = QPoint(round(center.x() - distance * 0.5),
                        round(center.y() + distance * 0.866))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
        QTest.mouseMove(canvas, target)
        unsnapped = canvas._rotation_preview_block
        assert unsnapped != block.rotated_degrees(45)
        QTest.keyPress(canvas, Qt.Key.Key_Shift)
        assert canvas._rotation_preview_block == block.rotated_degrees(45)
        QTest.keyRelease(canvas, Qt.Key.Key_Shift)
        assert canvas._rotation_preview_block == unsnapped
        QTest.keyPress(canvas, Qt.Key.Key_Shift)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        QTest.keyRelease(canvas, Qt.Key.Key_Shift)
        assert ((canvas.selection[2] - canvas.selection[0] + 1,
                          canvas.selection[3] - canvas.selection[1] + 1) == (block.rotated_degrees(45).width, block.rotated_degrees(45).height))
        assert len(self.edits) == 1

    def test_tool_letter_fallback_when_icons_are_missing(self):
        with patch("fivegraft.resources.asset_path", return_value=Path("missing-icon.png")), \
             patch("fivegraft.main_window.load_settings", return_value=self.window.settings):
            other = MainWindow()
        try:
            for tool, button in other.tool_buttons.items():
                assert button.icon().isNull(), tool
                assert button.text(), tool
                assert button.accessibleName(), tool
        finally:
            other.close()

    def test_supplied_font_loads(self):
        apply_app_font(self.app, "W95F.otf")
        assert self.app.font().family() == "W95FA"
        assert self.app.font("QMenu").family() == "W95FA"
        self.window._refresh_sprite_ui()
        for menu in self.window.findChildren(QMenu):
            assert menu.font().family() == "W95FA"

        apply_app_font(self.app, "Roboto-Regular.ttf")
        assert self.app.font().family() == "Roboto"
        assert self.app.font("QMenu").family() == "Roboto"
        apply_app_font(self.app, "W95F.otf")

    def test_font_added_to_folder_appears_in_settings_and_loads(self):
        from fivegraft.resources import resource_path

        with tempfile.TemporaryDirectory() as folder:
            font_folder = Path(folder) / "fonts"
            font_folder.mkdir()
            shutil.copyfile(resource_path("fonts/W95F.otf"), font_folder / "W95F.otf")
            shutil.copyfile(resource_path("fonts/Roboto-Regular.ttf"), font_folder / "Custom.ttf")
            with patch("fivegraft.app.resource_path", side_effect=lambda name: Path(folder) / name):
                assert ("Roboto", "Custom.ttf") in available_fonts()
                dialog = SettingsDialog(self.window.settings, self.window)
                assert dialog.font.findData("Custom.ttf") >= 0
                apply_app_font(self.app, "Custom.ttf")
                assert self.app.font().family() == "Roboto"
                dialog.close()
        apply_app_font(self.app, "W95F.otf")

    def test_mouse_wheel_updates_zoom_display(self):
        canvas = self.window.canvas
        canvas.set_zoom(16)
        assert self.window.zoom_label.text() == "1600%"
        canvas.pan_x = 80
        canvas.pan_y = -60
        for delta, expected in ((-120, "800%"), (120, "1600%")):
            center = QPointF(canvas.width() / 2, canvas.height() / 2)
            before_rect = canvas._image_rect()
            before = ((center.x() - before_rect.x()) / canvas.zoom,
                      (center.y() - before_rect.y()) / canvas.zoom)
            event = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0),
                                QPoint(0, delta), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
            QApplication.sendEvent(canvas, event)
            assert self.window.zoom_label.text() == expected
            after_rect = canvas._image_rect()
            after = ((center.x() - after_rect.x()) / canvas.zoom,
                     (center.y() - after_rect.y()) / canvas.zoom)
            assert after[0] == pytest.approx(before[0], abs=1e-7)
            assert after[1] == pytest.approx(before[1], abs=1e-7)

    def test_resize_stage_dialog_preserves_sprite_pixels_and_supports_undo(self):
        original_size = self.window.document.width, self.window.document.height
        color = (12, 34, 56, 78)
        self.window.document.set_pixel(1, 1, color)
        self.mark_document()
        self.window._sprite_checkpoint = self.window._sprite_state()

        def accept_with_new_size(dialog):
            dialog.width_input.setValue(40)
            dialog.height_input.setValue(20)
            return QDialog.DialogCode.Accepted

        with patch.object(CanvasResizeDialog, "exec", accept_with_new_size):
            self.window.resize_sprite_stage()

        assert (self.window.project.width, self.window.project.height) == (40, 20)
        assert (self.window.document.width, self.window.document.height) == original_size
        assert self.window.document.pixel(1, 1) == color
        assert self.window.project.composite(0).pixel(39, 19) == TRANSPARENT
        assert self.window.dimensions.text() == "Canvas 32 x 32"
        assert not self.document_changed()
        assert self.window.project.dirty
        self.window.undo()
        assert (self.window.document.width, self.window.document.height) == original_size
        assert not self.document_changed()

    def test_resize_sprite_can_crop_visible_pixels_without_resizing_stage(self):
        from script_helpers import script_costumes
        script_costumes(self.window.project.active_track.sprite)
        original_size = self.window.document.width, self.window.document.height
        stage_size = self.window.project.width, self.window.project.height
        color = (12, 34, 56, 255)
        self.window.document.set_pixel(4, 6, color)
        self.window.document.set_pixel(8, 10, (4, 3, 2, 1))
        self.mark_document()
        self.window._sprite_checkpoint = self.window._sprite_state()

        def accept_crop(dialog):
            assert dialog.crop_to_content_checkbox is not None
            dialog.width_input.setValue(40)
            dialog.height_input.setValue(20)
            dialog.crop_to_content_checkbox.setChecked(True)
            assert (dialog.width_input.value(), dialog.height_input.value()) == (5, 5)
            assert not dialog.width_input.isEnabled()
            dialog.crop_to_content_checkbox.setChecked(False)
            assert (dialog.width_input.value(), dialog.height_input.value()) == (40, 20)
            dialog.crop_to_content_checkbox.setChecked(True)
            return QDialog.DialogCode.Accepted

        with patch.object(CanvasResizeDialog, "exec", accept_crop):
            self.window.resize_sprite_canvas()

        assert (self.window.project.width, self.window.project.height) == stage_size
        assert (self.window.document.width, self.window.document.height) == (5, 5)
        assert self.window.document.pixel(0, 0) == color
        assert self.window.document.pixel(4, 4) == (4, 3, 2, 1)
        assert self.window.project.composite(0).pixel(4, 6) == color
        assert (self.window.project.active_track.sprite.x, self.window.project.active_track.sprite.y) == (4, 6)
        self.window.undo()
        assert (self.window.document.width, self.window.document.height) == original_size
        assert self.window.document.pixel(4, 6) == color
        assert not self.document_changed()

    def test_resize_stage_has_no_crop_option(self):
        stage_size = self.window.project.width, self.window.project.height
        sprite_size = self.window.document.width, self.window.document.height

        def accept_resize(dialog):
            assert dialog.crop_to_content_checkbox is None
            dialog.width_input.setValue(stage_size[0] + 1)
            return QDialog.DialogCode.Accepted

        with patch.object(CanvasResizeDialog, "exec", accept_resize):
            self.window.resize_sprite_stage()
        assert (self.window.project.width, self.window.project.height) == (stage_size[0] + 1, stage_size[1])
        assert (self.window.document.width, self.window.document.height) == sprite_size

    def test_canvas_can_pan_each_edge_to_viewport_center(self):
        canvas = self.window.canvas
        canvas.set_zoom(4)
        image_width = canvas.document.width * canvas.zoom
        image_height = canvas.document.height * canvas.zoom

        canvas.pan_x = image_width * 10
        canvas.pan_y = image_height * 10
        canvas._clamp_pan()
        rect = canvas._image_rect()
        assert rect.left() == pytest.approx(canvas.width() / 2, abs=1e-7)
        assert rect.top() == pytest.approx(canvas.height() / 2, abs=1e-7)

        canvas.pan_x = -image_width * 10
        canvas.pan_y = -image_height * 10
        canvas._clamp_pan()
        rect = canvas._image_rect()
        assert rect.right() == pytest.approx(canvas.width() / 2, abs=1e-7)
        assert rect.bottom() == pytest.approx(canvas.height() / 2, abs=1e-7)

    def test_zoom_out_and_back_in_keeps_canvas_corner_centered(self):
        canvas = self.window.canvas
        canvas.set_zoom(16)
        canvas.pan_x = canvas.document.width * canvas.zoom / 2
        canvas.pan_y = canvas.document.height * canvas.zoom / 2
        center = QPointF(canvas.width() / 2, canvas.height() / 2)

        canvas.zoom_out(center)
        zoomed_out = canvas._image_rect()
        assert zoomed_out.left() == pytest.approx(center.x(), abs=1e-7)
        assert zoomed_out.top() == pytest.approx(center.y(), abs=1e-7)

        canvas.zoom_in(center)
        zoomed_in = canvas._image_rect()
        assert zoomed_in.left() == pytest.approx(center.x(), abs=1e-7)
        assert zoomed_in.top() == pytest.approx(center.y(), abs=1e-7)
