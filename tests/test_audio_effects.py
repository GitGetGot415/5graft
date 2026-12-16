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
from fivegraft.media_io import render_sound_audio, save_mp4, ffmpeg_executable
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator, RuntimeDiagnostic
from fivegraft.easing import eased_progress
from test_sound_runtime import add_stack, sound_project


def test_pitch_changes_keep_position_adjust_waits_and_replay_backwards():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound", mode="play until done", sound_id=sound.id),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("sound_effect", effect="pitch", sound_id=sound.id, value=12), tick=30)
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
    add_stack(sprite, make_block("sound", sound_id=sound.id), make_block("sound", sound_id=other.id))
    add_stack(sprite, make_block("sound", sound_id=sound.id), tick=10)
    add_stack(sprite, make_block("sound_effect", sound_id=sound.id, value=50),
              make_block("sound_filter", sound_id=sound.id, frequency=800, peak=2), tick=20)
    add_stack(sprite, make_block("sound", mode="reset", sound_id=sound.id),
              make_block("sound", sound_id=sound.id), tick=40)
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
    add_stack(sprite, make_block("sound_effect", sound_id="", effect="pitch", value=36),
              make_block("sound_effect", sound_id=sound.id, effect=effect,
                         value=make_block("add", a=amount, b=0)),
              make_block("sound_filter", sound_id=sound.id, frequency=-20, peak=0),
              make_block("sound_filter", sound_id=sound.id, filter="lowpass", frequency=1e300, peak=1e300),
              make_block("sound", sound_id=sound.id))
    event, = project.sound_schedule()
    effects = event.changes[0].effects
    assert getattr(effects, effect) == expected
    assert (effects.highpass, effects.highpass_peak, effects.lowpass, effects.lowpass_peak) == (0, .1, 20000, 30)


def test_change_effect_and_automation_limit():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound", sound_id=sound.id))
    add_stack(sprite, make_block("sound_effect", sound_id=sound.id, mode="change", value=-25), tick=1)
    add_stack(sprite, make_block("sound_effect", sound_id=sound.id, mode="change", value=-25), tick=2)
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


@pytest.mark.parametrize("mode", ["preview", "sprite", "timeline"])
def test_pitch_and_volume_automation_are_audible_and_share_all_output_paths(tmp_path, mode):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound", sound_id=clip.id))
    add_stack(sprite, make_block("sound_effect", effect="pitch", sound_id=clip.id, value=12),
              make_block("sound_effect", effect="volume", sound_id=clip.id, value=50), tick=30)
    path = tmp_path / (mode + (".wav" if mode == "preview" else ".mp4"))
    if mode == "preview":
        render_sound_audio(project.sound_schedule()[0], path)
    elif mode == "sprite":
        save_mp4(path, project, sprite)
    else:
        save_mp4(path, project)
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
    node = make_block("sound_filter", sound_id=clip.id, filter=kind, frequency=cutoff)
    add_stack(sprite, node, make_block("sound", sound_id=clip.id))
    path = tmp_path / "filtered.wav"
    render_sound_audio(project.sound_schedule()[0], path)
    assert rms(decode(path)) < 250
    node.inputs.update(frequency=440, peak=.707)
    render_sound_audio(project.sound_schedule()[0], path)
    smooth = rms(decode(path))
    node.inputs["peak"] = 2
    render_sound_audio(project.sound_schedule()[0], path)
    assert rms(decode(path)) > smooth * 2.5


def test_trimmed_export_seeks_correct_source_after_midplay_pitch_change(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("graphics", mode="hide"))
    clip.trim_ms = 100
    # The first 0.6 source seconds are silent; the rest contain the tone.
    data = bytearray(clip.data)
    data[44:44 + 28800 * 2] = bytes(28800 * 2)
    clip.data = bytes(data)
    add_stack(sprite, make_block("sound", sound_id=clip.id, start_time=.1))
    add_stack(sprite, make_block("sound_effect", effect="pitch", sound_id=clip.id, value=12), tick=30)
    add_stack(sprite, make_block("switch_costume", costume_id=sprite.active_costume_id), make_block("graphics", mode="show"), tick=45)
    add_stack(sprite, make_block("graphics", mode="hide"), tick=75)
    path = tmp_path / "trimmed-effects.mp4"
    save_mp4(path, project, sprite, trim_visible=True)
    samples = decode(path)
    assert rms(samples, .03, .1) > 3000
    assert rms(samples, .2, .24) < 10


