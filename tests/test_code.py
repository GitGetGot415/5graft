from copy import deepcopy
import json
import zipfile

import pytest

from fivegraft.animation import ProjectAnimation, new_id
from fivegraft.code import (CodeStack, EventHat, MotionCommand, Program, evaluate_position,
                            translate_path, clamp_translation, MAX_POSITION, MIN_POSITION,
                            MAX_PROJECT_TICK, MAX_COMMANDS, MAX_STACKS)
from fivegraft.project import AnimationTrack, Project
from fivegraft.project_io import load_project, save_project, ProjectFormatError
from fivegraft.timeline_export import _visual_spans, save_timeline_mp4, save_timeline_apng


def stack(tick, *commands, x=30, y=30):
    return CodeStack(new_id(), x, y, None if tick is None else EventHat(new_id(), tick),
                     [MotionCommand(new_id(), kind, value) for kind, value in commands])


def program(*stacks):
    return Program(list(stacks), [s.id for s in stacks])


def moving_project():
    project = Project.create(width=100, height=60, animation_width=2, animation_height=2)
    animation = project.active_track.animation
    animation.x, animation.y = 10, 20
    animation.active_frame.duration_frames = 12
    animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
    animation.program = program(stack(0, ("change_x", 5)), stack(13, ("set_x", 40)),
                                stack(17, ("change_x", -3), ("change_y", -5)))
    return project


def test_reconstruction_same_tick_order_detached_and_outside_events():
    project = moving_project()
    animation = project.active_track.animation
    animation.program.stacks += [stack(None, ("set_x", 90)), stack(120, ("set_y", 50)),
                                 stack(17, ("change_x", 2))]
    animation.program.execution_order = [s.id for s in animation.program.stacks]
    animation.program.validate()
    original = project._content()
    for tick, expected in ((0, (15, 20)), (13, (40, 20)), (17, (39, 15)), (99, (39, 15)),
                           (3, (15, 20)), (17, (39, 15)), (120, (39, 50))):
        assert evaluate_position(animation, tick) == expected
    assert project.duration_ticks == 120
    assert original == project._content()
    # Explicit order wins over workspace/list order.
    animation.program.execution_order[2], animation.program.execution_order[-1] = (
        animation.program.execution_order[-1], animation.program.execution_order[2])
    animation.program.stacks[2].commands[0] = MotionCommand(new_id(), "set_x", 9)
    assert evaluate_position(animation, 17)[0] == 9


def test_visibility_composite_and_large_derived_positions():
    project = moving_project()
    track = project.active_track
    track.start_tick = 20
    assert project.composite(19).visible_bounds() is None
    assert project.composite(20).pixel(37, 15) == (255, 0, 0, 255)
    assert project.composite(140).visible_bounds() is None
    track.enabled = False
    assert project.composite(20).visible_bounds() is None
    track.enabled = True
    track.animation.program = program(stack(0, ("set_x", MAX_POSITION), ("change_x", MAX_POSITION)))
    assert evaluate_position(track, 20)[0] == 2 * MAX_POSITION
    assert project.composite(20).visible_bounds() is None


def test_translate_path_including_future_and_detached_targets_and_shared_limits():
    project = moving_project()
    a = project.active_track.animation
    a.program.stacks.append(stack(None, ("set_x", MAX_POSITION - 2), ("set_y", -8)))
    a.program.execution_order.append(a.program.stacks[-1].id)
    assert clamp_translation(a, 15, 10) == (2, 10)
    before = deepcopy(a)
    with pytest.raises(ValueError):
        translate_path(a, 15, 10)
    assert a.program == before.program and a.x == before.x
    translate_path(a, 2, 10)
    for tick in (0, 13, 17, 121):
        assert evaluate_position(a, tick) == tuple(v + d for v, d in zip(evaluate_position(before, tick), (2, 10)))
    assert a.program.stacks[-1].commands[0].value == MAX_POSITION
    assert a.program.stacks[-1].commands[1].value == 2
    assert a.program.stacks[0].commands[0].value == 5


def test_duplicate_timing_edits_and_history_keep_program_independent():
    project = moving_project()
    source = project.active_track
    checkpoint = project.snapshot()
    copy = project.duplicate_animation(source.id)
    assert not set(source.animation.program.ids()) & set(copy.animation.program.ids())
    assert copy.animation.program.event_ticks() == {0, 13, 17}
    copy.animation.program.stacks[0].commands[0].value = 33
    assert source.animation.program.stacks[0].commands[0].value == 5
    a = source.animation
    original = a.program.content()
    a.add_frame(duplicate=True)
    a.move_frame(a.active_frame_id, -1)
    a.set_frame_duration(a.active_frame_id, 5)
    a.delete_frame(a.active_frame_id)
    a.fps = 7
    project.set_start_tick(source.id, 32)
    assert a.program.content() == original
    project.restore(checkpoint)
    assert project.active_track.animation.program.content() == original


def test_crop_uses_motion_in_held_frame_and_translates_absolute_targets():
    project = moving_project()
    assert project.visible_bounds() == (15, 15, 40, 20)
    before = deepcopy(project.active_track.animation)
    assert project.crop_to_content()
    assert (project.width, project.height) == (26, 6)
    a = project.active_track.animation
    assert (a.x, a.y) == (-5, 5)
    for tick in (0, 13, 17):
        x, y = evaluate_position(before, tick)
        assert evaluate_position(a, tick) == (x - 15, y - 15)
        assert project.composite(tick).pixel(x - 15, y - 15)[3] == 255
    project.active_track.enabled = False
    assert project.visible_bounds() is None


