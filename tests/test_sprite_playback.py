from script_helpers import script_sound
from fractions import Fraction
from io import BytesIO
import json
import zipfile

from PIL import Image
import pytest

from fivegraft.animation import AudioClip, Costume, Sprite
from fivegraft.code import (CodeStack, EventHat, Program,
                            SpriteState, Block, evaluate_sprite,
                            MAX_COMMANDS, MAX_PROJECT_TICK, TICKS_PER_SECOND, new_id)
from fivegraft.model import PixelDocument
from fivegraft.media_io import import_mp4_timing, save_mp4
from fivegraft.png_io import PngError, load_png
from fivegraft.project import Project
from fivegraft.project_io import SCHEMA_VERSION, ProjectFormatError, load_project, save_project
from fivegraft.timeline_export import save_timeline_mp4


def attach(sprite, commands, tick=0):
    stack = CodeStack(new_id(), event=EventHat(new_id(), tick), commands=commands)
    sprite.program.stacks.append(stack)
    sprite.program.execution_order.append(stack.id)
    return stack


def example():
    project = Project.create(width=2, height=1)
    project.set_duration_ticks(120)
    sprite = project.active_track.sprite
    idle = sprite.active_costume
    idle.name = "Idle"
    idle.drawing.set_pixel(0, 0, (255, 0, 0, 255))
    blink = sprite.add_costume()
    blink.name = "Blink"
    blink.drawing.set_pixel(0, 0, (0, 0, 255, 255))
    attach(sprite, [Block(new_id(), "switch_costume", {"costume_id": idle.id}), Block(new_id(), "wait", {"ticks": 30}),
                    Block(new_id(), "switch_costume", {"costume_id": blink.id}), Block(new_id(), "wait", {"ticks": 10}),
                    Block(new_id(), "graphics", {"mode": "hide", "effect": "color", "value": 0}), Block(new_id(), "wait", {"ticks": 20}),
                    Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0}), Block(new_id(), "wait", {"ticks": 60})])
    appearance = attach(sprite, [Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0})])
    appearance.x = 350
    return project


def test_execution_cache_ignores_layout_and_disconnected_code_but_tracks_connections():
    from fivegraft.code import make_block
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    stack = attach(sprite, [Block(new_id(), "set_x", {"value": 7})])
    project.mark_saved()
    evaluator = project.evaluator()
    timeline = project.timeline_data()
    stack.x += 100
    stack.y -= 50
    assert project.dirty
    assert project.evaluator() is evaluator
    detached = CodeStack(new_id(), commands=[make_block("set_x", value=123)])
    sprite.program.stacks.append(detached)
    sprite.program.execution_order.append(detached.id)
    project.validate()
    assert project.evaluator() is evaluator
    assert project.timeline_data() is timeline
    assert project.state_at(sprite, 0).x == project.evaluator(fresh=True).evaluate(0).sprites[sprite.id].x == 7
    detached.event = EventHat(new_id(), 0)
    assert project.evaluator() is not evaluator
    assert project.state_at(sprite, 0).x == 123
    sprite.program.execution_order.reverse()
    assert project.state_at(sprite, 0).x == 7
    sprite.program.execution_order.reverse()
    detached.event.tick = 2
    assert project.state_at(sprite, 0).x == 7
    assert project.state_at(sprite, 2).x == 123
    detached.event = None
    assert project.state_at(sprite, 2).x == 7


def test_execution_cache_tracks_nested_inputs_and_bodies():
    from fivegraft.code import make_block
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    expression = make_block("add", a=1, b=2)
    repeat = make_block("repeat", count=2)
    repeat.bodies["body"] = [make_block("change_x", value=expression)]
    attach(sprite, [repeat])
    assert project.state_at(sprite, 1).x == 6
    expression.inputs["a"] = 5
    assert project.state_at(sprite, 1).x == 14
    repeat.bodies["body"].append(make_block("set_y", value=9))
    assert project.state_at(sprite, 1).y == 9