def test_muted_voice_keeps_advancing_until_unmuted_and_end_clips_slow_pitch(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound_effect", sound_id=clip.id, value=0),
              make_block("sound", mode="play until done", sound_id=clip.id), make_block("set_x", value=9))
    add_stack(sprite, make_block("sound_effect", sound_id=clip.id, value=100), tick=30)
    event, = project.sound_schedule()
    assert event.changes[-1].source_offset == .25
    path = tmp_path / "unmute.wav"
    render_sound_audio(event, path)
    samples = decode(path)
    assert rms(samples) == 0
    assert rms(samples, .35, .45) > 3000
    assert project.state_at(sprite, 119).x == 0
    project.set_duration_ticks(60)
    add_stack(sprite, make_block("sound_effect", effect="pitch", sound_id=clip.id, value=-36), tick=40)
    assert project.sound_schedule()[0].end_tick == 60
    assert project.state_at(sprite, 59).x == 0


def test_sound_reset_updates_pitch_wait_without_restarting_playback():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_effect", effect="pitch", sound_id=sound.id, value=12),
              make_block("sound", mode="play until done", sound_id=sound.id),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("sound", mode="reset", sound_id=sound.id,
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
    add_stack(other, make_block("sound", sound_id=ALL_SOUNDS))
    add_stack(sprite, make_block("sound_effect", sound_id=sound.id, value=40),
              make_block("sound_effect", sound_id=second.id, value=70),
              make_block("sound", sound_id=ALL_SOUNDS))
    add_stack(sprite, make_block("sound_effect", mode="change", sound_id=ALL_SOUNDS, value=10),
              make_block("sound_filter", sound_id=ALL_SOUNDS, frequency=800, peak=2),
              make_block("sound_filter", sound_id=ALL_SOUNDS, filter="lowpass", frequency=2000), tick=20)
    add_stack(sprite, make_block("sound", mode="reset", sound_id=ALL_SOUNDS,
                                start_time=make_block("divide", a=1, b=0)),
              make_block("sound", sound_id=ALL_SOUNDS), tick=40)
    events = project.sound_schedule()
    own = [e for e in events if e.sprite_id == sprite.id]
    assert len(own) == 4
    for event, original in zip(own[:2], (40, 70)):
        assert [(c.tick, c.effects.volume, c.effects.highpass, c.effects.lowpass) for c in event.changes] == [
            (0, original, 0, 0), (20, original + 10, 800, 2000), (40, 100, 0, 0)]
    assert all(e.changes[0].effects == SoundEffects() for e in own[2:])
    assert all(e.changes == (e.changes[0],) and e.changes[0].effects == SoundEffects()
               for e in events if e.sprite_id == other.id)


@pytest.mark.parametrize("curve", ["linear", "quad", "back", "elastic"])
@pytest.mark.parametrize("easing", ["in", "out", "in out"])
def test_sound_tween_easing_completion_and_seeking(curve, easing):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound", sound_id=sound.id),
              make_block("sound_effect", mode="tween", sound_id=sound.id, value=20,
                         ticks=8, curve=curve, easing=easing), make_block("set_x", value=9))
    evaluator = ProjectEvaluator(project)
    for tick in (4, 8, 0, 7, 3, 8):
        state = evaluator.evaluate(tick)
        expected = 20 if tick == 8 else max(0, min(200, 100 - 80 * eased_progress(tick / 8, curve, easing)))
        assert evaluator.state.sound_effects.get((sprite.id, sound.id), SoundEffects()).volume == pytest.approx(expected)
        assert state.sprites[sprite.id].x == (9 if tick >= 8 else 0)
        reference = ProjectEvaluator(project, reference=True)
        assert reference.evaluate(tick) == state
        assert reference.state.sounds == evaluator.state.sounds
    event, = project.sound_schedule()
    assert event.changes[-1].tick == 8
    assert event.changes[-1].effects.volume == 20


