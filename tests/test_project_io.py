from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from PIL import Image

from fivegraft.animation import AudioClip, ProjectAnimation, new_id
from fivegraft.project import AnimationTrack, AudioTrack, Project
from fivegraft.project_io import (FORMAT_ID, SCHEMA_VERSION, ProjectFormatError,
                                  ProjectSaveError, load_project, save_project)


def png_bytes(size=(2, 2), mode="RGBA"):
    output = BytesIO()
    Image.new(mode, size, (1, 2, 3, 4) if mode == "RGBA" else (1, 2, 3)).save(output, "PNG")
    return output.getvalue()


def manifest(**updates):
    value = {
        "format": FORMAT_ID, "schema_version": SCHEMA_VERSION, "name": "Fixture",
        "created_at": "2026-01-01T00:00:00Z", "modified_at": "2026-01-01T00:00:00Z",
        "stage": {"width": 2, "height": 2}, "active_visual_track_id": "track_one",
        "active_frame_id": "frame_one", "playhead_tick": 0,
        "visual_tracks": [{"id": "track_one", "name": "One",
                           "enabled": True, "start_tick": 0, "fps": 12, "loop": 0,
                           "width": 2, "height": 2, "x": 0, "y": 0,
                           "program": {"stacks": [], "execution_order": []},
                           "frames": [{"id": "frame_one", "path": "tracks/track_one/frames/frame_one.png",
                                       "duration_frames": 1}]}],
        "audio_tracks": [],
    }
    value.update(updates)
    return value


