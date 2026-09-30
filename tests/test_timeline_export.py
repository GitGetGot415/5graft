from script_helpers import script_sound
from array import array
from io import BytesIO
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import wave
from unittest.mock import patch

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.code import make_block
from test_sound_runtime import add_stack
from fivegraft.media_io import MediaError, ffmpeg_executable, load_mp4, probe_mp4, save_mp4
from fivegraft.model import PixelDocument
from script_helpers import script_costumes
from fivegraft.project import SpriteTrack, Project
from fivegraft.timeline_export import save_timeline_mp4, timeline_mp4_frame_count


class TimelineExportTests(unittest.TestCase):
    def test_sprite_time_trim_keeps_internal_hidden_gaps_and_single_visible_tick(self):
        project = Project.create(width=2, height=2)
        project.set_duration_ticks(20)
        sprite = project.active_track.sprite
        sprite.active_costume.drawing = PixelDocument(2, 2, bytes((255, 0, 0, 255)) * 4)
        script_costumes(sprite, [2], start=3, hide=True)
        add_stack(sprite, make_block("graphics", mode="hide"))
        add_stack(sprite, make_block("graphics", mode="show"), tick=8)
        add_stack(sprite, make_block("graphics", mode="hide"), tick=9)
        with patch("fivegraft.media_io._save_mp4_frames") as encode:
            save_mp4("sprite.mp4", sprite, project=project, trim_visible=True)
            args = encode.call_args.args
            self.assertEqual(args[4], 6)
            self.assertEqual(encode.call_args.kwargs["start_tick"], 3)
            self.assertEqual([frame.pixel(0, 0)[3] for frame in args[5]], [255, 255, 0, 0, 0, 255])
            save_mp4("sprite.mp4", sprite, project=project)
            self.assertEqual(encode.call_args.args[4], 20)
        script_costumes(sprite, [1], start=19, hide=True)
        add_stack(sprite, make_block("graphics", mode="hide"))
        with patch("fivegraft.media_io._save_mp4_frames") as encode:
            save_mp4("sprite.mp4", sprite, project=project, trim_visible=True)
            self.assertEqual(encode.call_args.args[4], 1)
            self.assertEqual(encode.call_args.kwargs["start_tick"], 19)

    def test_sprite_time_trim_rejects_never_visible_and_preserves_output_on_cancel(self):
        project = Project.create(width=2, height=2)
        sprite = project.active_track.sprite
        add_stack(sprite, make_block("graphics", mode="hide"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sprite.mp4"
            path.write_bytes(b"original")
            with self.assertRaisesRegex(MediaError, "never visible"):
                save_mp4(path, sprite, project=project, trim_visible=True)
            script_costumes(sprite, [1], start=3, hide=True)
            with self.assertRaisesRegex(MediaError, "canceled"):
                save_mp4(path, sprite, project=project, trim_visible=True, progress=lambda current, total: False)
            self.assertEqual(path.read_bytes(), b"original")

    def test_positioned_sprite_exports_own_size_and_timeline_exports_stage(self):
        project = Project.create(width=4, height=4)
        sprite = project.active_track.sprite
        sprite.resize_canvas(3, 2)
        sprite.set_position(-1, 2)
        sprite.active_costume.drawing = PixelDocument(3, 2, bytes((80, 160, 240, 128)) * 6)
        sprite.active_costume.drawing.set_pixel(0, 0, (7, 8, 9, 0))
        script_costumes(sprite)
        with tempfile.TemporaryDirectory() as folder:
            row_video = Path(folder) / "row.mp4"
            timeline_video = Path(folder) / "timeline.mp4"
            self.assertEqual(save_mp4(row_video, sprite), (4, 2))
            self.assertEqual(save_timeline_mp4(timeline_video, project), (4, 4))
            self.assertEqual(probe_mp4(row_video)["height"], 2)
            self.assertEqual(probe_mp4(timeline_video)["height"], 4)

    def test_selected_row_and_timeline_exports_keep_frame_holds(self):
        project = Project.create(width=4, height=4)
        sprite = project.active_track.sprite
        first = sprite.active_costume
        first.drawing = PixelDocument(4, 4, bytes((255, 0, 0, 255)) * 16)
        sprite.add_costume(PixelDocument(4, 4, bytes((0, 0, 255, 255)) * 16))
        script_costumes(sprite, [30, 10])
        project.set_duration_ticks(40)
        with tempfile.TemporaryDirectory() as folder:
            for name, exporter, source in (("row", save_mp4, sprite), ("timeline", save_timeline_mp4, project)):
                path = Path(folder) / f"{name}.mp4"
                exporter(path, source)
                decoded, _ = load_mp4(path, sample_ticks=10)
                self.assertEqual(decoded.costume_count, 4)
                self.assertTrue(all(frame.drawing.pixel(0, 0)[0] > 230 for frame in decoded.costumes[:3]))
                self.assertGreater(decoded.costumes[3].drawing.pixel(0, 0)[2], 230)

    def test_mp4_composites_video_and_mixes_offset_trimmed_audio(self):
        project = Project.create(width=4, height=4)
        script_costumes(project.active_track.sprite, [60], hide=True)
        project.active_track.sprite.costumes[0].drawing = PixelDocument(4, 4, bytes((255, 0, 0, 255)) * 16)
        top = SpriteTrack(new_id(), "Blue", Sprite(new_id(), "Blue", 4, 4))
        script_costumes(top.sprite, [60], start=120, hide=True)
        add_stack(top.sprite, make_block("graphics", mode="hide"))
        top.sprite.costumes[0].drawing = PixelDocument(4, 4, bytes((0, 0, 255, 255)) * 16)
        project.add_visual_track(top)
        data = BytesIO()
        with wave.open(data, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(48000)
            output.writeframes(b"\0\0" * 12000 + b"".join(
                struct.pack("<h", round(12000 * math.sin(2 * math.pi * 440 * i / 48000)))
                for i in range(36000)))
        for tick in (60, 120):
            script_sound(project, AudioClip(
                new_id(), "audio/wav", data.getvalue(), 1000, trim_ms=250, volume=50), start=tick)
        disabled = SpriteTrack(new_id(), "Disabled", Sprite(new_id(), "Disabled", 1, 1), enabled=False)
        project.add_visual_track(disabled)
        script_sound(project, AudioClip(new_id(), "audio/wav", b"invalid but disabled", 2300), sprite=disabled.sprite)
        project.set_duration_ticks(276)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeline.mp4"
            save_timeline_mp4(path, project)
            self.assertTrue(probe_mp4(path)["has_audio"])
            sprite, _ = load_mp4(path, sample_ticks=6)
            self.assertEqual(sprite.costume_count, 46)
            for index, expected in ((2, (255, 0, 0)), (12, (255, 255, 255)),
                                    (22, (0, 0, 255)), (40, (255, 255, 255))):
                actual = sprite.costumes[index].drawing.pixel(0, 0)
                self.assertTrue(all(abs(a - b) < 20 for a, b in zip(actual, expected)), (index, actual))
            decoded = subprocess.run([ffmpeg_executable(), "-v", "error", "-i", str(path),
                                      "-map", "0:a:0", "-ac", "1", "-ar", "48000",
                                      "-f", "s16le", "pipe:1"], capture_output=True, timeout=20)
            self.assertEqual(decoded.returncode, 0, decoded.stderr)
            samples = array("h", decoded.stdout)
            def rms(start, end):
                segment = samples[round(start * 48000):round(end * 48000)]
                return math.sqrt(sum(value * value for value in segment) / len(segment))
            self.assertLess(rms(0.1, 0.3), 10)
            self.assertGreater(rms(0.6, 0.8), 3000)
            self.assertAlmostEqual(rms(1.05, 1.2) / rms(0.6, 0.8), 2, delta=0.2)
            self.assertAlmostEqual(rms(1.4, 1.6) / rms(0.6, 0.8), 1, delta=0.2)
            self.assertLess(rms(1.9, 2.1), 10)
            project.set_duration_ticks(90)
            save_timeline_mp4(path, project)
            self.assertAlmostEqual(probe_mp4(path)["duration"], 0.75, delta=1 / 120)
            shortened, _ = load_mp4(path, sample_ticks=6)
            self.assertEqual(shortened.costume_count, 15)

    def test_mp4_cancel_and_limits(self):
        project = Project.create(width=2, height=2)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeline.mp4"
            path.write_bytes(b"original")
            with self.assertRaisesRegex(MediaError, "canceled"):
                save_timeline_mp4(path, project, progress=lambda current, total: False)
            self.assertEqual(path.read_bytes(), b"original")
            self.assertEqual(list(Path(folder).iterdir()), [path])
        project.set_duration_ticks(432001)
        with self.assertRaisesRegex(MediaError, "one hour"):
            timeline_mp4_frame_count(project)
        project.set_duration_ticks(5000)
        self.assertEqual(timeline_mp4_frame_count(project), 5000)
