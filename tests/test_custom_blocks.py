import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from fivegraft.animation import AudioClip, Sprite
from fivegraft.code import (ALL_SOUNDS, NEXT_COSTUME, PREVIOUS_COSTUME, Block, CodeStack, CustomHat,
                            EventHat, Program, make_block, new_id)
from fivegraft.custom_blocks import (available_definitions, delete_definition, make_call,
                                     normalize_calls, returns_value, return_types, definitions, uses)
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


def test_global_calls_run_on_definition_owner_and_local_definitions_are_hidden(tmp_path):
    project = Project.create(width=2, height=2)
    first = project.active_track.sprite
    custom = definition()
    custom.commands = [make_block("wait", ticks=3), make_block("set_x", value=argument(custom))]
    set_program(first, custom)
    second = Sprite(new_id(), "Second", 2, 2)
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = make_block("get", property="x position")
    project.add_visual_track(SpriteTrack(new_id(), "Second", second), select=False)
    set_program(second, scheduled(make_block("set_x", value=17), call, make_block("set_y", value=9)))
    assert custom.event.id not in available_definitions(project, second.id)
    with pytest.raises(ValueError, match="local to another sprite"):
        project.validate()
    custom.event.global_scope = True
    project.validate()
    assert custom.event.id in available_definitions(project, second.id)
    evaluator = project.evaluator()
    for tick in (2, 3, 0, 3):
        state = evaluator.evaluate(tick).sprites
        assert state[first.id].x == (17 if tick >= 3 else 0)
        assert state[first.id].y == 0
        assert (state[second.id].x, state[second.id].y) == (17, 9 if tick >= 3 else 0)
    path = tmp_path / "global-custom.5graft"
    save_project(path, project)
    assert load_project(path).evaluator().evaluate(3) == evaluator.evaluate(3)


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
    state = project.evaluator().evaluate(0).sprites
    assert state[first.id].x == 21
    assert state[other.id].x == 0


@pytest.mark.parametrize("selection", ["id", "reporter", "next", "previous"])
@pytest.mark.parametrize("matching_names", [False, True])
def test_global_definition_uses_owners_costumes(selection, matching_names):
    project = Project.create(width=2, height=2)
    first = project.active_track.sprite
    first.add_costume()
    first.add_costume()
    target = first.costumes[-1 if selection == "previous" else 1]
    costume_id = {"id": target.id, "reporter": make_block("join", value_0=target.name, value_1=""),
                  "next": NEXT_COSTUME, "previous": PREVIOUS_COSTUME}[selection]
    shared = definition(global_scope=True)
    shared.commands = [make_block("switch_costume", costume_id=costume_id)]
    set_program(first, shared)
    other = Sprite(new_id(), "Other", 2, 2)
    if matching_names:
        other.add_costume()
        other.costumes[1].name = target.name
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    set_program(other, scheduled(make_call(shared)))
    project.validate()
    state = project.evaluator().evaluate(0).sprites
    assert state[first.id].costume_id == target.id
    assert state[other.id].costume_id == other.costumes[0].id


