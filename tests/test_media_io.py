import subprocess
import tempfile
from pathlib import Path
import unittest
import wave
from io import BytesIO
from unittest.mock import Mock

import pytest

from fivegraft import media_io
from fivegraft.media_io import MediaError, ffmpeg_executable, load_mp4, probe_mp4, save_mp4, verify_audio
from fivegraft.animation import new_id
from fivegraft.project import Project, SpriteTrack
from script_helpers import script_costumes


class MediaIoTests(unittest.TestCase):
    def test_silent_video_odd_dimensions_and_audio_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            silent = Path(folder) / "silent.mp4"
            project = Project.create(width=3, height=3)
            project.set_duration_ticks(60)
            sprite = project.active_track.sprite
            script_costumes(sprite, [60])
            sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
            self.assertEqual(save_mp4(silent, project, sprite), (4, 4))
            self.assertEqual(probe_mp4(silent)["width"], 4)
            imported, audio = load_mp4(silent, sample_ticks=60)
            self.assertEqual(imported.costume_count, 1)
            self.assertIsNone(audio)
            with self.assertRaisesRegex(MediaError, "canceled"):
                load_mp4(silent, sample_ticks=60, progress=lambda current, total: False)
            canceled = Path(folder) / "canceled.mp4"
            with self.assertRaisesRegex(MediaError, "canceled"):
                save_mp4(canceled, project, sprite, progress=lambda current, total: False)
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
            imported_project = Project.create(width=imported.width, height=imported.height)
            imported_project.add_visual_track(SpriteTrack(new_id(), imported.name, imported))
            imported_project.set_duration_ticks(120)
            save_mp4(output, imported_project, imported)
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


@pytest.mark.parametrize("duration,size,frame_error,memory_error", [
    (40, 1, True, False),
    (1, 1024, False, True),
    (40, 1024, True, True),
])
def test_import_reports_only_exceeded_limits(monkeypatch, duration, size, frame_error, memory_error):
    monkeypatch.setattr(media_io, "probe_mp4", lambda path: {
        "duration": duration, "width": size, "height": size, "has_audio": False})
    decoder = Mock(side_effect=AssertionError("Oversized import must not start decoding"))
    monkeypatch.setattr(media_io, "ffmpeg_executable", decoder)
    with pytest.raises(MediaError) as error:
        load_mp4("video.mp4")
    message = str(error.value)
    assert ("frame count:" in message) == frame_error
    assert ("decoded pixels:" in message) == memory_error
    if frame_error:
        assert "Estimated frame count: 4,800; limit: 4,096 frames." in message
    if memory_error:
        byte_count = duration * 120 * size * size * 4
        assert f"Estimated decoded pixels: {byte_count:,} bytes" in message
        assert "at 1024 x 1024; limit: 256 MiB." in message
    decoder.assert_not_called()


@pytest.mark.parametrize("frame_limit,byte_limit,frame_error,memory_error", [
    (2, 64, True, False), (64, 8, False, True), (2, 8, True, True),
])
def test_decoder_reports_actual_limit_when_estimate_is_low(
        monkeypatch, frame_limit, byte_limit, frame_error, memory_error):
    monkeypatch.setattr(media_io, "MAX_COSTUMES", frame_limit)
    monkeypatch.setattr(media_io, "MAX_DECODED_BYTES", byte_limit)
    monkeypatch.setattr(media_io, "probe_mp4", lambda path: {
        "duration": 1, "width": 1, "height": 1, "has_audio": False})
    monkeypatch.setattr(media_io, "ffmpeg_executable", lambda: "ffmpeg")
    process = Mock(stdout=BytesIO(bytes(12)))
    process.poll.return_value = 0
    monkeypatch.setattr(media_io.subprocess, "Popen", lambda *args, **kwargs: process)
    with pytest.raises(MediaError) as error:
        load_mp4("video.mp4", sample_ticks=120)
    message = str(error.value)
    assert "Estimated" not in message
    assert ("frame count: 3; limit: 2 frames." in message) == frame_error
    assert ("decoded pixels: 12 bytes" in message) == memory_error
    assert process.stdout.closed


if __name__ == "__main__":
    unittest.main()
