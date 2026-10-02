from copy import deepcopy
import json

import pytest

from fivegraft.animation import Sprite
from fivegraft.block_registry import BLOCKS
from fivegraft.code import (Block, CodeStack, EventHat, Program, make_block as b, new_id,
                            translate_path, MAX_DEPTH, add_conditional_branch)
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import save_project, load_project
from fivegraft.runtime import ProjectEvaluator, RuntimeDiagnostic, EvaluationCancelled, pixel_position
from fivegraft.values import rounded, equal
from fivegraft.easing import TWEEN_CURVES, EASING_DIRECTIONS, eased_progress


def script(*nodes, tick=0):
    return CodeStack(new_id(), event=EventHat(new_id(), tick), commands=list(nodes))


def install(sprite, *stacks):
    sprite.program = Program(list(stacks), [s.id for s in stacks])


def setup():
    p = Project.create(width=32, height=16)
    p.active_track.sprite.resize_canvas(1, 1)
    p.active_document.set_pixel(0, 0, (1, 2, 3, 255))
    p.set_duration_ticks(20)
    return p, p.active_track.sprite


def test_rotation_wraps_signed_changes_and_tweens_through_full_turn(tmp_path):
    p, sprite = setup()
    install(sprite, script(b("rotation", mode="set", value=350),
                           b("rotation", mode="tween", value=370, ticks=4),
                           b("rotation", mode="change", value=-10)))
    assert [p.state_at(sprite, tick).rotation for tick in range(6)] == [350, 355, 0, 5, 0, 0]
    assert p.state_at(sprite, 2).rotation == p.evaluator(fresh=True).evaluate(2).sprites[sprite.id].rotation
    path = tmp_path / "rotation.5graft"
    save_project(path, p)
    loaded = load_project(path)
    assert [loaded.state_at(loaded.active_track.sprite, tick).rotation for tick in range(6)] == [350, 355, 0, 5, 0, 0]

    install(sprite, script(b("rotation", mode="set", value=720),
                           b("rotation", mode="change", value=-10)))
    assert p.state_at(sprite, 0).rotation == 350
    install(sprite, script(b("rotation", mode="set", value=370)))
    assert p.state_at(sprite, 0).rotation == 10


def test_rotation_turns_clockwise_and_preserves_expanded_stage_artwork():
    p = Project.create(width=8, height=8)
    sprite = p.active_track.sprite
    sprite.resize_canvas(3, 3)
    sprite.active_costume.drawing.set_pixel(1, 0, (255, 0, 0, 255))
    original = sprite.active_costume.drawing.pixel_bytes()
    install(sprite, script(b("rotation", mode="set", value=90)))
    assert p.composite(0).pixel(2, 1) == (255, 0, 0, 255)
    install(sprite, script(b("rotation", mode="change", value=-90)))
    assert p.composite(0).pixel(0, 1) == (255, 0, 0, 255)
    assert sprite.active_costume.drawing.pixel_bytes() == original

    sprite.resize_canvas(2, 3)
    for y in range(3):
        for x in range(2):
            sprite.active_costume.drawing.set_pixel(x, y, (255, 0, 0, 255))
    install(sprite, script(b("rotation", mode="set", value=90)))
    assert sum(p.composite(0).pixel(x, y)[3] > 0 for y in range(8) for x in range(8)) == 6


def test_random_seed_replays_through_checkpoints_save_and_export(monkeypatch, tmp_path):
    from fivegraft.timeline_export import save_timeline_mp4

    p, s = setup()
    p.set_duration_ticks(300)
    p.random_seed = 7123
    loop = b("forever")
    loop.bodies["body"] = [b("go_to", x=b("math", function="random", value=20),
                            y=b("math", function="random", value=10))]
    install(s, script(b("switch_costume", costume_id=s.active_costume_id),
                      b("graphics", mode="show"), loop))
    evaluator = p.evaluator()
    states = [evaluator.evaluate(t).sprites[s.id] for t in range(300)]
    assert evaluator.checkpoints
    assert len({(state.x, state.y) for state in states}) > 100
    assert all(type(state.x) is int and 0 <= state.x <= 20 and 0 <= state.y <= 10 for state in states)
    for tick in (299, 140, 0, 255, 130, 3, 299):
        assert evaluator.evaluate(tick).sprites[s.id] == states[tick]
        assert p.evaluator(fresh=True).evaluate(tick).sprites[s.id] == states[tick]
    expected = [bytes(p.composite(t).pixels) for t in range(300)]
    frames = []
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames",
        lambda path, w, h, fps, count, drawings, *args, **kwargs:
        frames.extend(bytes(d.pixels) for d in drawings))
    save_timeline_mp4(tmp_path / "random.mp4", p)
    assert frames == expected
    path = tmp_path / "random.5graft"
    save_project(path, p)
    loaded = load_project(path)
    assert loaded.random_seed == p.random_seed
    for tick in (0, 129, 299):
        assert loaded.state_at(loaded.active_track.sprite, tick) == states[tick]
    p.random_seed += 1
    assert p.evaluator() is not evaluator
    assert p.dirty
    assert [p.state_at(s, t) for t in range(20)] != states[:20]


@pytest.mark.parametrize("bound", [0, 1, -1, 7.0, .25, -3.5])
def test_random_bounds_and_input_reporter(bound):
    p, s = setup()
    p.set_duration_ticks(100)
    loop = b("forever")
    loop.bodies["body"] = [b("set_x", value=b("math", function="random",
        value=b("add", a=bound, b=0)))]
    install(s, script(loop))
    results = [p.state_at(s, t).x for t in range(100)]
    assert all(min(0, bound) <= result <= max(0, bound) for result in results)
    if bound in (1, -1):
        assert set(results) == {0, bound}
    elif bound != int(bound):
        assert any(result != int(result) for result in results)
    else:
        assert all(type(result) is int for result in results)