def test_nested_global_reporters_use_each_owner_and_restore_caller_context():
    project = Project.create(width=2, height=2)
    owner = project.active_track.sprite
    other_owner = Sprite(new_id(), "Other owner", 2, 2)
    caller = Sprite(new_id(), "Caller", 2, 2)
    for sprite in (other_owner, caller):
        project.add_visual_track(SpriteTrack(new_id(), sprite.name, sprite), select=False)
    remote = definition(global_scope=True)
    remote.commands = [make_block("go_to", mode="tween", x=argument(remote), y=4, ticks=4),
                       make_block("return", value=make_block("get", property="x position"))]
    set_program(other_owner, remote)
    shared = definition(global_scope=True)
    nested = make_call(remote)
    nested.inputs["arg_" + remote.event.parts[1]["id"]] = make_block("get", property="x position")
    shared.commands = [make_block("set_x", value=argument(shared)),
                       make_block("temp_var", variable="local", value=7),
                       make_block("set_y", value=nested),
                       make_block("return", value=make_block("add", a=make_block("get", property="y position"),
                                                             b=make_block("get_temp_var", variable="local")))]
    set_program(owner, shared)
    call = make_call(shared)
    call.inputs["arg_" + shared.event.parts[1]["id"]] = make_block("get", property="x position")
    set_program(caller, scheduled(make_block("set_x", value=10),
                                  make_block("temp_var", variable="local", value=100),
                                  make_block("set_y", value=make_block("add", a=call,
                                                                      b=make_block("get", property="x position"))),
                                  make_block("rotation", value=make_block("get_temp_var", variable="local"))))
    project.validate()
    evaluator = project.evaluator()
    for tick in (2, 4, 0, 4):
        states = evaluator.evaluate(tick).sprites
        assert (states[owner.id].x, states[owner.id].y) == (10, 10 if tick >= 4 else 0)
        assert (states[other_owner.id].x, states[other_owner.id].y) == (10 * tick / 4, tick)
        assert (states[caller.id].x, states[caller.id].y, states[caller.id].rotation) == (
            10, 27 if tick >= 4 else 0, 100 if tick >= 4 else 0)


@pytest.mark.parametrize("selection", ["id", "reporter", "all"])
def test_global_definition_uses_owners_sounds_and_effects(selection):
    project = Project.create(width=2, height=2)
    owner = project.active_track.sprite
    other = Sprite(new_id(), "Other", 2, 2)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    sound = AudioClip(new_id(), "audio/wav", b"test audio", 1000, 1, name="Chime")
    matching = AudioClip(new_id(), "audio/wav", b"other audio", 2000, 1, name="Chime")
    project.add_sound(owner, sound)
    project.add_sound(other, matching)
    def target():
        return {"id": sound.id, "reporter": make_block("join", value_0=sound.name, value_1=""),
                "all": ALL_SOUNDS}[selection]
    shared = definition(make_block("sound_effect", sound_id=target(), effect="volume", value=50),
                        make_block("sound_filter", sound_id=target(), filter="lowpass", frequency=600),
                        make_block("sound", sound_id=target(), mode="play until done"),
                        make_block("set_x", value=5), global_scope=True)
    set_program(owner, shared)
    set_program(other, scheduled(make_call(shared), make_block("set_y", value=9)))
    project.validate()
    evaluator = project.evaluator()
    for tick in (119, 120, 0, 120):
        state = evaluator.evaluate(tick).sprites
        assert state[owner.id].x == (5 if tick >= 120 else 0)
        assert state[other.id].x == 0
        assert state[other.id].y == (9 if tick >= 120 else 0)
        event, = evaluator.state.sounds
        assert (event.sprite_id, event.sound_id, event.start_tick, event.end_tick) == (owner.id, sound.id, 0, 120)
        assert set(evaluator.state.sound_effects) == {(owner.id, sound.id)}
        effects = evaluator.state.sound_effects[owner.id, sound.id]
        assert (effects.volume, effects.lowpass) == (50, 600)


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
    from fivegraft.appearance import appearance_colors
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
    assert category_color("Custom", window.settings).name().upper() == appearance_colors(window.settings)[0]["block_colors"]["Custom"]
    assert category_color("Variables", window.settings).name().upper() == window.settings.secondary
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
    assert editor.palette_blocks["custom:" + custom.event.id].has_cloud_icon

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
    from fivegraft.appearance import APPEARANCE_PRESETS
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
            assert category_color("Variables", window.settings).name().upper() == window.settings.secondary
            assert category_color("Custom", window.settings).name().upper() == APPEARANCE_PRESETS[theme]["block_colors"]["Custom"]
    finally:
        dialog.close()
        app.setFont(original_font)


