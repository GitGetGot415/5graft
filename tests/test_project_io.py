from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from PIL import Image

from fivegraft.project import Project
from fivegraft.project_io import (FORMAT_ID, SCHEMA_VERSION, ProjectFormatError,
                                  ProjectSaveError, load_project, save_project)


def png_bytes(size=(2, 2), mode="RGBA"):
    output = BytesIO()
    Image.new(mode, size, (1, 2, 3, 4) if mode == "RGBA" else (1, 2, 3)).save(output, "PNG")
    return output.getvalue()


def manifest(**updates):
    value = {
        "format": FORMAT_ID, "schema_version": SCHEMA_VERSION, "name": "Fixture",
        "active_animation_id": "animation_one",
        "animations": [{"id": "animation_one", "name": "Frames", "width": 2, "height": 2,
                        "fps": 12, "loop": 0, "active_frame_id": "frame_one",
                        "frames": [{"id": "frame_one", "path": "animations/animation_one/frames/frame_one.png"}],
                        "audio": None}],
    }
    value.update(updates)
    return value


class ProjectIoTests(unittest.TestCase):
    def test_archive_round_trip_preserves_metadata_and_exact_rgba_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roundtrip.5graft"
            project = Project.create("Exact pixels", 2, 2)
            first = project.active_animation
            first.name = "Front"
            first.active_frame.drawing.set_pixel(0, 0, (0, 1, 254, 255))
            first.active_frame.drawing.set_pixel(1, 1, (255, 0, 127, 3))
            second = first.add_frame(duplicate=True)
            second.drawing.set_pixel(0, 0, (11, 22, 33, 44))
            project.add_animation("Other", 1, 3)
            save_project(path, project)
            self.assertFalse(project.dirty)
            with zipfile.ZipFile(path) as archive:
                saved_manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual(saved_manifest["schema_version"], 5)
                self.assertNotIn("images", saved_manifest)
                self.assertEqual(len([name for name in archive.namelist() if "/frames/" in name]), 3)
            loaded = load_project(path)
            self.assertEqual([item.name for item in loaded.animations], ["Front", "Other"])
            self.assertEqual(loaded.animations[0].frames[0].drawing.pixel(1, 1), (255, 0, 127, 3))
            self.assertEqual(loaded.animations[0].frames[1].drawing.pixel(0, 0), (11, 22, 33, 44))
            self.assertEqual(loaded.active_animation.name, "Other")
            self.assertFalse(loaded.dirty)

    def test_external_filename_rename_sets_project_name_and_next_save_syncs_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / "Original.5graft"
            renamed = Path(folder) / "New name.5graft"
            project = Project.create("Old archive name", 2, 2)
            project.active_document.set_pixel(1, 1, (9, 8, 7, 6))
            save_project(original, project)
            original.rename(renamed)
            loaded = load_project(renamed)
            self.assertEqual(loaded.name, "New name")
            self.assertFalse(loaded.dirty)
            self.assertEqual(loaded.active_document.pixel(1, 1), (9, 8, 7, 6))
            save_project(renamed, loaded)
            with zipfile.ZipFile(renamed) as archive:
                self.assertEqual(json.loads(archive.read("manifest.json"))["name"], "New name")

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

    def _write_archive(self, path, data, members):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps(data))
            for name, payload in members.items():
                archive.writestr(name, payload)

    def test_rejects_old_schema_images_traversal_and_missing_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.5graft"
            frame_path = "animations/animation_one/frames/frame_one.png"
            self._write_archive(path, manifest(schema_version=4), {frame_path: png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "unsupported schema version"):
                load_project(path)
            self._write_archive(path, manifest(schema_version=99), {frame_path: png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "newer schema"):
                load_project(path)
            self._write_archive(path, manifest(images=[]), {frame_path: png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "image entries"):
                load_project(path)
            self._write_archive(path, manifest(), {frame_path: png_bytes(), "../escape": b"x"})
            with self.assertRaisesRegex(ProjectFormatError, "unsafe"):
                load_project(path)
            self._write_archive(path, manifest(), {})
            with self.assertRaisesRegex(ProjectFormatError, "Missing"):
                load_project(path)

    def test_rejects_mismatched_or_non_rgba_png_and_duplicate_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad-frame.5graft"
            frame_path = "animations/animation_one/frames/frame_one.png"
            self._write_archive(path, manifest(), {frame_path: png_bytes((1, 2))})
            with self.assertRaisesRegex(ProjectFormatError, "dimensions"):
                load_project(path)
            self._write_archive(path, manifest(), {frame_path: png_bytes(mode="RGB")})
            with self.assertRaisesRegex(ProjectFormatError, "8-bit RGBA"):
                load_project(path)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("manifest.json", json.dumps(manifest()))
                    archive.writestr(frame_path, png_bytes())
                    archive.writestr(frame_path, png_bytes())
            with self.assertRaisesRegex(ProjectFormatError, "duplicate member"):
                load_project(path)


if __name__ == "__main__":
    unittest.main()