@pytest.mark.parametrize("seed", [True, 1.5, "123", None, -(2 ** 31) - 1, 2 ** 31])
def test_invalid_random_seed_is_rejected(seed):
    p, _ = setup()
    p.random_seed = seed
    with pytest.raises(ValueError, match="Random seed"):
        p.validate()


def test_loops_waits_conditions_atomic_go_to_and_replay():
    p, s = setup()
    repeat = b("repeat", count=3)
    repeat.bodies["body"] = [b("change_x", value=2), b("wait", ticks=2)]
    install(s, script(repeat, b("go_to", x=b("get", property="y position"), y=b("get", property="x position"))))
    evaluator = p.evaluator()
    expected = [(2, 0)] * 3 + [(4, 0)] * 3 + [(6, 0)] * 3 + [(0, 6)] * 11
    sequential = [evaluator.evaluate(t).sprites[s.id] for t in range(20)]
    assert [(v.x, v.y) for v in sequential] == expected
    for tick in (19, 0, 8, 3, 12, 3):
        assert evaluator.evaluate(tick).sprites[s.id] == sequential[tick]
        assert ProjectEvaluator(p).evaluate(tick).sprites[s.id] == sequential[tick]
    assert s.x == 2 and p.duration_ticks == 20


@pytest.mark.parametrize("mode, expected", [("set", (3, 2)), ("change", (5, 5))])
def test_go_to_modes_read_both_inputs_before_writing_and_replay(mode, expected):
    p, s = setup()
    install(s, script(b("go_to", x=2, y=3)), script(b("go_to", mode=mode, x=b("get", property="y position"), y=b("get", property="x position")), tick=2))
    evaluator = p.evaluator()
    for tick in (0, 2, 19, 1, 2):
        state = evaluator.evaluate(tick).sprites[s.id]
        assert (state.x, state.y) == ((2, 3) if tick < 2 else expected)


def test_translate_path_preserves_go_to_change_amounts():
    p, s = setup()
    install(s, script(b("go_to", x=4, y=5), b("wait", ticks=2),
                      b("go_to", mode="change", x=-2, y=3)))
    before = deepcopy(s)
    translate_path(s, 10, -5)
    assert s.program.stacks[1].commands[-1].inputs == before.program.stacks[0].commands[-1].inputs
    for tick in (0, 2, 19):
        old = ProjectEvaluator.for_sprite(before).evaluate(tick).sprites[s.id]
        current = p.state_at(s, tick)
        assert (current.x, current.y) == (old.x + 10, old.y - 5)


def test_set_position_keeps_expression_driven_position_code():
    p, s = setup()
    install(s, script(b("set_x", value=b("add", a=2, b=3)), b("set_y", value=7)))
    before = deepcopy(s.program.stacks[0])
    assert s.set_position(10, 20)
    assert s.program.stacks[0] == before
    assert len(s.program.stacks) == 2
    assert pixel_position(p.state_at(s, 0)) == (10, 20)


def test_go_to_change_interrupts_tween_at_current_position():
    p, s = setup()
    install(s, script(b("go_to", mode="tween", ticks=4, x=8, y=12)),
            script(b("go_to", mode="change", x=-1, y=0), tick=2))
    for tick in (2, 4, 19, 2):
        state = p.state_at(s, tick)
        assert (state.x, state.y) == (3, 6)


def test_go_to_modes_export_matches_preview(monkeypatch, tmp_path):
    from fivegraft.timeline_export import save_timeline_mp4

    p, s = setup()
    p.set_duration_ticks(6)
    install(s, script(b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id),
                      b("go_to", x=4, y=5), b("wait", ticks=2),
                      b("go_to", mode="change", x=-2, y=3)))
    expected = [bytes(p.composite(t).pixels) for t in range(6)]
    assert p.composite(2).pixel(2, 8) == (1, 2, 3, 255)
    frames = []
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames",
                        lambda path, w, h, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    save_timeline_mp4(tmp_path / "motion.mp4", p)
    assert frames == expected


@pytest.mark.parametrize("mode", [None, "add", 1, b("get", property="x position")])
def test_invalid_go_to_mode_is_rejected(mode):
    p, s = setup()
    install(s, script(b("go_to", mode=mode)))
    if isinstance(mode, Block):
        p.validate()
        with pytest.raises(RuntimeDiagnostic, match="does not match any"):
            p.evaluator().evaluate(0)
        return
    with pytest.raises(ValueError):
        p.validate()


@pytest.mark.parametrize("mode", ["set", "change"])
def test_position_ignores_hidden_tween_duration(mode):
    p, s = setup()
    install(s, script(b("go_to", mode=mode, x=8, y=-4, ticks=b("divide", a=1, b=0)),
                      b("change_x", value=1)))
    assert pixel_position(p.state_at(s, 0)) == (9, -4)


@pytest.mark.parametrize("kind, left", [("and", False), ("or", True)])
def test_boolean_choices_short_circuit(kind, left):
    p, s = setup()
    condition = b("logic", value_0=left, operator_0=kind,
                  value_1=b("compare", value_0=b("divide", a=1, b=0), value_1=0, operator_0='='))
    branch = b("if_else", condition=condition)
    branch.bodies["body"] = [b("go_to", x=1)]
    branch.bodies["else"] = [b("go_to", x=2)]
    install(s, script(branch))
    assert p.state_at(s, 0).x == (1 if left else 2)


def test_repeat_until_if_else_and_immediate_wait_until():
    p, s = setup()
    loop = b("repeat_until", condition=b("compare", value_0=b("get", property="x position"), value_1=2, operator_0='>'))
    loop.bodies["body"] = [b("change_x", value=1)]
    branch = b("if_else", condition=b("compare", value_0=b("get", property="x position"), value_1=3, operator_0='='))
    branch.bodies["body"] = [b("set_y", value=7)]
    branch.bodies["else"] = [b("set_y", value=-7)]
    install(s, script(loop, b("wait_until", condition=True), branch))
    assert p.state_at(s, 2).y == 0
    assert p.state_at(s, 3).y == 7
    loop.inputs["condition"] = True
    assert p.state_at(s, 0).y == -7