def test_custom_output_shapes_follow_boolean_returns_and_nested_calls():
    project = Project.create(width=2, height=2)
    predicate = definition(make_block("return", value=make_block("compare", value_0=0, value_1=1)))
    wrapper = definition(make_block("return", value=make_call(predicate)))
    parameter = definition(boolean=True)
    parameter.commands = [make_block("return", value=argument(parameter))]
    literal = definition(make_block("return", value=True))
    branch = make_block("if_else", condition=True)
    branch.bodies = {"body": [make_block("return", value=True)], "else": [make_block("return", value=3)]}
    mixed = definition(branch)
    cyclic = definition(make_block("return", value=0))
    cyclic.commands[0].inputs["value"] = make_call(cyclic)
    statement = definition()
    set_program(project.active_track.sprite, wrapper, predicate, parameter, literal, mixed, cyclic, statement)
    project.validate()
    results = return_types(definitions(project))
    assert all(results[s.event.id] == "boolean" for s in (predicate, wrapper, parameter, literal))
    assert results[mixed.event.id] == results[cyclic.event.id] == "value"
    assert results[statement.event.id] is None


def test_custom_hat_has_continuous_fill_with_tall_inputs_and_font_changes(window):
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtCore import Qt
    from fivegraft.app import apply_app_font
    from fivegraft.code_ui import HAT_HEIGHT, HAT_RISE, category_color
    app = QApplication.instance()
    original_font = app.font()
    custom = definition()
    custom.event.parts.append({"id": new_id(), "kind": "boolean", "text": "enabled"})
    set_program(window.project.active_track.sprite, custom)
    editor = window.code_panel
    try:
        for font in ("W95F.otf", "Roboto-Regular.ttf"):
            window.settings.font = font
            apply_app_font(app, font)
            window._apply_appearance(font_changed=True)
            editor.sync(rebuild_now=True)
            flush()
            item = editor.items[custom.event.id]
            assert item.height > HAT_HEIGHT
            # The old extension overlapped the hat, cutting out a one-pixel stripe.
            assert item.path().contains(QPointF(item.width - 4, HAT_HEIGHT - .5))
            image = QImage(item.width + 2, item.height + 2, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(category_color("Custom", window.settings))
            painter.drawPath(item.path())
            painter.end()
            assert all(image.pixelColor(item.width - 4, y) == category_color("Custom", window.settings)
                       for y in range(HAT_RISE + 2, item.height - 1))
    finally:
        app.setFont(original_font)


def test_boolean_custom_calls_refresh_palette_workspace_nested_inputs_and_undo(window):
    from PySide6.QtGui import QPainterPath
    from fivegraft.nested_code_ui import InputRow
    project = window.project
    editor = window.code_panel
    custom = definition(make_block("return", value=0))
    call, nested = make_call(custom), make_call(custom)
    conditional = make_block("if", condition=nested)
    set_program(project.active_track.sprite, custom,
                CodeStack(new_id(), 40, 200, commands=[call]),
                scheduled(conditional))
    window._sprite_checkpoint = project.snapshot()
    editor.sync(rebuild_now=True)
    flush()
    token = "custom:" + custom.event.id
    curve = QPainterPath.ElementType.CurveToElement

    def check(result):
        palette = editor.palette_blocks[token]
        item = editor.items[call.id]
        row = next(row for row in editor.items[conditional.id].header.findChildren(InputRow)
                   if row.reporter and row.definition.category == "Custom")
        assert palette.result == item.header.result == row.result == result
        for path in (palette.outline, item.path()):
            has_curves = any(path.elementAt(i).type == curve for i in range(path.elementCount()))
            assert has_curves == (result != "boolean")
        return row

    check("value")
    editor.edit_input(custom.commands[0].id, "value", make_block("compare", value_0=0, value_1=1))
    flush()
    row = check("boolean")
    nested_preview = row.drag_pixmap().toImage()
    assert nested_preview.pixelColor(2, 2).alpha() == 0
    assert nested_preview.pixelColor(2, nested_preview.height() // 2).alpha() > 0
    for zoom in (.5, 1, 2):
        editor.view.set_zoom(zoom)
        preview, _ = editor.palette_drag_pixmap(token)
        assert not preview.isNull()
        image = preview.toImage()
        assert image.pixelColor(1, 1).alpha() == 0
    window.undo()
    flush()
    check("value")
    window.redo()
    flush()
    check("boolean")


@pytest.mark.parametrize("reporter", [False, True])
def test_global_cloud_icons_in_definitions_calls_and_previews_follow_appearance(window, reporter):
    from PySide6.QtGui import QColor
    from fivegraft.appearance import block_text_color
    from fivegraft.code_ui import CLOUD_ICON_HEIGHT, cloud_block_pixmap
    from fivegraft.nested_code_ui import BlockLabel
    from fivegraft.resources import asset_path
    project, editor = window.project, window.code_panel
    source = asset_path("Cloud.png").read_bytes()
    custom = definition(global_scope=True)
    local = definition()
    if reporter:
        custom.commands = [make_block("return", value=make_block("compare", value_0=0, value_1=1))]
    call = make_call(custom)
    if reporter:
        code = scheduled(make_block("if", condition=call))
    else:
        code = scheduled(call)
    set_program(project.active_track.sprite, custom, local, code)
    window._sprite_checkpoint = project.snapshot()
    editor.sync(rebuild_now=True)
    flush()
    token = "custom:" + custom.event.id
    assert editor.palette_blocks[token].has_cloud_icon
    assert editor.palette_blocks[token].accessibleName().startswith("Global")
    assert not editor.palette_blocks["custom:" + local.event.id].has_cloud_icon
    labels = [label for item in editor.items.values() if hasattr(item, "header")
              for label in item.header.findChildren(BlockLabel)
              if getattr(label, "has_cloud_icon", False)]
    assert len(labels) == 2  # Definition and call, including calls nested in sockets.
    for foreground in ("#FFFFFF", "#000000", "#28C97D"):
        window.settings.appearance = "Custom"
        window.settings.custom_block_text = foreground
        window._apply_appearance()
        flush()
        expected = cloud_block_pixmap(foreground).toImage()
        ink = [(x, y) for y in range(expected.height()) for x in range(expected.width())
               if expected.pixelColor(x, y).alpha()]
        assert ink and all(expected.pixelColor(x, y) == QColor(foreground) for x, y in ink)
        for label in labels:
            image = label.grab().toImage()
            top = (label.height() - CLOUD_ICON_HEIGHT) // 2
            assert all(image.pixelColor(x, top + y) == block_text_color(window.settings) for x, y in ink)
        palette = editor.palette_blocks[token]
        image = palette.grab().toImage()
        left = 3 + (16 if palette.result == "boolean" else 10)
        top = 3 + (26 - CLOUD_ICON_HEIGHT) // 2
        assert all(image.pixelColor(left + x, top + y) == QColor(foreground) for x, y in ink)
        preview, _ = editor.palette_drag_pixmap(token)
        assert not preview.isNull()
        # Full workspace previews include the same icon, rather than just the tray label.
        image = preview.toImage()
        assert any(image.pixelColor(x, y) == QColor(foreground)
                   for y in range(image.height()) for x in range(8, min(26, image.width())))
    assert asset_path("Cloud.png").read_bytes() == source


def test_cloud_icon_has_fallback_when_asset_is_missing(window, tmp_path):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap
    from fivegraft.code_ui import cloud_block_pixmap, paint_cloud_icon
    cloud_block_pixmap.cache_clear()
    try:
        with patch("fivegraft.code_ui.asset_path", return_value=tmp_path / "missing.png"):
            assert cloud_block_pixmap("#FFFFFF").isNull()
            pixmap = QPixmap(26, 26)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            paint_cloud_icon(painter, QRectF(0, 0, 26, 26), QColor("white"))
            painter.end()
            image = pixmap.toImage()
            assert any(image.pixelColor(x, y).alpha() for y in range(26) for x in range(26))
    finally:
        cloud_block_pixmap.cache_clear()
