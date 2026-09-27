from array import array
from io import BytesIO
import math
import struct
import subprocess
import wave

from fivegraft.animation import AudioClip, new_id
from fivegraft.code import make_block
from fivegraft.media_io import ffmpeg_executable, save_mp4
from fivegraft.project import Project
from fivegraft.timeline_export import save_timeline_mp4
from test_sound_runtime import add_stack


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
    add_stack(sprite, make_block("start_sound", sound_id=clip.id))
    add_stack(sprite, make_block("start_sound", sound_id=clip.id), tick=30)
    add_stack(sprite, make_block("stop_sounds"), tick=90)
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
