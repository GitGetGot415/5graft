from fivegraft.appearance import resolve_theme
import math
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QMouseEvent, QPalette, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QMenu, QMessageBox, QProxyStyle,
                               QPushButton, QStyle, QStyleOptionButton)
from PIL import Image

from fivegraft.app import apply_app_font, available_fonts
from fivegraft.canvas import CanvasWidget
from fivegraft.color_picker import ColorPicker
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import CanvasResizeDialog, CanvasSizeDialog, CustomAppearanceDialog, SettingsDialog
from fivegraft.model import DEFAULT_SIZE, MAX_SIZE, PixelDocument, TRANSPARENT
from fivegraft.png_io import load_png
from fivegraft.project import Project


class EditorSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setApplicationName("5graft-test")

    def setUp(self):
        with patch("fivegraft.main_window.load_settings") as load:
            from fivegraft.settings import AppSettings
            load.return_value = AppSettings()
            self.window = MainWindow(Project.create(width=32, height=32, initially_saved=True))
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

    def tearDown(self):
        self.window.project.mark_saved()
        with patch.object(self.window, "_confirm_unsaved", return_value=True):
            self.window.close()

    def test_canvas_center_guides_and_checkerboard_follow_pan(self):
        canvas = CanvasWidget(PixelDocument(24, 24))
        canvas.resize(300, 300)
        canvas.zoom = 8
        canvas.grid_enabled = False
        canvas.show()
        self.app.processEvents()
        try:
            rect = canvas._image_rect()
            before = canvas.grab().toImage()
            fixed_x = round(rect.center().x() + 3)
            fixed_y = round(rect.center().y() + 10)
            vertical_guide = before.pixelColor(round(rect.center().x()), round(rect.top() + 8))
            horizontal_guide = before.pixelColor(round(rect.left() + 8), round(rect.center().y()))
            self.assertNotEqual(vertical_guide,
                                before.pixelColor(round(rect.center().x() - 3), round(rect.top() + 8)))
            self.assertNotEqual(horizontal_guide,
                                before.pixelColor(round(rect.left() + 8), round(rect.center().y() - 3)))

            canvas.pan_x = 6
            canvas.repaint()
            moved_x = canvas.grab().toImage()
            self.assertNotEqual(moved_x.pixelColor(fixed_x, fixed_y),
                                before.pixelColor(fixed_x, fixed_y))
            rect = canvas._image_rect()
            self.assertEqual(moved_x.pixelColor(round(rect.center().x()), round(rect.top() + 8)),
                             vertical_guide)

            fixed_x = round(rect.center().x() + 10)
            fixed_y = round(rect.center().y() + 3)
            before_y = moved_x.pixelColor(fixed_x, fixed_y)
            canvas.pan_y = 6
            canvas.repaint()
            moved_y = canvas.grab().toImage()
            self.assertNotEqual(moved_y.pixelColor(fixed_x, fixed_y), before_y)
            rect = canvas._image_rect()
            self.assertEqual(moved_y.pixelColor(round(rect.left() + 8), round(rect.center().y())),
                             horizontal_guide)
            self.assertEqual(canvas.document.revision, 0)
        finally:
            canvas.close()

    def test_checkerboard_tiles_center_on_canvas_and_scale_with_zoom(self):
        canvas = CanvasWidget(PixelDocument(60, 60))
        canvas.resize(500, 500)
        canvas.grid_enabled = False
        canvas.show()
        self.app.processEvents()
        try:
            for zoom, tile_width in ((16, 128), (8, 64), (4, 32), (1, 8), (0.25, 2)):
                canvas.set_zoom(zoom)
                image = canvas.grab().toImage()
                rect = canvas._image_rect()
                x = round(rect.center().x())
                y = round(rect.center().y())
                if tile_width >= 8:
                    row = y + tile_width // 2
                    first_tile = image.pixelColor(x + 2, row)
                    self.assertEqual(image.pixelColor(x + tile_width - 2, row), first_tile)
                    self.assertNotEqual(image.pixelColor(x + tile_width + 2, row), first_tile)
                    self.assertEqual(image.pixelColor(x - tile_width // 2, y - tile_width // 2),
                                     image.pixelColor(x + tile_width // 2, y + tile_width // 2))
                    self.assertNotEqual(image.pixelColor(x - tile_width // 2, y - tile_width // 2),
                                        image.pixelColor(x + tile_width // 2, y - tile_width // 2))
                else:
                    self.assertNotEqual(image.pixelColor(x + 1, y + 3),
                                        image.pixelColor(x + 3, y + 3))
            self.assertEqual(canvas.document.revision, 0)
        finally:
            canvas.close()

    def test_canvas_size_dialogs_share_document_limits(self):
        for dialog in (CanvasSizeDialog("New canvas", DEFAULT_SIZE, DEFAULT_SIZE, self.window),
                       CanvasResizeDialog(self.window.document.width, self.window.document.height, self.window)):
            self.assertEqual(dialog.width_input.maximum(), MAX_SIZE)
            self.assertEqual(dialog.height_input.maximum(), MAX_SIZE)
            self.assertEqual(dialog.width_input.minimum(), 1)
            self.assertEqual(dialog.height_input.minimum(), 1)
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
            self.assertEqual(self.window.document.pixel(x, 0), self.window.active_color)
        self.assertTrue(self.document_changed())
        with tempfile.TemporaryDirectory() as folder:
            first_path = str(Path(folder) / "first.png")
            second_path = str(Path(folder) / "second.png")
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName",
                       side_effect=[(first_path, ""), (second_path, "")]) as choose:
                self.assertTrue(self.window.export_costume_png())
                self.assertTrue(self.window.export_costume_png())
                self.assertEqual(choose.call_count, 2)
            # PNG export is not a native project save.
            self.assertTrue(self.document_changed())
            self.assertEqual(bytes(load_png(second_path).pixels), bytes(self.window.document.pixels))

    def test_unsaved_cancel_keeps_image(self):
        self.window.document.begin_action()
        self.window.document.set_pixel(0, 0, (1, 2, 3, 4))
        self.window.document.commit_action()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Cancel):
            # A canceled message box has no selected Save or Discard button.
            self.assertFalse(self.window._confirm_unsaved())
        self.assertTrue(self.document_changed())

    def test_declined_overwrite_does_not_replace_png(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keep.png"
            path.write_bytes(b"existing file")
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")), \
                 patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                self.assertFalse(self.window.export_costume_png())
            self.assertEqual(path.read_bytes(), b"existing file")

    def test_deleted_recent_color_persists_when_picker_is_canceled(self):
        self.window.settings.recent_colors = ["#AABBCCFF", "#11223380"]

        def delete_then_cancel(picker):
            picker.recent_colors.pop(0)
            return QDialog.DialogCode.Rejected

        with patch.object(ColorPicker, "exec", delete_then_cancel), \
             patch("fivegraft.main_window.save_settings") as save:
            self.window.choose_color()

        self.assertEqual(self.window.settings.recent_colors, ["#11223380"])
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
        self.assertEqual(bytes(self.window.document.pixels), before)
        palette = self.app.palette()
        self.assertEqual(palette.color(QPalette.ColorRole.Highlight), QColor("#00FF00"))
        self.assertEqual(palette.color(QPalette.ColorRole.Accent), QColor("#E877AD"))
        tool_image = self.window.tool_buttons["brush"].icon().pixmap(22, 22).toImage()
        self.assertTrue(any(tool_image.pixelColor(x, y).name().upper() == "#00FF00"
                            for y in range(tool_image.height()) for x in range(tool_image.width())))
        for button in (self.window.zoom_out_button, self.window.fit_button,
                       self.window.zoom_in_button, self.window.settings_button):
            control_image = button.icon().pixmap(button.iconSize()).toImage()
            self.assertTrue(any(control_image.pixelColor(x, y).name().upper() == "#00FF00"
                                for y in range(control_image.height()) for x in range(control_image.width())))
        app_image = self.window.windowIcon().pixmap(60, 60).toImage()
        colors = {app_image.pixelColor(x, y).name().upper()
                  for y in range(app_image.height()) for x in range(app_image.width())}
        self.assertIn("#00FF00", colors)
        self.assertIn(self.window.settings.custom_background.upper(), colors)

    def test_secondary_color_can_be_chosen_and_restored(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.appearance.setCurrentText("Custom")
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        self.assertEqual(editor.color_buttons["primary"].text(), "#AA7FFF")
        self.assertEqual(editor.color_buttons["secondary"].text(), "#D47FFF")

        def choose_color(picker):
            picker.current = (18, 52, 86, 128)
            return QDialog.DialogCode.Accepted

        with patch.object(ColorPicker, "exec", choose_color):
            editor.color_buttons["secondary"].click()
        self.assertEqual(editor.draft.custom_secondary, "#12345680")
        self.assertEqual(editor.color_buttons["secondary"].text(), "#12345680")
        self.assertEqual(dialog.draft.custom_secondary, "#D47FFF")
        dialog._restore_defaults()
        self.assertEqual(dialog.draft.custom_primary, "#AA7FFF")
        self.assertEqual(dialog.draft.custom_secondary, "#D47FFF")
        self.assertFalse(dialog.edit_custom_button.isVisible())
        editor.close()
        dialog.close()

    def test_custom_colors_open_in_separate_dialog(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.app.processEvents()
        self.assertFalse(hasattr(dialog, "color_buttons"))
        for appearance in ("System", "Light", "Dark", "Midnight"):
            dialog.appearance.setCurrentText(appearance)
            self.assertFalse(dialog.edit_custom_button.isVisible())
        dialog.appearance.setCurrentText("Custom")
        self.assertTrue(dialog.edit_custom_button.isVisible())
        with patch.object(CustomAppearanceDialog, "exec", return_value=QDialog.DialogCode.Rejected) as opened:
            dialog.appearance.activated.emit(dialog.appearance.currentIndex())
            dialog.edit_custom_button.click()
        self.assertEqual(opened.call_count, 2)
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        self.assertEqual(set(editor.color_buttons), {"background", "primary", "secondary", "text", "block_text"})
        self.assertTrue(editor.import_colors.isEnabled())
        self.assertTrue(editor.export_colors.isEnabled())
        editor.close()
        dialog.appearance.setCurrentText("Dark")
        self.assertFalse(dialog.edit_custom_button.isVisible())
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
        self.assertEqual(dialog.draft.custom_primary, "#12345678")
        self.assertEqual(dialog.draft.custom_block_colors["Sound"], {"source": "custom", "color": "#FEDCBA80"})

        def cancel(editor):
            editor.draft.custom_block_colors["Sound"]["color"] = "#000000"
            return QDialog.DialogCode.Rejected

        with patch.object(CustomAppearanceDialog, "exec", cancel):
            dialog._edit_custom_colors()
        self.assertEqual(dialog.draft.custom_primary, "#12345678")
        self.assertEqual(dialog.draft.custom_block_colors["Sound"]["color"], "#FEDCBA80")
        dialog.close()

    def test_category_color_rows_select_one_source_and_preserve_custom_color(self):
        from fivegraft.block_registry import CATEGORIES
        editor = CustomAppearanceDialog(self.window.settings, self.window)
        editor.show()
        self.app.processEvents()
        self.assertEqual(tuple(editor.category_groups), CATEGORIES)
        for name, group in editor.category_groups.items():
            options = {button.property("color_source"): button for button in group.buttons()}
            self.assertEqual(set(options), {"primary", "secondary", "custom"})
            self.assertEqual(group.checkedButton(),
                             options[self.window.settings.custom_block_colors[name]["source"]])
            color_button = editor.category_color_buttons[name]
            self.assertEqual(color_button.isHidden(),
                             self.window.settings.custom_block_colors[name]["source"] != "custom")
            options["custom"].click()
            self.assertFalse(color_button.isHidden())
            self.assertEqual(sum(button.isChecked() for button in options.values()), 1)

            def choose_color(picker):
                picker.current = (18, 52, 86, 128)
                return QDialog.DialogCode.Accepted

            with patch.object(ColorPicker, "exec", choose_color):
                color_button.click()
            self.assertEqual(color_button.text(), "#12345680")
            options["primary"].click()
            self.assertTrue(color_button.isHidden())
            options["secondary"].click()
            self.assertTrue(color_button.isHidden())
            options["custom"].click()
            self.assertFalse(color_button.isHidden())
            self.assertEqual(color_button.text(), "#12345680")
            self.assertNotEqual(self.window.settings.custom_block_colors[name],
                                editor.draft.custom_block_colors[name])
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
                    self.assertEqual(group.checkedButton().property("color_source"), "custom")
                    for button in (*group.buttons(), editor.category_color_buttons[name]):
                        self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
                        self.assertGreaterEqual(button.height(), button.minimumSizeHint().height())
        finally:
            self.app.setFont(original_font)
            self.app.setPalette(original_palette)
        editor.close()

    def test_custom_appearance_width_fits_color_rows_without_extra_space(self):
        editor = CustomAppearanceDialog(self.window.settings, self.window)
        editor.show()
        for group in editor.category_groups.values():
            next(button for button in group.buttons() if button.property("color_source") == "custom").click()
        # Include alpha values, which need a wider swatch than the initial RGB text.
        for entry in editor.draft.custom_block_colors.values():
            entry["color"] = "#12345680"
        editor._refresh_colors()
        original_font = self.app.font()
        try:
            for filename in ("W95F.otf", "Roboto-Regular.ttf"):
                apply_app_font(self.app, filename)
                self.app.processEvents()
                self.app.processEvents()
                editor.resize(editor.minimumWidth(), editor.height())
                self.app.processEvents()
                self.assertEqual(editor.color_scroll.horizontalScrollBar().maximum(), 0)
                for name, group in editor.category_groups.items():
                    swatch = editor.category_color_buttons[name]
                    for button in (*group.buttons(), swatch):
                        self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
                    right = swatch.mapTo(editor, swatch.rect().topRight()).x()
                    self.assertLess(editor.width() - right, 60)
                if filename == "W95F.otf":
                    self.assertLess(editor.minimumWidth(), 600)
        finally:
            editor.close()
            self.app.setFont(original_font)

    def test_shortcut_heading_has_compact_spacing(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.app.processEvents()
        heading_bottom = (dialog.shortcuts_heading.mapTo(dialog, QPoint(0, 0)).y()
                          + dialog.shortcuts_heading.height())
        first_edit = next(iter(dialog.edits.values()))
        first_top = first_edit.mapTo(dialog, QPoint(0, 0)).y()
        self.assertLess(first_top - heading_bottom, 35)
        dialog.close()

    def test_custom_starts_with_selected_theme_colors(self):
        for appearance in ("Light", "Dark", "Midnight"):
            self.window.settings.appearance = appearance
            self.window._apply_appearance()
            before = self.app.palette()
            expected = self.window.theme.colors
            dialog = SettingsDialog(self.window.settings, self.window)
            dialog.appearance.setCurrentText("Custom")
            editor = CustomAppearanceDialog(dialog.draft, dialog)
            self.assertEqual({name: button.text() for name, button in editor.color_buttons.items()},
                             {name: expected[name] for name, _ in CustomAppearanceDialog.COLOR_LABELS})
            from fivegraft.appearance import apply_palette
            apply_palette(resolve_theme(dialog.draft))
            for role in (QPalette.ColorRole.Window, QPalette.ColorRole.WindowText,
                         QPalette.ColorRole.Base, QPalette.ColorRole.Button,
                         QPalette.ColorRole.Highlight, QPalette.ColorRole.Accent,
                         QPalette.ColorRole.HighlightedText):
                self.assertEqual(self.app.palette().color(role), before.color(role))
            editor.close()
            dialog.close()

    def test_preset_menu_and_custom_surfaces_follow_background(self):
        from fivegraft.appearance import appearance_options, css_color
        dialog = SettingsDialog(self.window.settings, self.window)
        self.assertEqual([dialog.appearance.itemText(i) for i in range(dialog.appearance.count())],
                         list(appearance_options()))
        dialog.close()
        self.window.settings.appearance = "Custom"
        self.window.settings.custom_background = "#5518597A"
        self.window._apply_appearance()
        surfaces = self.window.theme.surfaces
        palette = self.app.palette()
        self.assertEqual(palette.color(QPalette.ColorRole.Button), surfaces["button"])
        self.assertEqual(palette.color(QPalette.ColorRole.Base), surfaces["base"])
        self.assertEqual(palette.color(QPalette.ColorRole.Button).alpha(), 122)
        self.assertEqual(self.window.code_panel.view.palette().base().color(),
                         self.window.theme.code_background)
        self.assertIn(css_color(surfaces["button"]), self.window.zoom_controls.styleSheet())
        self.assertIn(css_color(surfaces["section"]),
                      next(iter(self.window.sections.values())).header.styleSheet())

    def test_custom_colors_round_trip_with_transparency(self):
        from fivegraft.appearance import apply_palette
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
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), colors | {"block_colors": block_colors})
            for name in colors:
                setattr(editor.draft, f"custom_{name}", "#FFFFFF")
            editor.draft.custom_block_colors["Control"]["color"] = "#000000"
            with patch("fivegraft.main_window.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                editor._import_custom_colors()
            self.assertEqual({name: getattr(editor.draft, f"custom_{name}") for name in colors}, colors)
            self.assertEqual(editor.draft.custom_block_colors, block_colors)
            self.assertEqual(editor.category_groups["Control"].checkedButton().property("color_source"), "custom")
            self.assertFalse(editor.category_color_buttons["Control"].isHidden())
            settings_path = Path(folder) / "settings.json"
            save_settings(editor.draft, settings_path)
            loaded = load_settings(settings_path)
            self.assertEqual({name: getattr(loaded, f"custom_{name}") for name in colors}, colors)
            self.assertEqual(loaded.custom_block_colors, block_colors)
            apply_palette(resolve_theme(loaded))
            self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window).alpha(), 0)
            self.assertEqual(self.app.palette().color(QPalette.ColorRole.Highlight).alpha(), 128)
            self.assertEqual(self.app.palette().color(QPalette.ColorRole.WindowText).alpha(), 128)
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
        self.assertEqual(marker.alpha(), 64)
        self.assertTrue(all(abs(actual - expected) <= 2 for actual, expected in
                            zip(marker.getRgb()[:3], (50, 60, 70))))
        untouched = result.pixelColor(1, 0)
        self.assertEqual(untouched.alpha(), 128)
        self.assertTrue(all(abs(actual - expected) <= 2 for actual, expected in
                            zip(untouched.getRgb()[:3], (10, 20, 30))))

    def test_window_icon_uses_primary_and_background_markers(self):
        from PySide6.QtGui import QPixmap
        from fivegraft.appearance import apply_window_icon
        from fivegraft.resources import asset_path
        self.window.settings.appearance = "Custom"
        self.window.settings.custom_primary = "#123456"
        self.window.settings.custom_background = "#ABCDEF"
        apply_window_icon(self.window, resolve_theme(self.window.settings))
        source = QPixmap(str(asset_path("live-icon.png"))).toImage()
        result = self.window.windowIcon().pixmap(source.size()).toImage()
        for marker, expected in ((QColor("red"), QColor("#123456")),
                                 (QColor("cyan"), QColor("#ABCDEF"))):
            point = next((x, y) for y in range(source.height()) for x in range(source.width())
                         if source.pixelColor(x, y) == marker)
            self.assertEqual(result.pixelColor(*point), expected)
        enlarged = self.window.windowIcon().pixmap(60, 60).toImage()
        self.assertEqual(enlarged.size().width(), 60)
        self.assertEqual({enlarged.pixelColor(x, y).name().upper()
                          for y in range(enlarged.height()) for x in range(enlarged.width())},
                         {"#123456", "#ABCDEF"})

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
            self.assertEqual(editor.draft.custom_primary, original)
        editor.close()
        dialog.close()

    def test_settings_swatches_and_checker_icon_contrast_with_dark_and_light_colors(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.app.processEvents()
        dialog.appearance.setCurrentText("Custom")
        editor = CustomAppearanceDialog(dialog.draft, dialog)
        editor.show()
        self.app.processEvents()
        for color, expected in (("#101010", QColor("white")), ("#F5F5F5", QColor("black"))):
            editor.draft.custom_primary = color
            editor.draft.custom_secondary = color
            editor._refresh_colors()
            self.app.processEvents()
            for button in (editor.color_buttons["primary"], editor.color_buttons["secondary"]):
                self.assertEqual(button.palette().color(QPalette.ColorRole.ButtonText), expected)

            self.window.settings.appearance = "Custom"
            self.window.settings.custom_secondary = color
            self.window._apply_appearance()
            checker = self.window.canvas_checker_button
            checker.setChecked(True)
            image = checker.icon().pixmap(checker.iconSize()).toImage()
            self.assertTrue(any(image.pixelColor(x, y) == expected
                                for y in range(image.height()) for x in range(image.width())))
        editor.close()
        dialog.close()

    def test_font_setting_keeps_pixel_controls(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        self.assertEqual([dialog.font.itemText(i) for i in range(dialog.font.count())], ["W95F", "Roboto"])
        self.assertEqual(dialog.font.currentData(), "W95F.otf")
        dialog.font.setCurrentIndex(dialog.font.findData("Roboto-Regular.ttf"))
        with patch("fivegraft.main_window.save_settings"):
            dialog._save()
        self.assertEqual(dialog.draft.font, "Roboto-Regular.ttf")
        self.window.settings.font = dialog.draft.font
        self.window._apply_appearance()
        self.assertTrue(self.window.undo_button.icon().isNull())
        self.assertEqual(self.window.undo_button.text(), "Undo")
        self.assertFalse(self.window.timeline.play_button.icon().isNull())
        self.assertEqual(self.window.timeline.play_button.text(), "")
        self.assertFalse(self.window.sounds_panel.play_button.icon().isNull())
        controls = self.window.timeline._row_order_controls(self.window.project.active_track)
        self.assertEqual([button.text() for button in controls.findChildren(QPushButton)], ["↑", "↓"])
        for button in (self.window.timeline.play_button, self.window.timeline.stage_play_button,
                       self.window.sounds_panel.play_button):
            self.assertFalse(button.icon().isNull())
            self.assertEqual(button.text(), "")
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.font.setCurrentIndex(dialog.font.findData("Roboto-Regular.ttf"))
        dialog._restore_defaults()
        self.assertEqual(dialog.font.currentData(), "W95F.otf")
        dialog.close()

    def test_pixelated_playback_and_native_section_arrows_follow_state(self):
        self.window.settings.font = "W95F.otf"
        self.window.settings.appearance = "Custom"
        self.window.settings.custom_primary = "#00FF00"
        self.window._apply_appearance()
        self.app.processEvents()
        for button in (self.window.timeline.play_button, self.window.timeline.stage_play_button,
                       self.window.sounds_panel.play_button):
            image = button.icon().pixmap(16, 16).toImage()
            self.assertTrue(any(image.pixelColor(x, y) == QColor("#00FF00")
                                for y in range(image.height()) for x in range(image.width())))
        with patch("fivegraft.main_window.save_settings"):
            for key in ("timeline", "onion_skins", "image_align"):
                section = self.window.sections[key]
                section.set_expanded(False)
                self.assertTrue(section.header.icon().isNull())
                self.assertEqual(section.header.arrowType(), Qt.ArrowType.RightArrow)
                section.set_expanded(True)
                self.assertTrue(section.header.icon().isNull())
                self.assertEqual(section.header.arrowType(), Qt.ArrowType.DownArrow)
        for button in (self.window.projects_button, self.window.export_button,
                       self.window.add_sprite_button):
            self.assertFalse(hasattr(button, "_triangle"))

        play_icon = self.window.timeline.play_button.icon().pixmap(16, 16).toImage()
        self.window._play_timer.start(100000)
        try:
            self.window.timeline._refresh_play_icons()
            self.assertEqual(self.window.timeline.play_button.text(), "")
            self.assertEqual(self.window.timeline.play_button.accessibleName(), "Pause timeline playback")
            self.assertNotEqual(self.window.timeline.play_button.icon().pixmap(16, 16).toImage(), play_icon)
        finally:
            self.window._play_timer.stop()
            self.window.timeline._refresh_play_icons()

        self.window.settings.font = "Roboto-Regular.ttf"
        self.window._apply_appearance()
        self.assertTrue(all(section.header.icon().isNull() for section in self.window.sections.values()))
        self.assertTrue(all(section.header.arrowType() == Qt.ArrowType.DownArrow
                            for section in self.window.sections.values()))

    def test_pixelated_playback_falls_back_to_text_when_assets_are_missing(self):
        self.window.settings.font = "W95F.otf"
        with patch("fivegraft.resources.asset_path", return_value=Path("missing.png")):
            self.window._apply_appearance()
        for button in (self.window.timeline.play_button, self.window.timeline.stage_play_button,
                       self.window.sounds_panel.play_button):
            self.assertTrue(button.icon().isNull())
            self.assertEqual(button.text(), "Play")
        for section in self.window.sections.values():
            self.assertTrue(section.header.icon().isNull())
            self.assertEqual(section.header.arrowType(),
                             Qt.ArrowType.DownArrow if section.is_expanded() else Qt.ArrowType.RightArrow)

    def test_zoom_button_background_updates_when_appearance_changes(self):
        self.window.settings.appearance = "Dark"
        self.window._apply_appearance()
        self.app.processEvents()
        dark = self.window.zoom_out_button.grab().toImage().pixelColor(5, 5)
        self.assertEqual(dark, self.window.theme.surfaces["button"])

        self.window.settings.appearance = "Light"
        self.window._apply_appearance()
        self.app.processEvents()
        light = self.window.zoom_out_button.grab().toImage().pixelColor(5, 5)
        self.assertEqual(light, self.window.theme.surfaces["button"])

        self.window.settings.appearance = "Dark"
        self.window._apply_appearance()
        self.app.processEvents()
        self.assertEqual(self.window.zoom_out_button.grab().toImage().pixelColor(5, 5), dark)

    def test_zoom_and_settings_controls_use_square_icon_layout(self):
        controls = (self.window.zoom_out_button, self.window.fit_button,
                    self.window.zoom_in_button, self.window.settings_button)
        for button in controls:
            self.assertEqual(button.width(), button.height())
            self.assertFalse(button.icon().isNull())
            self.assertTrue(button.accessibleName())
        self.assertLess(self.window.zoom_out_button.width(), self.window.settings_button.width())
        self.assertLess(self.window.zoom_out_button.x(), self.window.fit_button.x())
        self.assertLess(self.window.fit_button.x(), self.window.zoom_in_button.x())
        self.assertEqual(self.window.zoom_out_button.geometry().right() + 1, self.window.fit_button.x())
        self.assertEqual(self.window.fit_button.geometry().right() + 1, self.window.zoom_in_button.x())
        self.assertGreaterEqual(self.window.zoom_label.y(), self.window.zoom_out_button.geometry().bottom())

    def test_oversized_open_keeps_current_document(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "too-large.png"
            Image.new("RGBA", (MAX_SIZE + 1, 1)).save(path)
            before = self.window.document
            with patch("fivegraft.main_window.QFileDialog.getOpenFileNames", return_value=([str(path)], "")), \
                 patch("fivegraft.main_window.QMessageBox.warning"):
                self.window.media.import_costumes()
            self.assertIs(self.window.document, before)

    def test_outlined_rectangle_tool_preview_and_icons(self):
        self.assertEqual(self.window.canvas.tool, "brush")
        self.assertEqual(list(self.window.tool_buttons)[-4:],
                         ["rectangle", "outlined_rectangle", "filled_ellipse", "outlined_ellipse"])
        for tool, button in self.window.tool_buttons.items():
            self.assertFalse(button.icon().isNull(), tool)
            self.assertTrue(button.accessibleName())
        self.window.select_tool("outlined_rectangle")
        canvas = self.window.canvas
        rect = canvas._image_rect()
        first = QPoint(int(rect.x() + canvas.zoom * 1.5), int(rect.y() + canvas.zoom * 1.5))
        last = QPoint(int(rect.x() + canvas.zoom * 4.5), int(rect.y() + canvas.zoom * 4.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseMove(canvas, last)
        self.assertEqual(self.window.document.pixel(1, 1), TRANSPARENT)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=last)
        self.assertEqual(self.window.document.pixel(1, 1), self.window.active_color)
        self.assertEqual(self.window.document.pixel(4, 4), self.window.active_color)
        self.assertEqual(self.window.document.pixel(2, 2), TRANSPARENT)
        self.assertEqual(len(self.edits), 1)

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
        self.assertEqual(canvas.selection, (1, 1, 2, 2))
        self.assertEqual(len(self.edits), 0)

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(1, 1))
        QTest.mouseMove(canvas, point(4, 3))
        self.assertEqual(document.pixel(1, 1), red)
        self.assertEqual(document.pixel(4, 3), TRANSPARENT)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(4, 3))

        self.assertEqual(canvas.selection, (4, 3, 5, 4))
        self.assertEqual(document.pixel(1, 1), TRANSPARENT)
        self.assertEqual(document.pixel(4, 3), red)
        self.assertEqual(document.pixel(5, 4), blue)
        self.assertEqual(len(self.edits), 1)
        self.window.undo()
        self.assertIsNone(canvas.selection)
        self.assertEqual(self.window.document.pixel(1, 1), red)
        self.assertEqual(self.window.document.pixel(2, 2), blue)
        self.assertEqual(self.window.document.pixel(4, 3), TRANSPARENT)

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
            with self.subTest(start=start, end=end):
                canvas.clear_selection()
                QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(0, 0))
                QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(2, 2))
                self.assertEqual(canvas.selection, (1, 1, 1, 1))
                QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(*start))
                QTest.mouseMove(canvas, point(*end))
                QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(*end))
                self.assertIsNone(canvas.selection)
                self.assertIsNone(canvas._visible_selection())
                self.assertIsNone(canvas._selection_handle_placement)
                self.assertFalse(self.window.copy_selection_button.isEnabled())
                self.assertEqual(bytes(document.pixels), before)
                self.assertEqual(len(self.edits), 0)
                self.assertFalse(self.document_changed(document))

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
        self.assertTrue(self.window.copy_selection_button.isEnabled())
        # The configured default is below; selecting a wide row must not
        # silently override that explicit placement preference.
        self.assertEqual(canvas._selection_handle_placement, "bottom")
        right_handle = QPoint(int(rect.x() + 3 * canvas.zoom),
                              int(rect.y() + 1.5 * canvas.zoom))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=right_handle)
        QTest.mouseMove(canvas, point(4, 1))
        self.assertEqual(document.pixel(3, 1), TRANSPARENT)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(4, 1))
        self.assertEqual(canvas.selection, (1, 1, 4, 1))
        self.assertEqual([document.pixel(x, 1) for x in range(1, 5)], [red, red, blue, blue])
        self.assertEqual(len(self.edits), 1)

        self.window.copy_selection()
        canvas._selection_handle_placement = "bottom"
        selection_rect = canvas._selection_screen_rect()
        rotation_handle = canvas._rotation_handle_position(selection_rect)
        center = selection_rect.center()
        distance = rotation_handle.y() - center.y()
        end_rotation = QPoint(round(center.x() - distance), round(center.y()))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=rotation_handle.toPoint())
        QTest.mouseMove(canvas, end_rotation)
        self.assertEqual(document.pixel(1, 1), red)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end_rotation)
        self.assertEqual(canvas.selection, (3, 0, 3, 3))
        self.assertEqual([document.pixel(3, y) for y in range(4)], [red, red, blue, blue])
        self.assertEqual(len(self.edits), 2)
        self.window.paste_selection()
        self.assertEqual(canvas.selection, (4, 1, 7, 1))
        self.assertTrue(canvas.has_floating_selection)
        self.assertEqual(len(self.edits), 2)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(4, 1))
        QTest.mouseMove(canvas, point(6, 3))
        self.assertEqual(document.pixel(6, 3), TRANSPARENT)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(6, 3))
        self.assertEqual(canvas.selection, (6, 3, 9, 3))
        self.assertEqual([document.pixel(x, 3) for x in range(6, 10)], [red, red, blue, blue])
        self.assertEqual(len(self.edits), 3)
        self.window.undo()
        self.assertIsNone(canvas.selection)
        self.assertEqual(self.window.document.pixel(6, 3), TRANSPARENT)
        self.assertTrue(self.window.paste_selection_button.isEnabled())

    def test_selection_action_buttons_work_when_clicked(self):
        canvas = self.window.canvas
        document = self.window.document
        selection_buttons = (self.window.copy_selection_button, self.window.delete_selection_button,
                             self.window.flip_horizontal_button, self.window.flip_vertical_button)
        for appearance in ("Light", "Dark"):
            with self.subTest(appearance=appearance):
                self.window.settings.appearance = appearance
                self.window._apply_appearance()
                for button in (*selection_buttons, self.window.paste_selection_button):
                    self.assertFalse(button.isEnabled())
                    palette = button.palette()
                    self.assertNotEqual(
                        palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText),
                        palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText))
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
        self.assertEqual(canvas.selection, (2, 2, 3, 3))
        self.assertTrue(all(button.isEnabled() for button in selection_buttons))

        def click(button):
            canvas.setFocus()
            self.app.processEvents()
            self.assertTrue(button.isEnabled())
            self.assertIs(self.window.childAt(button.mapTo(self.window, button.rect().center())), button)
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.app.processEvents()

        click(self.window.copy_selection_button)
        self.assertIsNotNone(canvas._clipboard)
        click(self.window.flip_horizontal_button)
        self.assertEqual([document.pixel(x, y) for y in (2, 3) for x in (2, 3)],
                         [colors[1], colors[0], colors[3], colors[2]])
        click(self.window.flip_vertical_button)
        self.assertEqual([document.pixel(x, y) for y in (2, 3) for x in (2, 3)], list(reversed(colors)))
        click(self.window.delete_selection_button)
        self.assertTrue(all(document.pixel(x, y) == TRANSPARENT for y in (2, 3) for x in (2, 3)))
        self.assertTrue(all(not button.isEnabled() for button in selection_buttons))
        click(self.window.paste_selection_button)
        self.assertTrue(canvas.has_floating_selection)
        self.assertEqual(canvas.selection, (0, 0, 1, 1))
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        self.assertEqual([document.pixel(x, y) for y in (0, 1) for x in (0, 1)], colors)

    def test_selection_corner_handles_resize_both_axes_and_commit_once(self):
        cases = (("top_left", (0, 0), (0, 0, 2, 2)),
                 ("top_right", (3, 0), (1, 0, 3, 2)),
                 ("bottom_left", (0, 3), (0, 1, 2, 3)),
                 ("bottom_right", (3, 3), (1, 1, 3, 3)),
                 ("bottom_right", (1, 1), (1, 1, 1, 1)))
        for corner, target_pixel, expected in cases:
            with self.subTest(corner=corner, target=target_pixel):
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
                    self.assertEqual(canvas._handle_at(handle), corner)
                    image = canvas._image_rect()
                    target = QPointF(image.x() + (target_pixel[0] + 0.5) * canvas.zoom,
                                     image.y() + (target_pixel[1] + 0.5) * canvas.zoom)
                    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
                    move = QMouseEvent(QMouseEvent.Type.MouseMove, target, canvas.mapToGlobal(target.toPoint()),
                                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                       Qt.KeyboardModifier.NoModifier)
                    self.app.sendEvent(canvas, move)
                    self.assertEqual(bytes(document.pixels), before)
                    self.assertEqual(canvas._resize_bounds, expected)
                    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target.toPoint())
                    self.assertEqual(canvas.selection, expected)
                    self.assertEqual(len(edits), 1)
                    left, top, right, bottom = expected
                    for y in range(top, bottom + 1):
                        for x in range(left, right + 1):
                            self.assertEqual(document.pixel(x, y), color)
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
        self.assertEqual(canvas.selection, (0, 0, 0, 3))
        self.assertEqual([document.pixel(0, y) for y in range(4)], [color] * 4)
        self.assertEqual(len(self.edits), 1)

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
        self.assertTrue(canvas.has_floating_selection)
        self.assertEqual(bytes(document.pixels), before)
        self.assertFalse(self.document_changed(document))
        self.assertEqual(len(self.edits), 0)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(2, 2))
        QTest.mouseMove(canvas, point(5, 4))
        self.assertEqual(bytes(document.pixels), before)
        self.assertEqual(document.pixel(5, 4), underneath)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(5, 4))
        self.assertFalse(canvas.has_floating_selection)
        self.assertEqual(document.pixel(5, 4), source)
        self.assertEqual(document.pixel(1, 1), source)
        self.assertEqual(len(self.edits), 1)
        self.window.undo()
        self.assertEqual(bytes(self.window.document.pixels), before)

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
        self.assertFalse(canvas.has_floating_selection)
        self.assertEqual(len(self.edits), 0)
        self.window.select_tool("brush")
        self.window.paste_selection()
        self.assertEqual(canvas.tool, "select")
        self.assertTrue(canvas.has_floating_selection)
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        self.assertFalse(canvas.has_floating_selection)
        self.assertEqual(document.pixel(0, 0), color)
        self.assertEqual(len(self.edits), 1)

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
        self.assertEqual(bytes(document.pixels), before)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        self.assertNotEqual(bytes(document.pixels), before)
        self.assertEqual(len(self.edits), 1)
        left, top, right, bottom = canvas.selection
        self.assertEqual((right - left + 1, bottom - top + 1), (3, 3))
        self.window.undo()
        self.assertEqual(bytes(self.window.document.pixels), before)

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
        self.assertEqual(bytes(document.pixels), before)
        self.assertEqual((canvas._rotation_preview_block.width,
                          canvas._rotation_preview_block.height), (3, 3))
        self.assertEqual(canvas._rotation_bounds, (8, 8, 10, 10))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        self.assertEqual(canvas.selection, (8, 8, 10, 10))
        self.assertEqual(len(self.edits), 1)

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
        self.assertEqual(canvas._selection_handle_placement, "top")
        rect = canvas._selection_screen_rect()
        self.assertLess(canvas._rotation_handle_position(rect).y(), rect.top())

        document.set_pixel(20, 20, (0, 255, 0, 255))
        image = canvas._image_rect()
        point = QPoint(round(image.x() + canvas.zoom * 20.5),
                       round(image.y() + canvas.zoom * 20.5))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(canvas.selection, (20, 20, 20, 20))
        self.assertEqual(canvas._selection_handle_placement, "bottom")
        rect = canvas._selection_screen_rect()
        self.assertGreater(canvas._rotation_handle_position(rect).y(), rect.bottom())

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
        self.assertEqual(document.pixel(2, 2), TRANSPARENT)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "floating.png"
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                self.assertTrue(self.window.export_costume_png())
            self.assertEqual(load_png(path).pixel(2, 2), color)
        self.assertFalse(canvas.has_floating_selection)
        self.assertEqual(len(self.edits), 1)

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
        self.assertTrue(canvas.has_floating_selection)
        self.assertEqual(canvas.selection, (3, 2, 3, 3))
        self.assertEqual(bytes(document.pixels), before)
        self.assertEqual(document.pixel(3, 2), green)
        QTest.keyClick(canvas, Qt.Key.Key_Return)
        self.assertEqual(document.pixel(3, 2), red)
        self.assertEqual(document.pixel(3, 3), blue)
        self.assertEqual(len(self.edits), 1)
        self.window.undo()
        self.assertEqual(bytes(self.window.document.pixels), before)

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
        self.assertEqual(canvas.selection, (0, 0, 3, 3))
        self.assertEqual(bytes(document.pixels), before)
        self.assertEqual(len(self.edits), 0)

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
        self.assertTrue(canvas._rotation_fits)
        self.assertEqual((canvas._rotation_preview_block.width,
                          canvas._rotation_preview_block.height), (2, 2))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        self.assertEqual(canvas.selection, (1, 1, 2, 2))

    def test_rotation_snapping_range_and_settings_controls(self):
        canvas = self.window.canvas
        self.assertEqual(canvas._snapped_rotation_angle(43), 45)
        self.assertEqual(canvas._snapped_rotation_angle(87), 90)
        self.assertEqual(canvas._snapped_rotation_angle(40), 40)
        canvas.rotation_snap_range = 6.0
        self.assertEqual(canvas._snapped_rotation_angle(40), 45)
        canvas.rotation_snap_enabled = False
        self.assertEqual(canvas._snapped_rotation_angle(44), 44)
        self.assertEqual(canvas._snapped_rotation_angle(40, force_snap=True), 45)
        self.assertEqual(canvas._snapped_rotation_angle(-133, force_snap=True), -135)

        dialog = SettingsDialog(self.window.settings, self.window)
        self.assertTrue(dialog.rotation_snap_enabled.isChecked())
        self.assertEqual(dialog.rotation_snap_range.value(), 3.0)
        dialog.rotation_snap_enabled.setChecked(False)
        self.assertFalse(dialog.rotation_snap_range.isEnabled())
        dialog.rotation_snap_range.setValue(10.5)
        with patch("fivegraft.main_window.save_settings"):
            dialog._save()
        self.assertFalse(dialog.draft.rotation_snap_enabled)
        self.assertEqual(dialog.draft.rotation_snap_range, 10.5)
        dialog._restore_defaults()
        self.assertTrue(dialog.rotation_snap_enabled.isChecked())
        self.assertTrue(dialog.rotation_snap_range.isEnabled())
        self.assertEqual(dialog.rotation_snap_range.value(), 3.0)
        dialog.close()

        def accept_with_snap(settings_dialog):
            settings_dialog.draft.rotation_snap_enabled = False
            settings_dialog.draft.rotation_snap_range = 10.5
            return QDialog.DialogCode.Accepted

        with patch.object(SettingsDialog, "exec", accept_with_snap):
            self.window.open_settings()
        self.assertFalse(canvas.rotation_snap_enabled)
        self.assertEqual(canvas.rotation_snap_range, 10.5)
        canvas.selection = (2, 2, 3, 3)
        selection_rect = canvas._selection_screen_rect()
        self.assertGreater(canvas._rotation_handle_position(selection_rect).y(), selection_rect.bottom())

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
                self.assertLess(handle.x(), rect.left())
            else:
                self.assertGreater(handle.x(), rect.right())
            self.assertEqual(canvas._handle_at(handle), "rotate")
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
            self.assertTrue(canvas._rotating_selection)
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
            self.assertFalse(canvas._rotating_selection)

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
        self.assertNotEqual(unsnapped, block.rotated_degrees(45))
        QTest.keyPress(canvas, Qt.Key.Key_Shift)
        self.assertEqual(canvas._rotation_preview_block, block.rotated_degrees(45))
        QTest.keyRelease(canvas, Qt.Key.Key_Shift)
        self.assertEqual(canvas._rotation_preview_block, unsnapped)
        QTest.keyPress(canvas, Qt.Key.Key_Shift)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        QTest.keyRelease(canvas, Qt.Key.Key_Shift)
        self.assertEqual((canvas.selection[2] - canvas.selection[0] + 1,
                          canvas.selection[3] - canvas.selection[1] + 1),
                         (block.rotated_degrees(45).width, block.rotated_degrees(45).height))
        self.assertEqual(len(self.edits), 1)

    def test_tool_letter_fallback_when_icons_are_missing(self):
        with patch("fivegraft.resources.asset_path", return_value=Path("missing-icon.png")), \
             patch("fivegraft.main_window.load_settings", return_value=self.window.settings):
            other = MainWindow()
        try:
            for tool, button in other.tool_buttons.items():
                self.assertTrue(button.icon().isNull(), tool)
                self.assertTrue(button.text(), tool)
                self.assertTrue(button.accessibleName(), tool)
        finally:
            other.close()

    def test_supplied_font_loads(self):
        apply_app_font(self.app, "W95F.otf")
        self.assertEqual(self.app.font().family(), "W95FA")
        self.assertEqual(self.app.font("QMenu").family(), "W95FA")
        self.window._refresh_sprite_ui()
        for menu in self.window.findChildren(QMenu):
            self.assertEqual(menu.font().family(), "W95FA")

        apply_app_font(self.app, "Roboto-Regular.ttf")
        self.assertEqual(self.app.font().family(), "Roboto")
        self.assertEqual(self.app.font("QMenu").family(), "Roboto")
        apply_app_font(self.app, "W95F.otf")

    def test_font_added_to_folder_appears_in_settings_and_loads(self):
        from fivegraft.resources import resource_path

        with tempfile.TemporaryDirectory() as folder:
            font_folder = Path(folder) / "fonts"
            font_folder.mkdir()
            shutil.copyfile(resource_path("fonts/W95F.otf"), font_folder / "W95F.otf")
            shutil.copyfile(resource_path("fonts/Roboto-Regular.ttf"), font_folder / "Custom.ttf")
            with patch("fivegraft.app.resource_path", side_effect=lambda name: Path(folder) / name):
                self.assertIn(("Roboto", "Custom.ttf"), available_fonts())
                dialog = SettingsDialog(self.window.settings, self.window)
                self.assertGreaterEqual(dialog.font.findData("Custom.ttf"), 0)
                apply_app_font(self.app, "Custom.ttf")
                self.assertEqual(self.app.font().family(), "Roboto")
                dialog.close()
        apply_app_font(self.app, "W95F.otf")

    def test_timeline_sprite_header_font_follows_setting(self):
        apply_app_font(self.app, "W95F.otf")
        for filename, family in (("Roboto-Regular.ttf", "Roboto"), ("W95F.otf", "W95FA")):
            def accept_style(dialog):
                dialog.draft.font = filename
                return QDialog.DialogCode.Accepted

            with patch.object(SettingsDialog, "exec", accept_style):
                self.window.open_settings()
            self.app.processEvents()
            header = next(iter(self.window.timeline._timeline_headers.values()))
            self.assertEqual(header.font().family(), family)
            self.assertTrue(header.findChildren(QLabel))
            for label in header.findChildren(QLabel):
                self.assertEqual(label.font().family(), family)

    def test_dropdown_labels_keep_font_when_style_changes_arrow_font(self):
        class ArrowFontStyle(QProxyStyle):
            def __init__(self, parent):
                super().__init__("Fusion")
                self.setParent(parent)
                self.drawn_fonts = []

            def drawControl(self, element, option, painter, widget=None):
                if (element == QStyle.ControlElement.CE_PushButtonLabel
                        and option.features & QStyleOptionButton.ButtonFeature.HasMenu):
                    # Reproduce the font leak in Qt's Windows 11 menu-button renderer.
                    painter.setFont(QFont("Arial", 20))
                super().drawControl(element, option, painter, widget)

            def drawItemText(self, painter, rect, flags, palette, enabled, text,
                             text_role=QPalette.ColorRole.NoRole):
                if text:
                    self.drawn_fonts.append((text, painter.font().family()))
                super().drawItemText(painter, rect, flags, palette, enabled, text, text_role)

        apply_app_font(self.app, "W95F.otf")
        self.window._refresh_sprite_ui()
        style = ArrowFontStyle(self.window)
        self.app.processEvents()
        buttons = [self.window.projects_button, self.window.export_button, self.window.add_sprite_button]
        self.assertEqual({button.text() for button in buttons},
                         {"Projects", "Export", "Add sprite"})
        for button in buttons:
            button.setStyle(style)
            for enabled in (True, False):
                button.setEnabled(enabled)
                style.drawn_fonts.clear()
                button.grab()
                self.assertEqual(style.drawn_fonts, [(button.text(), "W95FA")])
            button.setEnabled(True)

    def test_mouse_wheel_updates_zoom_display(self):
        canvas = self.window.canvas
        canvas.set_zoom(16)
        self.assertEqual(self.window.zoom_label.text(), "1600%")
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
            self.assertEqual(self.window.zoom_label.text(), expected)
            after_rect = canvas._image_rect()
            after = ((center.x() - after_rect.x()) / canvas.zoom,
                     (center.y() - after_rect.y()) / canvas.zoom)
            self.assertAlmostEqual(after[0], before[0])
            self.assertAlmostEqual(after[1], before[1])

    def test_resize_stage_dialog_preserves_sprite_pixels_and_supports_undo(self):
        original_size = self.window.document.width, self.window.document.height
        color = (12, 34, 56, 78)
        self.window.document.set_pixel(1, 1, color)
        self.mark_document()
        self.window._sprite_checkpoint = self.window._sprite_state()

        def accept_with_new_size(dialog):
            self.assertEqual(dialog.preview_label.pixmap().size().width(), 240)
            before = dialog.preview_label.pixmap().toImage().pixelColor(180, 50)
            dialog.width_input.setValue(40)
            dialog.height_input.setValue(20)
            after = dialog.preview_label.pixmap().toImage().pixelColor(180, 50)
            self.assertNotEqual(before, after)
            return QDialog.DialogCode.Accepted

        with patch.object(CanvasResizeDialog, "exec", accept_with_new_size):
            self.window.resize_sprite_stage()

        self.assertEqual((self.window.project.width, self.window.project.height), (40, 20))
        self.assertEqual((self.window.document.width, self.window.document.height), original_size)
        self.assertEqual(self.window.document.pixel(1, 1), color)
        self.assertEqual(self.window.project.composite(0).pixel(39, 19), TRANSPARENT)
        self.assertEqual(self.window.dimensions.text(), "Canvas 32 x 32")
        self.assertFalse(self.document_changed())
        self.assertTrue(self.window.project.dirty)
        self.window.undo()
        self.assertEqual((self.window.document.width, self.window.document.height), original_size)
        self.assertFalse(self.document_changed())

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
            self.assertIsNotNone(dialog.crop_to_content_checkbox)
            before = dialog.preview_label.pixmap().toImage().pixelColor(20, 20)
            dialog.width_input.setValue(40)
            dialog.height_input.setValue(20)
            dialog.crop_to_content_checkbox.setChecked(True)
            self.assertEqual((dialog.width_input.value(), dialog.height_input.value()), (5, 5))
            self.assertFalse(dialog.width_input.isEnabled())
            after = dialog.preview_label.pixmap().toImage().pixelColor(20, 20)
            self.assertNotEqual(before, after)
            self.assertEqual((after.red(), after.green(), after.blue()), color[:3])
            dialog.crop_to_content_checkbox.setChecked(False)
            self.assertEqual((dialog.width_input.value(), dialog.height_input.value()), (40, 20))
            dialog.crop_to_content_checkbox.setChecked(True)
            return QDialog.DialogCode.Accepted

        with patch.object(CanvasResizeDialog, "exec", accept_crop):
            self.window.resize_sprite_canvas()

        self.assertEqual((self.window.project.width, self.window.project.height), stage_size)
        self.assertEqual((self.window.document.width, self.window.document.height), (5, 5))
        self.assertEqual(self.window.document.pixel(0, 0), color)
        self.assertEqual(self.window.document.pixel(4, 4), (4, 3, 2, 1))
        self.assertEqual(self.window.project.composite(0).pixel(4, 6), color)
        self.assertEqual((self.window.project.active_track.sprite.x, self.window.project.active_track.sprite.y), (4, 6))
        self.window.undo()
        self.assertEqual((self.window.document.width, self.window.document.height), original_size)
        self.assertEqual(self.window.document.pixel(4, 6), color)
        self.assertFalse(self.document_changed())

    def test_resize_stage_has_no_crop_option(self):
        stage_size = self.window.project.width, self.window.project.height
        sprite_size = self.window.document.width, self.window.document.height

        def accept_resize(dialog):
            self.assertIsNone(dialog.crop_to_content_checkbox)
            dialog.width_input.setValue(stage_size[0] + 1)
            return QDialog.DialogCode.Accepted

        with patch.object(CanvasResizeDialog, "exec", accept_resize):
            self.window.resize_sprite_stage()
        self.assertEqual((self.window.project.width, self.window.project.height),
                         (stage_size[0] + 1, stage_size[1]))
        self.assertEqual((self.window.document.width, self.window.document.height), sprite_size)

    def test_canvas_can_pan_each_edge_to_viewport_center(self):
        canvas = self.window.canvas
        canvas.set_zoom(4)
        image_width = canvas.document.width * canvas.zoom
        image_height = canvas.document.height * canvas.zoom

        canvas.pan_x = image_width * 10
        canvas.pan_y = image_height * 10
        canvas._clamp_pan()
        rect = canvas._image_rect()
        self.assertAlmostEqual(rect.left(), canvas.width() / 2)
        self.assertAlmostEqual(rect.top(), canvas.height() / 2)

        canvas.pan_x = -image_width * 10
        canvas.pan_y = -image_height * 10
        canvas._clamp_pan()
        rect = canvas._image_rect()
        self.assertAlmostEqual(rect.right(), canvas.width() / 2)
        self.assertAlmostEqual(rect.bottom(), canvas.height() / 2)

    def test_zoom_out_and_back_in_keeps_canvas_corner_centered(self):
        canvas = self.window.canvas
        canvas.set_zoom(16)
        canvas.pan_x = canvas.document.width * canvas.zoom / 2
        canvas.pan_y = canvas.document.height * canvas.zoom / 2
        center = QPointF(canvas.width() / 2, canvas.height() / 2)

        canvas.zoom_out(center)
        zoomed_out = canvas._image_rect()
        self.assertAlmostEqual(zoomed_out.left(), center.x())
        self.assertAlmostEqual(zoomed_out.top(), center.y())

        canvas.zoom_in(center)
        zoomed_in = canvas._image_rect()
        self.assertAlmostEqual(zoomed_in.left(), center.x())
        self.assertAlmostEqual(zoomed_in.top(), center.y())


if __name__ == "__main__":
    unittest.main()
