import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from fivegraft.code_ui import BLOCK_HEIGHT
from fivegraft.main_window import MainWindow, SettingsDialog
from fivegraft.project import Project
from fivegraft.settings import AppSettings


def test_block_tray_setting_switches_shapes_and_layout_while_visible():
    app = QApplication.instance() or QApplication([])
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings(block_tray="Compact")):
        window = MainWindow(Project.create(initially_saved=True))
    try:
        window.show()
        app.processEvents()
        editor = window.code_panel
        c_block, tick, wait = (editor.palette_blocks[k] for k in ("if", "event", "wait"))
        cavity = QPointF(c_block.block_width - 5, BLOCK_HEIGHT + 5)
        assert not tick.hat
        assert c_block.block_height == BLOCK_HEIGHT
        assert c_block.y() == tick.y() == wait.y()
        assert tick.x() < wait.x() < c_block.x()
        assert editor.palette_blocks["receive"].x() < editor.palette_blocks["broadcast"].x()

        def choose(mode):
            def save(dialog):
                dialog.block_tray.setCurrentText(mode)
                dialog._save()
                return dialog.result()
            with patch.object(SettingsDialog, "exec", save), patch("fivegraft.main_window.save_settings"):
                window.open_settings()
            app.processEvents()

        choose("Full")
        assert window.settings.block_tray == "Full"
        assert tick.hat
        assert tick.block_height > BLOCK_HEIGHT
        assert c_block.block_height > BLOCK_HEIGHT
        assert not c_block.outline.contains(cavity)
        assert tick.y() < wait.y() < c_block.y()
        assert editor.palette_blocks["receive"].hat
        assert editor.palette_blocks["receive"].y() < editor.palette_blocks["broadcast"].y()

        choose("Compact")
        assert window.settings.block_tray == "Compact"
        assert not tick.hat
        assert c_block.block_height == BLOCK_HEIGHT
        assert c_block.y() == tick.y() == wait.y()
        assert tick.x() < wait.x() < c_block.x()
        assert editor.palette_blocks["receive"].x() < editor.palette_blocks["broadcast"].x()
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()