def test_example_forward_reverse_direct_seek_spans_and_exports(tmp_path, monkeypatch):
    project = example()
    sprite = project.active_track.sprite
    assert TICKS_PER_SECOND == 120 and project.duration_ticks == 120
    expected = [(255, 0, 0, 255)] * 30 + [(0, 0, 255, 255)] * 10 + [(0, 0, 0, 0)] * 20 + [(0, 0, 255, 255)] * 60
    for ticks in (range(120), reversed(range(120)), [80, 40, 0, 60, 30, 29, 119]):
        for tick in ticks:
            assert project.composite(tick).pixel(0, 0) == expected[tick]
    assert project.active_track.spans(120) == [
        (0, 30, sprite.costumes[0].id, True), (30, 40, sprite.costumes[1].id, True),
        (40, 60, sprite.costumes[1].id, False), (60, 120, sprite.costumes[1].id, True)]
    frames = []
    def capture(path, width, height, fps, count, drawings, *args, **kwargs):
        frames.extend(d.pixel(0, 0) for d in drawings)
    monkeypatch.setattr("fivegraft.media_io._save_mp4_frames", capture)
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames", capture)
    save_timeline_mp4(tmp_path / "project.mp4", project)
    save_mp4(tmp_path / "sprite.mp4", sprite, duration_ticks=120)
    assert frames == expected * 2
    before = [evaluate_sprite(sprite, t) for t in range(120)]
    sprite.move_costume(sprite.costumes[1].id, -1)
    sprite.rename_costume(sprite.costumes[0].id, "Renamed")
    sprite.add_costume(duplicate=True)
    assert project.duration_ticks == 120
    assert [evaluate_sprite(sprite, t) for t in range(120)] == before


@pytest.mark.parametrize("wait,following,expected", [(0, False, 1), (30, False, 30),
                                                      (30, True, 31), (0, True, 1)])
def test_final_wait_and_instantaneous_action_boundaries(wait, following, expected):
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    commands = [Block(new_id(), "switch_costume", {"costume_id": sprite.active_costume_id}), Block(new_id(), "wait", {"ticks": wait})]
    if following:
        commands.append(Block(new_id(), "graphics", {"mode": "hide", "effect": "color", "value": 0}))
    attach(sprite, commands)
    project.validate()
    assert project.active_track.duration_ticks == expected
    assert project.duration_ticks == 600


def test_waits_only_delay_their_stack_and_saved_order_resolves_resumed_actions():
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    first, second = sprite.active_costume, sprite.add_costume()
    a = attach(sprite, [Block(new_id(), "switch_costume", {"costume_id": first.id}), Block(new_id(), "wait", {"ticks": 30}),
                        Block(new_id(), "switch_costume", {"costume_id": first.id}), Block(new_id(), "set_x", {"value": 5})])
    b = attach(sprite, [Block(new_id(), "switch_costume", {"costume_id": second.id}), Block(new_id(), "set_x", {"value": 9})], tick=30)
    attach(sprite, [Block(new_id(), "graphics", {"mode": "hide", "effect": "color", "value": 0}), Block(new_id(), "wait", {"ticks": 5}),
                    Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0})], tick=10)
    assert evaluate_sprite(sprite, 12) == SpriteState(0, 0, first.id, False)
    assert evaluate_sprite(sprite, 15).visible
    assert evaluate_sprite(sprite, 30) == SpriteState(9, 0, second.id, True)
    a.x, a.y, b.x, b.y = 600, -40, 0, 900
    sprite.program.stacks.reverse()
    assert evaluate_sprite(sprite, 30) == SpriteState(9, 0, second.id, True)
    sprite.program.execution_order[:2] = [b.id, a.id]
    assert evaluate_sprite(sprite, 30) == SpriteState(5, 0, first.id, True)