@pytest.mark.parametrize("conditions, chosen", [
    ((True, True, True), 1), ((False, True, True), 2),
    ((False, False, True), 3), ((False, False, False), 4),
])
def test_if_chain_first_match_wait_and_replay(conditions, chosen):
    p, s = setup()
    branch = b("if", condition=conditions[0])
    for _ in range(3):
        add_conditional_branch(branch)
    branch.inputs.update(condition_1=conditions[1], condition_2=conditions[2])
    for index, name in enumerate(("body", "else_if_1", "else_if_2", "else"), 1):
        branch.bodies[name] = [b("set_x", value=index), b("wait", ticks=2), b("set_y", value=index)]
    install(s, script(branch, b("change_x", value=10)))
    p.validate()
    evaluator = p.evaluator()
    for tick in (0, 1, 2, 10, 1, 0, 2):
        state = evaluator.evaluate(tick).sprites[s.id]
        assert (state.x, state.y) == ((chosen, 0) if tick < 2 else (chosen + 10, chosen))


def test_if_chain_does_not_evaluate_conditions_after_a_match():
    p, s = setup()
    branch = b("if", condition=True)
    add_conditional_branch(branch)
    add_conditional_branch(branch)
    branch.inputs["condition_1"] = b("compare", value_0=b("divide", a=1, b=0), value_1=1, operator_0='=')
    branch.bodies["body"] = [b("set_x", value=7)]
    install(s, script(branch))
    assert p.state_at(s, 0).x == 7


@pytest.mark.parametrize("invalid", ["condition_gap", "missing_body", "missing_else", "extra_body"])
def test_if_chain_rejects_incomplete_branch_structure(invalid):
    p, s = setup()
    branch = b("if")
    add_conditional_branch(branch)
    add_conditional_branch(branch)
    if invalid == "condition_gap":
        branch.inputs["condition_2"] = branch.inputs.pop("condition_1")
    elif invalid == "missing_body":
        del branch.bodies["else_if_1"]
    elif invalid == "missing_else":
        del branch.bodies["else"]
    else:
        branch.bodies["else_if_2"] = []
    install(s, script(branch))
    with pytest.raises(ValueError, match="Invalid block"):
        p.validate()


def test_tween_fractional_pixels_competing_writes_and_exact_finish():
    p, s = setup()
    install(s, script(b("go_to", mode="tween", ticks=4, x=6, y=-6), b("change_y", value=1)),
            script(b("set_x", value=9), tick=2))
    assert pixel_position(p.state_at(s, 1)) == (2, -2)
    assert (p.state_at(s, 1).x, p.state_at(s, 1).y) == (1.5, -1.5)
    assert pixel_position(p.state_at(s, 2)) == (9, -3)
    assert pixel_position(p.state_at(s, 4)) == (9, -5)
    before = deepcopy(s)
    translate_path(s, 2, 3)
    for tick in range(10):
        a = ProjectEvaluator.for_sprite(before).evaluate(tick).sprites[s.id]
        v = p.state_at(s, tick)
        assert (v.x, v.y) == (a.x + 2, a.y + 3)


def test_repeated_stage_moves_reuse_offset_code_and_preserve_tweens():
    p, s = setup()
    install(s, script(b("go_to", mode="tween", ticks=4, x=6, y=-6)))
    before = [p.state_at(s, tick) for tick in range(5)]
    for _ in range(70):
        translate_path(s, 1, 1)
    assert len(s.program.stacks) == 2
    for tick, previous in enumerate(before):
        current = p.state_at(s, tick)
        assert (current.x, current.y) == (previous.x + 70, previous.y + 70)


@pytest.mark.parametrize("curve", TWEEN_CURVES)
@pytest.mark.parametrize("direction", EASING_DIRECTIONS)
def test_tween_easing_seek_checkpoint_and_exact_completion(curve, direction):
    p, s = setup()
    p.set_duration_ticks(30)
    install(s, script(b("go_to", x=-10, y=8), b("go_to", mode="tween", x=80, y=-40, ticks=20, curve=curve, easing=direction),
                      b("change_y", value=1)))
    p.validate()
    evaluator = p.evaluator()
    evaluator.evaluate(5)
    evaluator._checkpoint()
    for tick in (0, 5, 10, 15, 20, 29, 7, 20, 0):
        state = evaluator.evaluate(tick).sprites[s.id]
        if tick < 20:
            progress = eased_progress(tick / 20, curve, direction)
            assert (state.x, state.y) == pytest.approx((-10 + 90 * progress, 8 - 48 * progress))
        else:
            assert (state.x, state.y) == (80, -39)


def test_eased_tween_axis_override_and_zero_duration():
    p, s = setup()
    install(s, script(b("go_to", mode="tween", ticks=4, x=20, y=40, curve="quad", easing="in"), b("change_y", value=1)),
            script(b("set_x", value=9), tick=2))
    assert pixel_position(p.state_at(s, 2)) == (9, 10)
    assert pixel_position(p.state_at(s, 4)) == (9, 41)
    install(s, script(b("go_to", mode="tween", ticks=0, x=20, y=40, curve="elastic", easing="out"), b("change_y", value=1)))
    assert pixel_position(p.state_at(s, 0)) == (20, 41)


def test_tween_without_explicit_curve_uses_linear_defaults():
    p, s = setup()
    tween = Block(new_id(), "go_to", {"mode": "tween", "x": 8, "y": -4, "ticks": 4})
    install(s, script(tween))
    s.program = Program.from_payload(s.program.payload())
    assert pixel_position(p.state_at(s, 2)) == (4, -2)