def test_pitch_tween_preserves_source_time_and_updates_play_wait():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound", mode="play until done", sound_id=sound.id),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("sound_effect", mode="tween", effect="pitch", sound_id=sound.id,
                                value=12, ticks=4), make_block("set_y", value=7))
    event, = project.sound_schedule()
    assert [(c.tick, c.effects.pitch) for c in event.changes] == [(0, 0), (1, 3), (2, 6), (3, 9), (4, 12)]
    offset = sum(SoundEffects(pitch=pitch).speed / 120 for pitch in (0, 3, 6, 9))
    assert event.changes[-1].source_offset == pytest.approx(offset)
    assert event.end_tick == 4 + math.ceil((1 - offset) * 60)
    assert project.state_at(sprite, 3).y == 0
    assert project.state_at(sprite, 4).y == 7
    assert project.state_at(sprite, event.end_tick - 1).x == 0
    assert project.state_at(sprite, event.end_tick).x == 9


def test_filter_tween_changes_both_parameters_and_leaves_other_effects_independent(tmp_path):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_filter", sound_id=sound.id, frequency=400, peak=1),
              make_block("sound", sound_id=sound.id),
              make_block("sound_filter", mode="tween", sound_id=sound.id, frequency=1200, peak=3, ticks=4),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("sound_effect", mode="tween", sound_id=sound.id, value=20, ticks=8))
    add_stack(sprite, make_block("sound_filter", sound_id=sound.id, filter="lowpass", frequency=5000), tick=2)
    event, = project.sound_schedule()
    assert [(c.tick, c.effects.highpass, c.effects.highpass_peak) for c in event.changes[:5]] == [
        (0, 400, 1), (1, 600, 1.5), (2, 800, 2), (3, 1000, 2.5), (4, 1200, 3)]
    assert event.changes[4].effects.volume == 60
    assert event.changes[-1].effects.volume == 20
    assert event.changes[-1].effects.lowpass == 5000
    assert project.state_at(sprite, 3).x == 0
    assert project.state_at(sprite, 4).x == 9
    path = tmp_path / "sound-tweens.5graft"
    save_project(path, project)
    assert load_project(path).sound_schedule() == project.sound_schedule()


@pytest.mark.parametrize("kind", ["highpass", "lowpass"])
@pytest.mark.parametrize("playing", [False, True])
def test_filter_tween_captures_prior_frequency_and_peak_on_every_transition(kind, playing):
    project, sprite, sound = sound_project()
    commands = [make_block("sound_filter", filter=kind, sound_id=sound.id, frequency=2000, peak=2),
                make_block("sound_filter", filter="lowpass" if kind == "highpass" else "highpass",
                           sound_id=sound.id, frequency=800, peak=5)]
    if playing:
        commands.append(make_block("sound", sound_id=sound.id))
    commands += [make_block("wait", ticks=4),
                 make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                            frequency=400, peak=4, ticks=4),
                 make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                            frequency=1200, peak=1, ticks=4)]
    add_stack(sprite, *commands)
    expected = {4: (2000, 2), 5: (1600, 2.5), 6: (1200, 3), 8: (400, 4),
                9: (600, 3.25), 10: (800, 2.5), 12: (1200, 1)}
    evaluator = ProjectEvaluator(project)
    for tick in (4, 6, 8, 10, 12, 5, 9, 4):
        evaluator.evaluate(tick)
        effects = evaluator.state.sound_effects[sprite.id, sound.id]
        assert (getattr(effects, kind), getattr(effects, kind + "_peak")) == expected[tick]
        other = "lowpass" if kind == "highpass" else "highpass"
        assert (getattr(effects, other), getattr(effects, other + "_peak")) == (800, 5)
    if playing:
        event, = project.sound_schedule()
        for change in event.changes:
            if change.tick in expected:
                assert (getattr(change.effects, kind), getattr(change.effects, kind + "_peak")) == expected[change.tick]


