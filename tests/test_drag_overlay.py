"""Run native overlay rendering in a child process so access violations are test failures."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("kind", ["if", "if_else", "repeat", "equals", "receive"])
def test_rich_block_palette_overlay_paints_and_deletes_safely(kind):
    source = r'''
import faulthandler
faulthandler.enable()
import sys
from unittest.mock import patch
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from fivegraft.app import apply_app_font
from fivegraft.main_window import MainWindow
from fivegraft.nested_code_ui import RichBlockItem
from fivegraft.settings import AppSettings

app = QApplication([])
apply_app_font(app)
with patch('fivegraft.main_window.load_settings', return_value=AppSettings()):
    window = MainWindow()
window.show()
editor = window.code_panel
window.editor_tabs.setCurrentWidget(editor)
app.processEvents()
kind = sys.argv[1]
if kind == 'receive':
    editor.add_definition('message', 'message', '')
editor.create_block(kind, QPointF(40, 40))
app.processEvents()
stack = editor.program.stacks[0]
block = stack.event if stack.event else stack.commands[0]
if kind in ('if', 'if_else'):
    editor.insert_reporter(block.id, 'condition', 'equals')
    app.processEvents()
elif kind == 'repeat':
    editor.insert_reporter(block.id, 'count', 'add')
    app.processEvents()
before = editor.program.content()
history = len(window._sprite_undo)
item = editor.items[block.id]
assert isinstance(item, RichBlockItem)
# Grab the painted border, outside the embedded header. This uses the rich
# graphics-item drag path, rather than the reporter label's pixmap path.
viewport = editor.view.viewport()
grip = QPointF(item.width / 2, item.height - 1) if kind == 'equals' else QPointF(2, item.height - 2)
origin = editor.view.mapFromScene(item.pos() + grip)
drop_global = editor.palette_scroll.viewport().mapToGlobal(editor.palette_scroll.viewport().rect().center())
drop = viewport.mapFromGlobal(drop_global)
def drag():
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=origin)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(drop), QPointF(drop_global),
                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    assert editor.drag is not None and 'reporter' not in editor.drag
    assert editor.palette_title.text() == 'Release to delete'
    # Force the exact QWidget overlay -> RichBlockItem.paint -> Qt paint path
    # from the crash report, even when a headless platform defers repaints.
    assert not editor.drag_overlay.grab().isNull()
    assert not editor.grab().isNull()
    app.processEvents()

drag()
assert editor.program.content() == before
QTest.keyClick(editor.view, Qt.Key.Key_Escape)
QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
assert editor.program.content() == before
assert len(window._sprite_undo) == history
drag()
QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
app.processEvents()
assert not editor.program.stacks
assert len(window._sprite_undo) == history + 1
window.undo()
app.processEvents()
assert editor.program.content() == before
window.redo()
app.processEvents()
assert not editor.program.stacks
with patch.object(window, '_confirm_unsaved', return_value=True):
    window.close()
app.processEvents()
print('overlay drag, cancel, delete, undo and redo passed')
'''
    result = subprocess.run(
        [sys.executable, "-c", source, kind], capture_output=True, text=True, timeout=30,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )
    assert result.returncode == 0, f"Child exited {result.returncode}\n{result.stdout}\n{result.stderr}"
    assert "overlay drag, cancel, delete, undo and redo passed" in result.stdout
