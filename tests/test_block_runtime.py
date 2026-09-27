from copy import deepcopy
import json

import pytest

from fivegraft.animation import Sprite
from fivegraft.block_registry import BLOCKS
from fivegraft.code import (Block, CodeStack, EventHat, Program, make_block as b, new_id,
                            translate_path, MAX_DEPTH, MotionCommand, WaitCommand, add_conditional_branch)
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import save_project, load_project
from fivegraft.runtime import ProjectEvaluator, RuntimeDiagnostic, EvaluationCancelled, pixel_position
from fivegraft.values import DataDefinition, rounded, equal


def script(*nodes, tick=0, message=None):
    return CodeStack(new_id(), event=EventHat(new_id(), tick, message), commands=list(nodes))


def install(sprite, *stacks):
    sprite.program = Program(list(stacks), [s.id for s in stacks], sprite.program.definitions)


def setup():
    p = Project.create(width=32, height=16)
    p.active_track.sprite.resize_canvas(1, 1)
    p.active_document.set_pixel(0, 0, (1, 2, 3, 255))
    p.set_duration_ticks(20)
    return p, p.active_track.sprite


def test_loops_waits_conditions_atomic_go_to_and_replay():
    p, s = setup()
    repeat = b("repeat", count=3)
    repeat.bodies["body"] = [b("change_x", value=2), b("wait", ticks=2)]
    install(s, script(repeat, b("go_to", x=b("y_position"), y=b("x_position"))))
    evaluator = p.evaluator()
    expected = [(2, 0)] * 3 + [(4, 0)] * 3 + [(6, 0)] * 3 + [(0, 6)] * 11
    sequential = [evaluator.evaluate(t).sprites[s.id] for t in range(20)]
    assert [(v.x, v.y) for v in sequential] == expected
    for tick in (19, 0, 8, 3, 12, 3):
        assert evaluator.evaluate(tick).sprites[s.id] == sequential[tick]
        assert ProjectEvaluator(p).evaluate(tick).sprites[s.id] == sequential[tick]
    assert s.x == 0 and p.duration_ticks == 20


def test_repeat_until_if_else_and_immediate_wait_until():
    p, s = setup()
    loop = b("repeat_until", condition=b("greater", a=b("x_position"), b=2))
    loop.bodies["body"] = [b("change_x", value=1)]
    branch = b("if_else", condition=b("equals", a=b("x_position"), b=3))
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
    branch.inputs["condition_1"] = b("equals", a=b("divide", a=1, b=0), b=1)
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


