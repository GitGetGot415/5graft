import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from fivegraft.block_style import BLOCK_HEIGHT
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import SettingsDialog
from fivegraft.project import Project
from fivegraft.settings import AppSettings
from test_code_ui import window, flush


@pytest.mark.parametrize("mode", ["Full", "Lite", "Compact"])
def test_make_block_button_follows_visible_tray_width_and_still_opens_editor(window, mode):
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
        assert button.width() == editor.palette_scroll.viewport().width() - 8
        assert button.x() == 4

    initial = button.width()
    drag(100)
    assert button.width() > initial + 40
    wide = button.width()
    drag(-160)
    assert button.width() < wide - 80
    if mode == "Full":
        assert editor.palette_scroll.widget().width() > editor.palette_scroll.viewport().width()
    editor.set_category(editor.categories.count() - 1)
    flush()
    with patch.object(editor, "open_custom_editor") as open_editor:
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    open_editor.assert_called_once()
    window._apply_appearance(font_changed=True)
    flush()
    assert button.width() == editor.palette_scroll.viewport().width() - 8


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
        control = [tick, wait, c_block, editor.palette_blocks["broadcast"]]
        assert sorted(control, key=lambda block: (block.y(), block.x())) == control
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
        assert tick.hat
        assert tick.block_height > BLOCK_HEIGHT
        assert c_block.block_height > BLOCK_HEIGHT
        assert not c_block.outline.contains(cavity)
        assert tick.y() < wait.y() < c_block.y()
        assert c_block.y() < editor.palette_blocks["broadcast"].y()

        full_width = editor.palette_blocks["go_to"].width()
        choose("Lite")
        assert tick.hat and c_block.block_height > BLOCK_HEIGHT
        assert tick.y() < wait.y() < c_block.y()
        assert not editor.palette_blocks["go_to"].preview_parts
        lite_width = editor.palette_blocks["go_to"].width()
        assert lite_width < full_width

        choose("Compact")
        assert window.settings.block_tray == "Compact"
        assert not tick.hat
        assert c_block.block_height == BLOCK_HEIGHT
        assert sorted(control, key=lambda block: (block.y(), block.x())) == control
        assert editor.palette_blocks["go_to"].width() == lite_width
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()


def test_compact_tray_shows_enabled_icons_in_preview_workspace_and_custom_blocks(window):
    from fivegraft.code import CodeStack, CustomHat, EventHat, Program, make_block, new_id
    from fivegraft.custom_blocks import make_call
    from fivegraft.block_rows import BlockLabel
    editor = window.code_panel
    custom = CodeStack(new_id(), 40, 40, CustomHat(new_id(),
        [{"id": new_id(), "kind": "label", "text": "global block"}], True))
    commands = [make_block("go_to"), make_block("sound"), make_block("var"), make_call(custom)]
    event = CodeStack(new_id(), 40, 140, EventHat(new_id()), commands)
    window.project.active_track.sprite.program = Program([custom, event], [custom.id, event.id])
    editor.sync(rebuild_now=True)
    flush()
    kinds = ("go_to", "sound", "get_var", "var")
    widths = {kind: editor.palette_blocks[kind].width() for kind in kinds}
    cloud = editor.palette_blocks["custom:" + custom.event.id]
    cloud_width = cloud.width()
    window.settings.block_tray = "Compact"
    editor.refresh_block_tray()
    flush()
    for kind in kinds:
        palette = editor.palette_blocks[kind]
        assert palette.icon_space > 0
        assert palette.has_animation_icon or palette.has_sound_icon or palette.has_variable_icon
        assert palette.width() < widths[kind]
    assert cloud.has_cloud_icon and cloud.width() == cloud_width
    labels = [label for node in commands[:3] for label in editor.items[node.id].header.findChildren(BlockLabel)]
    assert any(getattr(label, "has_animation_icon", False) for label in labels)
    assert any(getattr(label, "has_sound_icon", False) for label in labels)
    assert any(getattr(label, "has_variable_icon", False) for label in labels)
    window.settings.block_tray = "Full"
    editor.refresh_block_tray()
    assert all(editor.palette_blocks[kind].width() == widths[kind] for kind in kinds)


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


