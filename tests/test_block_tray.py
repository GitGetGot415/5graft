from unittest.mock import patch
from qt_helpers import close_window, flush, make_window, qt_app

import pytest
from fivegraft.dialogs import SettingsDialog
from fivegraft.project import Project
from fivegraft.settings import AppSettings
from test_code_ui import window


@pytest.mark.parametrize("mode", ["Full", "Lite", "Compact"])
def test_make_block_button_opens_editor_after_resizing_tray(window, mode):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    editor = window.code_panel
    window.settings.block_tray = mode
    editor.refresh_block_tray()
    flush()
    flush()
    button = editor.make_block_button
    handle = editor.tray_splitter.handle(1)

    def drag(dx):
        point = handle.rect().center()
        QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseMove(handle, point + QPoint(dx, 0))
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point + QPoint(dx, 0))
        flush()
        flush()

    drag(100)
    drag(-160)
    editor.set_category(editor.categories.count() - 1)
    flush()
    with patch.object(editor, "open_custom_editor") as open_editor:
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    open_editor.assert_called_once()


def test_block_tray_setting_switches_modes_while_visible():
    app = qt_app()
    window = make_window(Project.create(initially_saved=True), settings=AppSettings(block_tray="Compact"))
    try:
        window.show()
        app.processEvents()
        editor = window.code_panel
        assert "receive" not in editor.palette_blocks

        def choose(mode):
            def save(dialog):
                assert [dialog.block_tray.itemText(index) for index in range(dialog.block_tray.count())] == ["Full", "Lite", "Compact"]
                dialog.block_tray.setCurrentText(mode)
                dialog._save()
                return dialog.result()
            with patch.object(SettingsDialog, "exec", save), patch("fivegraft.main_window.save_settings"):
                window.open_settings()
            app.processEvents()

        choose("Full")
        assert window.settings.block_tray == "Full"
        assert editor.palette_blocks["go_to"].preview_parts
        choose("Lite")
        assert window.settings.block_tray == "Lite"
        assert not editor.palette_blocks["go_to"].preview_parts

        choose("Compact")
        assert window.settings.block_tray == "Compact"
    finally:
        close_window(window)


def test_tray_divider_drag_preserves_width_until_display_mode_changes(window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    editor = window.code_panel
    splitter = editor.tray_splitter
    handle = splitter.handle(1)
    initial = splitter.sizes()[0]

    def drag(dx):
        point = handle.rect().center()
        QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseMove(handle, point + QPoint(dx, 0))
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point + QPoint(dx, 0))
        flush()

    drag(65)
    adjusted = splitter.sizes()[0]
    assert adjusted > initial + 40
    editor.refresh_block_tray()
    editor.sync()
    window._apply_appearance()
    flush()
    assert splitter.sizes()[0] == adjusted
    editor.refresh_appearance(font_changed=True)
    flush()
    assert splitter.sizes()[0] == adjusted
    window.settings.block_tray = "Compact"
    editor.refresh_block_tray()
    flush()
    compact = splitter.sizes()[0]
    assert not editor._tray_user_sized
    drag(-60)
    assert splitter.sizes()[0] < compact - 40
    window.settings.block_tray = "Full"
    editor.refresh_block_tray()
    flush()
    assert abs(splitter.sizes()[0] - initial) <= 2
    assert not editor._tray_user_sized
    # Narrowing the tray permits horizontal scrolling rather than clipping blocks.
    drag(-70)
    assert splitter.sizes()[0] < initial - 40
    assert editor.palette_scroll.horizontalScrollBar().maximum() > 0 or \
        editor.palette_scroll.widget().width() <= editor.palette_scroll.viewport().width()


def test_resizing_compact_tray_reuses_palette_blocks(window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    window.resize(2200, 1000)
    window.stage_editor_splitter.setSizes([300, 1700])
    editor = window.code_panel
    window.settings.block_tray = "Compact"
    editor.refresh_block_tray()
    flush()
    originals = dict(editor.palette_blocks)

    handle = editor.tray_splitter.handle(1)
    point = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(handle, point + QPoint(700, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point + QPoint(700, 0))
    flush()
    flush()
    assert editor._tray_user_sized
    point = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(handle, point - QPoint(700, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point - QPoint(700, 0))
    flush()
    flush()
    assert editor.palette_blocks == originals


def test_compact_tray_can_scroll_to_long_custom_blocks(window):
    from fivegraft.code import CodeStack, CustomHat, Program, new_id
    window.resize(1800, 1000)
    window.stage_editor_splitter.setSizes([300, 1400])
    editor = window.code_panel
    stacks = [CodeStack(new_id(), event=CustomHat(new_id(),
              [{"id": new_id(), "kind": "label", "text": label}]))
              for label in ("small", "other", "long name " * 20)]
    window.project.active_track.sprite.program = Program(stacks, [stack.id for stack in stacks])
    editor.sync(rebuild_now=True)
    window.settings.block_tray = "Compact"
    editor.refresh_block_tray()
    flush()
    editor.tray_splitter.moveSplitter(400, 1)
    flush()
    flush()
    assert editor.palette_scroll.horizontalScrollBar().maximum() > 0


def test_block_icons_setting_can_be_toggled_without_changing_code(window):
    from fivegraft.code import CodeStack, CustomHat, EventHat, Program, make_block, new_id
    from fivegraft.custom_blocks import make_call
    from PySide6.QtWidgets import QDialog
    editor = window.code_panel
    custom = CodeStack(new_id(), 40, 40, CustomHat(new_id(),
        [{"id": new_id(), "kind": "label", "text": "global"}], True))
    nodes = [make_block("go_to"), make_block("sound"), make_block("var", value=make_block("get_var")),
             make_call(custom)]
    event = CodeStack(new_id(), 40, 140, EventHat(new_id()), nodes)
    window.project.active_track.sprite.program = Program([custom, event], [custom.id, event.id])
    editor.sync(rebuild_now=True)
    flush()
    token = "custom:" + custom.event.id
    before = editor.program.content()
    for text in ("Hide", "Show"):
        def save(dialog):
            dialog.show()
            flush()
            dialog.block_icons.setCurrentText(text)
            dialog._save()
            return QDialog.DialogCode.Accepted
        with patch.object(SettingsDialog, "exec", save), patch("fivegraft.main_window.save_settings"):
            window.open_settings()
        flush()
        show = text == "Show"
        assert window.settings.block_icons is show
        assert editor.palette_blocks[token].accessibleName().startswith("Global")
        assert editor.program.content() == before