def test_crop_coordinate_failure_is_atomic():
    project = moving_project()
    a = project.active_track.animation
    a.program.stacks.append(stack(None, ("set_x", MIN_POSITION)))
    a.program.execution_order.append(a.program.stacks[-1].id)
    before = project._content()
    with pytest.raises(ValueError, match="coordinate"):
        project.crop_to_content()
    assert project._content() == before


def test_apng_boundaries_and_mp4_skipped_events(monkeypatch, tmp_path):
    project = moving_project()
    project.active_track.animation.program.stacks.append(stack(120, ("set_x", 80)))
    project.active_track.animation.program.execution_order.append(project.active_track.animation.program.stacks[-1].id)
    assert _visual_spans(project) == [(0, 13), (13, 4), (17, 103)]
    apng = {}
    def capture_apng(path, width, height, count, frames, **kwargs):
        apng["frames"] = list(frames)
    monkeypatch.setattr("fivegraft.timeline_export._save_apng_frames", capture_apng)
    save_timeline_apng(tmp_path / "out.png", project)
    assert [(delay, rate) for _, delay, rate in apng["frames"]] == [(13, 120), (4, 120), (103, 120)]
    assert [d.visible_bounds() for d, _, _ in apng["frames"]] == [(15, 20, 15, 20), (40, 20, 40, 20), (37, 15, 37, 15)]
    mp4 = {}
    def capture_mp4(path, width, height, fps, count, frames, *args, **kwargs):
        mp4["frames"] = list(frames)
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames", capture_mp4)
    save_timeline_mp4(tmp_path / "out.mp4", project, fps=4)
    assert [d.visible_bounds() for d in mp4["frames"]] == [(15, 20, 15, 20)] + [(37, 15, 37, 15)] * 3


def test_non_divisor_fps_delayed_row_and_end_events():
    project = moving_project()
    track = project.active_track
    a = track.animation
    a.fps = 7
    a.active_frame.duration_frames = 1
    a.add_frame(duplicate=True)
    track.start_tick = 10
    a.program = program(stack(3, ("set_x", 25)), stack(27, ("change_x", 4)),
                        stack(28, ("change_x", 6)), stack(45, ("set_y", 50)))
    assert project.duration_ticks == 45
    assert _visual_spans(project) == [(0, 3), (3, 7), (10, 17), (27, 1), (28, 17)]
    assert project.composite(10).pixel(25, 20)[3] == 255
    assert project.composite(27).pixel(29, 20)[3] == 255
    assert project.composite(28).pixel(35, 20)[3] == 255
    assert project.composite(44).pixel(35, 20)[3] == 255
    assert project.composite(45).visible_bounds() is None
    before = a.program.content()
    project.resize_animation(track.id, 3, 4)
    project.resize_stage(20, 30)
    assert a.program.content() == before


def test_local_exports_do_not_include_stage_motion(tmp_path):
    from PIL import Image
    from fivegraft.animation_io import save_apng
    from fivegraft.png_io import save_png
    project = moving_project()
    a = project.active_track.animation
    for name, write in (("frame.png", lambda p: save_png(p, a.active_frame.drawing)),
                        ("row.png", lambda p: save_apng(p, a))):
        path = tmp_path / name
        write(path)
        with Image.open(path) as image:
            assert image.size == (2, 2)
            assert image.convert("RGBA").tobytes() == bytes(a.active_frame.drawing.pixels)


def test_roundtrip_dirty_and_saved_start(tmp_path):
    project = moving_project()
    project.playhead_tick = 17
    path = tmp_path / "code.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.active_track.animation.program == project.active_track.animation.program
    assert (loaded.active_track.animation.x, loaded.active_track.animation.y) == (10, 20)
    assert evaluate_position(loaded.active_track, 17) == (37, 15)
    for tick in (0, 99, 17, 3):
        loaded.composite(tick)
    assert not loaded.dirty
    checkpoint = loaded.snapshot()
    loaded.active_track.animation.program.stacks[0].x += 1
    assert loaded.dirty
    loaded.restore(checkpoint)
    assert not loaded.dirty


@pytest.mark.parametrize("value", [-1, True, 1.5, MAX_PROJECT_TICK + 1, None, "1"])
def test_invalid_tick(value):
    with pytest.raises(ValueError):
        program(stack(value, ("set_x", 1))).validate() if value is not None else Program.from_payload({
            "stacks": [{"id": "s", "x": 0, "y": 0, "event": {"id": "e", "tick": None}, "commands": []}],
            "execution_order": ["s"]})


@pytest.mark.parametrize("mutation", [
    lambda p: p.stacks[0].commands.__setitem__(0, MotionCommand("a", "unknown", 1)),
    lambda p: setattr(p.stacks[0].commands[0], "value", True),
    lambda p: setattr(p.stacks[0].commands[0], "value", MAX_POSITION + 1),
    lambda p: setattr(p.stacks[0], "x", float("nan")),
    lambda p: setattr(p.stacks[0].event, "id", p.stacks[0].id),
    lambda p: p.execution_order.clear(),
    lambda p: setattr(p, "stacks", p.stacks * (MAX_STACKS + 1)),
    lambda p: setattr(p.stacks[0], "commands", p.stacks[0].commands * (MAX_COMMANDS + 1)),
])
def test_malformed_saved_code_is_project_format_error(tmp_path, mutation):
    project = moving_project()
    path = tmp_path / "bad.5graft"
    save_project(path, project)
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    payload = json.loads(members["manifest.json"])
    mutation(project.active_track.animation.program)
    payload["visual_tracks"][0]["program"] = project.active_track.animation.program.payload()
    members["manifest.json"] = json.dumps(payload).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    with pytest.raises(ProjectFormatError):
        load_project(path)
