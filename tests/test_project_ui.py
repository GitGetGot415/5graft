import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtWidgets import QStyleOptionViewItem
from PySide6.QtGui import QColor, QPalette
from PIL import Image

from fivegraft.main_window import MainWindow, SettingsDialog
from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_browser import ProjectBrowser, discover_projects
from fivegraft.project_io import load_project, save_project
from fivegraft.png_io import load_png
from fivegraft.settings import AppSettings


class ProjectUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.project = Project.create("UI project", 3, 3, initially_saved=True)
        self.save_settings_patch = patch("fivegraft.main_window.save_settings")
        self.save_settings_patch.start()
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            self.window = MainWindow(self.project)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.project.mark_saved()
        self.window.close()
        self.save_settings_patch.stop()

    def test_switching_images_changes_target_and_onion_is_display_only(self):
        first = self.project.active_image
        first.document.set_pixel(0, 0, (255, 0, 0, 255))
        first.document.mark_saved()
        self.window.add_image()
        second = self.project.active_image
        second.document.set_pixel(1, 1, (0, 0, 255, 255))
        second.document.mark_saved()
        before = [bytes(image.document.pixels) for image in self.project.images]
        self.window.onion_previous.setChecked(True)
        self.window.onion_enabled.setChecked(True)
        self.assertEqual(self.window.canvas.onion_documents, [first.document])
        self.assertTrue(self.window.image_list.accessibleName())
        self.assertTrue(self.window.onion_enabled.accessibleName())
        self.window.onion_opacity.setValue(60)
        self.window.canvas.repaint()
        self.app.processEvents()
        self.assertEqual([bytes(image.document.pixels) for image in self.project.images], before)
        self.window.image_list.setCurrentRow(0)
        self.assertIs(self.window.document, first.document)
        self.assertIs(self.window.canvas.document, first.document)

    def test_mixed_sizes_and_four_onion_corner_alignments(self):
        first = self.project.active_document
        second = self.project.add_image("Narrow", PixelDocument(1, 2))
        self.window._adopt_active_image()
        self.assertEqual(self.window.dimensions.text(), "1 x 2")
        self.assertEqual([self.window.image_list.item(row).text() for row in range(2)],
                         ["Image 1 [3 × 3]", "Narrow [1 × 2]"])
        self.assertEqual(self.window.canvas.onion_documents, [first])
        self.project.mark_saved()
        rect = self.window.canvas._image_rect()
        for name, x, y in (("Top left", 0, 0), ("Top right", -2, 0),
                           ("Bottom left", 0, -1), ("Bottom right", -2, -1)):
            self.window.onion_alignment.setCurrentText(name)
            onion_rect = self.window.canvas._onion_rect(rect, first)
            self.assertEqual((onion_rect.x(), onion_rect.y()),
                             (rect.x() + x * self.window.canvas.zoom,
                              rect.y() + y * self.window.canvas.zoom))
            self.assertIs(self.project.active_document, second.document)
            self.assertFalse(self.project.dirty)
        self.window.image_list.setCurrentRow(0)
        self.assertEqual(self.window.dimensions.text(), "3 x 3")

    def test_image_list_sizes_refresh_after_resize_and_undo(self):
        self.window.add_image()
        self.window.document.resize_canvas(4, 2)
        self.window.canvas.document_resized()
        self.window._refresh()
        self.assertEqual([self.window.image_list.item(row).text() for row in range(2)],
                         ["Image 1 [3 × 3]", "Image 2 [4 × 2]"])
        self.window.undo()
        self.assertEqual(self.window.image_list.item(1).text(), "Image 2 [3 × 3]")

    def test_image_sizes_share_a_right_side_column(self):
        self.project.rename_image(self.project.active_image_id, "Long image name " * 12)
        self.project.add_image("Wide", PixelDocument(1024, 12))
        self.window._adopt_active_image()
        positions = []
        for row in range(2):
            item = self.window.image_list.item(row)
            option = QStyleOptionViewItem()
            option.rect = self.window.image_list.visualItemRect(item)
            option.widget = self.window.image_list
            self.window.image_list_delegate.initStyleOption(
                option, self.window.image_list.model().index(row, 0))
            _name_rect, size_rect = self.window.image_list_delegate._column_rects(option)
            positions.append(size_rect.x())
            self.assertLess(size_rect.right(), self.window.image_list.viewport().width())
        self.assertEqual(positions[0], positions[1])
        self.assertEqual(self.window.image_list.item(1).text(), "Wide [1024 × 12]")

    def test_selected_image_text_uses_dark_theme_foreground(self):
        self.window.settings.appearance = "Dark"
        self.window._apply_appearance()
        self.app.processEvents()
        image_list = self.window.image_list
        option = QStyleOptionViewItem()
        option.rect = image_list.visualItemRect(image_list.item(0))
        option.widget = image_list
        self.window.image_list_delegate.initStyleOption(option, image_list.model().index(0, 0))
        name_rect, _size_rect = self.window.image_list_delegate._column_rects(option)
        rendered = image_list.viewport().grab().toImage()
        self.assertTrue(any(
            all(channel > 230 for channel in (color.red(), color.green(), color.blue()))
            for y in range(name_rect.top(), name_rect.bottom() + 1)
            for x in range(name_rect.left(), name_rect.right() + 1)
            for color in (rendered.pixelColor(x, y),)
        ))

    def test_center_image_button_changes_only_active_image(self):
        first = self.project.active_document
        first.set_pixel(0, 0, (255, 0, 0, 255))
        self.window.add_image()
        second = self.project.active_document
        second.set_pixel(0, 0, (0, 0, 255, 128))
        self.project.mark_saved()

        self.assertEqual(self.window.center_image_button.accessibleName(),
                         "Center active image on canvas")
        self.window.center_image_button.click()
        self.assertEqual(second.pixel(1, 1), (0, 0, 255, 128))
        self.assertEqual(second.pixel(0, 0), (0, 0, 0, 0))
        self.assertEqual(first.pixel(0, 0), (255, 0, 0, 255))
        self.assertTrue(self.project.dirty)
        self.window.undo()
        self.assertEqual(second.pixel(0, 0), (0, 0, 255, 128))
        self.assertFalse(self.project.dirty)

    def test_image_alignment_buttons_form_three_by_three_grid(self):
        expected = (
            ("top", "left"), ("top", "center"), ("top", "right"),
            ("center", "left"), ("center", "center"), ("center", "right"),
            ("bottom", "left"), ("bottom", "center"), ("bottom", "right"),
        )
        self.assertEqual(set(self.window.image_alignment_buttons), set(expected))
        for index, alignment in enumerate(expected):
            button = self.window.image_alignment_buttons[alignment]
            widget_index = self.window.image_alignment_layout.indexOf(button)
            row, column, row_span, column_span = self.window.image_alignment_layout.getItemPosition(widget_index)
            self.assertEqual((row, column, row_span, column_span),
                             (index // 3, index % 3, 1, 1))
            self.assertTrue(button.accessibleName())
            self.assertTrue(button.toolTip())

    def test_corner_alignment_changes_only_active_image_and_is_undoable(self):
        first = self.project.active_document
        first.set_pixel(0, 0, (255, 0, 0, 255))
        self.window.add_image()
        second = self.project.active_document
        second.set_pixel(0, 0, (0, 0, 255, 128))
        self.project.mark_saved()

        self.window.image_alignment_buttons[("bottom", "right")].click()
        self.assertEqual(second.pixel(2, 2), (0, 0, 255, 128))
        self.assertEqual(second.pixel(0, 0), (0, 0, 0, 0))
        self.assertEqual(first.pixel(0, 0), (255, 0, 0, 255))
        self.window.undo()
        self.assertEqual(second.pixel(0, 0), (0, 0, 255, 128))

    def test_native_save_and_reopen_preserves_image_panel_state(self):
        self.window.add_image()
        self.project.rename_image(self.project.active_image_id, "Overlay")
        self.project.set_image_visible(self.project.images[0].id, False)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ui.5graft"
            self.window.project_path = path
            self.assertTrue(self.window.save_project())
            reopened = load_project(path)
        self.assertEqual([image.name for image in reopened.images], ["Image 1", "Overlay"])
        self.assertFalse(reopened.images[0].visible)
        self.assertEqual(reopened.active_image.name, "Overlay")

    def test_png_export_is_active_only_and_does_not_save_project(self):
        self.project.active_document.begin_action()
        self.project.active_document.set_pixel(2, 2, (10, 20, 30, 40))
        self.project.active_document.commit_action()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "active.png"
            with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                self.assertTrue(self.window.save_png_dialog())
            exported = load_png(path)
        self.assertEqual(exported.pixel(2, 2), (10, 20, 30, 40))
        self.assertTrue(self.project.dirty)

    def test_image_management_and_png_import(self):
        self.window.add_image()
        with patch("fivegraft.main_window.QInputDialog.getText", return_value=("Renamed", True)):
            self.window.rename_image()
        self.assertEqual(self.project.active_image.name, "Renamed")
        self.window.duplicate_image()
        self.assertEqual(len(self.project.images), 3)
        duplicate_id = self.project.active_image_id
        self.window.move_image(-1)
        self.assertEqual(self.project.images[1].id, duplicate_id)
        self.window.delete_image()
        self.assertEqual(len(self.project.images), 2)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "import.png"
            Image.new("RGBA", (3, 3), (7, 8, 9, 10)).save(path)
            with patch("fivegraft.main_window.QFileDialog.getOpenFileNames", return_value=([str(path)], "")):
                self.window.open_png()
        self.assertEqual(len(self.project.images), 3)
        self.assertEqual(self.project.active_image.name, "import")
        self.assertEqual(self.project.active_document.pixel(0, 0), (7, 8, 9, 10))
        self.window._refresh()
        self.assertTrue(self.window.windowTitle().startswith("*"))

    def test_png_import_keeps_individual_dimensions(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder) / "small.png", Path(folder) / "large.png"]
            Image.new("RGBA", (1, 2), (1, 2, 3, 4)).save(paths[0])
            Image.new("RGBA", (4, 5), (5, 6, 7, 8)).save(paths[1])
            with patch("fivegraft.main_window.QFileDialog.getOpenFileNames",
                       return_value=([str(path) for path in paths], "")):
                self.window.open_png()
        self.assertEqual([(image.document.width, image.document.height)
                          for image in self.project.images], [(3, 3), (1, 2), (4, 5)])
        self.assertEqual(self.window.dimensions.text(), "4 x 5")

    def test_discovery_keeps_malformed_item_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.5graft"
            bad.write_bytes(b"not a zip")
            listings, error = discover_projects(folder)
        self.assertIsNone(error)
        self.assertEqual(len(listings), 1)
        self.assertIsNotNone(listings[0].error)

    def test_browser_lists_and_opens_selected_project(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "browser.5graft"
            save_project(path, Project.create("Browser project", 2, 2))
            renamed = Path(folder) / "Renamed in Explorer.5graft"
            path.rename(renamed)
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                self.assertEqual(browser.project_list.count(), 1)
                self.assertTrue(browser.project_list.item(0).text().startswith("Renamed in Explorer"))
                self.assertTrue(browser.open_button.isEnabled())
                with patch.object(browser, "open_project") as opened:
                    browser.open_selected()
                self.assertEqual(opened.call_args.args[0].name, "Renamed in Explorer")
                self.assertEqual(opened.call_args.args[1], renamed)
            finally:
                browser.close()

    def test_browser_uses_saved_interface_colors_before_opening_editor(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder, appearance="Dark",
                                                 accent="#123456", secondary="#E877AD"))
            try:
                palette = self.app.palette()
                self.assertEqual(palette.color(QPalette.ColorRole.Highlight), QColor("#123456"))
                self.assertEqual(palette.color(QPalette.ColorRole.Accent), QColor("#E877AD"))
                icon = browser.windowIcon().pixmap(60, 60).toImage()
                self.assertTrue(any(icon.pixelColor(x, y) == QColor("#123456")
                                    for y in range(icon.height()) for x in range(icon.width())))
            finally:
                browser.close()

    def test_browser_heading_updates_on_appearance_change(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder, appearance="Dark"))
            try:
                browser.show()
                self.app.processEvents()
                self.assertEqual(browser.heading.palette().color(QPalette.ColorRole.WindowText),
                                 QColor("#F5F5F7"))
                browser.settings.appearance = "Light"
                browser._apply_appearance()
                self.app.processEvents()
                self.assertEqual(browser.heading.palette().color(QPalette.ColorRole.WindowText),
                                 QColor("#202026"))
            finally:
                browser.close()

    def test_editor_settings_remain_current_in_project_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                browser.open_project(self.project, Path(folder) / "ui.5graft")

                def accept_secondary(dialog):
                    dialog.draft.secondary = "#123456"
                    return QDialog.DialogCode.Accepted

                with patch.object(SettingsDialog, "exec", accept_secondary):
                    browser.editor.open_settings()
                self.assertEqual(browser.settings.secondary, "#123456")
            finally:
                if browser.editor is not None:
                    browser.editor.close()
                browser.close()


if __name__ == "__main__":
    unittest.main()