def test_tray_rows_fit_available_width_and_follow_modes_icons_and_fonts(window):
    from fivegraft.app import apply_app_font
    from fivegraft.block_registry import CATEGORIES
    from fivegraft.block_style import category
    app = QApplication.instance()
    original_font = app.font()
    editor = window.code_panel
    try:
        for font in ("W95F.otf", "Roboto-Regular.ttf"):
            apply_app_font(app, font)
            for mode in ("Compact", "Full", "Lite", "Compact"):
                window.settings.block_tray = mode
                editor.refresh_block_tray()
                window._apply_appearance(font_changed=True)
                flush()
                for name in CATEGORIES:
                    blocks = [block for kind, block in editor.palette_blocks.items() if category(kind) == name]
                    rows = {}
                    for block in blocks:
                        rows.setdefault(block.y(), []).append(block)
                    if mode != "Compact":
                        assert max(map(len, rows.values())) == 1
                    else:
                        assert all(block.x() + block.width() <= editor.palette_scroll.viewport().width() - 4
                                   for block in blocks)
                    for row in rows.values():
                        ordered = sorted(row, key=lambda block: block.x())
                        assert all(left.x() + left.width() <= right.x() for left, right in zip(ordered, ordered[1:]))
            for show in (False, True):
                window.settings.block_icons = show
                editor.refresh_block_tray()
                flush()
                assert editor.palette_blocks["sound"].has_sound_icon is show
                assert editor.palette_blocks["go_to"].has_animation_icon is show
                assert editor.palette_blocks["temp_var"].has_variable_icon is show
                assert editor.palette_blocks["var"].has_variable_icon is show
    finally:
        app.setFont(original_font)


def test_compact_rows_reflow_when_tray_is_dragged_and_can_exceed_five_blocks(window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from fivegraft.block_style import category
    window.resize(2200, 1000)
    window.stage_editor_splitter.setSizes([300, 1700])
    editor = window.code_panel
    window.settings.block_tray = "Compact"
    editor.refresh_block_tray()
    flush()
    originals = dict(editor.palette_blocks)

    def rows():
        groups = {}
        for kind, block in editor.palette_blocks.items():
            if category(kind) == "Reporters":
                groups.setdefault(block.y(), []).append(block)
        return list(groups.values())

    narrow = len(rows())
    handle = editor.tray_splitter.handle(1)
    point = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(handle, point + QPoint(700, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point + QPoint(700, 0))
    flush()
    flush()
    assert editor._tray_user_sized
    assert len(rows()) < narrow
    assert max(map(len, rows())) > 5
    wide = len(rows())
    point = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(handle, point - QPoint(700, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point - QPoint(700, 0))
    flush()
    flush()
    assert len(rows()) > wide
    assert editor.palette_blocks == originals
    for row in rows():
        assert max(block.x() + block.width() for block in row) <= editor.palette_scroll.viewport().width() - 4
    custom = editor.palette_blocks["return"]
    assert custom.y() >= editor.make_block_button.y() + editor.make_block_button.height()


def test_compact_custom_blocks_wrap_without_widening_other_categories(window):
    from fivegraft.code import CodeStack, CustomHat, Program, new_id
    from fivegraft.block_style import category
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
    small, other, long = [editor.palette_blocks["custom:" + stack.event.id] for stack in stacks]
    assert small.y() == other.y()
    assert long.y() > other.y()
    assert editor.palette_scroll.horizontalScrollBar().maximum() > 0
    for kind, block in editor.palette_blocks.items():
        if category(kind) != "Custom":
            assert block.x() + block.width() <= editor.palette_scroll.viewport().width() - 4
    for mode in ("Lite", "Full"):
        window.settings.block_tray = mode
        editor.refresh_block_tray()
        flush()
        assert small.y() < other.y() < long.y()


def test_block_icons_setting_updates_tray_workspace_custom_blocks_and_drag_previews(window):
    from fivegraft.code import CodeStack, CustomHat, EventHat, Program, make_block, new_id
    from fivegraft.custom_blocks import make_call
    from fivegraft.block_rows import BlockLabel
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
    full_width = editor.palette_blocks[token].width()
    preview_width = editor.palette_drag_pixmap("go_to")[0].width()
    for text in ("Hide", "Show"):
        def save(dialog):
            dialog.show()
            flush()
            assert dialog.block_icons.y() > dialog.block_tray.y()
            dialog.block_icons.setCurrentText(text)
            dialog._save()
            return QDialog.DialogCode.Accepted
        with patch.object(SettingsDialog, "exec", save), patch("fivegraft.main_window.save_settings"):
            window.open_settings()
        flush()
        show = text == "Show"
        assert window.settings.block_icons is show
        icons = [label for item in editor.items.values() if hasattr(item, "header")
                 for label in item.header.findChildren(BlockLabel)
                 if any(getattr(label, "has_" + kind + "_icon", False)
                        for kind in ("animation", "sound", "variable", "cloud"))]
        assert len(icons) == (6 if show else 0)
        assert editor.palette_blocks[token].has_cloud_icon is show
        assert editor.palette_blocks[token].accessibleName().startswith("Global")
        assert editor.palette_blocks[token].width() == full_width if show else editor.palette_blocks[token].width() < full_width
        preview = editor.palette_drag_pixmap("go_to")[0]
        assert preview.width() == preview_width if show else preview.width() < preview_width
