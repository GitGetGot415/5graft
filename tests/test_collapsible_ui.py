from unittest.mock import patch
from qt_helpers import make_window, qt_app
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from fivegraft.app import apply_app_font
from fivegraft.appearance import resolve_theme
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import SettingsDialog
from fivegraft.project import Project
from fivegraft.settings import AppSettings


class TestCollapsibleUi:
    @classmethod
    def setup_class(cls):
        cls.app = qt_app()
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
                assert not align.is_expanded()
                assert align.content.isHidden()
                align.header.setFocus()
                QTest.keyClick(align.header, Qt.Key.Key_Space)
                QApplication.processEvents()
                assert align.is_expanded()
                assert window.center_image_button.isVisible()
                assert settings.section_expanded["image_align"]
                assert not project.dirty
                save.assert_called()
                assert window.sections["timeline"].isEnabled()
                assert len(window.project.active_track.sprite.costumes) == 1
            finally:
                window.close()

    def test_sprite_sections_are_available_with_the_default_sprite(self):
        for appearance in ("Light", "Dark"):
            window = make_window(Project.create(initially_saved=True), settings=AppSettings(appearance=appearance))
            try:
                for key in ("onion_skins", "timeline"):
                    assert window.sections[key].header.isEnabled()
                assert "audio" not in window.sections
                assert window.export_button.isEnabled()
                assert window.resize_button.isEnabled()
            finally:
                window.close()

    def test_initialization_section_is_removed(self):
        window = make_window(Project.create(initially_saved=True))
        try:
            assert "initialization" not in window.sections
            assert not hasattr(window, "sprite_initial_visible")
        finally:
            window.close()

    def test_closed_and_open_headers_have_hover_style(self):
        window = make_window(Project.create(initially_saved=True), settings=AppSettings(appearance="Dark"))
        try:
            header = window.sections["image_align"].header
            assert "QToolButton:hover" in header.styleSheet()
            header.click()
            assert "QToolButton:checked:hover" in header.styleSheet()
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
                    assert collapsed[1] == section.header.height()
                    assert collapsed[0] > before[0]
                    section.header.click()
                    QApplication.processEvents()
                    assert splitter.sizes() == before
            finally:
                window.close()

    def test_restoring_settings_defaults_preserves_panel_layout(self):
        for expanded in (False, True):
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
                    assert window.theme.accent == resolve_theme(AppSettings()).accent
                    assert window.settings.grid_enabled
                    assert window.settings.section_expanded == layout
                    assert not window.sections["timeline"].is_expanded()
                    assert window.workspace_splitter.sizes() == sizes
                    assert save.call_args.args[0].section_expanded == layout
                finally:
                    window.close()