@pytest.mark.parametrize("field, invalid", [("curve", "unknown"), ("easing", "sideways"), ("curve", b("get", property="x position"))])
def test_invalid_tween_choices_are_rejected(field, invalid):
    p, s = setup()
    tween = b("go_to", mode="tween")
    tween.inputs[field] = invalid
    install(s, script(tween))
    if isinstance(invalid, Block):
        p.validate()
        with pytest.raises(RuntimeDiagnostic, match="does not match any"):
            p.evaluator().evaluate(0)
        return
    with pytest.raises(ValueError):
        p.validate()


def test_expression_paths_and_crop_are_rejected_atomically():
    p, s = setup()
    install(s, script(b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id),
                      b("set_x", value=b("add", a=b("get", property="x position"), b=10))))
    before = p._content()
    with pytest.raises(ValueError, match="expression-driven"):
        translate_path(s, 1, 0)
    with pytest.raises(ValueError, match="expression-driven"):
        p.crop_to_content()
    assert p._content() == before


def test_sprite_crop_rejects_expression_path_without_changing_pixels():
    p, s = setup()
    s.resize_canvas(3, 3)
    s.active_costume.drawing.set_pixel(0, 0, (0, 0, 0, 0))
    s.active_costume.drawing.set_pixel(1, 1, (1, 2, 3, 255))
    install(s, script(b("set_x", value=b("add", a=b("get", property="x position"), b=10))))
    before = p._content()
    with pytest.raises(ValueError, match="expression-driven"):
        p.crop_sprite_to_content(p.active_track.id)
    assert p._content() == before


def test_wait_until_observes_later_write_next_tick():
    p, s = setup()
    install(s, script(b("wait_until", condition=b("compare", value_0=b("get", property="x position"), value_1=1, operator_0='=')), b("set_x", value=4)),
            script(b("set_x", value=1)))
    assert p.state_at(s, 0).x == 1
    assert p.state_at(s, 1).x == 4


def test_calculate_replay_roundtrip_and_duplicate(tmp_path):
    p, s = setup()
    loop = b("repeat", count=10)
    loop.bodies["body"] = [b("set_x", value=b("mod", a=b("add", a=b("get", property="x position"), b=1), b=8)),
                           b("change_y", value=1)]
    install(s, script(loop))
    p.validate()
    evaluator = p.evaluator()
    expected = [evaluator.evaluate(t) for t in range(20)]
    assert all(0 <= state.sprites[s.id].x < 8 for state in expected)
    assert expected[4].sprites[s.id].y == 5
    for tick in (19, 0, 7, 2, 19):
        assert evaluator.evaluate(tick) == expected[tick]
    path = tmp_path / "nested.5graft"
    save_project(path, p)
    loaded = load_project(path)
    assert loaded.evaluator().evaluate(19) == expected[19]
    assert not loaded.dirty
    copy = loaded.duplicate_sprite(loaded.active_track.id).sprite
    assert set(copy.program.ids()).isdisjoint(s.program.ids())
    assert copy.program.stacks[0].commands[0].bodies["body"][0].inputs["value"].kind == "mod"
    loaded.validate()


@pytest.mark.parametrize("expr, expected", [
    (b("mod", a=-7, b=3), 2), (b("mod", a=7, b=-3), -2),
    (b("math", function="ceiling", value=-2.5), -2),
    (b("math", function="floor", value=-2.5), -3),
    (b("math", function="sqrt", value=9), 3),
    (b("math", function="sin", value=90), 1), (b("math", function="log", value=100), 2),
    (b("divide", a="6", b=2), 3),
    (b("power", a="2", b=3), 8), (b("power", a=4, b=-1), 0.25),
    (b("power", a=9, b=0.5), 3), (b("power", a=-2, b=3), -8),
])
def test_reporter_values(expr, expected):
    p, s = setup()
    install(s, script(b("set_x", value=deepcopy(expr))))
    assert p.state_at(s, 0).x == expected


@pytest.mark.parametrize("kind, operands, operators, expected", [
    ("add", (2, 3, 4), ("*",), 14),
    ("multiply", (2, 3, 4), ("+",), 10),
    ("power", (2, 3, 2), ("^",), 512),
    ("subtract", (10, 2, 3), ("-",), 5),
    ("divide", (20, 2, 5), ("*",), 50),
    ("add", (1, 7, 4, 2), ("mod", "*"), 7),
    ("multiply", (2, 3, 2, 1, 4), ("^", "-", "+"), 21),
    ("add", ("2", True, 4), ("*",), 6),
    ("mod", (-7, 3, 2), ("+",), 4),
])
def test_expanded_calculate_math_precedence_and_replay(kind, operands, operators, expected):
    p, s = setup()
    inputs = {"a": operands[0], "b": operands[1]}
    inputs.update({f"value_{i}": n for i, n in enumerate(operands[2:], 2)})
    inputs.update({f"operator_{i}": op for i, op in enumerate(operators, 1)})
    install(s, script(b("set_x", value=b(kind, **inputs))))
    p.validate()
    evaluator = p.evaluator()
    for tick in (0, 10, 3, 19, 0):
        assert evaluator.evaluate(tick).sprites[s.id].x == expected


@pytest.mark.parametrize("operation, operand", [("/", 0), ("mod", 0), ("^", -1),
                                              ("/", b("math", value=0))])
def test_expanded_calculate_errors_have_block_context(operation, operand):
    p, s = setup()
    expr = b("add", a=2, b=0, operator_1=operation, value_2=operand)
    install(s, script(b("set_x", value=expr)))
    with pytest.raises(RuntimeDiagnostic) as error:
        p.state_at(s, 0)
    assert error.value.block_id == expr.id