def test_show_before_selection_and_switch_while_hidden_preserve_other_properties():
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing.set_pixel(0, 0, (1, 2, 3, 255))
    attach(sprite, [Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0}), Block(new_id(), "wait", {"ticks": 2}),
                    Block(new_id(), "graphics", {"mode": "hide", "effect": "color", "value": 0}), Block(new_id(), "switch_costume", {"costume_id": sprite.active_costume_id}),
                    Block(new_id(), "change_y", {"value": 7}), Block(new_id(), "wait", {"ticks": 0}),
                    Block(new_id(), "wait", {"ticks": 3}), Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0})])
    assert project.active_track.costume_at_tick(0) is sprite.costumes[0]
    assert evaluate_sprite(sprite, 2) == SpriteState(0, 7, sprite.active_costume_id, False)
    assert project.active_track.costume_at_tick(4) is None
    assert evaluate_sprite(sprite, 5) == SpriteState(0, 7, sprite.active_costume_id, True)
    assert project.active_track.duration_ticks == 6
    assert project.duration_ticks == 600


def test_empty_detached_disabled_zero_audio_and_long_wait_ranges():
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    attach(sprite, [], MAX_PROJECT_TICK - 1)
    detached = CodeStack(new_id(), commands=[Block(new_id(), "wait", {"ticks": MAX_PROJECT_TICK})])
    sprite.program.stacks.append(detached)
    sprite.program.execution_order.append(detached.id)
    audio = AudioClip(new_id(), "audio/wav", b"x", 1, 1)
    project.add_sound(sprite, audio)
    assert project.duration_ticks == 600
    stack = attach(sprite, [Block(new_id(), "wait", {"ticks": MAX_PROJECT_TICK})])
    project.active_track.enabled = False
    project.validate()
    assert project.duration_ticks == 600
    project.set_duration_ticks(MAX_PROJECT_TICK)
    assert len(sprite.program.schedule().actions) == 0
    assert project.active_track.spans(project.duration_ticks) == [
        (0, MAX_PROJECT_TICK, sprite.costumes[0].id, True)]
    stack.commands[0].inputs["ticks"] = 1
    audio.trim_ms = 0
    script_sound(project, AudioClip(new_id(), "audio/wav", b"x", 1), start=500)
    assert project.sound_schedule()[0].duration_ticks == 1
    assert project.duration_ticks == MAX_PROJECT_TICK
    audio.enabled = False
    assert project.duration_ticks == MAX_PROJECT_TICK


@pytest.mark.parametrize("value", [-1, 0.5, "invalid", None, MAX_PROJECT_TICK + 1])
def test_wait_operand_validation(value):
    sprite = Sprite(new_id(), "Test", 1, 1)
    attach(sprite, [Block(new_id(), "wait", {"ticks": value})])
    with pytest.raises(ValueError):
        sprite.validate()


@pytest.mark.parametrize("commands,tick", [([Block("w", "wait", {"ticks": 2})], MAX_PROJECT_TICK - 1),
                                           ([Block("w", "wait", {"ticks": MAX_PROJECT_TICK}), Block("h", "graphics", {"mode": "hide", "effect": "color", "value": 0})], 0)])
def test_cumulative_tick_overflow(commands, tick):
    sprite = Sprite(new_id(), "Test", 1, 1)
    attach(sprite, commands, tick)
    with pytest.raises(ValueError, match="Cumulative"):
        sprite.validate()


def test_duplicate_retargets_all_references_and_referenced_deletion_is_atomic():
    project = example()
    source = project.active_track.sprite
    unused = source.add_costume()
    detached = CodeStack(new_id(), commands=[Block(new_id(), "switch_costume", {"costume_id": unused.id})])
    source.program.stacks.append(detached)
    source.program.execution_order.append(detached.id)
    before = project._content()
    with pytest.raises(ValueError, match=detached.commands[0].id):
        source.delete_costume(unused.id)
    assert before == project._content()
    copied = project.duplicate_sprite(project.active_track.id).sprite
    ids = {c.id for c in copied.costumes}
    assert ids.isdisjoint(c.id for c in source.costumes)
    assert all(c.inputs["costume_id"] in ids for s in copied.program.stacks for c in s.commands if c.kind == "switch_costume")
    copied.costumes[0].drawing.set_pixel(0, 0, (7, 8, 9, 0))
    assert source.costumes[0].drawing.pixel(0, 0) == (255, 0, 0, 255)
    unused2 = source.add_costume()
    source.delete_costume(unused2.id)
    project.validate()