@pytest.mark.parametrize("kind", ["highpass", "lowpass"])
def test_filter_tween_into_and_out_of_bypass_preserves_peak(kind):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_filter", filter=kind, sound_id=sound.id, frequency=0, peak=2),
              make_block("sound", sound_id=sound.id),
              make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                         frequency=400, peak=4, ticks=4),
              make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                         frequency=0, peak=1, ticks=4))
    opened = 20000 if kind == "lowpass" else 0
    expected = {0: (0, 2), 2: ((opened + 400) / 2, 3), 4: (400, 4),
                6: ((opened + 400) / 2, 2.5), 8: (0, 1)}
    evaluator = ProjectEvaluator(project)
    for tick in (0, 2, 4, 6, 8, 2, 6):
        evaluator.evaluate(tick)
        effects = evaluator.state.sound_effects[sprite.id, sound.id]
        assert (getattr(effects, kind), getattr(effects, kind + "_peak")) == expected[tick]
    event, = project.sound_schedule()
    assert getattr(event.changes[0].effects, kind) == 0
    assert getattr(event.changes[-1].effects, kind) == 0


@pytest.mark.parametrize("kind", ["highpass", "lowpass"])
def test_replacing_filter_tween_captures_current_frequency_and_peak(kind):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_filter", filter=kind, sound_id=sound.id, frequency=2000, peak=2),
              make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                         frequency=400, peak=4, ticks=8))
    add_stack(sprite, make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                                frequency=2400, peak=1, ticks=4), tick=4)
    evaluator = ProjectEvaluator(project)
    for tick, expected in ((4, (1200, 3)), (6, (1800, 2)), (8, (2400, 1))):
        evaluator.evaluate(tick)
        effects = evaluator.state.sound_effects[sprite.id, sound.id]
        assert (getattr(effects, kind), getattr(effects, kind + "_peak")) == expected


@pytest.mark.parametrize("kind", ["highpass", "lowpass"])
def test_filter_peak_tween_retains_previous_resonance_with_constant_cutoff(kind):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_filter", filter=kind, sound_id=sound.id, frequency=440, peak=2),
              make_block("sound", sound_id=sound.id),
              make_block("sound_filter", mode="tween", filter=kind, sound_id=sound.id,
                         frequency=440, peak=4, ticks=4))
    event, = project.sound_schedule()
    assert [getattr(c.effects, kind) for c in event.changes] == [440] * 5
    assert [getattr(c.effects, kind + "_peak") for c in event.changes] == [2, 2.5, 3, 3.5, 4]


def test_lowpass_peak_tween_keeps_disabled_filter_off():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound", sound_id=sound.id),
              make_block("sound_filter", mode="tween", filter="lowpass", sound_id=sound.id,
                         frequency=0, peak=2, ticks=4))
    event, = project.sound_schedule()
    assert all(c.effects.lowpass == 0 for c in event.changes)
    assert event.changes[-1].effects.lowpass_peak == 2


def test_lowpass_tween_from_bypass_starts_audibly_open(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound", sound_id=clip.id),
              make_block("sound_filter", mode="tween", filter="lowpass", sound_id=clip.id,
                         frequency=100, peak=.707, ticks=60))
    event, = project.sound_schedule()
    assert event.changes[0].effects.lowpass == 0
    assert event.changes[1].effects.lowpass > 19000
    path = tmp_path / "lowpass-from-bypass.wav"
    render_sound_audio(event, path)
    samples = decode(path)
    assert rms(samples, .05, .1) > 3000
    assert rms(samples, .6, .7) < 250


