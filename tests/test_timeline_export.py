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

from PIL import Image

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.animation_io import SpriteIoError, save_apng
from fivegraft.media_io import MediaError, ffmpeg_executable, load_mp4, probe_mp4, save_mp4
from fivegraft.model import PixelDocument
from script_helpers import script_costumes
from fivegraft.project import SpriteTrack, Project
from fivegraft.timeline_export import save_timeline_apng, save_timeline_mp4, timeline_mp4_frame_count


class TimelineExportTests(unittest.TestCase):
    def test_positioned_sprite_exports_own_size_and_timeline_exports_stage(self):
        project = Project.create(width=4, height=4)
        sprite = project.active_track.sprite
        sprite.resize_canvas(3, 2)
        sprite.set_position(-1, 2)
        sprite.active_costume.drawing = PixelDocument(3, 2, bytes((80, 160, 240, 128)) * 6)
        sprite.active_costume.drawing.set_pixel(0, 0, (7, 8, 9, 0))
        script_costumes(sprite)
        with tempfile.TemporaryDirectory() as folder:
            row = Path(folder) / "row.png"
            timeline = Path(folder) / "timeline.png"
            save_apng(row, sprite)
            save_timeline_apng(timeline, project)
            with Image.open(row) as image:
                self.assertEqual(image.size, (3, 2))
                self.assertEqual(image.convert("RGBA").tobytes(), bytes(sprite.active_costume.drawing.pixels))
            with Image.open(timeline) as image:
                self.assertEqual(image.size, (4, 4))
                self.assertEqual(image.convert("RGBA").tobytes(), bytes(project.composite(0).pixels))
                self.assertEqual(image.getpixel((0, 2)), (80, 160, 240, 128))
                self.assertEqual(image.getpixel((2, 2)), (0, 0, 0, 0))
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
            for name, exporter, source in (("row", save_apng, sprite), ("timeline", save_timeline_apng, project)):
                path = Path(folder) / f"{name}.png"
                exporter(path, source)
                with Image.open(path) as image:
                    self.assertEqual(image.n_frames, 2)
                    self.assertAlmostEqual(image.info["duration"], 250)
                    self.assertEqual(image.convert("RGBA").getpixel((0, 0)), (255, 0, 0, 255))
                    image.seek(1)
                    self.assertAlmostEqual(image.info["duration"], 1000 / 12)
                    self.assertEqual(image.convert("RGBA").getpixel((0, 0)), (0, 0, 255, 255))
            for name, exporter, source in (("row", save_mp4, sprite), ("timeline", save_timeline_mp4, project)):
                path = Path(folder) / f"{name}.mp4"
                exporter(path, source)
                decoded, _ = load_mp4(path, sample_ticks=10)
                self.assertEqual(decoded.costume_count, 4)
                self.assertTrue(all(frame.drawing.pixel(0, 0)[0] > 230 for frame in decoded.costumes[:3]))
                self.assertGreater(decoded.costumes[3].drawing.pixel(0, 0)[2], 230)

    def test_apng_matches_every_playback_tick_including_gaps_layers_and_audio_tail(self):
        project = Project.create(width=2, height=2)
        bottom = project.active_track
        bottom.sprite.active_costume.drawing.set_pixel(0, 0, (31, 63, 95, 128))
        bottom.sprite.add_costume(PixelDocument(2, 2, bytes((12, 34, 56, 255)) * 4))
        top = SpriteTrack(new_id(), "Overlay", Sprite(new_id(), "Overlay", 2, 2))
        script_costumes(bottom.sprite, [17, 18], start=3, hide=True)
        script_costumes(top.sprite, [9], start=12, hide=True)
        top.sprite.active_costume.drawing.set_pixel(0, 0, (240, 50, 110, 127))
        project.add_visual_track(top)
        hidden = SpriteTrack(new_id(), "Hidden", Sprite(new_id(), "Hidden", 2, 2), enabled=False)
        hidden.sprite.active_costume.drawing.set_pixel(0, 0, (0, 255, 0, 255))
        project.add_visual_track(hidden)
        script_sound(project, AudioClip(new_id(), "audio/wav", b"unused", 1000))
        project.mark_saved()
        selection = project.active_visual_track_id
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeline.png"
            save_timeline_apng(path, project)
            with Image.open(path) as image:
                self.assertEqual(image.info["loop"], 1)
                tick = 0
                for index in range(image.n_frames):
                    image.seek(index)
                    ticks = round(image.info["duration"] * 120 / 1000)
                    self.assertGreater(ticks, 0)
                    for offset in range(ticks):
                        self.assertEqual(image.convert("RGBA").tobytes(), bytes(project.composite(tick + offset).pixels))
                    tick += ticks
                self.assertEqual(tick, project.duration_ticks)
        self.assertFalse(project.dirty)
        self.assertEqual(project.active_visual_track_id, selection)
        self.assertEqual(project.playhead_tick, 0)

    def test_apng_splits_long_holds_and_cancel_preserves_destination(self):
        project = Project.create(width=1, height=1)
        script_costumes(project.active_track.sprite, start=70000)
        project.set_duration_ticks(70010)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeline.png"
            save_timeline_apng(path, project)
            with Image.open(path) as image:
                self.assertEqual(image.n_frames, 3)
                duration = 0
                for index in range(image.n_frames):
                    image.seek(index)
                    duration += image.info["duration"]
                self.assertAlmostEqual(duration, project.duration_ticks * 1000 / 120)
            original = path.read_bytes()
            with self.assertRaisesRegex(SpriteIoError, "canceled"):
                save_timeline_apng(path, project, progress=lambda current, total: False)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_mp4_composites_video_and_mixes_offset_trimmed_audio(self):
        project = Project.create(width=4, height=4)
        script_costumes(project.active_track.sprite, [60], hide=True)
        project.active_track.sprite.costumes[0].drawing = PixelDocument(4, 4, bytes((255, 0, 0, 255)) * 16)
        top = SpriteTrack(new_id(), "Blue", Sprite(new_id(), "Blue", 4, 4))
        script_costumes(top.sprite, [60], start=120, hide=True)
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