@pytest.mark.parametrize("mutate", [
    lambda n: n.inputs.update(value_2=3),
    lambda n: n.inputs.update(value_2=3, operator_2="+"),
    lambda n: n.inputs.update(value_2=3, operator_1="unknown"),
    lambda n: n.inputs.update(value_2=b("not"), operator_1="+"),
])
def test_malformed_calculate_chains_are_rejected(mutate):
    p, s = setup()
    expr = b("add")
    mutate(expr)
    install(s, script(b("set_x", value=expr)))
    with pytest.raises(ValueError):
        p.validate()
    with pytest.raises(ValueError):
        Program.from_payload(s.program.payload())


def test_expanded_calculate_roundtrip_duplicate_and_export(tmp_path, monkeypatch):
    from dataclasses import replace
    from fivegraft.timeline_export import save_timeline_mp4
    p, s = setup()
    p.set_duration_ticks(4)
    expr = b("add", a=2, b=b("math", value=-3), operator_1="*", value_2=4,
             operator_2="-", value_3=b("get", property="y position"))
    install(s, script(b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id),
                      b("set_x", value=expr), b("wait", ticks=1), b("change_x", value=1)))
    states = [p.state_at(s, t) for t in range(4)]
    assert [state.x for state in states] == [14, 15, 15, 15]
    path = tmp_path / "calculate.5graft"
    save_project(path, p)
    loaded = load_project(path)
    loaded_sprite = loaded.active_track.sprite
    assert loaded_sprite.program.content() == s.program.content()
    assert [loaded.state_at(loaded_sprite, t) for t in range(4)] == states
    copy = loaded.duplicate_sprite(loaded.active_track.id).sprite
    assert set(copy.program.ids()).isdisjoint(s.program.ids())
    assert [loaded.state_at(copy, t) for t in range(4)] == [
        replace(state, costume_id=copy.active_costume_id, layer=2) for state in states]
    loaded.validate()
    frames = []
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames",
        lambda path, w, h, fps, count, drawings, *args, **kwargs: frames.extend(bytes(d.pixels) for d in drawings))
    save_timeline_mp4(tmp_path / "calculate.mp4", p)
    assert frames == [bytes(p.composite(t).pixels) for t in range(4)]


@pytest.mark.parametrize("kind, a, other, expected", [
    ("≥", 4, 4, True), ("≥", 5, 4, True),
    ("≥", 3, 4, False), ("≥", "4", 4, True),
    ("≤", 4, 4, True), ("≤", 3, 4, True),
    ("≤", 5, 4, False), ("≤", "a", "b", True),
    ("!=", 4, 4, False), ("!=", "4", 4, False),
    ("!=", "A", "a", True), ("!=", True, 1, False),
])
def test_comparison_reporters(kind, a, other, expected):
    p, s = setup()
    branch = b("if_else", condition=b("compare", value_0=a, operator_0=kind, value_1=other))
    branch.bodies["body"] = [b("set_x", value=1)]
    branch.bodies["else"] = [b("set_x", value=0)]
    install(s, script(branch))
    assert p.state_at(s, 0).x == int(expected)


@pytest.mark.parametrize("values, operators, expected", [
    ((1, 2, 3, 3), ("<", "<", "="), True),
    ((1, 2, 3), ("<", ">"), False),
    (("2", 2, 1, 4), ("=", "≥", "!="), True),
    (("a", "b", "a"), ("<", "≤"), False),
])
def test_compare_chains_check_adjacent_values(values, operators, expected):
    p, s = setup()
    inputs = {f"value_{i}": v for i, v in enumerate(values)}
    inputs.update({f"operator_{i}": op for i, op in enumerate(operators)})
    branch = b("if", condition=b("compare", **inputs))
    branch.bodies["body"] = [b("set_x", value=1)]
    install(s, script(branch))
    p.validate()
    assert p.state_at(s, 0).x == int(expected)


@pytest.mark.parametrize("values, operators, expected", [
    ((True, False, False), ("or", "and"), True),
    ((False, True, False), ("or", "and"), False),
    ((False, False, True), ("and", "or"), True),
    ((True, True, False, True), ("and", "or", "and"), True),
    ((False, True, True, False), ("and", "or", "and"), False),
])
def test_logic_chains_apply_and_before_or(values, operators, expected):
    p, s = setup()
    inputs = {f"value_{i}": v for i, v in enumerate(values)}
    inputs.update({f"operator_{i}": op for i, op in enumerate(operators)})
    branch = b("if", condition=b("logic", **inputs))
    branch.bodies["body"] = [b("set_x", value=1)]
    install(s, script(branch))
    p.validate()
    assert p.state_at(s, 0).x == int(expected)


def test_chains_short_circuit_and_evaluate_shared_comparison_input_once(monkeypatch):
    p, s = setup()
    failing = b("compare", value_0=b("divide", a=1, b=0), operator_0="=", value_1=0)
    chains = [b("logic", value_0=False, operator_0="and", value_1=failing, operator_1="or", value_2=True),
              b("logic", value_0=True, operator_0="or", value_1=failing, operator_1="and", value_2=failing),
              b("compare", value_0=1, operator_0=">", value_1=2, operator_1="<", value_2=b("divide", a=1, b=0))]
    for chain, expected in zip(chains, (True, True, False)):
        chain = deepcopy(chain)
        # Do not reuse node IDs in two sockets.
        if chain.kind == "logic" and "value_2" in chain.inputs and isinstance(chain.inputs["value_2"], Block):
            chain.inputs["value_2"] = b("compare", value_0=b("divide", a=1, b=0))
        branch = b("if", condition=chain)
        branch.bodies["body"] = [b("set_x", value=1)]
        install(s, script(branch))
        p.validate()
        assert p.state_at(s, 0).x == int(expected)
    middle = b("get", property="x position")
    chain = b("compare", value_0=-1, operator_0="<", value_1=middle, operator_1="<", value_2=1)
    branch = b("if", condition=chain)
    branch.bodies["body"] = [b("set_x", value=2)]
    install(s, script(branch))
    calls = []
    original = ProjectEvaluator.expression
    def expression(self, expr, task):
        if isinstance(expr, Block) and expr.id == middle.id:
            calls.append(expr.id)
        return original(self, expr, task)
    monkeypatch.setattr(ProjectEvaluator, "expression", expression)
    assert p.state_at(s, 0).x == 2
    assert calls == [middle.id]