def test_lowpass_tween_in_preview_does_not_click_at_tick_boundaries(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound_filter", sound_id=clip.id, filter="lowpass", frequency=1600),
              make_block("sound", sound_id=clip.id), make_block("wait", ticks=15),
              make_block("sound_filter", mode="tween", sound_id=clip.id, filter="lowpass",
                         frequency=160, ticks=75))
    path = tmp_path / "preview.wav"
    sound, = project.sound_schedule()
    render_sound_audio(sound, path)
    samples = decode(path)
    assert rms(samples, .85, .95) < rms(samples, .05, .1) / 4
    boundaries = (change.tick * 400 for change in sound.changes if 15 < change.tick < 90)
    # At 48 kHz the largest normal sample step for this tone is about 288 units.
    # Restarting the filter at each change produces jumps of several thousand units.
    assert max(abs(samples[i] - samples[i - 1]) for i in boundaries) < 450


def test_pitch_tween_in_preview_does_not_insert_silent_samples_between_spans(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound", sound_id=clip.id), make_block("wait", ticks=15),
              make_block("sound_effect", mode="tween", sound_id=clip.id, effect="pitch", value=12, ticks=50))
    path = tmp_path / "preview.wav"
    sound, = project.sound_schedule()
    render_sound_audio(sound, path)
    samples = decode(path)
    boundaries = (change.tick * 400 for change in sound.changes[1:])
    assert max(abs(samples[i] - samples[i - 1]) for i in boundaries) < 1000


@pytest.mark.parametrize("kind", ["highpass", "lowpass"])
def test_filter_peak_tween_is_audible_from_prior_resonance(tmp_path, kind):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound_filter", filter=kind, sound_id=clip.id, frequency=440, peak=2),
              make_block("sound", sound_id=clip.id), make_block("wait", ticks=30),
              make_block("sound_filter", mode="tween", filter=kind, sound_id=clip.id,
                         frequency=440, peak=4, ticks=30))
    path = tmp_path / (kind + "-peak-tween.wav")
    render_sound_audio(project.sound_schedule()[0], path)
    samples = decode(path)
    assert 1.8 < rms(samples, .6, .7) / rms(samples, .1, .2) < 2.2


@pytest.mark.parametrize("reset", [False, True])
def test_later_sound_writes_cancel_tweens_but_original_stack_waits(reset):
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound", sound_id=sound.id),
              make_block("sound_effect", mode="tween", sound_id=sound.id, value=0, ticks=8),
              make_block("set_x", value=9))
    add_stack(sprite, make_block("sound_filter", mode="tween", sound_id=sound.id, frequency=1600, peak=2, ticks=8))
    add_stack(sprite, (make_block("sound", mode="reset", sound_id=sound.id) if reset else
                       make_block("sound_effect", mode="change", sound_id=sound.id, value=10)), tick=4)
    evaluator = ProjectEvaluator(project)
    for tick in (4, 7, 8, 0, 8):
        state = evaluator.evaluate(tick)
        if tick >= 4:
            effects = evaluator.state.sound_effects[sprite.id, sound.id]
            assert effects.volume == (100 if reset else 60)
            assert effects.highpass == (0 if reset else min(tick, 8) * 200)
        assert state.sprites[sprite.id].x == (9 if tick == 8 else 0)


def test_all_sounds_tween_starts_from_each_asset_and_applies_to_future_voices():
    project, sprite, sound = sound_project()
    second = replace(sound, id=new_id())
    project.add_sound(sprite, second)
    add_stack(sprite, make_block("sound_effect", sound_id=sound.id, value=40),
              make_block("sound_effect", sound_id=second.id, value=80),
              make_block("sound_effect", mode="tween", sound_id=ALL_SOUNDS, value=20, ticks=4))
    add_stack(sprite, make_block("sound", sound_id=ALL_SOUNDS), tick=2)
    add_stack(sprite, make_block("sound", sound_id=ALL_SOUNDS), tick=5)
    events = project.sound_schedule()
    assert [e.changes[0].effects.volume for e in events] == [30, 50, 20, 20]
    assert all(e.changes[-1].effects.volume == 20 for e in events)
    assert [e.changes[-1].tick for e in events] == [4, 4, 5, 5]


