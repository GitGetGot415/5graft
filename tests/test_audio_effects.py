from array import array
from dataclasses import replace
from io import BytesIO
import math
import struct
import subprocess
import wave
from unittest.mock import patch

import pytest

from fivegraft.animation import AudioClip, new_id
from fivegraft.audio_effects import SoundEffects
from fivegraft.code import make_block, ALL_SOUNDS
from fivegraft.media_io import render_gamut_audio, save_mp4, ffmpeg_executable
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator, RuntimeDiagnostic
from fivegraft.timeline_export import save_timeline_mp4
from test_sound_runtime import add_stack, sound_project


def test_pitch_changes_keep_position_adjust_waits_and_replay_backwards():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut", mode="play until done", sound_id=sound.id),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("gamut_effect", effect="pitch", sound_id=sound.id, value=12), tick=30)
    # 0.25 source seconds played normally, then the remaining 0.75 at double speed.
    event, = project.sound_schedule()
    assert event.end_tick == 75
    assert [(c.tick, c.source_offset, c.effects.pitch) for c in event.changes] == [(0, 0, 0), (30, .25, 12)]
    for evaluator in (ProjectEvaluator(project), ProjectEvaluator(project, reference=True)):
        for tick in (90, 29, 74, 75, 0, 90):
            assert evaluator.evaluate(tick).sprites[sprite.id].x == (9 if tick >= 75 else 0)
    # Slowing the same voice extends the wait, even past its previous completion.
    sprite.program.stacks[1].commands[0].inputs["value"] = -12
    assert project.sound_schedule()[0].end_tick == 210
    assert project.state_at(sprite, 120).x == 0
    assert project.state_at(sprite, 210).x == 9


def test_effects_target_one_asset_apply_to_overlaps_and_reset_for_future_plays(tmp_path):
    project, sprite, sound = sound_project()
    other = replace(sound, id=new_id())
    project.add_sound(sprite, other)
    add_stack(sprite, make_block("gamut", sound_id=sound.id), make_block("gamut", sound_id=other.id))
    add_stack(sprite, make_block("gamut", sound_id=sound.id), tick=10)
    add_stack(sprite, make_block("gamut_effect", sound_id=sound.id, value=50),
              make_block("gamut_filter", sound_id=sound.id, frequency=800, peak=2), tick=20)
    add_stack(sprite, make_block("gamut", mode="reset", sound_id=sound.id),
              make_block("gamut", sound_id=sound.id), tick=40)
    events = project.sound_schedule()
    assert len(events) == 4
    for event in (events[0], events[2]):
        assert [(c.tick, c.effects.volume, c.effects.highpass) for c in event.changes] == [
            (event.start_tick, 100, 0), (20, 50, 800), (40, 100, 0)]
    assert events[1].changes[0].effects == events[3].changes[0].effects == SoundEffects()
    assert sound.volume == 100
    path = tmp_path / "effects.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.sound_schedule() == events
    copied = loaded.duplicate_sprite(loaded.active_track.id).sprite
    assert all(n.inputs["sound_id"] in {s.id for s in copied.sounds}
               for n in copied.program.nodes() if "sound_id" in n.inputs)


@pytest.mark.parametrize("effect, amount, expected", [("volume", -100, 0), ("volume", 1e300, 200),
                                                      ("pitch", -1e300, -36), ("pitch", 1e300, 36)])
def test_effect_ranges_reporters_and_empty_targets(effect, amount, expected):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut_effect", sound_id="", effect="pitch", value=36),
              make_block("gamut_effect", sound_id=sound.id, effect=effect,
                         value=make_block("add", a=amount, b=0)),
              make_block("gamut_filter", sound_id=sound.id, frequency=-20, peak=0),
              make_block("gamut_filter", sound_id=sound.id, filter="lowpass", frequency=1e300, peak=1e300),
              make_block("gamut", sound_id=sound.id))
    event, = project.sound_schedule()
    effects = event.changes[0].effects
    assert getattr(effects, effect) == expected
    assert (effects.highpass, effects.highpass_peak, effects.lowpass, effects.lowpass_peak) == (0, .1, 20000, 30)


