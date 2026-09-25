import subprocess
import tempfile
from pathlib import Path
import unittest
import wave

from fivegraft.media_io import MediaError, ffmpeg_executable, load_mp4, probe_mp4, save_mp4, verify_audio
from fivegraft.project import Project


class MediaIoTests(unittest.TestCase):
    def test_silent_video_odd_dimensions_and_audio_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            silent = Path(folder) / "silent.mp4"
            project = Project.create(width=2, height=2)
            animation = project.add_animation(width=3, height=3, fps=2)
            animation.active_shot.drawing.set_pixel(0, 0, (255, 0, 0, 255))
            self.assertEqual(save_mp4(silent, animation, project), (4, 4))
            self.assertEqual(probe_mp4(silent)["width"], 4)
            imported = load_mp4(silent, fps=2)
            self.assertEqual((len(imported.shots), len(imported.sources)), (1, 1))
            self.assertIsNone(imported.audio)
            with self.assertRaisesRegex(MediaError, "canceled"):
                load_mp4(silent, fps=2, progress=lambda current, total: False)
            canceled = Path(folder) / "canceled.mp4"
            with self.assertRaisesRegex(MediaError, "canceled"):
                save_mp4(canceled, animation, project, progress=lambda current, total: False)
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
            imported = load_mp4(sound, fps=2)
            self.assertEqual(len(imported.shots), 2)
            self.assertIsNotNone(imported.audio)
            project.animations.append(imported)
            save_mp4(output, imported, project)
            self.assertTrue(probe_mp4(output)["has_audio"])
            measured = subprocess.run([
                ffmpeg_executable(), "-hide_banner", "-i", str(output),
                "-vn", "-af", "volumedetect", "-f", "null", "-",
            ], capture_output=True, timeout=20)
            self.assertEqual(measured.returncode, 0)
            self.assertIn("mean_volume:", measured.stderr.decode(errors="replace"))
            self.assertNotIn("mean_volume: -inf", measured.stderr.decode(errors="replace"))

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


if __name__ == "__main__":
    unittest.main()