def test_schema_roundtrip_keeps_every_identity_selection_and_derived_state(tmp_path):
    project = example()
    copy = project.duplicate_sprite(project.active_track.id)
    project.visual_tracks[0].sprite.active_costume_id = project.visual_tracks[0].sprite.costumes[0].id
    copy.sprite.active_costume_id = copy.sprite.costumes[1].id
    project.playhead_tick = 80
    path = tmp_path / "code.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded._content() == project._content()
    assert [t.sprite.active_costume_id for t in loaded.visual_tracks] == [t.sprite.active_costume_id for t in project.visual_tracks]
    for tick in (80, 0, 30, 40, 60, 119):
        assert loaded.composite(tick).pixels == project.composite(tick).pixels
    checkpoint = loaded.snapshot()
    loaded.active_track.sprite.program.stacks[0].commands[-1].inputs["ticks"] = 80
    assert loaded.active_track.duration_ticks == 140 and loaded.dirty
    assert loaded.duration_ticks == 120
    loaded.restore(checkpoint)
    assert loaded.duration_ticks == 120 and not loaded.dirty
    with zipfile.ZipFile(path) as archive:
        data = json.loads(archive.read("manifest.json"))
    assert data["schema_version"] == SCHEMA_VERSION
    assert "definitions" not in data
    for track in data["visual_tracks"]:
        assert "definitions" not in track["program"]
        for stack in track["program"]["stacks"]:
            if stack["event"] is not None:
                assert set(stack["event"]) == {"id", "tick", "mode", "broadcast"}
    assert data["duration_ticks"] == 120 and "tick_rate" not in data
    assert all(not {"fps", "loop", "start_tick"} & row.keys() for row in data["visual_tracks"])
    assert all(set(c) == {"id", "name", "path"} for row in data["visual_tracks"] for c in row["costumes"])


def test_long_import_and_resource_limits(tmp_path):
    large = Sprite(new_id(), "4096 images", 1, 1,
                   costumes=[Costume(new_id(), PixelDocument(1, 1), f"Costume {i}") for i in range(4096)])
    import_mp4_timing(large, 1, Fraction(4096, 120))
    assert len(list(large.program.nodes())) == 6
    project = Project.create(width=1, height=1)
    project.active_track.sprite = large
    project.execution_order = [large.id]
    save_project(tmp_path / "large.5graft", project)
    loaded = load_project(tmp_path / "large.5graft")
    assert evaluate_sprite(loaded.active_track.sprite, 4095).costume_id == large.costumes[-1].id
    assert not evaluate_sprite(loaded.active_track.sprite, 4096).visible
    assert loaded.duration_ticks == 600
    large.program.stacks[0].commands = [Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0}) for _ in range(MAX_COMMANDS + 1)]
    with pytest.raises(ValueError, match="8193"):
        large.validate()


def test_png_import_and_archive_reject_animated_costume_assets(tmp_path):
    buffer = BytesIO()
    Image.new("RGBA", (1, 1), "red").save(buffer, "PNG", save_all=True,
                                         append_images=[Image.new("RGBA", (1, 1), "blue")], duration=100)
    png = tmp_path / "animated.png"
    png.write_bytes(buffer.getvalue())
    with pytest.raises(PngError, match="Animated"):
        load_png(png)
    project = Project.create(width=1, height=1)
    path = tmp_path / "invalid.5graft"
    save_project(path, project)
    with zipfile.ZipFile(path) as archive:
        members = {n: archive.read(n) for n in archive.namelist()}
    members[next(n for n in members if n.endswith(".png"))] = buffer.getvalue()
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    with pytest.raises(ProjectFormatError, match="one 8-bit"):
        load_project(path)
