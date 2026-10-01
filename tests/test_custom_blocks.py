import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from fivegraft.animation import Sprite
from fivegraft.code import Block, CodeStack, CustomHat, EventHat, Program, make_block, new_id
from fivegraft.custom_blocks import (available_definitions, delete_definition, make_call,
                                     normalize_calls, returns_value, uses)
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project


def definition(*commands, global_scope=False, boolean=False):
    hat = CustomHat(new_id(), [{"id": new_id(), "kind": "label", "text": "duplicate"},
                               {"id": new_id(), "kind": "boolean" if boolean else "value", "text": "number"}],
                    global_scope)
    return CodeStack(new_id(), 40, 40, hat, list(commands))


def argument(stack):
    part = stack.event.parts[1]
    return Block(new_id(), "custom_boolean" if part["kind"] == "boolean" else "custom_argument",
                 {"definition": stack.event.id, "parameter": part["id"]})


def set_program(sprite, *stacks):
    sprite.program = Program(list(stacks), [stack.id for stack in stacks])


def scheduled(*commands, tick=0):
    return CodeStack(new_id(), 40, 240, EventHat(new_id(), tick), list(commands))


def test_custom_statement_waits_and_preserves_argument_scope(tmp_path):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    custom = definition()
    custom.commands = [make_block("wait", ticks=3), make_block("set_x", value=argument(custom))]
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = 7
    set_program(sprite, custom, scheduled(call, make_block("set_y", value=9)))
    project.validate()
    evaluator = project.evaluator()
    assert evaluator.evaluate(2).sprites[sprite.id].x == 0
    assert evaluator.evaluate(3).sprites[sprite.id].x == 7
    assert evaluator.evaluate(3).sprites[sprite.id].y == 9
    assert evaluator.evaluate(1).sprites[sprite.id].y == 0
    assert evaluator.evaluate(4).sprites[sprite.id].x == 7
    path = tmp_path / "custom.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == sprite.program.content()
    assert loaded.evaluator().evaluate(3).sprites[sprite.id].x == 7


def test_custom_reporter_waits_returns_and_supports_nested_calls():
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    inner = definition()
    inner.commands = [make_block("wait", ticks=2),
                      make_block("return", value=make_block("multiply", a=argument(inner), b=2))]
    outer = definition()
    nested = make_call(inner)
    nested.inputs["arg_" + inner.event.parts[1]["id"]] = argument(outer)
    outer.commands = [make_block("return", value=nested)]
    call = make_call(outer)
    call.inputs["arg_" + outer.event.parts[1]["id"]] = 6
    set_program(sprite, inner, outer, scheduled(make_block("set_x", value=make_block("add", a=call, b=1))))
    project.validate()
    evaluator = project.evaluator()
    assert evaluator.evaluate(1).sprites[sprite.id].x == 0
    assert evaluator.evaluate(2).sprites[sprite.id].x == 13
    assert evaluator.evaluate(0).sprites[sprite.id].x == 0
    assert evaluator.evaluate(2).sprites[sprite.id].x == 13


def test_global_calls_run_on_caller_and_local_definitions_are_hidden():
    project = Project.create(width=2, height=2)
    first = project.active_track.sprite
    custom = definition()
    custom.commands = [make_block("set_x", value=argument(custom))]
    set_program(first, custom)
    second = Sprite(new_id(), "Second", 2, 2)
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = 17
    project.add_visual_track(SpriteTrack(new_id(), "Second", second), select=False)
    set_program(second, scheduled(call))
    assert custom.event.id not in available_definitions(project, second.id)
    with pytest.raises(ValueError, match="local to another sprite"):
        project.validate()
    custom.event.global_scope = True
    project.validate()
    assert custom.event.id in available_definitions(project, second.id)
    state = project.evaluator().evaluate(0).sprites
    assert state[first.id].x == 0
    assert state[second.id].x == 17


