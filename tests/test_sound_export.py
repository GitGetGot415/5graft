from array import array
from io import BytesIO
import math
import struct
import subprocess
import wave

import pytest

from fivegraft.animation import AudioClip, new_id
from fivegraft.code import make_block
from fivegraft.media_io import ffmpeg_executable, load_mp4, probe_mp4, save_mp4
from fivegraft.project import Project, SpriteTrack
from fivegraft.animation import Sprite
from fivegraft.model import PixelDocument
from script_helpers import script_costumes
from fivegraft.timeline_export import save_timeline_mp4
from test_sound_runtime import add_stack


@pytest.mark.parametrize("mode", ["sprite", "standalone sprite", "timeline"])
def test_sound_start_seconds_skip_source_audio_in_exports(tmp_path, mode):
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(120)
    sprite = project.active_track.sprite
    data = BytesIO()
    with wave.open(data, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        tone = b"".join(struct.pack("<h", round(8000 * math.sin(2 * math.pi * 440 * i / 48000)))
                        for i in range(12000))
        output.writeframes(b"\0\0" * 24000 + tone)
    clip = AudioClip(new_id(), "audio/wav", data.getvalue(), 750, trim_ms=250)
    project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound", start_time=.25, sound_id=clip.id), tick=30)
    add_stack(sprite, make_block("sound", start_time=.35, sound_id=clip.id), tick=36)
    path = tmp_path / f"{mode}.mp4"
    if mode == "timeline":
        save_timeline_mp4(path, project)
    elif mode == "sprite":
        save_mp4(path, sprite, project=project)
    else:
        save_mp4(path, sprite, duration_ticks=120)
    decoded = subprocess.run([ffmpeg_executable(), "-v", "error", "-i", str(path),
                              "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1"],
                             capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr
    samples = array("h", decoded.stdout)

    def rms(start, end):
        values = samples[round(start * 48000):round(end * 48000)]
        return math.sqrt(sum(v * v for v in values) / len(values))

    assert rms(.05, .15) < 10
    assert rms(.33, .4) > 10000
    assert rms(.65, .75) < 10


def test_export_reuses_sound_asset_overlaps_and_obeys_stop_for_sprite_and_timeline(tmp_path):
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(120)
    sprite = project.active_track.sprite
    data = BytesIO()
    with wave.open(data, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(b"".join(struct.pack("<h", round(8000 * math.sin(2 * math.pi * 440 * i / 48000)))
                                    for i in range(48000)))
    clip = AudioClip(new_id(), "audio/wav", data.getvalue(), 1000)
    project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound", sound_id=clip.id))
    add_stack(sprite, make_block("sound", sound_id=clip.id), tick=30)
    add_stack(sprite, make_block("sound", mode="stop", sound_id=clip.id), tick=90)
    for mode in ("sprite", "timeline"):
        path = tmp_path / f"{mode}.mp4"
        if mode == "sprite":
            save_mp4(path, sprite, project=project)
        else:
            save_timeline_mp4(path, project)
        decoded = subprocess.run([ffmpeg_executable(), "-v", "error", "-i", str(path),
                                  "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1"],
                                 capture_output=True, timeout=20)
        assert decoded.returncode == 0
        samples = array("h", decoded.stdout)
        assert len(samples) >= 48000
        def rms(start, end):
            values = samples[round(start * 48000):round(end * 48000)]
            return math.sqrt(sum(v * v for v in values) / len(values))
        assert rms(.05, .15) > 4000
        assert 1.8 < rms(.4, .5) / rms(.05, .15) < 2.2
        assert rms(.85, .95) < 10


def test_trimmed_sprite_export_crops_audio_source_and_keeps_gaps_overlaps_and_stops(tmp_path):
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(240)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing = PixelDocument(2, 2, bytes((255, 0, 0, 255)) * 4)
    script_costumes(sprite, [30], start=61, hide=True)
    add_stack(sprite, make_block("graphics", mode="hide"))
    add_stack(sprite, make_block("graphics", mode="show"), tick=121)
    add_stack(sprite, make_block("graphics", mode="hide"), tick=181)
    data = BytesIO()
    tone = b"".join(struct.pack("<h", round(8000 * math.sin(2 * math.pi * 440 * i / 48000)))
                    for i in range(48000))
    with wave.open(data, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(b"\0\0" * 48000 + tone)
    clip = AudioClip(new_id(), "audio/wav", data.getvalue(), 2000, trim_ms=250)
    project.add_sound(sprite, clip)
    add_stack(sprite, make_block("sound", sound_id=clip.id))
    add_stack(sprite, make_block("sound", sound_id=clip.id), tick=30)
    add_stack(sprite, make_block("sound", mode="stop", sound_id=clip.id), tick=151)
    other = Sprite(new_id(), "Other", 2, 2)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other))
    loud = BytesIO()
    with wave.open(loud, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(tone)
    other_clip = AudioClip(new_id(), "audio/wav", loud.getvalue(), 1000)
    project.add_sound(other, other_clip)
    add_stack(other, make_block("sound", sound_id=other_clip.id), tick=61)
    path = tmp_path / "trimmed.mp4"
    before = project._content()
    save_mp4(path, sprite, project=project, trim_visible=True)
    assert abs(probe_mp4(path)["duration"] - 1) <= 1 / 120
    imported, _ = load_mp4(path, sample_ticks=30)
    assert imported.costume_count == 4
    assert imported.costumes[0].drawing.pixel(0, 0)[0] > 230
    assert all(c > 230 for c in imported.costumes[1].drawing.pixel(0, 0)[:3])
    assert imported.costumes[2].drawing.pixel(0, 0)[1] < 20
    decoded = subprocess.run([ffmpeg_executable(), "-v", "error", "-i", str(path),
                              "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1"],
                             capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr
    samples = array("h", decoded.stdout)
    def rms(start, end):
        values = samples[round(start * 48000):round(end * 48000)]
        return math.sqrt(sum(v * v for v in values) / len(values))
    assert rms(.05, .15) < 10
    assert rms(.3, .4) > 4000
    assert 1.8 < rms(.6, .7) / rms(.3, .4) < 2.2
    assert rms(.85, .95) < 10
    assert project._content() == before