@pytest.mark.parametrize("mutate", [
    lambda n: n.inputs.pop("value_1"),
    lambda n: n.inputs.update(value_3=0),
    lambda n: n.inputs.update(value_2=0, operator_2="<"),
    lambda n: n.inputs.update(operator_0="unknown"),
    lambda n: n.inputs.update(operator_0=b("get")),
])
def test_malformed_chain_inputs_rejected(mutate):
    p, s = setup()
    chain = b("compare")
    mutate(chain)
    install(s, script(b("if", condition=chain)))
    if isinstance(chain.inputs.get("operator_0"), Block):
        p.validate()
        Program.from_payload(s.program.payload())
        with pytest.raises(RuntimeDiagnostic, match="does not match any"):
            p.evaluator().evaluate(0)
        return
    with pytest.raises(ValueError):
        p.validate()
    with pytest.raises(ValueError):
        Program.from_payload(s.program.payload())


@pytest.mark.parametrize("expr", [b("divide", a=1, b=0), b("mod", a=1, b=0),
    b("math", function="sqrt", value=-1), b("math", function="ln", value=0),
    b("power", a=10, b=10000), b("power", a=-1, b=0.5), b("power", a=0, b=-1),
    b("math", function="tan", value=90)])
def test_invalid_dynamic_arithmetic_has_context(expr):
    p, s = setup()
    expr = deepcopy(expr)
    install(s, script(b("set_x", value=expr), tick=2))
    for tick in (2, 5, 2):
        with pytest.raises(RuntimeDiagnostic) as caught:
            p.state_at(s, tick)
        assert caught.value.block_id == expr.id
        assert caught.value.tick == 2
        assert caught.value.sprite_id == s.id


def test_static_optimization_matches_reference():
    p, s = setup()
    install(s, script(Block(new_id(), "set_x", {"value": 4}), Block(new_id(), "wait", {"ticks": 2}),
                      Block(new_id(), "change_y", {"value": 3})),
            script(Block(new_id(), "set_y", {"value": 12}), tick=2))
    fast, slow = ProjectEvaluator(p), ProjectEvaluator(p, reference=True)
    for tick in (0, 1, 2, 10, 1, 2):
        assert fast.evaluate(tick) == slow.evaluate(tick)


def test_empty_forever_cancellation_long_wait_and_checkpoint_bounds():
    p, s = setup()
    p.set_duration_ticks(2_000_000_000)
    install(s, script(b("wait", ticks=1_900_000_000), b("set_x", value=2)))
    ev = ProjectEvaluator(p, reference=True)
    assert ev.evaluate(1_900_000_001).sprites[s.id].x == 2
    assert ev.steps == 2
    install(s, script(b("forever")))
    ev = p.evaluator()
    calls = []
    def cancel():
        calls.append(1)
        return len(calls) > 100
    with pytest.raises(EvaluationCancelled):
        ev.evaluate(1_000_000, cancel=cancel)
    assert ev.evaluate(1000).sprites[s.id].x == 0
    assert len(ev.checkpoints) <= 16 and ev.checkpoint_bytes <= 8 * 1024 * 1024


def test_concurrent_timeline_stack_limit_is_deterministic(monkeypatch):
    import fivegraft.runtime as runtime
    p, s = setup()
    monkeypatch.setattr(runtime, "MAX_INVOCATIONS", 1)
    install(s, script(b("forever")), script(b("forever")))
    for _ in range(2):
        with pytest.raises(RuntimeDiagnostic, match="invocation limit"):
            p.state_at(s, 0)


def test_recursive_validation_and_costume_references():
    p, s = setup()
    root = b("repeat", count=1)
    root.bodies["body"] = [b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id)]
    install(s, script(root))
    p.validate()
    assert s.program.costume_references(s.active_costume_id) == [root.bodies["body"][-1].id]
    assert Program.from_payload(s.program.payload()).content() == s.program.content()
    root.bodies["body"] = [b("get", property="x position")]
    with pytest.raises(ValueError, match="body"):
        p.validate()
    current = root
    for _ in range(MAX_DEPTH + 1):
        child = b("repeat", count=1)
        current.bodies["body"] = [child]
        current = child
    with pytest.raises(ValueError, match="nesting"):
        Program.from_payload(s.program.payload())


@pytest.mark.parametrize("kind", ["variable", "set_variable", "change_variable", "list_add",
                                  "list_length", "broadcast_wait",
                                  "stage_width", "stage_height", "random", "x_position", "y_position", "costume_name"])
def test_removed_block_kinds_are_rejected(kind):
    p, s = setup()
    assert kind not in BLOCKS
    install(s, script(Block(new_id(), kind)))
    with pytest.raises(ValueError, match="Unknown code block"):
        p.validate()
    with pytest.raises(ValueError, match="Unknown code block"):
        Program.from_payload(s.program.payload())


@pytest.mark.parametrize("property_name", ["width", "costume", "tick", "", 0, b("get")])
def test_get_property_requires_a_known_literal_choice(property_name):
    p, s = setup()
    install(s, script(b("set_x", value=b("get", property=property_name))))
    if isinstance(property_name, Block):
        p.validate()
        Program.from_payload(s.program.payload())
        with pytest.raises(RuntimeDiagnostic, match="does not match any"):
            p.evaluator().evaluate(0)
        return
    with pytest.raises(ValueError):
        p.validate()
    with pytest.raises(ValueError):
        Program.from_payload(s.program.payload())