def test_boolean_arguments_and_return_short_circuit():
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    custom = definition(boolean=True)
    custom.commands = [make_block("return", value=argument(custom)), make_block("set_x", value=99)]
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = True
    condition = make_block("if", condition=call)
    condition.bodies["body"] = [make_block("set_y", value=8)]
    set_program(sprite, custom, scheduled(condition))
    project.validate()
    state = project.evaluator().evaluate(0).sprites[sprite.id]
    assert state.x == 0 and state.y == 8
    call.inputs["arg_" + custom.event.parts[1]["id"]] = 1
    with pytest.raises(ValueError, match="Boolean"):
        project.validate()


def test_global_definition_can_call_its_local_helper():
    project = Project.create(width=2, height=2)
    first = project.active_track.sprite
    helper = definition()
    helper.commands = [make_block("set_x", value=argument(helper))]
    shared = definition(global_scope=True)
    inner = make_call(helper)
    inner.inputs["arg_" + helper.event.parts[1]["id"]] = argument(shared)
    shared.commands = [inner]
    set_program(first, helper, shared)
    other = Sprite(new_id(), "Other", 2, 2)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    call = make_call(shared)
    call.inputs["arg_" + shared.event.parts[1]["id"]] = 21
    set_program(other, scheduled(call))
    project.validate()
    assert helper.event.id not in available_definitions(project, other.id)
    assert project.evaluator().evaluate(0).sprites[other.id].x == 21


def test_global_definition_resolves_costumes_on_the_calling_sprite():
    project = Project.create(width=2, height=2)
    first = project.active_track.sprite
    first.add_costume()
    target = first.costumes[1]
    shared = definition(global_scope=True)
    shared.commands = [make_block("switch_costume", costume_id=target.id)]
    set_program(first, shared)
    other = Sprite(new_id(), "Other", 2, 2)
    other.add_costume()
    other.costumes[1].name = target.name
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    set_program(other, scheduled(make_call(shared)))
    project.validate()
    assert project.evaluator().evaluate(0).sprites[other.id].costume_id == other.costumes[1].id
    other.costumes[1].name = "Different"
    with pytest.raises(ValueError, match="no costume named"):
        project.evaluator().evaluate(0)


def test_recursive_calls_are_bounded():
    project = Project.create(width=2, height=2)
    custom = definition()
    custom.commands = [make_call(custom)]
    set_program(project.active_track.sprite, custom, scheduled(make_call(custom)))
    project.validate()
    with pytest.raises(ValueError, match="call depth exceeds"):
        project.evaluator().evaluate(0)


def test_call_shape_changes_preserve_arguments_and_detach_uses():
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    custom = definition()
    call = make_call(custom)
    key = "arg_" + custom.event.parts[1]["id"]
    call.inputs[key] = "23"
    caller = scheduled(call, make_block("set_y", value=8))
    set_program(sprite, custom, caller)
    custom.commands.append(make_block("return", value=argument(custom)))
    normalize_calls(project)
    project.validate()
    detached = next(s for s in sprite.program.stacks if s.event is None)
    assert detached.commands[0].id == call.id
    assert detached.commands[0].kind == "custom_reporter"
    assert detached.commands[0].inputs[key] == "23"
    assert [n.kind for n in caller.commands] == ["set_y"]
    caller.commands.insert(0, make_block("set_x", value=detached.commands[0]))
    sprite.program.stacks.remove(detached)
    sprite.program.execution_order.remove(detached.id)
    project.validate()
    assert project.evaluator().evaluate(0).sprites[sprite.id].x == 23
    custom.commands.clear()
    normalize_calls(project)
    project.validate()
    assert caller.commands[0].inputs["value"] == 0
    assert sprite.program.stacks[-1].commands[0].kind == "custom_call"
    assert sprite.program.stacks[-1].commands[0].inputs[key] == "23"


