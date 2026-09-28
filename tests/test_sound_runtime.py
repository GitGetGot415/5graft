from dataclasses import replace
from unittest.mock import patch

import pytest

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.code import CodeStack, EventHat, make_block
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator, RuntimeDiagnostic


def add_stack(sprite, *commands, tick=0):
    stack = CodeStack(new_id(), event=EventHat(new_id(), tick), commands=list(commands))
    sprite.program.stacks.append(stack)
    sprite.program.execution_order.append(stack.id)
    return stack


def sound_project():
    project = Project.create(width=1, height=1)
    sound = AudioClip(new_id(), "audio/wav", b"test audio", 1001, 1, name="Chime")
    project.add_sound(project.active_track.sprite, sound)
    return project, project.active_track.sprite, sound


def test_assets_are_silent_until_code_plays_them_and_end_is_manual():
    project, sprite, sound = sound_project()
    assert project.sound_schedule() == []
    add_stack(sprite, make_block("gamut", sound_id=sound.id), make_block("set_x", value=7), tick=20)
    assert project.state_at(sprite, 20).x == 7
    event, = project.sound_schedule()
    assert (event.start_tick, event.end_tick, event.sprite_id) == (20, 140, sprite.id)
    assert project.duration_ticks == 600
    project.set_duration_ticks(60)
    assert project.sound_schedule()[0].end_tick == 60
    project.set_duration_ticks(20)
    assert project.sound_schedule() == []


def test_until_done_waits_exact_ticks_and_stop_wakes_only_own_sprite():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut", mode="play until done", sound_id=sound.id), make_block("set_x", value=9))
    assert project.state_at(sprite, 119).x == 0
    assert project.state_at(sprite, 120).x == 9
    other = Sprite(new_id(), "Other", 1, 1)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other))
    second = replace(sound, id=new_id())
    project.add_sound(other, second)
    add_stack(other, make_block("gamut", mode="play until done", sound_id=second.id), make_block("set_x", value=5))
    add_stack(sprite, make_block("stop_sounds"), tick=15)
    assert project.state_at(sprite, 14).x == 0
    assert project.state_at(sprite, 15).x == 9
    assert project.state_at(other, 15).x == 0
    assert [(e.sprite_id, e.end_tick) for e in project.sound_schedule()] == [(sprite.id, 15), (other.id, 120)]


def test_repeated_and_overlapping_sounds_replay_deterministically():
    project, sprite, sound = sound_project()
    loop = make_block("repeat", count=4)
    loop.bodies["body"] = [make_block("gamut", sound_id=sound.id), make_block("wait", ticks=5)]
    add_stack(sprite, loop)
    expected = [(0, 120), (6, 126), (12, 132), (18, 138)]
    assert [(s.start_tick, s.end_tick) for s in project.sound_schedule()] == expected
    evaluator = ProjectEvaluator(project)
    for tick in (140, 0, 19, 7, 140):
        evaluator.evaluate(tick)
        assert [(s.start_tick, s.end_tick) for s in evaluator.state.sounds] == [s for s in expected if s[0] <= tick]
    sprite.sounds[0].trim_ms = 501
    assert project.sound_schedule()[0].duration_ticks == 60


def test_sound_ownership_duplicate_remap_delete_and_archive(tmp_path):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut", sound_id=sound.id))
    with pytest.raises(ValueError, match="used by graft"):
        sprite.delete_sound(sound.id)
    copy = project.duplicate_sprite(project.active_track.id).sprite
    assert copy.sounds[0].id != sound.id
    assert copy.program.stacks[0].commands[0].inputs["sound_id"] == copy.sounds[0].id
    copy.sounds[0].volume = 25
    assert sound.volume == 100
    path = tmp_path / "sounds.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert [(s.name, s.data, s.volume) for t in loaded.visual_tracks for s in t.sprite.sounds] == [
        ("Chime", b"test audio", 100), ("Chime", b"test audio", 25)]
    assert [(s.start_tick, s.end_tick) for s in loaded.sound_schedule()] == [(0, 120), (0, 120)]
    copy.program.stacks[0].commands[0].inputs["sound_id"] = sound.id
    with pytest.raises(ValueError, match="missing sound"):
        project.validate()


def test_empty_sound_selection_and_fully_trimmed_audio_do_not_wait():
    project, sprite, sound = sound_project()
    sound.trim_ms = sound.duration_ms
    add_stack(sprite, make_block("gamut", mode="play until done", sound_id=""),
              make_block("gamut", mode="play until done", sound_id=sound.id), make_block("set_x", value=10))
    project.validate()
    assert project.sound_schedule() == []
    assert project.state_at(sprite, 0).x == 10


@pytest.mark.parametrize("mode", ["start", "play until done"])
@pytest.mark.parametrize("offset, duration", [(-2, 120), (0, 120), (.25, 90),
                                            (1 / 3, 80), (2 / 3, 40), (.995, 1),
                                            (1 - 1e-10, 1), (1, 0), (1e300, 0)])
def test_gamut_source_seconds_control_remaining_duration_and_stack_wait(mode, offset, duration):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut", start_time=offset, mode=mode, sound_id=sound.id),
              make_block("set_x", value=9), tick=5)
    project.validate()
    schedule = project.sound_schedule()
    if duration:
        event, = schedule
        assert (event.start_tick, event.end_tick, event.source_offset) == (5, 5 + duration, max(0, offset))
    else:
        assert schedule == []
    completion = 5 + duration if mode == "play until done" else 5
    evaluator = ProjectEvaluator(project)
    reference = ProjectEvaluator(project, reference=True)
    for tick in (completion, completion - 1, 5, completion):
        expected = 9 if tick >= completion else 0
        assert evaluator.evaluate(tick).sprites[sprite.id].x == expected
        assert reference.evaluate(tick).sprites[sprite.id].x == expected


def test_gamut_reporter_start_time_and_playback_mode_survive_archive(tmp_path):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut", start_time=make_block("add", a=.1, b=.15),
                                mode="play until done", sound_id=sound.id), make_block("set_x", value=7))
    path = tmp_path / "offset.5graft"
    save_project(path, project)
    loaded = load_project(path)
    loaded_sprite = loaded.active_track.sprite
    event, = loaded.sound_schedule()
    assert (event.start_tick, event.end_tick, event.source_offset) == (0, 90, .25)
    assert loaded.state_at(loaded_sprite, 89).x == 0
    assert loaded.state_at(loaded_sprite, 90).x == 7


def test_disabled_sprite_mutes_sound_but_hide_does_not():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("hide"), make_block("gamut", sound_id=sound.id))
    assert project.sound_schedule()[0].enabled
    project.active_track.enabled = False
    assert not project.sound_schedule()[0].enabled


def test_sound_event_limit_and_project_audio_limit_fail_cleanly():
    project, sprite, sound = sound_project()
    loop = make_block("forever")
    loop.bodies["body"] = [make_block("gamut", sound_id=sound.id)]
    add_stack(sprite, loop)
    with patch("fivegraft.runtime.MAX_SOUND_EVENTS", 3):
        with pytest.raises(RuntimeDiagnostic, match="sound playback events"):
            project.sound_schedule()
    count = len(sprite.sounds)
    with patch("fivegraft.project.MAX_PROJECT_AUDIO_BYTES", project.audio_bytes):
        with pytest.raises(ValueError, match="64 MiB"):
            project.add_sound(sprite, replace(sound, id=new_id()))
    assert len(sprite.sounds) == count