@pytest.mark.parametrize("function", ["mod", "exp"])
def test_math_rejects_removed_binary_functions(function):
    p, s = setup()
    install(s, script(b("set_x", value=b("math", function=function))))
    with pytest.raises(ValueError, match="Unknown function"):
        p.validate()


@pytest.mark.parametrize("curve, direction", [("linear", "in"), ("sine", "in out"), ("bounce", "out")])
def test_tween_mp4_matches_preview_and_preserves_destination_on_failure(tmp_path, monkeypatch, curve, direction):
    from fivegraft.timeline_export import save_timeline_mp4
    p, s = setup()
    p.set_duration_ticks(6)
    install(s, script(b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id),
                      b("go_to", mode="tween", ticks=4, x=4, y=0, curve=curve, easing=direction)))
    path = tmp_path / "output.mp4"
    frames = []
    def capture(_path, _width, _height, _fps, _count, drawings, *_args, **_kwargs):
        frames.extend(bytes(d.pixels) for d in drawings)
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames", capture)
    save_timeline_mp4(path, p)
    assert frames == [bytes(p.composite(t).pixels) for t in range(6)]
    path.write_bytes(b"original")
    before = path.read_bytes()
    s.program.stacks[0].commands.append(b("set_x", value=b("divide", a=1, b=0)))
    with pytest.raises(RuntimeDiagnostic):
        save_timeline_mp4(path, p)
    assert path.read_bytes() == before


def test_selected_row_export_uses_timeline_tick(tmp_path):
    from fivegraft.media_io import save_mp4
    p, s = setup()
    install(s, script(b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id), tick=3))
    path = tmp_path / "row.mp4"
    save_mp4(path, s, project=p, duration_ticks=20)
    from fivegraft.media_io import load_mp4
    decoded, _ = load_mp4(path, sample_ticks=1)
    assert all(abs(a - b) < 20 for a, b in zip(decoded.costumes[0].drawing.pixel(0, 0)[:3], (1, 2, 3)))
    assert all(abs(a - b) < 20 for a, b in zip(decoded.costumes[3].drawing.pixel(0, 0)[:3], (1, 2, 3)))


def test_zero_repeat_zero_tween_zero_wait_and_get_costume_name():
    p, s = setup()
    first = s.costumes[0]
    second = s.add_costume()
    repeat = b("repeat", count=0)
    repeat.bodies["body"] = [b("set_x", value=999)]
    branch = b("if", condition=b("compare", value_0=b("get", property="costume name"),
                                 value_1=first.name, operator_0='='))
    branch.bodies["body"] = [b("set_y", value=9)]
    install(s, script(repeat, b("go_to", mode="tween", ticks=0, x=3, y=4), b("wait", ticks=0), branch))
    assert pixel_position(p.state_at(s, 0)) == (3, 9)
    s.program.stacks[0].commands.insert(0, b("switch_costume", costume_id=second.id))
    assert pixel_position(p.state_at(s, 0)) == (3, 4)
    branch.inputs["condition"].inputs["value_1"] = second.name
    assert pixel_position(p.state_at(s, 0)) == (3, 9)


def test_runtime_limits_and_invalid_dynamic_count(monkeypatch):
    import fivegraft.runtime as runtime
    p, s = setup()
    monkeypatch.setattr(runtime, "MAX_INSTRUCTIONS", 10)
    install(s, script(*(b("change_x", value=1) for _ in range(20))))
    with pytest.raises(RuntimeDiagnostic, match="Instruction limit"):
        p.state_at(s, 0)
    install(s, script(b("repeat", count=b("divide", a=1, b=2))))
    with pytest.raises(RuntimeDiagnostic, match="Repeat count"):
        p.state_at(s, 0)


def test_captured_revision_workspace_edits_and_returned_states_are_independent():
    p, s = setup()
    install(s, script(b("set_x", value=b("mod", a=103, b=100))))
    evaluator = p.evaluator()
    original = evaluator.evaluate(0)
    x = original.sprites.pop(s.id).x
    assert evaluator.evaluate(0).sprites[s.id].x == x
    s.program.stacks[0].x += 200
    assert p.state_at(s, 0).x == x
    s.program.stacks[0].commands[0].inputs["value"] = 77
    assert evaluator.evaluate(0).sprites[s.id].x == x
    assert p.state_at(s, 0).x == 77


def test_malformed_nested_payloads_rejected_before_png_decode(tmp_path, monkeypatch):
    import zipfile
    import fivegraft.project_io as io
    p, s = setup()
    expr = b("add", a=b("get", property="x position"), b=2)
    install(s, script(b("set_x", value=expr)))
    path = tmp_path / "bad.5graft"
    save_project(path, p)
    with zipfile.ZipFile(path) as archive:
        members = {n: archive.read(n) for n in archive.namelist()}
    manifest = json.loads(members["manifest.json"])
    def decode(*args):
        pytest.fail("Malformed code must fail before decoding PNGs")
    monkeypatch.setattr(io, "_decode_rgba_png", decode)
    def unknown(p):
        p["stacks"][0]["commands"][0]["kind"] = "unknown"
    def duplicate(p):
        p["stacks"][0]["commands"][0]["inputs"]["value"]["id"] = p["stacks"][0]["id"]
    def invalid_type(p):
        p["stacks"][0]["commands"][0]["inputs"]["value"] = b("compare", value_0=1, value_1=1, operator_0='=')
        from fivegraft.code import command_payload
        p["stacks"][0]["commands"][0]["inputs"]["value"] = command_payload(p["stacks"][0]["commands"][0]["inputs"]["value"])
    def removed_definitions(p):
        p["definitions"] = []
    def removed_message_event(p):
        p["stacks"][0]["event"]["message_id"] = "old_message"
    for mutation in (unknown, duplicate, invalid_type, removed_definitions, removed_message_event):
        altered = deepcopy(manifest)
        mutation(altered["visual_tracks"][0]["program"])
        with zipfile.ZipFile(path, "w") as archive:
            for name, payload in members.items():
                archive.writestr(name, json.dumps(altered).encode() if name == "manifest.json" else payload)
        with pytest.raises(io.ProjectFormatError):
            load_project(path)