def test_custom_calls_survive_checkpoints_and_random_seeks():
    from fivegraft.runtime import ProjectEvaluator
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(450)
    project.random_seed = 47
    sprite = project.active_track.sprite
    custom = definition()
    custom.commands = [make_block("wait", ticks=1), make_block("return", value=argument(custom))]
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = make_block("math", function="random", value=10)
    loop = make_block("repeat", count=150)
    loop.bodies["body"] = [make_block("change_x", value=call)]
    set_program(sprite, custom, scheduled(loop))
    project.validate()
    evaluator = project.evaluator()
    expected = ProjectEvaluator(project, reference=True)
    for tick in (0, 150, 310, 1, 240, 70, 310):
        assert evaluator.evaluate(tick) == expected.evaluate(tick)
    assert evaluator.checkpoints
    assert evaluator.evaluate(310).sprites[sprite.id].x > 0


def test_duplicate_sprite_remaps_local_definitions_and_parameter_ids():
    project = Project.create(width=2, height=2)
    custom = definition()
    custom.commands = [make_block("return", value=argument(custom))]
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = 15
    set_program(project.active_track.sprite, custom, scheduled(make_block("set_x", value=call)))
    copied = project.duplicate_sprite(project.active_visual_track_id)
    project.validate()
    new_definition = next(s for s in copied.sprite.program.stacks if isinstance(s.event, CustomHat))
    assert new_definition.event.id != custom.event.id
    assert new_definition.event.parts[1]["id"] != custom.event.parts[1]["id"]
    assert project.evaluator().evaluate(0).sprites[copied.sprite.id].x == 15


@pytest.fixture
def window():
    from fivegraft.app import apply_app_font
    from fivegraft.main_window import MainWindow
    from fivegraft.settings import AppSettings
    app = QApplication.instance() or QApplication([])
    apply_app_font(app)
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(Project.create(width=2, height=2, initially_saved=True))
    window.show()
    window.editor_tabs.setCurrentWidget(window.code_panel)
    app.processEvents()
    yield window
    with patch.object(window, "_confirm_unsaved", return_value=True):
        window.close()


def flush():
    QApplication.processEvents()
    QApplication.processEvents()


def test_custom_editor_creates_hat_palette_inputs_and_return(window):
    from fivegraft.custom_block_ui import CustomBlockDialog, CustomDefinitionItem
    from fivegraft.code_ui import category_color
    editor = window.code_panel

    def create(dialog):
        assert not dialog.global_scope.isChecked()
        dialog.rename_part("duplicate")
        dialog.add_part("value")
        dialog.rename_part("number")
        dialog.add_part("boolean")
        dialog.rename_part("enabled")
        dialog.add_part("label")
        dialog.rename_part("times")
        dialog.accept()
        return dialog.result()

    with patch.object(CustomBlockDialog, "exec", create):
        editor.make_block_button.click()
    flush()
    custom = editor.program.stacks[0]
    assert isinstance(custom.event, CustomHat)
    assert not custom.event.global_scope
    assert isinstance(editor.items[custom.event.id], CustomDefinitionItem)
    token = "custom:" + custom.event.id
    assert token in editor.palette_blocks
    assert editor.make_block_button.y() < editor.palette_blocks["return"].y() < editor.palette_blocks[token].y()
    assert category_color("Custom", window.settings).name().upper() == window.settings.accent
    assert category_color("Variables", window.settings).name().upper() == window.settings.accent
    item = editor.items[custom.event.id]
    editor.create_block("return", item.pos() + QPointF(15, item.height + 2))
    flush()
    assert returns_value(editor.program.stacks[0])
    assert editor.palette_blocks[token].kind == "custom_reporter"
    return_node = editor.program.stacks[0].commands[0]
    target = next(t for t in editor.sockets if t[0] == return_node.id)
    point = target[2].mapToGlobal(target[2].rect().center())
    scene_point = editor.view.mapToScene(editor.view.viewport().mapFromGlobal(point))
    editor.create_block(f"arg:{custom.event.id}:{custom.event.parts[1]['id']}", scene_point)
    flush()
    assert editor.program.stacks[0].commands[0].inputs["value"].kind == "custom_argument"
    window.undo()
    flush()
    assert editor.program.stacks[0].commands[0].inputs["value"] == 0


