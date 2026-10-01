from copy import deepcopy

import pytest

from fivegraft.animation import Sprite
from fivegraft.code import (CodeStack, CustomHat, EventHat, Program, make_block as b, new_id,
                            validate_block)
from fivegraft.custom_blocks import make_call
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator


def stack(*commands, tick=0, broadcast=""):
    return CodeStack(new_id(), event=EventHat(new_id(), tick, "receive" if broadcast else "tick", broadcast),
                     commands=list(commands))


def install(sprite, *stacks):
    sprite.program = Program(list(stacks), [node.id for node in stacks])


def get(name="count"):
    return b("get_temp_var", variable=name)


def write(value, mode="set", name="count", **inputs):
    return b("temp_var", variable=name, mode=mode, value=value, **inputs)


def test_temp_variables_set_change_tween_wait_and_isolate_stacks_sprites_and_project(tmp_path):
    project = Project.create(width=2, height=2)
    project.variables = ["count"]
    sprite = project.active_track.sprite
    first = stack(b("var", variable="count", value=100), write(4), write(2, "change"),
                  write(14, "tween", ticks=8), b("set_x", value=get()), b("wait", ticks=2),
                  write(1, "change"), b("set_y", value=get()))
    second = stack(b("rotation", value=get()), write(70), write(74, "tween", ticks=4),
                   b("rotation", value=get()), tick=2)
    install(sprite, first, second)
    other = Sprite(new_id(), "Other", 2, 2)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    install(other, stack(b("set_y", value=get()), write(200), b("set_x", value=get())))
    project.validate()
    evaluator = project.evaluator()
    expected = [evaluator.evaluate(tick) for tick in range(12)]
    assert expected[4].sprites[sprite.id].x == 0
    assert expected[8].sprites[sprite.id].x == 14
    assert expected[10].sprites[sprite.id].y == 15
    assert expected[6].sprites[sprite.id].rotation == 74
    assert expected[0].sprites[other.id].x == 200 and expected[0].sprites[other.id].y == 0
    assert all(result.variables == {"count": 100} for result in expected)
    assert not evaluator.state.tasks
    for tick in (4, 10, 0, 8):
        assert evaluator.evaluate(tick) == expected[tick]
    evaluator.evaluate(4)
    locals_by_stack = {task.stack: task.temp_variables for task in evaluator.state.tasks.values()}
    assert locals_by_stack[first.id]["count"] == 10
    assert locals_by_stack[second.id]["count"] == 72
    destination = tmp_path / "temporary-variables.5graft"
    save_project(destination, project)
    loaded = load_project(destination)
    assert loaded.active_track.sprite.program.content() == sprite.program.content()
    assert loaded.evaluator().evaluate(10) == expected[10]


def test_overlapping_broadcast_invocations_start_fresh_and_preserve_their_own_values():
    project = Project.create(width=2, height=2)
    project.variables = ["total", "initial"]
    project.broadcasts = ["go"]
    sprite = project.active_track.sprite
    install(sprite,
            stack(write(500), b("broadcast", broadcast="go"), b("wait", ticks=1), b("broadcast", broadcast="go")),
            stack(b("var", mode="change", variable="initial", value=get()), write(5, "change"),
                  b("wait", ticks=3), b("var", mode="change", variable="total", value=get()), broadcast="go"))
    project.validate()
    evaluator = project.evaluator()
    assert evaluator.evaluate(2).variables == {"total": 0, "initial": 0}
    assert evaluator.evaluate(3).variables == {"total": 5, "initial": 0}
    assert evaluator.evaluate(4).variables == {"total": 10, "initial": 0}
    assert not evaluator.state.tasks
    assert evaluator.evaluate(1).variables == {"total": 0, "initial": 0}
    assert evaluator.evaluate(4).variables == {"total": 10, "initial": 0}


def test_custom_calls_have_separate_temporary_scope_for_every_call():
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    custom = CodeStack(new_id(), event=CustomHat(new_id(), [{"id": new_id(), "kind": "label", "text": "counter"}]),
                       commands=[write(3, "change"), b("wait", ticks=1), b("return", value=get())])
    caller = stack(write(100), b("set_x", value=b("add", a=make_call(custom), b=make_call(custom))),
                   b("set_y", value=get()), b("rotation", value=get("Count")))
    install(sprite, custom, caller)
    project.validate()
    evaluator = project.evaluator()
    assert evaluator.evaluate(1).sprites[sprite.id].x == 0
    result = evaluator.evaluate(2).sprites[sprite.id]
    assert (result.x, result.y, result.rotation) == (6, 100, 0)
    assert not evaluator.state.tasks
    assert evaluator.evaluate(0).sprites[sprite.id].y == 0
    assert evaluator.evaluate(2).sprites[sprite.id] == result


def test_temporary_values_survive_loops_and_checkpoints_without_becoming_project_state():
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    loop = b("repeat", count=150)
    loop.bodies["body"] = [write(1, "change"), b("wait", ticks=1), b("set_x", value=get())]
    install(sprite, stack(loop, b("set_y", value=get())))
    project.validate()
    evaluator = project.evaluator()
    assert evaluator.evaluate(300).sprites[sprite.id].x == 150
    assert evaluator.checkpoints
    for tick in (150, 1, 0, 299, 50, 300):
        expected = ProjectEvaluator(project, reference=True).evaluate(tick)
        assert evaluator.evaluate(tick) == expected
        assert evaluator.evaluate(tick).variables == {}
    assert evaluator.evaluate(300).sprites[sprite.id].y == 150


@pytest.mark.parametrize("kind", ["temp_var", "get_temp_var"])
@pytest.mark.parametrize("name", ["", "  ", "x" * 256, 12, False, b("join")])
def test_temporary_variable_names_must_be_typed_nonempty_text(kind, name):
    with pytest.raises(ValueError, match="Temporary variable|does not fit"):
        validate_block(b(kind, variable=deepcopy(name)))