@pytest.mark.parametrize("curve, direction", [("linear", "in"), ("back", "in out"), ("elastic", "out")])
def test_mp4_preencoding_frames_match_tween_preview(monkeypatch, tmp_path, curve, direction):
    from fivegraft.timeline_export import save_timeline_mp4
    p, s = setup()
    install(s, script(b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id),
                      b("go_to", mode="tween", ticks=10, x=10, y=0, curve=curve, easing=direction)))
    frames = []
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames", lambda path, w, h, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    save_timeline_mp4(tmp_path / "out.mp4", p)
    assert frames == [bytes(p.composite(t).pixels) for t in range(p.duration_ticks)]


def test_every_registry_node_roundtrips(tmp_path):
    from fivegraft.block_registry import REPORTERS
    p, s = setup()
    refs = {"costume_id": s.active_costume_id}
    statements, detached = [], []
    for kind, definition in BLOCKS.items():
        if kind in ("event", "custom_define", "custom_call", "custom_reporter", "custom_argument", "custom_boolean", "return"):
            continue
        node = b(kind, **{i.name: refs[i.name] for i in definition.inputs if i.name in refs})
        if kind in REPORTERS:
            detached.append(CodeStack(new_id(), commands=[node]))
        else:
            statements.append(node)
    install(s, script(*statements), *detached)
    path = tmp_path / "all-blocks.5graft"
    save_project(path, p)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == s.program.content()


def test_empty_nested_loops_repeat_count_captured_once_and_text_equality():
    p, s = setup()
    loop = b("repeat", count=b("get", property="y position"))
    loop.bodies["body"] = [b("set_y", value=100), b("repeat", count=2), b("change_x", value=1)]
    install(s, script(b("set_y", value=2), loop, b("set_y", value=9)))
    assert p.state_at(s, 2).x == 1
    assert p.state_at(s, 5).x == 2
    assert p.state_at(s, 6).y == 9
    assert equal("10", 10) and not equal("Cat", "cat")
    assert rounded(-0.5) == -1 and rounded(0.5) == 1


def test_wait_until_matches_selected_mp4_frames(monkeypatch, tmp_path):
    from fivegraft.media_io import save_mp4
    p, s = setup()
    install(s, script(b("graphics", mode="hide")),
            script(b("wait_until", condition=b("compare", value_0=b("get", property="x position"), value_1=1, operator_0='=')),
                      b("graphics", mode="show"), b("switch_costume", costume_id=s.active_costume_id)),
            script(b("set_x", value=1), tick=5))
    frames = []
    monkeypatch.setattr("fivegraft.media_io._save_mp4_frames", lambda path, w, h, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    save_mp4(tmp_path / "out.mp4", s, project=p)
    assert frames == [b"\0\0\0\0"] * 6 + [bytes(s.active_costume.drawing.pixels)] * 14


@pytest.mark.parametrize("effect, amount, changed, expected", [
    ("color", 300.5, -20, 280.5), ("brightness", -150, 25.5, -74.5), ("opacity", 150, -20.5, 79.5),
])
def test_get_graphics_effects_follow_set_change_reset_and_sprite_ownership(effect, amount, changed, expected, tmp_path):
    p, s = setup()
    install(s, script(b("set_x", value=b("get", property=effect)),
                      b("graphics", effect=effect, value=amount),
                      b("graphics", mode="change", effect=effect, value=changed),
                      b("wait", ticks=2), b("set_x", value=b("get", property=effect)),
                      b("wait", ticks=2), b("graphics", mode="reset"),
                      b("set_y", value=b("get", property=effect))))
    other = Sprite(new_id(), "Other", 1, 1)
    install(other, script(b("set_x", value=b("get", property=effect)), tick=2))
    p.add_visual_track(SpriteTrack(new_id(), "Other", other))
    path = tmp_path / "get-effects.5graft"
    save_project(path, p)
    p = load_project(path)
    for evaluator in (ProjectEvaluator(p), ProjectEvaluator(p, reference=True)):
        for tick in (4, 0, 2, 3, 4, 19):
            states = evaluator.evaluate(tick).sprites
            assert states[s.id].x == (expected if tick >= 2 else 0)
            assert states[s.id].y == 0
            assert getattr(states[s.id], effect + "_effect") == (0 if tick >= 4 else expected)
            assert states[other.id].x == 0


def test_tick_uses_execution_time_through_waits_conditions_and_seeking(tmp_path):
    p, s = setup()
    install(s, script(b("set_x", value=b("tick")), b("wait", ticks=5),
                      b("set_y", value=b("tick")),
                      b("wait_until", condition=b("compare", value_0=b("tick"),
                                                   operator_0="≥", value_1=12)),
                      b("set_x", value=b("tick"))))
    other = Sprite(new_id(), "Other", 1, 1)
    install(other, script(b("set_x", value=b("tick")), tick=12))
    p.add_visual_track(SpriteTrack(new_id(), "Other", other))
    path = tmp_path / "get-tick.5graft"
    save_project(path, p)
    p = load_project(path)
    for evaluator in (ProjectEvaluator(p), ProjectEvaluator(p, reference=True)):
        for tick in (19, 0, 5, 11, 12, 4, 19):
            states = evaluator.evaluate(tick).sprites
            assert states[s.id].x == states[other.id].x == (12 if tick >= 12 else 0)
            assert states[s.id].y == (5 if tick >= 5 else 0)