def test_definition_deletion_counts_all_calls_and_undoes_across_sprites(window):
    project = window.project
    custom = definition(global_scope=True)
    custom.commands = [make_block("return", value=argument(custom))]
    set_program(project.active_track.sprite, custom,
                scheduled(make_block("set_x", value=make_call(custom))))
    other = Sprite(new_id(), "Other", 2, 2)
    set_program(other, scheduled(make_block("set_x", value=make_call(custom)),
                                 make_block("set_y", value=make_call(custom))))
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    window._sprite_checkpoint = project.snapshot()
    window.code_panel.rebuild()
    flush()
    assert uses(project, custom.event.id) == (3, 2)
    before = project._content()
    window.code_panel.select(custom.event.id)
    with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Cancel) as warning:
        window.code_panel.delete_selected()
    assert "3 uses across 2 sprites" in warning.call_args.args[2]
    assert project._content() == before
    with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes):
        window.code_panel.delete_selected()
    flush()
    assert uses(project, custom.event.id) == (0, 0)
    assert all(not isinstance(s.event, CustomHat) for s in project.active_track.sprite.program.stacks)
    assert other.program.stacks[0].commands[0].inputs["value"] == 0
    window.undo()
    flush()
    assert project._content() == before
    window.redo()
    flush()
    assert uses(project, custom.event.id) == (0, 0)


def test_signature_edits_refresh_existing_calls_and_remove_unused_parameter_references(window):
    from fivegraft.custom_block_ui import CustomBlockDialog
    project = window.project
    editor = window.code_panel
    custom = definition()
    custom.commands = [make_block("return", value=argument(custom))]
    call = make_call(custom)
    key = "arg_" + custom.event.parts[1]["id"]
    call.inputs[key] = 18
    set_program(project.active_track.sprite, custom, scheduled(make_block("set_x", value=call)))
    window._sprite_checkpoint = project.snapshot()
    editor.rebuild()
    flush()

    def edit(dialog):
        dialog.select_part(custom.event.parts[0]["id"])
        dialog.rename_part("multiply")
        dialog.add_part("boolean")
        dialog.rename_part("enabled")
        dialog.global_scope.setChecked(True)
        dialog.accept()
        return dialog.result()

    with patch.object(CustomBlockDialog, "exec", edit):
        editor.open_custom_editor(custom.event.id)
    flush()
    project.validate()
    assert custom.event.global_scope
    assert call.inputs[key] == 18
    assert call.inputs["arg_" + custom.event.parts[-1]["id"]] is False
    assert editor.palette_blocks["custom:" + custom.event.id].label.startswith("multiply")

    def remove(dialog):
        dialog.select_part(custom.event.parts[1]["id"])
        dialog.delete_part()
        dialog.accept()
        return dialog.result()

    with patch.object(CustomBlockDialog, "exec", remove):
        editor.open_custom_editor(custom.event.id)
    flush()
    project.validate()
    assert key not in call.inputs
    assert custom.commands[0].inputs["value"] == 0
    window.undo()
    flush()
    restored = next(s for s in editor.program.stacks if isinstance(s.event, CustomHat))
    assert restored.commands[0].inputs["value"].kind == "custom_argument"


def test_custom_dialog_and_existing_blocks_follow_fonts_and_appearance(window):
    from fivegraft.app import apply_app_font
    from fivegraft.custom_block_ui import CustomBlockDialog
    from fivegraft.code_ui import category_color
    app = QApplication.instance()
    original_font = app.font()
    dialog = CustomBlockDialog(window.settings, parent=window)
    dialog.add_part("value")
    dialog.add_part("boolean")
    dialog.show()
    flush()
    try:
        for theme, font in (("Dark", "Roboto-Regular.ttf"), ("Light", "W95F.otf")):
            window.settings.appearance = theme
            window.settings.font = font
            apply_app_font(app, font)
            window._apply_appearance(font_changed=True)
            flush()
            for button in dialog.part_buttons.values():
                assert button.width() >= button.sizeHint().width()
                assert button.height() >= button.sizeHint().height()
                assert not button.grab().isNull()
            assert not dialog.grab().isNull()
            assert category_color("Variables", window.settings) == category_color("Custom", window.settings)
    finally:
        dialog.close()
        app.setFont(original_font)
