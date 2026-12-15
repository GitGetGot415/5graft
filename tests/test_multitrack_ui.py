from script_helpers import script_sound
import os
from fractions import Fraction
from pathlib import Path
import unittest
import tempfile
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QColor, QMouseEvent, QDropEvent

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.app import apply_app_font
from fivegraft.main_window import MainWindow
from fivegraft.playback_audio import AudioPlayback
from fivegraft.media_io import import_mp4_timing
from fivegraft.model import PixelDocument
from fivegraft.png_io import load_png
from fivegraft.project import SpriteTrack, Project
from fivegraft.settings import AppSettings
from script_helpers import script_costumes


def test_audio_cleanup_retries_when_windows_decoder_holds_file():
    path = Mock()
    path.unlink.side_effect = [PermissionError("decoder still open"), None]
    with patch("fivegraft.playback_audio.QTimer.singleShot") as retry:
        AudioPlayback.remove_file(path)
        assert retry.call_args.args[0] == 250
        retry.call_args.args[1]()
    assert path.unlink.call_count == 2


def accept_scale(scale):
    """Accept the export options dialog with the given nearest-neighbor scale."""
    def accept(options):
        options.enlarge_spin.setValue(scale)
        return QDialog.DialogCode.Accepted
    return accept


class FakeClock:
    def __init__(self):
        self.value = 0

    def start(self):
        self.value = 0

    def elapsed(self):
        return self.value


class MultitrackUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_app_font(cls.app)

    def make_window(self, project=None):
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            return MainWindow(project or Project.create(width=2, height=2, initially_saved=True))

    def close_window(self, window):
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()

    def test_editor_resizes_with_fixed_width_tool_tray(self):
        window = self.make_window()
        try:
            window.editor_tabs.setCurrentWidget(window.editor_panel)
            window.show()
            self.app.processEvents()
            splitter = window.stage_editor_splitter
            self.assertEqual(splitter.count(), 2)
            self.assertEqual([splitter.widget(i) for i in range(2)],
                             [window.stage_panel, window.editor_tabs])
            self.assertIs(window.costume_browser_panel.parentWidget(), window.editor_panel)
            self.assertIs(window.controls_tray.parentWidget(), window.editor_panel)
            self.assertIs(window.canvas_panel.parentWidget(), window.editor_panel)
            tray = window.controls_tray.widget()
            self.assertTrue(tray.isAncestorOf(window.tool_buttons["brush"]))
            self.assertTrue(tray.isAncestorOf(window.copy_selection_button))
            for key in ("image_align", "onion_skins"):
                self.assertTrue(tray.isAncestorOf(window.sections[key]))
                window.sections[key].set_expanded(True)
            self.app.processEvents()
            original = splitter.sizes()
            canvas_width = window.canvas_panel.width()
            splitter.moveSplitter(splitter.handle(1).x() - 50, 1)
            self.app.processEvents()
            resized = splitter.sizes()
            self.assertLess(resized[0], original[0])
            self.assertGreater(resized[1], original[1])
            self.assertGreater(window.canvas_panel.width(), canvas_width)
            self.assertEqual(window.costume_browser_panel.width(), 140)
            self.assertEqual(window.controls_tray.width(), 160)
            self.assertGreater(window.controls_tray.verticalScrollBar().maximum(), 0)
            self.assertFalse(window.project.dirty)
        finally:
            self.close_window(window)

    def test_save_reminder_tracks_unsaved_edits_and_saves_on_click(self):
        project = Project.create("My project", width=2, height=2, initially_saved=True)
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            button = window.save_reminder_button
            top = window.centralWidget().layout().itemAt(0).layout()
            self.assertLess(top.indexOf(button), top.indexOf(window.settings_button))
            self.assertFalse(button.isVisible())
            project.active_document.set_pixel(0, 0, (1, 2, 3, 255))
            window._sprite_edited()
            self.assertTrue(button.isVisible())
            self.assertEqual(button.text(), "Save As My project.5graft")
            self.assertTrue(button.font().bold())
            with tempfile.TemporaryDirectory() as folder:
                destination = Path(folder) / "My project.5graft"
                window.project_path = destination
                button.click()
                self.assertTrue(destination.is_file())
                self.assertFalse(project.dirty)
                self.assertFalse(button.isVisible())
                window.undo()
                self.assertTrue(button.isVisible())
        finally:
            self.close_window(window)

    def test_save_reminder_uses_save_as_for_new_project(self):
        window = self.make_window(Project.create("Fresh", width=2, height=2))
        try:
            window.show()
            self.app.processEvents()
            self.assertEqual(window.save_reminder_button.text(), "Save As Fresh.5graft")
            self.assertTrue(window.save_reminder_button.isVisible())
            with tempfile.TemporaryDirectory() as folder:
                destination = Path(folder) / "Fresh.5graft"
                with patch.object(window, "_choose_project_save_path", return_value=destination):
                    window.save_reminder_button.click()
                self.assertEqual(window.project_path, destination)
                self.assertTrue(destination.is_file())
                self.assertFalse(window.save_reminder_button.isVisible())
        finally:
            self.close_window(window)

    def test_visible_save_reminder_follows_font_changes(self):
        window = self.make_window(Project.create("Fresh", width=2, height=2))
        try:
            window.show()
            self.app.processEvents()
            self.assertTrue(window.save_reminder_button.isVisible())

            def choose_font(dialog, filename):
                dialog.draft.font = filename
                return QDialog.DialogCode.Accepted

            with patch("fivegraft.main_window.save_settings"):
                for filename, family in (("Roboto-Regular.ttf", "Roboto"),
                                         ("W95F.otf", "W95FA")):
                    with patch("fivegraft.dialogs.SettingsDialog.exec",
                               lambda dialog, name=filename: choose_font(dialog, name)):
                        window.open_settings()
                    self.assertEqual(window.save_reminder_button.font().family(), family)
                    self.assertTrue(window.save_reminder_button.font().bold())
                    self.assertTrue(window.save_reminder_button.isVisible())
        finally:
            apply_app_font(self.app)
            self.close_window(window)

    def test_timeline_column_drag_aligns_rows_and_survives_rebuilds_and_resize(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        sprite = Sprite(new_id(), "Second sprite", 2, 2)
        project.add_visual_track(SpriteTrack(new_id(), sprite.name, sprite), select=False)
        project.mark_saved()
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            ruler = window.timeline.timeline_ruler_splitter
            original_display_width = ruler.widget(1).width()

            def drag(splitter, delta):
                handle = splitter.handle(1)
                point = handle.rect().center()
                QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
                QTest.mouseMove(handle, point + QPoint(delta, 0))
                QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point + QPoint(delta, 0))
                self.app.processEvents()

            def assert_aligned():
                columns = [splitter.sizes()[0] - splitter._header_offset
                           for splitter in window.timeline._timeline_column_splitters]
                self.assertEqual(len(set(columns)), 1)
                origins = [lane.mapTo(window.timeline.timeline_panel, QPoint()).x()
                           for lane in window.timeline._timeline_lanes]
                self.assertEqual(len(set(origins)), 1)
                self.assertTrue(all(splitter.sizes()[1] >= 160
                                    for splitter in window.timeline._timeline_column_splitters))

            drag(window.timeline._timeline_column_splitters[1], 100)
            wide = window.timeline._timeline_header_width
            self.assertGreater(wide, 120)
            self.assertLess(ruler.widget(1).width(), original_display_width)
            assert_aligned()
            drag(ruler, -50)
            self.assertLess(window.timeline._timeline_header_width, wide)
            wanted = window.timeline._timeline_header_width
            assert_aligned()

            window.timeline.timeline_zoom.setValue(8)
            self.app.processEvents()
            self.assertEqual(window.timeline._timeline_header_width, wanted)
            self.assertIs(window.timeline.timeline_ruler_splitter, ruler)
            assert_aligned()
            order = list(project.timeline_order)
            direction = 1 if order.index(project.active_visual_track_id) > 0 else -1
            window._step_track(project.active_visual_track_id, direction)
            self.app.processEvents()
            self.assertNotEqual(project.timeline_order, order)
            self.assertEqual(window.timeline._timeline_header_width, wanted)
            assert_aligned()
            window.undo()
            self.app.processEvents()
            self.assertEqual(project.timeline_order, order)
            assert_aligned()
            ruler.widget(1).horizontalScrollBar().setValue(200)
            self.assertTrue(all(scroll.horizontalScrollBar().value() == 200
                                for scroll in window.timeline._timeline_scrolls))

            drag(ruler, 2000)
            assert_aligned()
            window.resize(720, 480)
            self.app.processEvents()
            assert_aligned()
            window.timeline.timeline_zoom.setValue(4)
            self.app.processEvents()
            assert_aligned()
            window.resize(1260, 830)
            self.app.processEvents()
            assert_aligned()
            drag(ruler, -2000)
            self.assertEqual(window.timeline._timeline_header_width, 120)
            assert_aligned()
            self.assertFalse(project.dirty)
        finally:
            self.close_window(window)

    def test_narrow_tray_alignment_and_row_controls_fit(self):
        window = self.make_window()
        try:
            for key in ("image_align", "onion_skins"):
                window.sections[key].set_expanded(True)
            window.show()
            self.app.processEvents()
            viewport = window.controls_tray.viewport()
            self.assertLessEqual(window.controls_tray.widget().width(), viewport.width())
            self.assertNotIn("initialization", window.sections)
            self.assertFalse(any(button.text() == "Duplicate sprite"
                                 for button in window.controls_tray.findChildren(QPushButton)))
            window.editor_tabs.setCurrentWidget(window.code_panel)
            self.app.processEvents()
            window.editor_tabs.setCurrentWidget(window.editor_panel)
            self.app.processEvents()
            controls = [*window.image_alignment_buttons.values(),
                        window.copy_selection_button, window.paste_selection_button,
                        window.delete_selection_button, window.flip_horizontal_button,
                        window.flip_vertical_button, window.onion_enabled, window.onion_reset_button]
            for control in controls:
                left = control.mapTo(viewport, QPoint(0, 0)).x()
                self.assertGreaterEqual(left, 0)
                self.assertLessEqual(left + control.width(), viewport.width())
                self.assertTrue(control.isVisible())
        finally:
            self.close_window(window)

    def test_onion_skins_reset_and_compact_layout(self):
        window = self.make_window()
        try:
            window.editor_tabs.setCurrentWidget(window.editor_panel)
            window.sections["onion_skins"].set_expanded(True)
            window.sections["image_align"].set_expanded(True)
            window.show()
            self.app.processEvents()
            for before, after in ((window.sprite_past_tint, window.sprite_future_tint),
                                  (window.sprite_past_opacity, window.sprite_future_opacity)):
                self.assertEqual(before.mapTo(window, QPoint()).y(), after.mapTo(window, QPoint()).y())
            for button in window.image_alignment_buttons.values():
                self.assertEqual(button.height(), window.flip_horizontal_button.height())
            original = window.project._content()
            with patch("fivegraft.main_window.save_settings"):
                window.onion_enabled.setChecked(False)
                window.sprite_previous.setValue(4)
                window.sprite_next.setValue(0)
                window.sprite_past_opacity.setValue(90)
                window.sprite_future_opacity.setValue(5)
                window.sprite_past_tint.setCurrentText("Red")
                window.sprite_future_tint.setCurrentText("Blue")
                window.onion_reset_button.click()
            self.assertTrue(window.onion_enabled.isChecked())
            self.assertTrue(window.settings.onion_enabled)
            self.assertEqual((window.sprite_previous.value(), window.sprite_next.value()), (1, 1))
            self.assertEqual((window.sprite_past_opacity.value(), window.sprite_future_opacity.value()), (30, 30))
            self.assertEqual((window.sprite_past_tint.currentText(), window.sprite_future_tint.currentText()), ("Original", "Original"))
            self.assertEqual(window.project._content(), original)
        finally:
            self.close_window(window)

    def test_every_sprite_starts_visible_with_first_costume(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        window = self.make_window(project)
        try:
            self.assertNotIn("initialization", window.sections)
            for _ in range(2):
                sprite = project.active_track.sprite
                state = project.state_at(sprite, 0)
                self.assertEqual((state.x, state.y, state.costume_id, state.visible),
                                 (0, 0, sprite.costumes[0].id, True))
                window.add_sprite_track()
        finally:
            self.close_window(window)

    def test_costume_browser_selects_and_refreshes_costumes(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        sprite = project.active_track.sprite
        sprite.add_costume()
        sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        project.mark_saved()
        window = self.make_window(project)
        try:
            browser = window.costume_browser
            self.assertEqual(browser.count(), 2)
            self.assertEqual(browser.currentRow(), 1)
            self.assertEqual(browser.item(1).text(), "Costume 2\n2 x 2")
            self.assertFalse(browser.item(1).icon().isNull())
            browser.setCurrentRow(0)
            self.assertIs(window.document, sprite.costumes[0].drawing)
            self.assertEqual(window._play_tick, 0)
            self.assertFalse(project.dirty)
            window.add_costume()
            self.assertEqual(browser.count(), 3)
            self.assertEqual(browser.currentRow(), 1)
            window.undo()
            self.assertEqual(browser.count(), 2)
            window.redo()
            self.assertEqual(browser.count(), 3)
            window.delete_costume()
            self.assertEqual(browser.count(), 2)
            window.add_sprite_track()
            self.assertEqual(browser.count(), 1)
            self.assertEqual(browser.item(0).text(), "Costume 1\n256 x 256")
        finally:
            self.close_window(window)

    def test_sprite_cards_select_without_seeking_and_sync_with_timeline(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        first = project.active_track
        first.sprite.add_costume()
        second = SpriteTrack(new_id(), "Second", Sprite(new_id(), "Second", 2, 2))
        second.enabled = False
        project.add_visual_track(second)
        project.mark_saved()
        window = self.make_window(project)
        try:
            window.show()
            window.seek(37)
            self.app.processEvents()
            browser = window.sprite_browser
            self.assertEqual(browser.count(), 2)
            first_item = next(browser.item(i) for i in range(browser.count())
                              if browser.item(i).data(Qt.ItemDataRole.UserRole) == first.id)
            QTest.mouseClick(browser.viewport(), Qt.MouseButton.LeftButton,
                             pos=browser.visualItemRect(first_item).center())
            self.assertEqual(project.active_visual_track_id, first.id)
            self.assertIs(window.document, first.sprite.active_costume.drawing)
            self.assertEqual(window.costume_browser.currentRow(), 1)
            self.assertEqual(window._play_tick, 37)
            self.assertFalse(project.dirty)
            window._select_costume(second.id, second.sprite.active_costume_id, 42)
            self.assertEqual(browser.currentItem().data(Qt.ItemDataRole.UserRole), second.id)
            self.assertFalse(browser.currentItem().icon().isNull())
            self.assertFalse(project.dirty)
        finally:
            self.close_window(window)

    def test_sprite_cards_search_and_follow_edits_and_undo(self):
        window = self.make_window()
        try:
            browser = window.sprite_browser
            first_id = window.project.active_visual_track_id
            window.add_sprite_track()
            second_id = window.project.active_visual_track_id
            window._rename_track(second_id, "Cat")
            self.assertEqual(browser.count(), 2)
            window.sprite_search.setText("CAT")
            visible = [browser.item(i) for i in range(browser.count())
                       if not browser.item(i).isHidden()]
            self.assertEqual([item.text() for item in visible], ["Cat"])
            window._select_sprite(first_id)
            self.assertEqual(window.project.active_visual_track_id, first_id)
            window.sprite_search.clear()
            self.assertTrue(all(not browser.item(i).isHidden() for i in range(browser.count())))
            window.project.mark_saved()
            window._remove_visual(second_id)
            self.assertEqual(browser.count(), 1)
            window.undo()
            self.assertEqual(browser.count(), 2)
            self.assertIn("Cat", [browser.item(i).text() for i in range(browser.count())])
            window.redo()
            self.assertEqual(browser.count(), 1)
        finally:
            self.close_window(window)

    def test_sprites_panel_is_always_visible_beneath_stage(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            panel = window.sprites_panel
            self.assertIs(panel.parentWidget(), window.stage_sprites_splitter)
            self.assertGreater(panel.y(), window.preview.geometry().bottom())
            self.assertNotIn("sprites", window.sections)
            self.assertNotIn("sprites", window.settings.section_expanded)
            self.assertTrue(window.sprite_search.isVisible())
            self.assertTrue(window.sprite_browser.isVisible())
            self.assertFalse(window.project.dirty)
        finally:
            self.close_window(window)

    def test_stage_playback_bar_shares_playback_and_seeking(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            panel = window.timeline.stage_timeline_panel
            self.assertIs(panel.parentWidget(), window.stage_panel)
            self.assertLess(panel.geometry().bottom(), window.stage_sprites_splitter.y())
            with patch("fivegraft.main_window.save_settings"):
                window.sections["timeline"].set_expanded(False)
            ruler = window.timeline.stage_timeline_ruler
            width = ruler.width()
            window.timeline.timeline_zoom.setValue(2)
            self.app.processEvents()
            self.assertEqual(ruler.width(), width)
            point = QPoint(width // 4, 20)
            QTest.mouseClick(ruler, Qt.MouseButton.LeftButton, pos=point)
            expected = round(window.project.duration_ticks * point.x() / (width - 1))
            self.assertEqual(window.project.playhead_tick, expected)
            self.assertEqual(window._play_tick, expected)
            window.seek(40)
            clock = FakeClock()
            window._play_clock = clock
            window.timeline.stage_play_button.click()
            self.assertTrue(window._play_timer.isActive())
            self.assertFalse(window.timeline.play_button.icon().isNull())
            self.assertEqual(window.timeline.play_button.text(), "")
            self.assertEqual(window.timeline.stage_play_button.text(), "")
            self.assertEqual(window.timeline.stage_play_button.accessibleName(), "Pause stage playback")
            clock.value = 3000
            window._play_step()
            self.assertEqual(window._play_tick, 400)
            x = round(window._play_tick * ruler.tick_scale())
            self.assertGreaterEqual(x, 0)
            self.assertLess(x, ruler.width())
            window.timeline.play_button.click()
            self.assertFalse(window._play_timer.isActive())
            self.assertEqual(window.timeline.stage_play_button.text(), "")
            self.assertEqual(window.timeline.stage_play_button.accessibleName(), "Play stage playback")
            window.timeline.stage_play_button.click()
            clock.value = 10000
            window._play_step()
            self.assertEqual(window._play_tick, window.project.duration_ticks)
            self.assertEqual(window.timeline.play_button.text(), "")
            self.assertEqual(window.timeline.stage_play_button.text(), "")
            self.assertFalse(window.project.dirty)
        finally:
            self.close_window(window)

    def test_stage_timeline_stays_visible_after_refresh(self):
        window = self.make_window()
        try:
            ruler = window.timeline.stage_timeline_ruler
            window.add_sprite_track()
            window.undo()
            self.assertIs(window.timeline.stage_timeline_ruler, ruler)
            window.show()
            self.app.processEvents()
            self.assertNotIn("stage_timeline", window.sections)
            self.assertNotIn("stage_timeline", window.settings.section_expanded)
            self.assertTrue(window.timeline.stage_play_button.isVisible())
            self.assertTrue(ruler.isVisible())
        finally:
            self.close_window(window)

    def test_stage_playback_bar_fits_duration_after_resize_and_main_zoom(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            ruler = window.timeline.stage_timeline_ruler
            for duration in (1, 600, 2_147_483_647):
                window.project.set_duration_ticks(duration)
                for width, zoom in ((300, 1), (500, 16)):
                    window.stage_editor_splitter.setSizes([width, 750])
                    window.timeline.timeline_zoom.setValue(zoom)
                    window._refresh()
                    self.app.processEvents()
                    self.assertAlmostEqual(ruler.tick_scale() * duration, ruler.width() - 1)
                    QTest.mouseClick(ruler, Qt.MouseButton.LeftButton,
                                     pos=QPoint(ruler.width() - 1, 15))
                    self.assertEqual(window._play_tick, duration)
                    QTest.mouseClick(ruler, Qt.MouseButton.LeftButton, pos=QPoint(0, 15))
                    self.assertEqual(window._play_tick, 0)
                    midpoint = (ruler.width() - 1) // 2
                    QTest.mousePress(ruler, Qt.MouseButton.LeftButton, pos=QPoint(0, 15))
                    QTest.mouseMove(ruler, QPoint(midpoint, 15))
                    QTest.mouseRelease(ruler, Qt.MouseButton.LeftButton, pos=QPoint(midpoint, 15))
                    self.assertEqual(window._play_tick, round(duration * midpoint / (ruler.width() - 1)))
        finally:
            self.close_window(window)

    def test_timeline_minimum_zoom_fits_end_at_any_duration_and_resize(self):
        window = self.make_window()
        try:
            window.timeline.timeline_section.set_expanded(True)
            window.show()
            self.app.processEvents()
            self.assertGreater(window.timeline.timeline_zoom.width(), 56)
            for duration in (600, 120_000, 2_147_483_647):
                window.project.set_duration_ticks(duration)
                window._refresh()
                window.timeline.timeline_zoom.setValue(8)
                window.timeline._timeline_scrolls[0].horizontalScrollBar().setValue(120)
                window.timeline.timeline_zoom.setValue(1)
                for width in (320, 460):
                    window.stage_editor_splitter.setSizes([width, 750])
                    self.app.processEvents()
                    viewport = window.timeline._timeline_scrolls[0].viewport()
                    marker = window.timeline._end_markers[0]
                    end_x = marker.mapTo(viewport, QPoint(4, 0)).x()
                    self.assertEqual(window.timeline._timeline_scrolls[0].horizontalScrollBar().value(), 0)
                    self.assertGreaterEqual(end_x, 0)
                    self.assertLess(end_x + marker.width() - 4, viewport.width())
        finally:
            self.close_window(window)

    def test_end_button_sets_exact_tick_with_undo_and_cancel(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            before = len(window._sprite_undo)
            with patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(120_345, False)):
                window.timeline.timeline_end_button.click()
            self.assertEqual(window.project.duration_ticks, 600)
            self.assertEqual(len(window._sprite_undo), before)
            with patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(120_345, True)) as dialog:
                window.timeline.timeline_end_button.click()
            self.assertEqual(dialog.call_args.args[3:6], (600, 1, 2_147_483_647))
            self.assertEqual(window.project.duration_ticks, 120_345)
            self.assertEqual(len(window._sprite_undo), before + 1)
            window.undo()
            self.assertEqual(window.project.duration_ticks, 600)
            window.redo()
            self.assertEqual(window.project.duration_ticks, 120_345)
        finally:
            self.close_window(window)

    def test_costume_browser_add_button_appends_and_supports_undo(self):
        window = self.make_window()
        try:
            window.add_costume()
            browser = window.costume_browser
            browser.setCurrentRow(0)
            history = len(window._sprite_undo)
            window.add_preview_costume_button.click()
            self.assertEqual(browser.count(), 3)
            self.assertEqual(browser.currentRow(), 2)
            self.assertEqual(window.project.active_track.sprite.costume_count, 3)
            self.assertFalse(any(window.document.pixels))
            self.assertEqual(len(window._sprite_undo), history + 1)
            window.undo()
            self.assertEqual(browser.count(), 2)
            window.redo()
            self.assertEqual(browser.count(), 3)
            self.assertEqual(browser.currentRow(), 2)
        finally:
            self.close_window(window)

    def test_costume_browser_context_menu_targets_clicked_card(self):
        window = self.make_window()
        try:
            window.add_costume()
            window.show()
            self.app.processEvents()
            browser = window.costume_browser
            first = browser.item(0)
            position = browser.visualItemRect(first).center()
            with patch.object(window, "_show_costume_menu") as show_menu:
                browser.customContextMenuRequested.emit(position)
                show_menu.assert_called_once_with(
                    browser.viewport(), *first.data(Qt.ItemDataRole.UserRole), position)
            with patch.object(window, "_show_costume_menu") as show_menu:
                browser.customContextMenuRequested.emit(QPoint(-1, -1))
                show_menu.assert_not_called()
        finally:
            self.close_window(window)

    def test_timeline_edge_resizes_track_area(self):
        window = self.make_window()
        try:
            window.timeline.timeline_section.set_expanded(True)
            window.show()
            self.app.processEvents()
            splitter = window.workspace_splitter
            original = window.timeline.track_scroll.height()
            splitter.moveSplitter(splitter.sizes()[0] - 80, 1)
            self.app.processEvents()
            self.assertGreater(window.timeline.track_scroll.height(), original)
            self.assertGreater(window.canvas.height(), 0)
            splitter.moveSplitter(splitter.sizes()[0] + 80, 1)
            self.app.processEvents()
            self.assertLess(window.timeline.track_scroll.height(), original + 80)
        finally:
            self.close_window(window)

    def test_expanded_timeline_keeps_ruler_compact(self):
        window = self.make_window()
        try:
            window.timeline.timeline_section.set_expanded(True)
            window.resize(1260, 1100)
            window.show()
            self.app.processEvents()
            ruler_height = window.timeline.ruler_container.height()
            tracks_height = window.timeline.track_scroll.height()
            window.workspace_splitter.setSizes([400, 600])
            self.app.processEvents()
            self.assertEqual(window.timeline.ruler_container.height(), ruler_height)
            self.assertGreater(window.timeline.track_scroll.height(), tracks_height)
            self.assertLess(window.timeline.ruler_container.height(), 80)
        finally:
            self.close_window(window)

    def test_sprite_browser_add_menu_and_timeline_row_header_layout(self):
        window = self.make_window()
        try:
            window.timeline.timeline_section.set_expanded(True)
            window.show()
            self.app.processEvents()
            buttons = window.timeline.timeline_panel.findChildren(QPushButton)
            add_row = window.add_sprite_button
            self.assertEqual([action.text() for action in add_row.menu().actions()],
                             ["Blank sprite", "MP4", "APNG", "GIF"])
            self.assertIs(add_row.parentWidget(), window.sprites_panel)
            self.assertTrue(add_row.isVisible())
            self.assertFalse(any(button.text() == "Add sprite" for button in buttons))
            self.assertFalse(any(button.text() in ("+", "Add PNG") for button in buttons))
            self.assertFalse(any(button.accessibleName().startswith("Move costume ") for button in buttons))
            toolbar_labels = [button.text() for button in buttons
                              if button.parentWidget() is window.timeline.timeline_panel]
            self.assertNotIn("Add sprite", toolbar_labels)
            self.assertNotIn("Add PNG", toolbar_labels)

            name = window.project.active_track.name
            controls = next(button for button in buttons if button.accessibleName() == f"Raise {name}").parentWidget()
            row_buttons = controls.findChildren(QPushButton)
            self.assertEqual([button.accessibleName() for button in row_buttons],
                             [f"Raise {name}", f"Lower {name}"])
            self.assertEqual(row_buttons[0].x(), row_buttons[1].x())
            self.assertLess(row_buttons[0].y(), row_buttons[1].y())
            self.assertEqual(row_buttons[0].geometry().bottom() + 1, row_buttons[1].y())
            self.assertEqual(controls.height(), 36)
            self.assertLess(controls.parentWidget().height(), 54)
            self.assertFalse(window.timeline.track_scroll.findChildren(QLineEdit))
            self.assertEqual(controls.parentWidget().width(), 120)
            self.assertLess(add_row.width(), controls.parentWidget().width())
            self.assertFalse({label.text() for label in window.timeline.track_scroll.findChildren(QLabel)}
                             & {"SPRITE", "AUDIO", "MP4"})

            window.add_preview_costume_button.click()
            self.assertEqual(len(window.project.active_track.sprite.costumes), 2)
            add_row.menu().actions()[0].trigger()
            self.assertEqual(len(window.project.visual_tracks), 2)
            self.assertEqual(window.sprite_browser.count(), 2)
            self.assertEqual(window.sprite_browser.currentItem().data(Qt.ItemDataRole.UserRole),
                             window.project.active_visual_track_id)
        finally:
            self.close_window(window)

    def test_sprite_browser_context_menu_targets_clicked_card(self):
        window = self.make_window()
        try:
            first_id = window.project.active_visual_track_id
            window.add_sprite_track()
            window.show()
            self.app.processEvents()
            browser = window.sprite_browser
            item = next(browser.item(i) for i in range(browser.count())
                        if browser.item(i).data(Qt.ItemDataRole.UserRole) == first_id)
            position = browser.visualItemRect(item).center()
            with patch.object(window, "_sprite_menu") as make_menu:
                browser.customContextMenuRequested.emit(position)
                make_menu.assert_called_once_with(first_id)
                make_menu.return_value.exec.assert_called_once_with(browser.viewport().mapToGlobal(position))
            with patch.object(window, "_sprite_menu") as make_menu:
                browser.customContextMenuRequested.emit(QPoint(-1, -1))
                make_menu.assert_not_called()
        finally:
            self.close_window(window)

    def test_sprite_menu_rename_duplicate_delete_target_and_undo(self):
        window = self.make_window()
        try:
            first_id = window.project.active_visual_track_id
            self.assertFalse(window._sprite_menu(first_id).actions()[2].isEnabled())
            window.add_sprite_track()
            second_id = window.project.active_visual_track_id
            menu = window._sprite_menu(first_id)
            self.assertEqual([action.text() for action in menu.actions()], ["Rename", "Duplicate", "Delete", "Export MP4", "Export APNG", "Export GIF"])
            with patch("fivegraft.timeline_ui.QInputDialog.getText", return_value=("Hero", True)):
                menu.actions()[0].trigger()
            self.assertEqual(window.project.track(first_id).name, "Hero")
            self.assertEqual(window.project.active_visual_track_id, second_id)
            self.assertTrue(any(label.text() == "Hero" for label in window.timeline.track_scroll.findChildren(QLabel)))
            window.undo()
            self.assertNotEqual(window.project.track(first_id).name, "Hero")
            window.redo()
            menu.actions()[1].trigger()
            copy_id = window.project.active_visual_track_id
            self.assertNotIn(copy_id, (first_id, second_id))
            self.assertTrue(window.project.active_track.name.startswith("Hero"))
            self.assertEqual(window.document.width, 2)
            window.undo()
            self.assertEqual(len(window.project.visual_tracks), 2)
            with patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                menu.actions()[2].trigger()
            self.assertEqual(len(window.project.visual_tracks), 2)
            with patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                menu.actions()[2].trigger()
            self.assertEqual([track.id for track in window.project.visual_tracks], [second_id])
            self.assertEqual(window.sprite_browser.count(), 1)
            window.undo()
            self.assertEqual(window.project.track(first_id).name, "Hero")
            self.assertEqual(window.sprite_browser.count(), 2)
            window.redo()
            self.assertEqual(window.sprite_browser.count(), 1)
        finally:
            self.close_window(window)

    def test_preview_add_appends_and_timeline_strip_ends_at_last_costume(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        sprite = project.active_track.sprite
        first = sprite.active_costume
        second = sprite.add_costume()
        sprite.active_costume_id = first.id
        script_costumes(sprite, [17, 18], start=3)
        window = self.make_window(project)
        try:
            window.show()
            for scale in (1, 4, 16):
                window.timeline._timeline_zoom_changed(scale)
                self.app.processEvents()
                lane = window.timeline._timeline_lanes[1]
                last = list(window.timeline._costume_hover_ticks)[-1]
                self.assertFalse(any(button.text() == "+" for button in lane.findChildren(QPushButton)))
                self.assertIn("border-top-right-radius", last.styleSheet())
            history = len(window._sprite_undo)
            window.add_preview_costume_button.click()
            self.assertEqual([costume.id for costume in sprite.costumes[:2]], [first.id, second.id])
            self.assertEqual(sprite.costume_count, 3)
            self.assertEqual(bytes(sprite.costumes[-1].drawing.pixels), bytes(4))
            self.assertEqual(sprite.active_costume_id, sprite.costumes[-1].id)
            self.assertEqual(len(window._sprite_undo), history + 1)
            window.undo()
            self.assertEqual(project.active_track.sprite.costume_count, 2)
            window.redo()
            self.assertEqual(project.active_track.sprite.costume_count, 3)
        finally:
            self.close_window(window)

    def test_timing_controls_are_code_only(self):
        window = self.make_window()
        try:
            self.assertFalse(hasattr(window, "sprite_fps"))
            self.assertFalse(hasattr(window, "sprite_loop"))
            self.assertFalse(hasattr(window.project.active_track, "start_tick"))
            self.assertFalse(hasattr(window.project.active_track.sprite.active_costume, "duration_costumes"))
            self.assertEqual(window.project.duration_ticks, 600)
        finally:
            self.close_window(window)


    def drag_cell(self, cell, pixels, before_release=None):
        local = cell.rect().center()
        end = cell.mapToGlobal(local) + QPoint(pixels, 0)
        QTest.mousePress(cell, Qt.MouseButton.LeftButton, pos=local)
        move = QMouseEvent(QEvent.Type.MouseMove, cell.mapFromGlobal(end), end,
                          Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(cell, move)
        if before_release:
            before_release()
        QTest.mouseRelease(cell, Qt.MouseButton.LeftButton, pos=cell.mapFromGlobal(end))
        self.app.processEvents()

    def test_wait_edit_updates_spans_without_changing_duration_in_one_undo_step(self):
        project = Project.create(width=1, height=1)
        sprite = project.active_track.sprite
        sprite.add_costume()
        script_costumes(sprite, [10, 10])
        window = self.make_window(project)
        try:
            self.app.processEvents()
            wait = sprite.program.stacks[0].commands[1]
            history = len(window._sprite_undo)
            window.code_panel.edit_value(wait.id, 30)
            self.app.processEvents()
            self.assertEqual(project.duration_ticks, 600)
            self.assertEqual(sorted(window.timeline._costume_hover_ticks.values()), [0, 30])
            self.assertEqual(len(window._sprite_undo), history + 1)
            window.undo()
            self.assertEqual(project.duration_ticks, 600)
            window.redo()
            self.assertEqual(project.duration_ticks, 600)
        finally:
            self.close_window(window)




    def test_sprite_spans_and_edges_cannot_change_timing(self):
        project = Project.create(width=1, height=1)
        sprite = project.active_track.sprite
        sprite.add_costume()
        script_costumes(sprite)
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            before = project._content()
            history = len(window._sprite_undo)
            cells = list(window.timeline._costume_hover_ticks)
            self.drag_cell(cells[0], 80)
            self.assertEqual(project._content(), before)
            self.assertEqual(len(window._sprite_undo), history)
            self.assertFalse(window.timeline._timeline_lanes[1].moving_widgets)
            self.assertEqual(cells[0].contextMenuPolicy(), Qt.ContextMenuPolicy.DefaultContextMenu)
        finally:
            self.close_window(window)



    def test_joined_controls_follow_appearance(self):
        project = Project.create(width=1, height=1)
        script_costumes(project.active_track.sprite)
        window = self.make_window(project)
        try:
            window.show()
            for appearance in ("Dark", "Light"):
                window.settings.appearance = appearance
                window._apply_appearance()
                self.app.processEvents()
                cell = next(iter(window.timeline._costume_hover_ticks))
                self.assertEqual(cell.grab().toImage().pixelColor(5, 5),
                                 window.theme.surfaces["button"])
        finally:
            self.close_window(window)


    def test_layer_arrows_step_and_shift_to_edges(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        target = project.active_track
        for name in ("Middle", "Top"):
            project.add_visual_track(SpriteTrack(new_id(), name, Sprite(new_id(), name, 1, 1)))
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()

            def click(action, modifiers=Qt.KeyboardModifier.NoModifier):
                button = next(button for button in window.timeline.track_scroll.widget().findChildren(QPushButton)
                              if button.accessibleName() == f"{action} {target.name}")
                QTest.mouseClick(button, Qt.MouseButton.LeftButton, modifiers)
                self.app.processEvents()

            click("Raise")
            self.assertEqual(project.visual_tracks[1].id, target.id)
            click("Lower")
            self.assertEqual(project.visual_tracks[0].id, target.id)
            click("Raise", Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(project.visual_tracks[-1].id, target.id)
            click("Lower", Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(project.visual_tracks[0].id, target.id)
            window.undo()
            self.assertEqual(project.visual_tracks[-1].id, target.id)
        finally:
            self.close_window(window)

    def test_preview_drop_reorders_costumes_and_undoes_once(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        sprite = project.active_track.sprite
        first = sprite.active_costume
        first.name = "Idle"
        first.drawing.set_pixel(0, 0, (17, 23, 41, 59))
        second = sprite.add_costume()
        third = sprite.add_costume()
        sprite.active_costume_id = first.id
        project.mark_saved()
        window = self.make_window(project)
        try:
            window.resize(1260, 1000)
            window.show()
            self.app.processEvents()
            browser = window.costume_browser
            original = [first.id, second.id, third.id]
            history = len(window._sprite_undo)

            def drop(source, target, after):
                browser.setCurrentRow(source)
                self.app.processEvents()
                rect = browser.visualItemRect(browser.item(target))
                pos = QPoint(rect.center().x(), rect.bottom() - 1 if after else rect.top() + 1)
                mime = browser.mimeData(browser.selectedItems())
                internal_event = type("InternalDrop", (QDropEvent,), {"source": lambda event: browser})
                event = internal_event(QPointF(pos), Qt.DropAction.MoveAction, mime,
                                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                browser._dragged_costume = browser.currentItem().data(Qt.ItemDataRole.UserRole)
                browser.dropEvent(event)
                browser._dragged_costume = None
                self.assertTrue(event.isAccepted())
                self.app.processEvents()

            drop(0, 2, True)
            self.assertEqual([costume.id for costume in sprite.costumes], [second.id, third.id, first.id])
            self.assertEqual(sprite.active_costume_id, first.id)
            self.assertEqual(browser.currentRow(), 2)
            self.assertIs(window.document, first.drawing)
            self.assertEqual(first.name, "Idle")
            self.assertEqual(first.drawing.pixel(0, 0), (17, 23, 41, 59))
            self.assertEqual(len(window._sprite_undo), history + 1)
            window.undo()
            self.assertEqual([costume.id for costume in project.active_track.sprite.costumes], original)
            window.redo()
            self.assertEqual(browser.currentRow(), 2)
            drop(2, 0, False)
            self.assertEqual([costume.id for costume in project.active_track.sprite.costumes], original)
            history = len(window._sprite_undo)
            drop(0, 0, False)
            self.assertEqual(len(window._sprite_undo), history)
        finally:
            self.close_window(window)

    def test_preview_png_button_imports_into_selected_sprite(self):
        window = self.make_window()
        try:
            image = PixelDocument(2, 2, bytes((17, 23, 41, 59)) * 4)
            with (patch("fivegraft.media_ui.QFileDialog.getOpenFileNames", return_value=(["image.png"], "")),
                  patch("fivegraft.media_ui.load_image", return_value=image)):
                window.import_costume_button.click()
            self.assertEqual(window.project.active_track.sprite.costume_count, 2)
            self.assertEqual(window.document.pixel(0, 0), (17, 23, 41, 59))
            window.undo()
            self.assertEqual(window.project.active_track.sprite.costume_count, 1)
        finally:
            self.close_window(window)

    def test_costume_context_menu_edits_the_clicked_costume(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        sprite = project.active_track.sprite
        first = sprite.active_costume
        first.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        second = sprite.add_costume()
        second.drawing.set_pixel(0, 0, (0, 0, 255, 255))
        sprite.active_costume_id = first.id
        window = self.make_window(project)
        try:
            bar_labels = [button.text() for button in window.timeline.timeline_panel.findChildren(QPushButton)
                          if button.parentWidget() is window.timeline.timeline_panel]
            self.assertNotIn("Duplicate", bar_labels)
            self.assertNotIn("Delete costume", bar_labels)
            menu = window._costume_menu(project.active_track.id, second.id, 10)
            self.assertEqual([action.text() for action in menu.actions()],
                             ["Rename costume", "Duplicate costume", "Delete costume", "Export PNG"])
            menu.actions()[1].trigger()
            self.assertEqual(sprite.costume_count, 3)
            self.assertEqual(sprite.active_costume.drawing.pixel(0, 0), (0, 0, 255, 255))

            menu = window._costume_menu(project.active_track.id, second.id, 10)
            menu.actions()[2].trigger()
            self.assertEqual(sprite.costume_count, 2)
            self.assertNotIn(second.id, [costume.id for costume in sprite.costumes])
            remaining = next(costume for costume in sprite.costumes if costume.id != first.id)
            window._costume_menu(project.active_track.id, remaining.id, 10).actions()[2].trigger()
            self.assertFalse(window._costume_menu(project.active_track.id, first.id, 0).actions()[2].isEnabled())
        finally:
            self.close_window(window)

    def test_costume_context_export_targets_clicked_card_without_selection_change(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        sprite = project.active_track.sprite
        first = sprite.active_costume
        second = sprite.add_costume()
        second.drawing.set_pixel(0, 0, (12, 34, 56, 78))
        sprite.active_costume_id = first.id
        project.mark_saved()
        window = self.make_window(project)
        try:
            menu = window._costume_menu(project.active_track.id, second.id, 0)
            export = next(action for action in menu.actions() if action.text() == "Export PNG")
            with tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "costume.png"
                with patch("fivegraft.main_window.QFileDialog.getSaveFileName",
                           return_value=(str(output), "")) as choose:
                    export.trigger()
                self.assertEqual(load_png(output).pixel(0, 0), (12, 34, 56, 78))
                self.assertEqual(Path(choose.call_args.args[2]).name, second.name + ".png")
            self.assertEqual(sprite.active_costume_id, first.id)
            self.assertIs(window.document, first.drawing)
            self.assertFalse(project.dirty)
            labels = [button.text() for button in window.findChildren(QPushButton)]
            for label in ("Import PNGs", "Export Costume PNG", "Export selected costume PNG"):
                self.assertNotIn(label, labels)
        finally:
            self.close_window(window)

    def test_row_selection_composite_visibility_reorder_and_undo(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        bottom = project.active_track
        bottom.sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        sprite = Sprite(new_id(), "Blue", 1, 1)
        sprite.active_costume.drawing.set_pixel(0, 0, (0, 0, 255, 255))
        top = SpriteTrack(new_id(), "Blue", sprite)
        project.add_visual_track(top)
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        window = self.make_window(project)
        try:
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 255, 255))
            window._set_track_enabled(top.id, False)
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 255, 255))
            window.redo()
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            window._step_track(bottom.id, 1)
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window._select_costume(top.id, top.sprite.active_costume_id, 0)
            self.assertIs(window.document, project.active_document)
            window.document.set_pixel(0, 0, (0, 255, 0, 255))
            self.assertEqual(project.active_track.sprite.active_costume.drawing.pixel(0, 0),
                             (0, 255, 0, 255))
            self.assertEqual(project.visual_tracks[1].sprite.active_costume.drawing.pixel(0, 0),
                             (255, 0, 0, 255))
        finally:
            self.close_window(window)

    def test_playback_end_holds_final_composite_and_preserves_editing_costume(self):
        project = Project.create(width=2, height=1)
        bottom = project.active_track
        script_costumes(bottom.sprite, [1], hide=True)
        bottom.sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        sprite = Sprite(new_id(), "Last", 2, 1)
        first = sprite.active_costume
        first.drawing.set_pixel(1, 0, (0, 255, 0, 255))
        last = sprite.add_costume()
        last.drawing.set_pixel(1, 0, (0, 0, 255, 255))
        sprite.active_costume_id = first.id
        script_costumes(sprite, [1, 1])
        project.add_visual_track(SpriteTrack(new_id(), "Last", sprite))
        project.mark_saved()
        window = self.make_window(project)
        try:
            clock = FakeClock()
            window._play_clock = clock
            window.toggle_play()
            # Skip straight past the end, as can happen with a delayed timer.
            clock.value = 6000
            window._play_step()
            self.assertFalse(window._play_timer.isActive())
            self.assertEqual(project.playhead_tick, project.duration_ticks)
            self.assertEqual(sprite.active_costume_id, first.id)
            self.assertIs(window.document, first.drawing)
            self.assertEqual(window._stage_display().pixel(1, 0), (0, 0, 255, 255))
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 0, 0))
            self.assertEqual(window.preview.image.pixelColor(1, 0).getRgb(), (0, 0, 255, 255))
            self.assertIsNotNone(window.preview.selection_bounds)
            self.assertFalse(project.dirty)
            # Export/model timing still excludes the exact end boundary.
            self.assertEqual(project.composite(project.duration_ticks).pixel(1, 0), (0, 0, 255, 255))
            window.seek(0)
            window.seek(project.duration_ticks)
            self.assertIs(window.document, first.drawing)
            self.assertEqual(window._stage_display().pixel(1, 0), (0, 0, 255, 255))
            self.assertTrue(window._pick_stage_sprite(1, 0))
            window._finish_stage_move(False)
            window.toggle_play()
            self.assertEqual(project.playhead_tick, 0)
            self.assertIs(window.document, last.drawing)
        finally:
            self.close_window(window)

    def test_end_preview_preserves_intentionally_transparent_final_costume(self):
        project = Project.create(width=1, height=1)
        sprite = project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        last = sprite.add_costume()
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        window = self.make_window(project)
        try:
            window.seek(0)
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window.seek(project.duration_ticks)
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 0, 0))
            self.assertIs(window.document, last.drawing)
        finally:
            self.close_window(window)

    def test_audio_players_seek_and_cleanup(self):
        project = Project.create(width=1, height=1)
        for index in range(2):
            clip = AudioClip(new_id(), "audio/wav", b"RIFFdata" + bytes([index]), 1000)
            script_sound(project, clip, start=index * 10)
        window = self.make_window(project)
        try:
            window.seek(30)
            self.assertEqual(len(window.audio.players), 2)
            paths = [entry[2] for entry in window.audio.players.values()]
            self.assertTrue(all(path.exists() for path in paths))
            window.seek(30)
            self.assertEqual(window.project.playhead_tick, 30)
            clock = FakeClock()
            window._play_clock = clock
            window.toggle_play()
            clock.value = 5000
            window._play_step()
            self.assertEqual(window._play_tick, project.duration_ticks)
            self.assertFalse(window._play_timer.isActive())
            self.assertEqual(len(window.audio.players), 0)
        finally:
            self.close_window(window)
        self.assertTrue(all(not path.exists() for path in paths))

    def test_timeline_export_menu_uses_whole_project_and_closes_progress(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        window = self.make_window(project)
        try:
            actions = window.export_button.menu().actions()
            self.assertEqual([action.text() for action in actions], ["MP4", "APNG", "GIF"])
            top = window.centralWidget().layout().itemAt(0).layout()
            self.assertLess(top.indexOf(window.projects_button), top.indexOf(window.export_button))
            self.assertLess(top.indexOf(window.export_button), top.indexOf(window.history_controls))
            self.assertNotIn("sprite_exchange", window.sections)
            progress = Mock()
            update = lambda current, total: True
            destination = Path("timeline.mp4")
            with (patch.object(window, "_choose_export_path", return_value=destination),
                  patch.object(window, "_progress_callback", return_value=(progress, update)),
                  patch("fivegraft.media_ui.ExportDialog.exec", new=accept_scale(2)),
                  patch("fivegraft.media_ui.QColorDialog.getColor", return_value=QColor("#123456")),
                  patch("fivegraft.media_io.save_mp4") as export):
                actions[0].trigger()
                export.assert_called_once_with(destination, project, None,
                                               background=(18, 52, 86), enlarge=2, progress=update)
                progress.close.assert_called_once()
            self.assertFalse(project.dirty)
        finally:
            self.close_window(window)

    def test_apng_export_actions_use_selected_sprite_and_whole_stage(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        window = self.make_window(project)
        try:
            progress = Mock()
            update = lambda current, total: True
            with (patch.object(window, "_choose_export_path", return_value=Path("stage.png")),
                  patch.object(window, "_progress_callback", return_value=(progress, update)),
                  patch("fivegraft.media_ui.ExportDialog.exec", new=accept_scale(2)),
                  patch("fivegraft.apng_io.save_apng") as export):
                next(action for action in window.export_button.menu().actions()
                     if action.text() == "APNG").trigger()
                export.assert_called_once_with(Path("stage.png"), project, None, enlarge=2, progress=update)
                progress.close.assert_called_once()
            progress.reset_mock()
            with (patch("fivegraft.media_ui.ExportDialog.exec",
                        return_value=QDialog.DialogCode.Accepted),
                  patch.object(window, "_choose_export_path", return_value=Path("sprite.png")),
                  patch.object(window, "_progress_callback", return_value=(progress, update)),
                  patch("fivegraft.apng_io.save_apng") as export):
                next(action for action in window._sprite_menu(project.active_track.id).actions()
                     if action.text() == "Export APNG").trigger()
                export.assert_called_once_with(Path("sprite.png"), project, project.active_track.sprite,
                                               enlarge=1, trim_visible=False, progress=update)
                progress.close.assert_called_once()
            self.assertFalse(project.dirty)
        finally:
            self.close_window(window)

    def test_sprite_context_export_targets_clicked_sprite_and_offers_time_trim(self):
        window = self.make_window()
        try:
            source = window.project.active_track
            window.add_sprite_track()
            active_id = window.project.active_visual_track_id
            window.project.mark_saved()
            document = window.document
            action = next(action for action in window._sprite_menu(source.id).actions()
                          if action.text() == "Export MP4")
            for trim in (False, True):
                with self.subTest(trim=trim):
                    def accept(options):
                        self.assertFalse(options.trim_visible_check.isChecked())
                        options.enlarge_spin.setValue(2)
                        options.trim_visible_check.setChecked(trim)
                        return QDialog.DialogCode.Accepted
                    progress = Mock()
                    update = lambda current, total: True
                    destination = Path("sprite.mp4")
                    with (patch("fivegraft.media_ui.ExportDialog.exec", new=accept),
                          patch.object(window, "_choose_export_path", return_value=destination) as choose,
                          patch.object(window, "_progress_callback", return_value=(progress, update)),
                          patch("fivegraft.media_ui.QColorDialog.getColor", return_value=QColor("#123456")),
                          patch("fivegraft.media_io.save_mp4") as export):
                        action.trigger()
                        export.assert_called_once_with(destination, window.project, source.sprite,
                            background=(18, 52, 86), enlarge=2, trim_visible=trim, progress=update)
                        self.assertEqual(choose.call_args.kwargs["name"], source.sprite.name)
                        progress.close.assert_called_once()
                    self.assertEqual(window.project.active_visual_track_id, active_id)
                    self.assertIs(window.document, document)
                    self.assertFalse(window.project.dirty)
            with (patch("fivegraft.media_ui.ExportDialog.exec", return_value=QDialog.DialogCode.Rejected),
                  patch("fivegraft.media_io.save_mp4") as export):
                action.trigger()
                export.assert_not_called()
        finally:
            self.close_window(window)

    def test_imports_append_atomically_and_labels_are_explicit(self):
        window = self.make_window()
        try:
            labels = [button.text() for button in window.findChildren(QPushButton)]
            self.assertIn("Export", labels)
            for label in ("+ Sprite", "+ Audio", "+ MP4"):
                self.assertNotIn(label, labels)
            clip = AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000)
            movie = Sprite(new_id(), "Video", 2, 2)
            movie.add_costume()
            window.seek(7)
            import_mp4_timing(movie, 12, Fraction(24, 120), start_tick=7)
            with (patch("fivegraft.media_ui.QFileDialog.getOpenFileName",
                        return_value=("sample.mp4", "")),
                  patch("fivegraft.media_ui.probe_mp4",
                        return_value={"fps": 12, "duration": 1, "has_audio": True}),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)),
                  patch.object(window, "_progress_callback",
                               return_value=(type("Progress", (), {"close": lambda self: None})(),
                                             lambda current, total: True)),
                  patch("fivegraft.media_ui.load_mp4", return_value=(movie, clip))):
                window.media.import_animation("MP4")
            self.assertEqual(len(window.project.visual_tracks), 2)
            self.assertIs(window.project.active_track.sprite, movie)
            self.assertEqual(sum(len(t.sprite.sounds) for t in window.project.visual_tracks), 1)
            self.assertEqual(len(movie.program.stacks), 2)
            stack = movie.program.stacks[0]
            hide = movie.program.stacks[1]
            self.assertEqual(movie.program.execution_order, [hide.id, stack.id])
            self.assertEqual(hide.event.tick, 0)
            self.assertEqual(hide.commands[0].inputs["mode"], "hide")
            self.assertEqual(stack.event.tick, 7)
            self.assertEqual([command.kind for command in stack.commands],
                             ["sound", "graphics", "switch_costume", "repeat", "graphics"])
            self.assertEqual(stack.commands[1].inputs["mode"], "show")
            self.assertEqual(stack.commands[-1].inputs["mode"], "hide")
            self.assertEqual(stack.commands[0].inputs["sound_id"], clip.id)
            self.assertEqual(window.project.state_at(movie, 7).costume_id, movie.costumes[0].id)
            self.assertEqual(window.project.state_at(movie, 19).costume_id, movie.costumes[1].id)
            self.assertFalse(window.project.state_at(movie, 31).visible)
            sounds = window.project.sound_schedule()
            self.assertEqual(len(sounds), 1)
            self.assertEqual((sounds[0].start_tick, sounds[0].end_tick), (7, 127))
            second_movie = Sprite(new_id(), "Video two", 2, 2)
            import_mp4_timing(second_movie, 12, Fraction(12, 120), start_tick=window._play_tick)
            second_clip = AudioClip(new_id(), "audio/wav", b"RIFFdata2", 1500)
            with (patch("fivegraft.media_ui.QFileDialog.getOpenFileName",
                        return_value=("second.mp4", "")),
                  patch("fivegraft.media_ui.probe_mp4",
                        return_value={"fps": 12, "duration": 1, "has_audio": True}),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)),
                  patch.object(window, "_progress_callback",
                               return_value=(type("Progress", (), {"close": lambda self: None})(),
                                             lambda current, total: True)),
                  patch("fivegraft.media_ui.load_mp4", return_value=(second_movie, second_clip))):
                window.media.import_animation("MP4")
            self.assertEqual(len(window.project.visual_tracks), 3)
            self.assertIs(window.project.active_track.sprite, second_movie)
            self.assertEqual(sum(len(t.sprite.sounds) for t in window.project.visual_tracks), 2)
            self.assertEqual(len(window.audio.players), 2)
            before = window.project.snapshot()
            with (patch("fivegraft.media_ui.QFileDialog.getOpenFileName",
                        return_value=("broken.mp4", "")),
                  patch("fivegraft.media_ui.probe_mp4",
                        return_value={"fps": 12, "duration": 1, "has_audio": True}),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)),
                  patch.object(window, "_progress_callback",
                               return_value=(type("Progress", (), {"close": lambda self: None})(),
                                             lambda current, total: True)),
                  patch("fivegraft.media_ui.load_mp4", side_effect=ValueError("audio failed")),
                  patch("fivegraft.main_window.QMessageBox.warning")):
                window.media.import_animation("MP4")
            self.assertEqual(len(window.project.visual_tracks), len(before[2]))
            self.assertEqual(sum(len(t.sprite.sounds) for t in window.project.visual_tracks), sum(len(t.sprite.sounds) for t in before[2]))
        finally:
            self.close_window(window)

    def test_costume_editing_does_not_seek_and_hover_uses_code(self):
        project = Project.create(width=1, height=1)
        sprite = project.active_track.sprite
        second = sprite.add_costume()
        second.drawing.set_pixel(0, 0, (1, 2, 3, 255))
        script_costumes(sprite, [18, 10])
        window = self.make_window(project)
        try:
            window._select_costume(project.active_track.id, second.id, 17)
            self.assertEqual(window._play_tick, 17)
            hovered = next(button for button, tick in window.timeline._costume_hover_ticks.items() if tick == 18)
            window.timeline.eventFilter(hovered, QEvent(QEvent.Type.Enter))
            self.assertEqual(window._stage_display().pixel(0, 0), (1, 2, 3, 255))
            window.timeline.eventFilter(hovered, QEvent(QEvent.Type.Leave))
            window._before_canvas_edit()
            self.assertEqual(window._play_tick, 17)
            window.document.set_pixel(0, 0, (4, 5, 6, 255))
            self.assertEqual(window.document.pixel(0, 0), (4, 5, 6, 255))
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 0, 0))
        finally:
            self.close_window(window)

    def test_ruler_drag_survives_costume_changes(self):
        for offset in (0, 200):
            with self.subTest(scroll_offset=offset):
                project = Project.create(width=1, height=1, initially_saved=True)
                sprite = project.active_track.sprite
                for _ in range(40):
                    sprite.add_costume()
                script_costumes(sprite)
                window = self.make_window(project)
                try:
                    window.timeline.timeline_section.set_expanded(True)
                    window.show()
                    self.app.processEvents()
                    scroll = window.timeline._timeline_scrolls[0]
                    scroll.horizontalScrollBar().setValue(offset)
                    ruler = window.timeline._timeline_lanes[0]
                    base_tick = round(offset / window.timeline._tick_scale)

                    def check_seek(tick):
                        self.app.processEvents()
                        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                        self.assertIs(window.timeline._timeline_lanes[0], ruler)
                        self.assertIs(window.timeline._timeline_scrolls[0], scroll)
                        self.assertTrue(ruler.isVisible())
                        self.assertEqual(scroll.horizontalScrollBar().value(), offset)
                        self.assertEqual(project.playhead_tick, tick)
                        self.assertIs(window.document, sprite.active_costume.drawing)
                        self.assertIs(window.document, project.active_document)
                        self.assertTrue(all(marker.x() == round(tick * window.timeline._tick_scale)
                                            for marker in window.timeline._playhead_markers))

                    point = QPoint(round((base_tick + 1) * window.timeline._tick_scale), 10)
                    QTest.mousePress(ruler, Qt.MouseButton.LeftButton, pos=point)
                    check_seek(base_tick + 1)
                    # Cross costumes in both directions, including outside the ruler vertically.
                    for delta, y in ((15, 10), (25, -5), (12, 10)):
                        tick = base_tick + delta
                        point = QPoint(round(tick * window.timeline._tick_scale), y)
                        event = QMouseEvent(QEvent.Type.MouseMove, point, ruler.mapToGlobal(point),
                                            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                            Qt.KeyboardModifier.NoModifier)
                        self.app.sendEvent(ruler, event)
                        check_seek(tick)
                    QTest.mouseRelease(ruler, Qt.MouseButton.LeftButton, pos=point)
                    point += QPoint(40, 0)
                    event = QMouseEvent(QEvent.Type.MouseMove, point, ruler.mapToGlobal(point),
                                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                        Qt.KeyboardModifier.NoModifier)
                    self.app.sendEvent(ruler, event)
                    self.assertEqual(project.playhead_tick, base_tick + 12)
                finally:
                    self.close_window(window)

    def test_ruler_and_rows_share_horizontal_scroll(self):
        project = Project.create(width=1, height=1)
        sprite = project.active_track.sprite
        for _ in range(40):
            sprite.add_costume()
        second = Sprite(new_id(), "Second", 1, 1)
        project.add_visual_track(SpriteTrack(new_id(), "Second", second))
        for row in project.visual_tracks:
            script_costumes(row.sprite)
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            ruler = window.timeline._timeline_scrolls[0]
            ruler.horizontalScrollBar().setValue(200)
            self.assertTrue(all(scroll.horizontalScrollBar().value() == 200
                                for scroll in window.timeline._timeline_scrolls))
            starts = [lane.mapTo(window, QPoint(0, 0)).x() for lane in window.timeline._timeline_lanes]
            self.assertEqual(starts, [starts[0]] * len(starts))
            ruler.horizontalScrollBar().setValue(ruler.horizontalScrollBar().maximum())
            self.assertEqual(len({scroll.horizontalScrollBar().value()
                                  for scroll in window.timeline._timeline_scrolls}), 1)
        finally:
            self.close_window(window)

    def test_unsaved_visual_row_removal_requires_confirmation(self):
        window = self.make_window()
        try:
            window.add_sprite_track()
            track_id = window.project.active_track.id
            with patch("fivegraft.main_window.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.No):
                window._remove_visual(track_id)
            self.assertEqual(len(window.project.visual_tracks), 2)
            with patch("fivegraft.main_window.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.Yes):
                window._remove_visual(track_id)
            self.assertEqual(len(window.project.visual_tracks), 1)
        finally:
            self.close_window(window)


if __name__ == "__main__":
    unittest.main()
