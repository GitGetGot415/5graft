import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from fivegraft.main_window import MainWindow
from fivegraft.project import Project
from fivegraft.settings import AppSettings, DEFAULT_TOOL_SHORTCUTS
from fivegraft.text_ui import TextDialog, render_text, text_font_family
from fivegraft.app import available_fonts


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_w95f_text_has_exact_color_and_unsmoothed_edges(app):
    color = (27, 91, 153, 128)
    block = render_text("Hello", 16, color)
    colors = {tuple(block.pixels[i:i + 4]) for i in range(0, len(block.pixels), 4)}
    assert color in colors
    assert all(pixel[3] in (0, 128) for pixel in colors)
    assert all(pixel == color for pixel in colors if pixel[3])
    larger = render_text("Hello", 32, color)
    assert larger.width > block.width
    assert larger.height > block.height
    multiline = render_text("Hello\nHello", 16, color)
    assert multiline.height > block.height
    assert text_font_family()
    with pytest.raises(ValueError, match="Enter"):
        render_text(" ", 16, color)
    with pytest.raises(ValueError, match="4096"):
        render_text("W" * 4097, 16, color)


def test_text_dialog_size_preview_and_fit_validation(app):
    dialog = TextDialog(256, 256, (10, 20, 30, 255))
    ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert not ok.isEnabled()
    dialog.text_input.setPlainText("Hello")
    assert ok.isEnabled()
    width = dialog.block.width
    dialog.size_input.setValue(32)
    assert dialog.block.width > width
    assert not dialog.preview.pixmap().isNull()
    dialog.size_input.setValue(256)
    assert dialog.block is None
    assert not ok.isEnabled()
    dialog.close()


def test_text_dialog_font_choice_changes_pixels(app):
    dialog = TextDialog(512, 512, (27, 91, 153, 128))
    try:
        assert dialog.font_input.currentData() == "W95F.otf"
        dialog.text_input.setPlainText("Hello")
        w95f = dialog.block
        roboto = dialog.font_input.findData("Roboto-Regular.ttf")
        assert roboto >= 0
        dialog.font_input.setCurrentIndex(roboto)
        assert dialog.block is not None
        assert dialog.block != w95f
        assert dialog.block == render_text("Hello", 16, (27, 91, 153, 128), "Roboto-Regular.ttf")
        with pytest.raises(ValueError, match="unavailable"):
            render_text("Hello", 16, (27, 91, 153, 128), "missing-font.ttf")
    finally:
        dialog.close()


def test_text_font_picker_separates_5graft_and_system_fonts(app):
    with patch("fivegraft.text_ui.QFontDatabase.families", return_value=["System Test Font"]):
        dialog = TextDialog(512, 512, (27, 91, 153, 255))
    try:
        bundled = available_fonts()
        separator_index = len(bundled)
        picker = dialog.font_input
        assert [picker.itemData(i) for i in range(separator_index)] == [filename for _, filename in bundled]
        assert picker.itemText(separator_index) == "-----"
        assert picker.itemData(separator_index) is None
        assert picker.count() > separator_index + 1
        flags = picker.model().item(separator_index).flags()
        assert not flags & Qt.ItemFlag.ItemIsEnabled
        assert not flags & Qt.ItemFlag.ItemIsSelectable
        picker.setCurrentIndex(separator_index - 1)
        QTest.keyClick(picker, Qt.Key.Key_Down)
        assert picker.currentIndex() != separator_index
        picker.setCurrentIndex(0)
        dialog.show()
        picker.showPopup()
        app.processEvents()
        view = picker.view()
        viewport = view.viewport()
        separator_rect = view.visualRect(picker.model().index(separator_index, 0))
        font_rect = view.visualRect(picker.model().index(separator_index - 1, 0))
        assert separator_rect.intersects(viewport.rect())
        activated = []
        picker.activated.connect(activated.append)
        QTest.mouseMove(viewport, pos=font_rect.center())
        app.processEvents()
        unhovered = viewport.grab().toImage().copy(separator_rect)
        QTest.mouseMove(viewport, pos=separator_rect.center())
        app.processEvents()
        assert viewport.grab().toImage().copy(separator_rect) == unhovered
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=separator_rect.center())
        app.processEvents()
        assert picker.currentIndex() == 0
        assert not activated
        assert view.isVisible()
    finally:
        dialog.font_input.hidePopup()
        dialog.close()


@pytest.mark.parametrize("color, background", [
    ((240, 240, 240, 255), "#000000"),
    ((20, 20, 20, 255), "#FFFFFF"),
])
def test_text_preview_background_contrasts_with_text(app, color, background):
    dialog = TextDialog(256, 256, color)
    try:
        dialog.text_input.setPlainText("Hello")
        dialog.show()
        app.processEvents()
        assert dialog.preview.grab().toImage().pixelColor(0, 0).name().upper() == background
    finally:
        dialog.close()


def test_text_placement_cancel_commit_undo_and_eyedropper_layout(app):
    project = Project.create(width=128, height=128, initially_saved=True)
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(project)
    try:
        window.editor_tabs.setCurrentWidget(window.editor_panel)
        window.show()
        app.processEvents()
        eye = window.tool_buttons["eyedropper"]
        color = window.color_button
        text = window.tool_buttons["text"]
        assert eye.parentWidget() is color.parentWidget()
        assert eye.x() > color.geometry().right()
        assert eye.height() == color.height()
        assert eye.height() < text.height()
        assert text.parentWidget().layout().itemAtPosition(2, 1).widget() is text
        assert DEFAULT_TOOL_SHORTCUTS["text"] == "T"
        eye.click()
        assert window.canvas.tool == "eyedropper"

        def accept_text(dialog):
            dialog.text_input.setPlainText("Hello")
            dialog.size_input.setValue(16)
            assert dialog.block is not None
            return QDialog.DialogCode.Accepted

        before = bytes(window.document.pixels)
        for commit in (False, True):
            text.click()
            rect = window.canvas._image_rect()
            point = QPoint(round(rect.x() + 10.5 * window.canvas.zoom),
                           round(rect.y() + 10.5 * window.canvas.zoom))
            with patch.object(TextDialog, "exec", accept_text):
                QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=point)
            assert window.canvas.has_floating_selection
            assert bytes(window.document.pixels) == before
            assert not project.dirty
            QTest.keyClick(window.canvas, Qt.Key.Key_Return if commit else Qt.Key.Key_Escape)
            assert not window.canvas.has_floating_selection
        assert bytes(window.document.pixels) != before
        assert len(window._sprite_undo) == 1
        window.undo()
        assert bytes(window.document.pixels) == before
        window.redo()
        assert bytes(window.document.pixels) != before
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()