class ProjectIoTests(unittest.TestCase):
    def _write_archive(self, path, data, members):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps(data))
            for name, payload in members.items():
                archive.writestr(name, payload)

    def test_schema_ten_round_trip_multiple_rows_and_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roundtrip.5graft"
            project = Project.create("Exact pixels", 2, 2)
            project.active_document.set_pixel(0, 0, (0, 1, 254, 255))
            for kind in ("apng", "mp4"):
                animation = ProjectAnimation(new_id(), kind, 3, 4, fps=7, x=-1, y=3)
                animation.active_frame.drawing.set_pixel(1, 1, (255, 0, 127, 3))
                project.add_visual_track(AnimationTrack(new_id(), kind, animation,
                                                        enabled=kind == "apng", start_tick=17))
            for index in range(2):
                clip = AudioClip(new_id(), "audio/wav", b"RIFFdata" + bytes([index]), 1000, 30, 80)
                project.add_audio_track(AudioTrack(new_id(), f"Audio {index}", clip,
                                                   bool(index), 8))
            project.playhead_tick = 19
            project.move_track(project.audio_tracks[0].id, 1)
            save_project(path, project)
            self.assertFalse(project.dirty)
            with zipfile.ZipFile(path) as archive:
                saved = json.loads(archive.read("manifest.json"))
                self.assertEqual(saved["schema_version"], 10)
                self.assertEqual(len(saved["visual_tracks"]), 3)
                for row in saved["visual_tracks"]:
                    self.assertNotIn("source_kind", row)
                    with Image.open(BytesIO(archive.read(row["frames"][0]["path"]))) as image:
                        self.assertEqual(image.size, (row["width"], row["height"]))
                self.assertEqual(len(saved["audio_tracks"]), 2)
            loaded = load_project(path)
            self.assertEqual(loaded.timeline_order, project.timeline_order)
            self.assertEqual([t.name for t in loaded.visual_tracks], ["Exact pixels", "apng", "mp4"])
            self.assertEqual([t.enabled for t in loaded.visual_tracks], [True, True, False])
            self.assertEqual(loaded.visual_tracks[1].animation.active_frame.drawing.pixel(1, 1),
                             (255, 0, 127, 3))
            self.assertEqual(loaded.audio_tracks[1].clip.volume, 80)
            self.assertEqual(loaded.playhead_tick, 19)
            self.assertEqual(loaded.active_visual_track_id, project.active_visual_track_id)
            self.assertFalse(loaded.dirty)
            for expected, actual in zip(project.visual_tracks, loaded.visual_tracks):
                a, b = expected.animation, actual.animation
                self.assertEqual((b.width, b.height, b.x, b.y), (a.width, a.height, a.x, a.y))
                self.assertEqual(bytes(b.active_frame.drawing.pixels), bytes(a.active_frame.drawing.pixels))
            self.assertEqual(bytes(project.composite(19).pixels), bytes(loaded.composite(19).pixels))

    def test_frame_durations_persist_and_old_schemas_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "held.5graft"
            project = Project.create(width=2, height=2)
            frame = project.active_track.animation.active_frame
            project.active_track.animation.set_frame_duration(frame.id, 5)
            save_project(path, project)
            loaded = load_project(path)
            self.assertEqual(loaded.active_track.animation.active_frame.duration_frames, 5)
            self.assertEqual(loaded.duration_ticks, 50)
            self.assertFalse(loaded.dirty)

            frame_path = "tracks/track_one/frames/frame_one.png"
            for version in range(1, 10):
                self._write_archive(path, manifest(schema_version=version), {frame_path: png_bytes()})
                with self.assertRaisesRegex(ProjectFormatError, "unsupported schema"):
                    load_project(path)
            for value in (0, -1, 4097, True, 1.5, None):
                data = manifest()
                data["visual_tracks"][0]["frames"][0]["duration_frames"] = value
                self._write_archive(path, data, {frame_path: png_bytes()})
                with self.assertRaisesRegex(ProjectFormatError, "duration_frames"):
                    load_project(path)

    def test_failed_atomic_replace_keeps_old_file_and_project_dirty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "safe.5graft"
            project = Project.create("Safe", 2, 2)
            save_project(path, project)
            before = path.read_bytes()
            project.active_document.set_pixel(0, 0, (9, 9, 9, 9))
            with patch("fivegraft.project_io.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(ProjectSaveError):
                    save_project(path, project)
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(project.dirty)

    def test_rejects_invalid_timeline_order(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad-order.5graft"
            frame_path = "tracks/track_one/frames/frame_one.png"
            for order in (None, "track_one", [], ["missing"],
                          ["track_one", "track_one"], [{}]):
                with self.subTest(order=order):
                    self._write_archive(path, manifest(timeline_order=order),
                                        {frame_path: png_bytes()})
                    with self.assertRaisesRegex(ProjectFormatError, "Timeline order"):
                        load_project(path)

    def test_rejects_old_schema_paths_members_and_bad_pngs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.5graft"
            frame_path = "tracks/track_one/frames/frame_one.png"
            self._write_archive(path, manifest(schema_version=6), {frame_path: png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "unsupported schema version"):
                load_project(path)
            self._write_archive(path, manifest(schema_version=99), {frame_path: png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "newer schema"):
                load_project(path)
            self._write_archive(path, manifest(), {frame_path: png_bytes(), "../escape": b"x"})
            with self.assertRaisesRegex(ProjectFormatError, "unsafe"):
                load_project(path)
            self._write_archive(path, manifest(), {})
            with self.assertRaisesRegex(ProjectFormatError, "Missing"):
                load_project(path)
            self._write_archive(path, manifest(), {frame_path: png_bytes((1, 2))})
            with self.assertRaisesRegex(ProjectFormatError, "dimensions"):
                load_project(path)
            self._write_archive(path, manifest(), {frame_path: png_bytes(mode="RGB")})
            with self.assertRaisesRegex(ProjectFormatError, "8-bit RGBA"):
                load_project(path)
            duplicate = manifest()
            duplicate["visual_tracks"].append(dict(duplicate["visual_tracks"][0]))
            self._write_archive(path, duplicate, {frame_path: png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "Duplicate project ID"):
                load_project(path)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("manifest.json", json.dumps(manifest()))
                    archive.writestr(frame_path, png_bytes())
                    archive.writestr(frame_path, png_bytes())
            with self.assertRaisesRegex(ProjectFormatError, "duplicate member"):
                load_project(path)

    def test_rejects_duplicate_json_keys_unexpected_member_and_rgba_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.5graft"
            frame_path = "tracks/track_one/frames/frame_one.png"
            manifest_text = json.dumps(manifest()).replace('"name": "Fixture"',
                                                          '"name": "Fixture", "name": "Duplicate"', 1)
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", manifest_text)
                archive.writestr(frame_path, png_bytes())
            with self.assertRaisesRegex(ProjectFormatError, "Duplicate manifest field"):
                load_project(path)
            self._write_archive(path, manifest(), {frame_path: png_bytes(), "extra.bin": b"x"})
            with self.assertRaisesRegex(ProjectFormatError, "unexpected files"):
                load_project(path)
            large = manifest()
            large["visual_tracks"][0].update(width=4096, height=4096)
            large["visual_tracks"][0]["frames"] = [
                {"id": f"frame_{i}", "path": f"tracks/track_one/frames/frame_{i}.png"}
                for i in range(9)]
            self._write_archive(path, large, {})
            with self.assertRaisesRegex(ProjectFormatError, "512 MiB"):
                load_project(path)

    def test_animation_geometry_is_required_and_validated_before_decoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "geometry.5graft"
            frame_path = "tracks/track_one/frames/frame_one.png"
            for field in ("width", "height", "x", "y"):
                values = [None, True, 1.5, "1"]
                if field in ("width", "height"):
                    values += [0, -1, 4097]
                for value in values:
                    with self.subTest(field=field, value=value):
                        data = manifest()
                        if value is None:
                            del data["visual_tracks"][0][field]
                        else:
                            data["visual_tracks"][0][field] = value
                        self._write_archive(path, data, {frame_path: png_bytes()})
                        with self.assertRaisesRegex(ProjectFormatError, field):
                            load_project(path)
            data = manifest(stage={"width": 4096, "height": 4096})
            self._write_archive(path, data, {frame_path: png_bytes()})
            with patch("fivegraft.project_io.MAX_PROJECT_RGBA_BYTES", 16):
                loaded = load_project(path)
            self.assertEqual(loaded.rgba_bytes, 16)


if __name__ == "__main__":
    unittest.main()