def test_change_effect_and_automation_limit():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut", sound_id=sound.id))
    add_stack(sprite, make_block("gamut_effect", sound_id=sound.id, mode="change", value=-25), tick=1)
    add_stack(sprite, make_block("gamut_effect", sound_id=sound.id, mode="change", value=-25), tick=2)
    assert [c.effects.volume for c in project.sound_schedule()[0].changes] == [100, 75, 50]
    with patch("fivegraft.runtime.MAX_SOUND_CHANGES", 1):
        with pytest.raises(RuntimeDiagnostic, match="sound effect changes"):
            ProjectEvaluator(project).evaluate(2)


def tone_project():
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(120)
    data = BytesIO()
    with wave.open(data, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(b"".join(struct.pack("<h", round(5000 * math.sin(2 * math.pi * 440 * i / 48000)))
                                    for i in range(48000)))
    clip = AudioClip(new_id(), "audio/wav", data.getvalue(), 1000)
    project.add_sound(project.active_track.sprite, clip)
    return project, project.active_track.sprite, clip


def decode(path):
    result = subprocess.run([ffmpeg_executable(), "-v", "error", "-i", str(path), "-map", "0:a:0",
                             "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1"],
                            capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    return array("h", result.stdout)


def rms(samples, first=.1, end=.2):
    values = samples[round(first * 48000):round(end * 48000)]
    return math.sqrt(sum(v * v for v in values) / len(values))


@pytest.mark.parametrize("mode", ["preview", "sprite", "standalone", "timeline"])
def test_pitch_and_volume_automation_are_audible_and_share_all_output_paths(tmp_path, mode):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("gamut", sound_id=clip.id))
    add_stack(sprite, make_block("gamut_effect", effect="pitch", sound_id=clip.id, value=12),
              make_block("gamut_effect", effect="volume", sound_id=clip.id, value=50), tick=30)
    path = tmp_path / (mode + (".wav" if mode == "preview" else ".mp4"))
    if mode == "preview":
        render_gamut_audio(project.sound_schedule()[0], path)
    elif mode == "sprite":
        save_mp4(path, sprite, project=project)
    elif mode == "standalone":
        save_mp4(path, sprite, duration_ticks=120)
    else:
        save_timeline_mp4(path, project)
    samples = decode(path)
    assert .46 < rms(samples, .35, .45) / rms(samples) < .54
    values = samples[16800:21600]
    crossings = sum(a <= 0 < b for a, b in zip(values, values[1:]))
    assert 85 <= crossings <= 90  # 880 Hz after +12 semitones.
    if mode != "preview":
        assert rms(samples, .75, .85) < 10  # Completion moved from 1 second to 0.625 seconds.


@pytest.mark.parametrize("kind, cutoff", [("highpass", 2000), ("lowpass", 100)])
def test_filters_remove_expected_frequencies_and_peak_boosts_cutoff(tmp_path, kind, cutoff):
    project, sprite, clip = tone_project()
    node = make_block("gamut_filter", sound_id=clip.id, filter=kind, frequency=cutoff)
    add_stack(sprite, node, make_block("gamut", sound_id=clip.id))
    path = tmp_path / "filtered.wav"
    render_gamut_audio(project.sound_schedule()[0], path)
    assert rms(decode(path)) < 250
    node.inputs.update(frequency=440, peak=.707)
    render_gamut_audio(project.sound_schedule()[0], path)
    smooth = rms(decode(path))
    node.inputs["peak"] = 2
    render_gamut_audio(project.sound_schedule()[0], path)
    assert rms(decode(path)) > smooth * 2.5


def test_trimmed_export_seeks_correct_source_after_midplay_pitch_change(tmp_path):
    project, sprite, clip = tone_project()
    clip.trim_ms = 100
    # The first 0.6 source seconds are silent; the rest contain the tone.
    data = bytearray(clip.data)
    data[44:44 + 28800 * 2] = bytes(28800 * 2)
    clip.data = bytes(data)
    add_stack(sprite, make_block("gamut", sound_id=clip.id, start_time=.1))
    add_stack(sprite, make_block("gamut_effect", effect="pitch", sound_id=clip.id, value=12), tick=30)
    add_stack(sprite, make_block("switch_costume", costume_id=sprite.active_costume_id), make_block("show"), tick=45)
    add_stack(sprite, make_block("hide"), tick=75)
    path = tmp_path / "trimmed-effects.mp4"
    save_mp4(path, sprite, project=project, trim_visible=True)
    samples = decode(path)
    assert rms(samples, .03, .1) > 3000
    assert rms(samples, .2, .24) < 10


def test_muted_voice_keeps_advancing_until_unmuted_and_end_clips_slow_pitch(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("gamut_effect", sound_id=clip.id, value=0),
              make_block("gamut", mode="play until done", sound_id=clip.id), make_block("set_x", value=9))
    add_stack(sprite, make_block("gamut_effect", sound_id=clip.id, value=100), tick=30)
    event, = project.sound_schedule()
    assert event.changes[-1].source_offset == .25
    path = tmp_path / "unmute.wav"
    render_gamut_audio(event, path)
    samples = decode(path)
    assert rms(samples) == 0
    assert rms(samples, .35, .45) > 3000
    assert project.state_at(sprite, 119).x == 0
    project.set_duration_ticks(60)
    add_stack(sprite, make_block("gamut_effect", effect="pitch", sound_id=clip.id, value=-36), tick=40)
    assert project.sound_schedule()[0].end_tick == 60
    assert project.state_at(sprite, 59).x == 0


def test_sound_reset_updates_pitch_wait_without_restarting_playback():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("gamut_effect", effect="pitch", sound_id=sound.id, value=12),
              make_block("gamut", mode="play until done", sound_id=sound.id),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("gamut", mode="reset", sound_id=sound.id,
                                start_time=make_block("divide", a=1, b=0)), tick=30)
    event, = project.sound_schedule()
    assert event.end_tick == 90
    assert [(c.tick, c.source_offset, c.effects.pitch) for c in event.changes] == [
        (0, 0, 12), (30, .5, 0)]
    for evaluator in (ProjectEvaluator(project), ProjectEvaluator(project, reference=True)):
        for tick in (90, 29, 60, 89, 90):
            assert evaluator.evaluate(tick).sprites[sprite.id].x == (9 if tick >= 90 else 0)



