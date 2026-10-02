import pytest

from fivegraft.block_registry import BLOCKS, INPUT_CHOICES
from fivegraft.code import (Block, CodeStack, EventHat, Program, make_block as b, new_id,
                           add_conditional_branch, remove_conditional_branch)
from fivegraft.runtime import Invocation, RuntimeDiagnostic
from fivegraft.project_io import save_project, load_project
from fivegraft.custom_blocks import make_call, delete_definition, normalize_calls, uses
from test_block_runtime import setup, script, install
from test_custom_blocks import definition


def choice(option):
    return b("join", value_0=option, value_1="")


@pytest.mark.parametrize("socket,option", [(socket, option) for socket, options in INPUT_CHOICES.items()
                                          for option in options])
def test_every_enum_option_can_be_resolved_from_a_reporter(socket, option):
    project, sprite = setup()
    evaluator = project.evaluator(fresh=True)
    evaluator.budget = 100000
    task = Invocation(1, sprite.id, "test", [], 0)
    assert evaluator.dropdown(choice(option), socket, task, "owner") == option


@pytest.mark.parametrize("kind,spec", [(kind, spec) for kind, block in BLOCKS.items()
                                     for spec in block.inputs if spec.type in INPUT_CHOICES
                                     and kind != "event"])
def test_choice_inputs_accept_and_serialize_reporters(kind, spec):
    node = b(kind, **{spec.name: choice(INPUT_CHOICES[spec.type][0])})
    stack = CodeStack(new_id(), commands=[node])
    program = Program([stack], [stack.id])
    program.validate()
    restored = Program.from_payload(program.payload())
    assert isinstance(restored.stacks[0].commands[0].inputs[spec.name], Block)
    assert restored.payload() == program.payload()


def test_dynamic_choices_drive_commands_operators_and_text(tmp_path):
    project, sprite = setup()
    project.variables = ["result"]
    install(sprite, script(
        b("var", variable=choice("result"), mode=choice("set"), value=3),
        b("go_to", mode=choice("set"), x=b("get_var", variable=choice("result")), y=0),
        b("rotation", mode=choice("set"), value=b("math", function=choice("abs"), value=-20)),
        b("set_y", value=b("add", a=5, b=2, _selector=choice("*")))))
    project.validate()
    state = project.state_at(sprite, 0)
    assert (state.x, state.y, state.rotation) == (3, 10, 20)
    path = tmp_path / "dropdowns.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.state_at(loaded.active_track.sprite, 0) == state


def test_loop_and_wait_mode_reporters_keep_inputs_and_body():
    project, sprite = setup()
    loop = b("if", _selector=choice("loop"), count=3)
    loop.bodies["body"] = [b("go_to", mode="change", x=2, y=0)]
    install(sprite, script(loop, b("wait", _selector=choice("until"),
                                  condition=b("compare", value_0=b("get", property="tick"), operator_0=">", value_1=3)),
                           b("set_y", value=9)))
    project.validate()
    assert project.state_at(sprite, 3).y == 0
    assert (project.state_at(sprite, 4).x, project.state_at(sprite, 4).y) == (6, 9)


def test_dynamic_conditional_selector_does_not_corrupt_branch_numbering():
    node = b("if", _selector=choice("if"))
    add_conditional_branch(node)
    add_conditional_branch(node)
    assert "condition_1" in node.inputs
    assert "else_if_1" in node.bodies
    assert remove_conditional_branch(node) == (False, [])
    assert "condition_1" not in node.inputs


def test_custom_reporter_can_wait_before_returning_a_dropdown_choice():
    project, sprite = setup()
    custom = definition(b("wait", ticks=3), b("return", value="tween"))
    install(sprite, custom, script(b("go_to", mode=make_call(custom), x=8, y=0, ticks=4,
                                    curve=choice("linear"), easing=choice("in out"))))
    project.validate()
    assert [project.state_at(sprite, tick).x for tick in range(8)] == [0, 0, 0, 0, 2, 4, 6, 8]


def test_pending_curve_reporter_does_not_cancel_an_existing_tween():
    project, sprite = setup()
    custom = definition(b("wait", ticks=3), b("return", value="linear"))
    install(sprite, custom, script(b("go_to", mode="tween", x=10, y=0, ticks=10)),
            script(b("go_to", mode="tween", x=20, y=0, ticks=2, curve=make_call(custom)), tick=1))
    assert [project.state_at(sprite, tick).x for tick in range(5)] == [0, 1, 2, 3, 4]
    assert project.state_at(sprite, 6).x == 20


