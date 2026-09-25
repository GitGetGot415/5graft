from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from PIL import Image

from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_io import (FORMAT_ID, SCHEMA_VERSION, ProjectFormatError,
                                  ProjectSaveError, load_project, save_project)


def png_bytes(size=(2, 2), mode="RGBA"):
    output = BytesIO()
    Image.new(mode, size, (1, 2, 3, 4) if mode == "RGBA" else (1, 2, 3)).save(output, "PNG")
    return output.getvalue()


def manifest(image_id="image_one", path="images/image_one.png", **updates):
    value = {
        "format": FORMAT_ID,
        "schema_version": SCHEMA_VERSION,
        "name": "Fixture",
        "active_image_id": image_id,
        "images": [{"id": image_id, "name": "Image", "visible": True,
                    "width": 2, "height": 2, "path": path}],
    }
    value.update(updates)
    return value


class ProjectIoTests(unittest.TestCase):
    def test_archive_round_trip_preserves_metadata_and_rgba(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roundtrip.5graft"
            project = Project.create("Exact pixels", 2, 2)
            project.active_image.name = "Front"
            project.active_document.set_pixel(0, 0, (0, 1, 254, 255))
            project.active_document.set_pixel(1, 1, (255, 0, 127, 3))
            back = project.add_image("Back", PixelDocument(1, 3))
            back.visible = False
            back.document.set_pixel(0, 2, (11, 22, 33, 44))
            save_project(path, project)
            self.assertFalse(project.dirty)
            self.assertEqual(project.name, "roundtrip")
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(set(archive.namelist()), {
                    "manifest.json", *(f"images/{image.id}.png" for image in project.images)})
            loaded = load_project(path)
            self.assertEqual(loaded.name, "roundtrip")
            self.assertEqual([image.name for image in loaded.images], ["Front", "Back"])
            self.assertEqual([(image.document.width, image.document.height) for image in loaded.images],
                             [(2, 2), (1, 3)])
            self.assertFalse(loaded.images[1].visible)
            self.assertEqual(bytes(loaded.images[0].document.pixels),
                             bytes(project.images[0].document.pixels))
            self.assertEqual(bytes(loaded.images[1].document.pixels),
                             bytes(project.images[1].document.pixels))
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
            with zipfile.ZipFile(renamed) as archive:
                self.assertEqual(json.loads(archive.read("manifest.json"))["name"], "Original")

            save_project(renamed, loaded)
            with zipfile.ZipFile(renamed) as archive:
                self.assertEqual(json.loads(archive.read("manifest.json"))["name"], "New name")
            self.assertEqual(load_project(renamed).name, "New name")

    def test_legacy_same_size_project_opens_and_saves_as_new_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.5graft"
            data = manifest(schema_version=1, width=2, height=2)
            del data["images"][0]["width"]
            del data["images"][0]["height"]
            self._write_archive(path, data, {"images/image_one.png": png_bytes()})
            project = load_project(path)
            self.assertEqual((project.width, project.height), (2, 2))
            project.add_image("Different", PixelDocument(3, 1))
            save_project(path, project)
            with zipfile.ZipFile(path) as archive:
                saved = json.loads(archive.read("manifest.json"))
            self.assertEqual(saved["schema_version"], SCHEMA_VERSION)
            self.assertEqual([(entry["width"], entry["height"]) for entry in saved["images"]],
                             [(2, 2), (3, 1)])

    def test_schema_two_project_opens_without_animation_or_dirty_marker(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "schema-two.5graft"
            self._write_archive(path, manifest(schema_version=2),
                                {"images/image_one.png": png_bytes()})
            project = load_project(path)
            self.assertEqual(project.animations, [])
            self.assertIsNone(project.active_animation_id)
            self.assertFalse(project.dirty)

    def test_failed_atomic_replace_keeps_old_file_and_project_dirty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "safe.5graft"
            project = Project.create("Safe", 2, 2)
            save_project(path, project)
            before = path.read_bytes()
            project.active_document.begin_action()
            project.active_document.set_pixel(0, 0, (9, 9, 9, 9))
            project.active_document.commit_action()
            with patch("fivegraft.project_io.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(ProjectSaveError):
                    save_project(path, project)
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(project.dirty)

    def _write_archive(self, path: Path, data: dict, members: dict[str, bytes]) -> None:
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps(data))
            for name, payload in members.items():
                archive.writestr(name, payload)

    def test_rejects_unsupported_version_traversal_and_missing_image(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.5graft"
            self._write_archive(path, manifest(schema_version=99), {"images/image_one.png": png_bytes()})
            with self.assertRaisesRegex(ProjectFormatError, "newer schema"):
                load_project(path)
            self._write_archive(path, manifest(), {"images/image_one.png": png_bytes(), "../escape": b"x"})
            with self.assertRaisesRegex(ProjectFormatError, "unsafe"):
                load_project(path)
            self._write_archive(path, manifest(), {})
            with self.assertRaisesRegex(ProjectFormatError, "missing image"):
                load_project(path)

    def test_rejects_mismatched_or_non_rgba_png_and_duplicate_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad-image.5graft"
            self._write_archive(path, manifest(), {"images/image_one.png": png_bytes((1, 2))})
            with self.assertRaisesRegex(ProjectFormatError, "dimensions"):
                load_project(path)
            self._write_archive(path, manifest(), {"images/image_one.png": png_bytes(mode="RGB")})
            with self.assertRaisesRegex(ProjectFormatError, "8-bit RGBA"):
                load_project(path)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("manifest.json", json.dumps(manifest()))
                    archive.writestr("images/image_one.png", png_bytes())
                    archive.writestr("images/image_one.png", png_bytes())
            with self.assertRaisesRegex(ProjectFormatError, "duplicate member"):
                load_project(path)


if __name__ == "__main__":
    unittest.main()