def test_all_sound_effects_filters_and_reset_apply_per_asset_and_preserve_other_sprite():
    project, sprite, sound = sound_project()
    second = replace(sound, id=new_id())
    project.add_sound(sprite, second)
    other = project.duplicate_sprite(project.active_track.id).sprite
    add_stack(other, make_block("gamut", sound_id=ALL_SOUNDS))
    add_stack(sprite, make_block("gamut_effect", sound_id=sound.id, value=40),
              make_block("gamut_effect", sound_id=second.id, value=70),
              make_block("gamut", sound_id=ALL_SOUNDS))
    add_stack(sprite, make_block("gamut_effect", mode="change", sound_id=ALL_SOUNDS, value=10),
              make_block("gamut_filter", sound_id=ALL_SOUNDS, frequency=800, peak=2),
              make_block("gamut_filter", sound_id=ALL_SOUNDS, filter="lowpass", frequency=2000), tick=20)
    add_stack(sprite, make_block("gamut", mode="reset", sound_id=ALL_SOUNDS,
                                start_time=make_block("divide", a=1, b=0)),
              make_block("gamut", sound_id=ALL_SOUNDS), tick=40)
    events = project.sound_schedule()
    own = [e for e in events if e.sprite_id == sprite.id]
    assert len(own) == 4
    for event, original in zip(own[:2], (40, 70)):
        assert [(c.tick, c.effects.volume, c.effects.highpass, c.effects.lowpass) for c in event.changes] == [
            (0, original, 0, 0), (20, original + 10, 800, 2000), (40, 100, 0, 0)]
    assert all(e.changes[0].effects == SoundEffects() for e in own[2:])
    assert all(e.changes == (e.changes[0],) and e.changes[0].effects == SoundEffects()
               for e in events if e.sprite_id == other.id)