def test_asset_names_and_sprite_labels_resolve_to_the_selected_option():
    project, sprite = setup()
    evaluator = project.evaluator(fresh=True)
    evaluator.budget = 100000
    task = Invocation(1, sprite.id, "test", [], 0)
    assert evaluator.dropdown(choice(sprite.active_costume.name), "costume", task, "owner") == sprite.active_costume_id
    assert evaluator.dropdown(choice("this sprite"), "sprite", task, "owner") == "@self"
    assert evaluator.dropdown(choice(project.active_track.name), "sprite", task, "owner") == sprite.id
    install(sprite, script(b("switch_costume", costume_id=choice(sprite.active_costume.name))))
    project.validate()
    assert project.state_at(sprite, 0).costume_id == sprite.active_costume_id


def test_reporter_output_must_match_a_dropdown_option():
    project, sprite = setup()
    command = b("go_to", mode=choice("SET"), x=12, y=0)
    install(sprite, script(command))
    project.validate()
    with pytest.raises(RuntimeDiagnostic, match="does not match any") as diagnostic:
        project.state_at(sprite, 0)
    assert diagnostic.value.block_id == command.id


def test_unused_dropdown_reporters_are_not_evaluated():
    project, sprite = setup()
    install(sprite, script(b("graphics", mode=choice("reset"), effect=choice("invalid")),
                           b("go_to", mode=choice("set"), x=5, y=0, curve=choice("invalid"))))
    assert project.state_at(sprite, 0).x == 5


def test_event_dropdown_reporters_match_broadcasts_and_survive_save_and_duplicate(tmp_path):
    project, sprite = setup()
    project.broadcasts = ["start", "other"]
    receiver = CodeStack(new_id(), event=EventHat(new_id(), mode=choice("broadcast"),
                                                broadcast=choice("start")),
                         commands=[b("go_to", mode="change", x=4, y=0)])
    install(sprite, receiver, script(b("broadcast", broadcast=choice("other")),
                                     b("broadcast", broadcast=choice("start"))))
    project.validate()
    assert project.state_at(sprite, 0).x == 4
    duplicate = sprite.program.duplicate()
    assert not set(sprite.program.ids()) & set(duplicate.ids())
    path = tmp_path / "events.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.state_at(loaded.active_track.sprite, 0).x == 4


def test_event_tick_mode_reporter_runs_at_its_tick():
    project, sprite = setup()
    event = EventHat(new_id(), tick=5, mode=choice("tick"))
    stack = CodeStack(new_id(), event=event, commands=[b("set_x", value=7)])
    install(sprite, stack)
    assert project.state_at(sprite, 4).x == 0
    assert project.state_at(sprite, 5).x == 7


def test_custom_event_selector_is_validated_updated_and_deleted():
    project, sprite = setup()
    custom = definition(b("return", value="tick"))
    call = make_call(custom)
    event = EventHat(new_id(), mode=call)
    install(sprite, custom, CodeStack(new_id(), event=event, commands=[b("set_x", value=8)]))
    project.validate()
    assert uses(project, custom.event.id) == (1, 1)
    assert project.state_at(sprite, 0).x == 8
    call.inputs["definition"] = "missing"
    with pytest.raises(ValueError, match="missing definition"):
        project.validate()
    call.inputs["definition"] = custom.event.id
    custom.event.parts[1]["text"] = "renamed"
    normalize_calls(project)
    project.validate()
    delete_definition(project, custom.event.id)
    assert event.mode == "tick"
    project.validate()


def test_legacy_costume_dropdown_reporter_can_be_duplicated():
    from fivegraft.code import CostumeCommand
    project, sprite = setup()
    install(sprite, script(CostumeCommand(new_id(), choice(sprite.active_costume.name))))
    duplicate = sprite.program.duplicate()
    duplicate.validate({sprite.active_costume_id})
    assert not set(sprite.program.ids()) & set(duplicate.ids())


@pytest.mark.parametrize("delete", [False, True])
def test_custom_operation_selector_restores_dropdown_and_detaches_unused_inputs(delete):
    project, sprite = setup()
    custom = definition(b("return", value="loop"))
    count = b("add", a=1, b=2)
    loop = b("if", _selector=make_call(custom), count=count)
    install(sprite, custom, script(loop))
    if delete:
        delete_definition(project, custom.event.id)
    else:
        custom.commands.clear()
        normalize_calls(project)
    assert "_selector" not in loop.inputs
    assert "count" not in loop.inputs
    assert any(stack.event is None and stack.commands[0].id == count.id for stack in sprite.program.stacks)
    project.validate()
