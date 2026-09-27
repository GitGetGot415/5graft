import subprocess
import tempfile
from pathlib import Path
import unittest
import wave

from fivegraft.media_io import MediaError, ffmpeg_executable, load_mp4, probe_mp4, save_mp4, verify_audio
from fivegraft.project import Project
from script_helpers import script_costumes


class MediaIoTests(unittest.TestCase):
    def test_silent_video_odd_dimensions_and_audio_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            silent = Path(folder) / "silent.mp4"
            project = Project.create(width=3, height=3)
            sprite = project.active_track.sprite
            script_costumes(sprite, [60])
            sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
            self.assertEqual(save_mp4(silent, sprite), (4, 4))
            self.assertEqual(probe_mp4(silent)["width"], 4)
            imported, audio = load_mp4(silent, sample_ticks=60)
            self.assertEqual(imported.costume_count, 1)
            self.assertIsNone(audio)
            with self.assertRaisesRegex(MediaError, "canceled"):
                load_mp4(silent, sample_ticks=60, progress=lambda current, total: False)
            canceled = Path(folder) / "canceled.mp4"
            with self.assertRaisesRegex(MediaError, "canceled"):
                save_mp4(canceled, sprite, progress=lambda current, total: False)
            self.assertFalse(canceled.exists())

            sound = Path(folder) / "sound.mp4"
            output = Path(folder) / "sound-export.mp4"
            generated = subprocess.run([
                ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=red:s=4x4:r=2:d=1",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                "-c:v", "libx264", "-c:a", "aac", "-shortest", str(sound),
            ], capture_output=True, timeout=20)
            self.assertEqual(generated.returncode, 0, generated.stderr.decode(errors="replace"))
            imported, audio = load_mp4(sound, sample_ticks=60)
            self.assertEqual(imported.costume_count, 2)
            self.assertIsNotNone(audio)
            self.assertGreaterEqual(audio.duration_ms, 900)
            save_mp4(output, imported, duration_ticks=120)
            self.assertFalse(probe_mp4(output)["has_audio"])

    def test_corrupt_video_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "corrupt.mp4"
            path.write_bytes(b"not video")
            with self.assertRaises(MediaError):
                probe_mp4(path)

    def test_audio_is_decoded_before_embedding(self):
        with tempfile.TemporaryDirectory() as folder:
            valid = Path(folder) / "valid.wav"
            with wave.open(str(valid), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(8000)
                output.writeframes(b"\0\0" * 800)
            verify_audio(valid)
            corrupt = Path(folder) / "corrupt.wav"
            corrupt.write_bytes(b"RIFFdata")
            with self.assertRaisesRegex(MediaError, "could not be decoded"):
                verify_audio(corrupt)

    def test_video_audio_is_not_truncated_to_visual_frame_duration(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "long-audio.mp4"
            result = subprocess.run([
                ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=blue:s=4x4:r=1:d=1",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                "-c:v", "libx264", "-c:a", "aac", str(source),
            ], capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            sprite, audio = load_mp4(source, sample_ticks=120)
            self.assertEqual(sprite.costume_count, 1)
            self.assertIsNotNone(audio)
            self.assertGreaterEqual(audio.duration_ms, 1900)


if __name__ == "__main__":
    unittest.main()
