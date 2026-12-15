import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from fivegraft.app import apply_app_font
from fivegraft.appearance import resolve_theme
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import SettingsDialog
from fivegraft.project import Project
from fivegraft.settings import AppSettings


class CollapsibleUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_app_font(cls.app)

    def test_sections_hide_controls_and_remember_state_without_editing_project(self):
        settings = AppSettings()
        project = Project.create(initially_saved=True)
        with (patch("fivegraft.main_window.load_settings", return_value=settings),
              patch("fivegraft.main_window.save_settings") as save):
            window = MainWindow(project)
            try:
                window.editor_tabs.setCurrentWidget(window.editor_panel)
                window.show()
                QApplication.processEvents()
                align = window.sections["image_align"]
                self.assertFalse(align.is_expanded())
                self.assertTrue(align.content.isHidden())
                align.header.setFocus()
                QTest.keyClick(align.header, Qt.Key.Key_Space)
                QApplication.processEvents()
                self.assertTrue(align.is_expanded())
                self.assertTrue(window.center_image_button.isVisible())
                self.assertTrue(settings.section_expanded["image_align"])
                self.assertFalse(project.dirty)
                save.assert_called()
                self.assertTrue(window.sections["timeline"].isEnabled())
                self.assertEqual(len(window.project.active_track.sprite.costumes), 1)
            finally:
                window.close()

    def test_sprite_sections_are_available_with_the_default_sprite(self):
        for appearance in ("Light", "Dark"):
            with self.subTest(appearance=appearance):
                with patch("fivegraft.main_window.load_settings",
                           return_value=AppSettings(appearance=appearance)):
                    window = MainWindow(Project.create(initially_saved=True))
                try:
                    for key in ("onion_skins", "timeline"):
                        self.assertTrue(window.sections[key].header.isEnabled())
                    self.assertNotIn("audio", window.sections)
                    self.assertTrue(window.export_button.isEnabled())
                    self.assertTrue(window.resize_button.isEnabled())
                finally:
                    window.close()

    def test_initialization_section_is_removed(self):
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(Project.create(initially_saved=True))
            try:
                self.assertNotIn("initialization", window.sections)
                self.assertFalse(hasattr(window, "sprite_initial_visible"))
            finally:
                window.close()

    def test_closed_and_open_headers_have_hover_style(self):
        with patch("fivegraft.main_window.load_settings",
                   return_value=AppSettings(appearance="Dark")):
            window = MainWindow(Project.create(initially_saved=True))
        try:
            header = window.sections["image_align"].header
            self.assertIn("QToolButton:hover", header.styleSheet())
            header.click()
            self.assertIn("QToolButton:checked:hover", header.styleSheet())
        finally:
            window.close()

    def test_timeline_collapse_releases_space_and_restores_resized_height(self):
        with (patch("fivegraft.main_window.load_settings", return_value=AppSettings()),
              patch("fivegraft.main_window.save_settings")):
            window = MainWindow(Project.create(initially_saved=True))
            try:
                window.show()
                QApplication.processEvents()
                splitter = window.workspace_splitter
                section = window.sections["timeline"]
                section.set_expanded(True)
                splitter.setSizes([250, 400])
                QApplication.processEvents()
                before = splitter.sizes()
                for _ in range(2):
                    section.header.click()
                    QApplication.processEvents()
                    collapsed = splitter.sizes()
                    self.assertEqual(collapsed[1], section.header.height())
                    self.assertGreater(collapsed[0], before[0])
                    section.header.click()
                    QApplication.processEvents()
                    self.assertEqual(splitter.sizes(), before)
            finally:
                window.close()

    def test_restoring_settings_defaults_preserves_panel_layout(self):
        for expanded in (False, True):
            with self.subTest(timeline_expanded=expanded):
                settings = AppSettings(appearance="Custom", custom_primary="#123456", grid_enabled=False)
                settings.section_expanded.update(timeline=expanded, onion_skins=True)
                layout = dict(settings.section_expanded)
                layout["timeline"] = False
                with (patch("fivegraft.main_window.load_settings", return_value=settings),
                      patch("fivegraft.dialogs.save_settings") as save):
                    window = MainWindow(Project.create(initially_saved=True))
                    try:
                        window.show()
                        self.app.processEvents()
                        sizes = window.workspace_splitter.sizes()

                        def restore_and_save(dialog):
                            next(button for button in dialog.findChildren(QPushButton)
                                 if button.text() == "Restore defaults").click()
                            dialog._save()
                            return dialog.result()

                        with patch.object(SettingsDialog, "exec", restore_and_save):
                            window.open_settings()
                        self.app.processEvents()
                        self.assertEqual(window.theme.accent, resolve_theme(AppSettings()).accent)
                        self.assertTrue(window.settings.grid_enabled)
                        self.assertEqual(window.settings.section_expanded, layout)
                        self.assertFalse(window.sections["timeline"].is_expanded())
                        self.assertEqual(window.workspace_splitter.sizes(), sizes)
                        self.assertEqual(save.call_args.args[0].section_expanded, layout)
                    finally:
                        window.close()


if __name__ == "__main__":
    unittest.main()