def test_glide_fractional_pixels_competing_writes_and_exact_finish():
    p, s = setup()
    install(s, script(b("glide", ticks=4, x=6, y=-6), b("change_y", value=1)),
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


def test_expression_paths_and_crop_are_rejected_atomically():
    p, s = setup()
    install(s, script(b("switch_costume", costume_id=s.active_costume_id),
                      b("set_x", value=b("add", a=b("x_position"), b=10))))
    before = p._content()
    with pytest.raises(ValueError, match="expression-driven"):
        translate_path(s, 1, 0)
    with pytest.raises(ValueError, match="expression-driven"):
        p.crop_to_content()
    assert p._content() == before


def test_messages_shared_data_disabled_rows_and_execution_order():
    p, s = setup()
    other = Sprite(new_id(), "Other", 1, 1)
    t = SpriteTrack(new_id(), "Other", other, enabled=False)
    p.add_visual_track(t)
    shared = DataDefinition(new_id(), "shared", initial=0)
    message = DataDefinition(new_id(), "go", "message", "")
    p.definitions = [shared, message]
    install(s, script(b("broadcast_wait", message_id=message.id),
                      b("set_x", value=b("variable", variable_id=shared.id))))
    install(other, script(b("wait", ticks=2), b("set_variable", variable_id=shared.id, value=8), message=message.id))
    assert p.state_at(s, 1).x == 0
    assert p.state_at(s, 2).x == 8
    p.move_visual_track(t.id, 0)
    assert p.state_at(s, 2).x == 8
    assert shared.initial == 0
    assert p.evaluator().evaluate(3).data[shared.id] == 8


def test_broadcast_fifo_no_listeners_nested_and_forever_receiver():
    p, s = setup()
    outer = DataDefinition(new_id(), "outer", "message", "")
    inner = DataDefinition(new_id(), "inner", "message", "")
    p.definitions = [outer, inner]
    install(s, script(b("broadcast", message_id=outer.id), b("set_x", value=1)),
            script(b("broadcast_wait", message_id=inner.id), b("change_x", value=10), message=outer.id),
            script(b("wait", ticks=2), b("change_x", value=2), message=inner.id))
    assert p.state_at(s, 0).x == 1
    assert p.state_at(s, 2).x == 13
    s.program.stacks[0].commands[0].kind = "broadcast_wait"
    s.program.stacks[2].commands = [b("forever")]
    assert p.state_at(s, 19).x == 0
    s.program.stacks = s.program.stacks[:1]
    s.program.execution_order = [s.program.stacks[0].id]
    assert p.state_at(s, 0).x == 1


def test_wait_until_observes_later_write_next_tick():
    p, s = setup()
    d = DataDefinition(new_id(), "ready", initial=False)
    p.definitions = [d]
    install(s, script(b("wait_until", condition=b("variable", variable_id=d.id)), b("set_x", value=4)),
            script(b("set_variable", variable_id=d.id, value=True)))
    assert p.state_at(s, 0).x == 0
    assert p.state_at(s, 1).x == 4


def test_lists_random_and_saved_initial_values_roundtrip_duplicate(tmp_path):
    p, s = setup()
    data = DataDefinition(new_id(), "samples", "list", [9])
    local = DataDefinition(new_id(), "local", initial=0)
    s.program.definitions = [local, data]
    loop = b("repeat", count=10)
    loop.bodies["body"] = [b("list_add", list_id=data.id, value=b("random", a=8, b=1)),
                           b("set_variable", variable_id=local.id, value=b("list_length", list_id=data.id))]
    install(s, script(loop, b("list_insert", list_id=data.id, index=1, value="first"),
                      b("list_replace", list_id=data.id, index=2, value="9"),
                      b("list_delete", list_id=data.id, index=99),
                      b("set_x", value=b("list_index", list_id=data.id, value=9)),
                      b("set_y", value=b("list_item", list_id=data.id, index=3))))
    p.validate()
    expected = p.evaluator().evaluate(19)
    assert expected.sprites[s.id].x == 2
    assert all(1 <= v <= 8 for v in expected.data[data.id][2:])
    assert p.evaluator().evaluate(4).data[local.id] == 6
    assert p.evaluator().evaluate(19) == expected
    path = tmp_path / "nested.5graft"
    save_project(path, p)
    loaded = load_project(path)
    assert loaded.evaluator().evaluate(19) == expected
    assert not loaded.dirty
    copy = loaded.duplicate_sprite(loaded.active_track.id).sprite
    assert {d.id for d in copy.program.definitions}.isdisjoint({local.id, data.id})
    assert copy.program.definitions[1].initial == [9]
    loaded.validate()


@pytest.mark.parametrize("expr, expected", [
    (b("mod", a=-7, b=3), 2), (b("mod", a=7, b=-3), -2),
    (b("round", value=-2.5), -3), (b("math", function="sqrt", value=9), 3),
    (b("math", function="sin", value=90), 1), (b("math", function="log", value=100), 2),
    (b("divide", a="6", b=2), 3), (b("stage_width"), 32),
])
def test_reporter_values(expr, expected):
    p, s = setup()
    install(s, script(b("set_x", value=deepcopy(expr))))
    assert p.state_at(s, 0).x == expected


@pytest.mark.parametrize("expr", [b("divide", a=1, b=0), b("mod", a=1, b=0),
    b("math", function="sqrt", value=-1), b("math", function="ln", value=0),
    b("math", function="exp", value=10000), b("math", function="tan", value=90)])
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
    install(s, script(MotionCommand(new_id(), "set_x", 4), WaitCommand(new_id(), 2),
                      MotionCommand(new_id(), "change_y", 3)),
            script(MotionCommand(new_id(), "set_y", 12), tick=2))
    fast, slow = ProjectEvaluator(p), ProjectEvaluator(p, reference=True)
    for tick in (0, 1, 2, 10, 1, 2):
        assert fast.evaluate(tick) == slow.evaluate(tick)


def test_empty_forever_cancellation_long_wait_and_checkpoint_bounds():
    p, s = setup()
    p.set_duration_ticks(2_000_000_000)
    install(s, script(b("wait", ticks=1_900_000_000), b("set_x", value=2)))
    ev = p.evaluator()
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


def test_message_storm_limit_is_deterministic():
    p, s = setup()
    d = DataDefinition(new_id(), "again", "message", "")
    p.definitions = [d]
    install(s, script(b("broadcast_wait", message_id=d.id)),
            script(b("broadcast_wait", message_id=d.id), message=d.id))
    for _ in range(2):
        with pytest.raises(RuntimeDiagnostic, match="invocation limit"):
            p.state_at(s, 0)


def test_recursive_validation_and_costume_references():
    p, s = setup()
    root = b("repeat", count=1)
    root.bodies["body"] = [b("switch_costume", costume_id=s.active_costume_id)]
    install(s, script(root))
    p.validate()
    assert s.program.costume_references(s.active_costume_id) == [root.bodies["body"][0].id]
    assert Program.from_payload(s.program.payload()).content() == s.program.content()
    root.bodies["body"] = [b("x_position")]
    with pytest.raises(ValueError, match="body"):
        p.validate()
    current = root
    for _ in range(MAX_DEPTH + 1):
        child = b("repeat", count=1)
        current.bodies["body"] = [child]
        current = child
    with pytest.raises(ValueError, match="nesting"):
        Program.from_payload(s.program.payload())


def test_glide_apng_matches_preview_and_preserves_destination_on_failure(tmp_path):
    from PIL import Image
    from fivegraft.timeline_export import save_timeline_apng
    p, s = setup()
    p.set_duration_ticks(6)
    install(s, script(b("switch_costume", costume_id=s.active_costume_id), b("glide", ticks=4, x=4, y=0)))
    path = tmp_path / "output.png"
    save_timeline_apng(path, p)
    decoded = []
    with Image.open(path) as image:
        for i in range(image.n_frames):
            image.seek(i)
            decoded.extend([image.convert("RGBA").tobytes()] * round(image.info["duration"] * 120 / 1000))
    assert decoded == [bytes(p.composite(t).pixels) for t in range(6)]
    before = path.read_bytes()
    s.program.stacks[0].commands.append(b("set_x", value=b("divide", a=1, b=0)))
    with pytest.raises(RuntimeDiagnostic):
        save_timeline_apng(path, p)
    assert path.read_bytes() == before


def test_selected_row_exports_evaluate_other_disabled_sprites(tmp_path):
    from PIL import Image
    from fivegraft.animation_io import save_apng
    p, s = setup()
    message = DataDefinition(new_id(), "appear", "message", "")
    p.definitions = [message]
    other = Sprite(new_id(), "sender", 1, 1)
    p.add_visual_track(SpriteTrack(new_id(), "sender", other, False))
    install(other, script(b("broadcast", message_id=message.id), tick=3))
    install(s, script(b("switch_costume", costume_id=s.active_costume_id), message=message.id))
    path = tmp_path / "row.png"
    save_apng(path, s, project=p, duration_ticks=20)
    with Image.open(path) as image:
        assert image.n_frames == 2
        assert round(image.info["duration"] * 120 / 1000) == 3
        image.seek(1)
        assert image.convert("RGBA").getpixel((0, 0)) == (1, 2, 3, 255)


def test_local_scope_foreign_references_and_shared_duplication():
    p, s = setup()
    local = DataDefinition(new_id(), "local", initial=1)
    shared = DataDefinition(new_id(), "shared", initial=2)
    p.definitions = [shared]
    s.program.definitions = [local]
    install(s, script(b("set_x", value=b("variable", variable_id=local.id)),
                      b("set_y", value=b("variable", variable_id=shared.id))))
    copy = p.duplicate_sprite(p.active_track.id).sprite
    assert p.state_at(copy, 0).x == 1 and p.state_at(copy, 0).y == 2
    p.validate()
    copy.program.stacks[0].commands[0].inputs["value"].inputs["variable_id"] = local.id
    with pytest.raises(ValueError, match="missing variable"):
        p.validate()


def test_list_index_limits_and_domain_failures():
    p, s = setup()
    d = DataDefinition(new_id(), "items", "list", ["a", "b"])
    p.definitions = [d]
    install(s, script(b("list_insert", list_id=d.id, index=3, value="c"),
                      b("list_replace", list_id=d.id, index=0, value="no"),
                      b("list_delete", list_id=d.id, index=-1),
                      b("set_variable", variable_id="dummy", value=0)))
    s.program.stacks[0].commands.pop()
    assert p.evaluator().evaluate(0).data[d.id] == ["a", "b", "c"]
    s.program.stacks[0].commands.append(b("list_delete", list_id=d.id, index=1.5))
    with pytest.raises(RuntimeDiagnostic, match="List index"):
        p.state_at(s, 0)
    d.initial = [0] * 10000
    install(s, script(b("list_add", list_id=d.id, value=1)))
    with pytest.raises(RuntimeDiagnostic, match="10000"):
        p.state_at(s, 0)
    assert len(d.initial) == 10000
    install(s, script(b("list_clear", list_id=d.id)))
    assert p.evaluator().evaluate(0).data[d.id] == []


def test_zero_repeat_zero_glide_zero_wait_and_costume_name():
    p, s = setup()
    d = DataDefinition(new_id(), "name", initial="")
    p.definitions = [d]
    repeat = b("repeat", count=0)
    repeat.bodies["body"] = [b("set_x", value=999)]
    install(s, script(repeat, b("glide", ticks=0, x=3, y=4), b("wait", ticks=0),
                      b("set_variable", variable_id=d.id, value=b("costume_name"))))
    assert p.evaluator().evaluate(0).data[d.id] == ""
    assert pixel_position(p.state_at(s, 0)) == (3, 4)
    s.program.stacks[0].commands.insert(0, b("switch_costume", costume_id=s.active_costume_id))
    assert p.evaluator().evaluate(0).data[d.id] == s.active_costume.name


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


def test_captured_revision_workspace_edits_and_returned_data_are_independent():
    p, s = setup()
    d = DataDefinition(new_id(), "list", "list", [1])
    p.definitions = [d]
    install(s, script(b("set_x", value=b("random", a=0, b=100))))
    evaluator = p.evaluator()
    original = evaluator.evaluate(0)
    original.data[d.id].append(2)
    assert evaluator.evaluate(0).data[d.id] == [1]
    x = original.sprites[s.id].x
    s.program.stacks[0].x += 200
    assert p.state_at(s, 0).x == x
    s.program.stacks[0].commands[0].inputs["value"] = 77
    assert evaluator.evaluate(0).sprites[s.id].x == x
    assert p.state_at(s, 0).x == 77


def test_malformed_nested_payloads_rejected_before_png_decode(tmp_path, monkeypatch):
    import zipfile
    import fivegraft.project_io as io
    p, s = setup()
    expr = b("add", a=b("x_position"), b=2)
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
        p["stacks"][0]["commands"][0]["inputs"]["value"] = b("equals", a=1, b=1)
        from fivegraft.code import command_payload
        p["stacks"][0]["commands"][0]["inputs"]["value"] = command_payload(p["stacks"][0]["commands"][0]["inputs"]["value"])
    for mutation in (unknown, duplicate, invalid_type):
        altered = deepcopy(manifest)
        mutation(altered["visual_tracks"][0]["program"])
        with zipfile.ZipFile(path, "w") as archive:
            for name, payload in members.items():
                archive.writestr(name, json.dumps(altered).encode() if name == "manifest.json" else payload)
        with pytest.raises(io.ProjectFormatError):
            load_project(path)


def test_mp4_preencoding_frames_match_glide_preview(monkeypatch, tmp_path):
    from fivegraft.timeline_export import save_timeline_mp4
    p, s = setup()
    install(s, script(b("switch_costume", costume_id=s.active_costume_id), b("glide", ticks=10, x=10, y=0)))
    frames = []
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames", lambda path, w, h, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    save_timeline_mp4(tmp_path / "out.mp4", p)
    assert frames == [bytes(p.composite(t).pixels) for t in range(p.duration_ticks)]


def test_every_registry_node_roundtrips_with_shared_and_local_references(tmp_path):
    from fivegraft.block_registry import REPORTERS
    p, s = setup()
    shared = [DataDefinition(new_id(), "v", initial=1), DataDefinition(new_id(), "list", "list", ["item"]),
              DataDefinition(new_id(), "message", "message", "")]
    p.definitions = shared
    refs = {d.kind + "_id": d.id for d in shared}
    refs["costume_id"] = s.active_costume_id
    statements, detached = [], []
    for kind, definition in BLOCKS.items():
        if kind in ("event", "receive"):
            continue
        node = b(kind, **{i.name: refs[i.name] for i in definition.inputs if i.name in refs})
        if kind in REPORTERS:
            detached.append(CodeStack(new_id(), commands=[node]))
        else:
            statements.append(node)
    install(s, script(*statements), script(message=refs["message_id"]), *detached)
    path = tmp_path / "all-blocks.5graft"
    save_project(path, p)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == s.program.content()
    assert loaded.definitions == shared


def test_empty_nested_loops_repeat_count_captured_once_and_text_equality():
    p, s = setup()
    d = DataDefinition(new_id(), "count", initial=2)
    p.definitions = [d]
    loop = b("repeat", count=b("variable", variable_id=d.id))
    loop.bodies["body"] = [b("set_variable", variable_id=d.id, value=100),
                           b("repeat", count=2), b("change_x", value=1)]
    install(s, script(loop, b("set_y", value=9)))
    assert p.state_at(s, 2).x == 1
    assert p.state_at(s, 5).x == 2
    assert p.state_at(s, 6).y == 9
    assert equal("10", 10) and not equal("Cat", "cat")
    assert rounded(-0.5) == -1 and rounded(0.5) == 1


def test_disabled_dependency_matches_selected_mp4_frames(monkeypatch, tmp_path):
    from fivegraft.media_io import save_mp4
    p, s = setup()
    ready = DataDefinition(new_id(), "ready", initial=False)
    p.definitions = [ready]
    sender = Sprite(new_id(), "sender", 1, 1)
    p.add_visual_track(SpriteTrack(new_id(), "sender", sender, False))
    install(sender, script(b("set_variable", variable_id=ready.id, value=True), tick=5))
    install(s, script(b("wait_until", condition=b("variable", variable_id=ready.id)),
                      b("switch_costume", costume_id=s.active_costume_id)))
    frames = []
    monkeypatch.setattr("fivegraft.media_io._save_mp4_frames", lambda path, w, h, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    save_mp4(tmp_path / "out.mp4", s, project=p)
    assert frames == [b"\0\0\0\0"] * 6 + [bytes(s.active_costume.drawing.pixels)] * 14