def test_filter_change_clamps_zero_duration_tween_and_hidden_ticks_are_ignored():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_filter", sound_id=sound.id, frequency=400, peak=2),
              make_block("sound_filter", mode="change", sound_id=sound.id, frequency=100, peak=-1,
                         ticks=make_block("divide", a=1, b=0)),
              make_block("sound_effect", mode="tween", sound_id=sound.id, value=500, ticks=0),
              make_block("sound", sound_id=sound.id), make_block("set_x", value=9))
    event, = project.sound_schedule()
    assert (event.changes[0].effects.highpass, event.changes[0].effects.highpass_peak,
            event.changes[0].effects.volume) == (500, 1, 200)
    assert project.state_at(sprite, 0).x == 9


@pytest.mark.parametrize("mode", ["preview", "sprite", "timeline"])
def test_sound_volume_tween_is_audible_in_preview_and_exports(tmp_path, mode):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound", sound_id=clip.id),
              make_block("sound_effect", mode="tween", sound_id=clip.id, value=0, ticks=60))
    path = tmp_path / (mode + (".wav" if mode == "preview" else ".mp4"))
    if mode == "preview":
        render_sound_audio(project.sound_schedule()[0], path)
    elif mode == "sprite":
        save_mp4(path, project, sprite)
    else:
        save_mp4(path, project)
    samples = decode(path)
    assert rms(samples, .05, .1) > 2500
    assert .15 < rms(samples, .4, .45) / rms(samples, .05, .1) < .22
    assert rms(samples, .6, .7) < 10


def test_filter_tween_is_audible_and_later_set_cancels_both_parameters(tmp_path):
    project, sprite, clip = tone_project()
    add_stack(sprite, make_block("sound", sound_id=clip.id),
              make_block("sound_filter", mode="tween", sound_id=clip.id, frequency=2000, peak=.707, ticks=60))
    path = tmp_path / "filter-tween.wav"
    render_sound_audio(project.sound_schedule()[0], path)
    samples = decode(path)
    assert rms(samples, .6, .7) < rms(samples, .02, .05) * .1
    add_stack(sprite, make_block("sound_filter", sound_id=clip.id, frequency=800, peak=2), tick=30)
    event, = project.sound_schedule()
    assert event.changes[-1].tick == 30
    assert (event.changes[-1].effects.highpass, event.changes[-1].effects.highpass_peak) == (800, 2)


def test_sound_tween_checkpoint_restore_and_silent_large_tick_jumps():
    project, sprite, sound = sound_project()
    sound.duration_ms = 4000
    add_stack(sprite, make_block("sound", sound_id=sound.id),
              make_block("sound_effect", mode="tween", sound_id=sound.id, value=20, ticks=300))
    evaluator = ProjectEvaluator(project)
    for tick in (299, 129, 300, 128, 270):
        reference = ProjectEvaluator(project, reference=True)
        assert evaluator.evaluate(tick) == reference.evaluate(tick)
        assert evaluator.state.sounds == reference.state.sounds
    assert evaluator.checkpoints
    # A sound setting can tween while no voice plays, without scanning millions of ticks.
    sprite.program.stacks[0].commands.pop(0)
    sprite.program.stacks[0].commands[0].inputs["ticks"] = 1_000_000
    project.set_duration_ticks(1_000_001)
    evaluator = ProjectEvaluator(project)
    evaluator.evaluate(500_000)
    assert evaluator.state.sound_effects[sprite.id, sound.id].volume == 60
    evaluator.evaluate(1_000_000)
    assert evaluator.state.sound_effects[sprite.id, sound.id].volume == 20
    assert evaluator.steps == 2


def test_empty_sound_tween_does_not_wait_and_automation_limit_still_applies():
    project, sprite, sound = sound_project()
    add_stack(sprite, make_block("sound_effect", mode="tween", ticks=4), make_block("set_x", value=9))
    assert project.state_at(sprite, 0).x == 9
    add_stack(sprite, make_block("sound", sound_id=sound.id),
              make_block("sound_effect", mode="tween", sound_id=sound.id, value=0, ticks=4))
    with patch("fivegraft.runtime.MAX_SOUND_CHANGES", 1):
        with pytest.raises(RuntimeDiagnostic, match="sound effect changes"):
            ProjectEvaluator(project).evaluate(4)
