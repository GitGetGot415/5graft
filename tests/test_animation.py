import json
import tempfile
from pathlib import Path
import unittest
import zipfile
from io import BytesIO

from PIL import Image

from fivegraft.animation import AudioClip, new_id
from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_io import ProjectFormatError, load_project, save_project


class AnimationTests(unittest.TestCase):
    def test_each_frame_owns_exact_pixels_and_reordering_changes_playback(self):
        project = Project.create(width=2, height=2)
        animation = project.add_animation("Walk", 2, 2, 12)
        first = animation.active_frame
        first.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        second = animation.add_frame(duplicate=True)
        second.drawing.set_pixel(0, 0, (5, 6, 7, 8))
        self.assertEqual(first.drawing.pixel(0, 0), (1, 2, 3, 4))
        self.assertEqual(animation.frames[1].drawing.pixel(0, 0), (5, 6, 7, 8))
        self.assertEqual(animation.duration, 2 / 12)
        animation.move_frame(second.id, -1)
        self.assertEqual(animation.frames[0].drawing.pixel(0, 0), (5, 6, 7, 8))
        animation.delete_frame(first.id)
        self.assertEqual(animation.frame_count, 1)
        with self.assertRaisesRegex(ValueError, "final frame"):
            animation.delete_frame(second.id)

    def test_frames_and_project_images_are_independent(self):
        project = Project.create(width=2, height=2)
        project.active_document.set_pixel(0, 0, (255, 0, 0, 255))
        animation = project.add_animation(width=3, height=3)
        source = PixelDocument(3, 3, bytes((1, 2, 3, 4)) * 9)
        frame = animation.add_frame(source)
        source.set_pixel(0, 0, (9, 9, 9, 9))
        frame.drawing.set_pixel(1, 1, (8, 7, 6, 5))
        self.assertEqual(frame.drawing.pixel(0, 0), (1, 2, 3, 4))
        self.assertEqual(project.active_document.pixel(1, 1), (0, 0, 0, 0))
        animation.resize_stage(2, 2)
        self.assertEqual([(item.drawing.width, item.drawing.height) for item in animation.frames],
                         [(2, 2), (2, 2)])

    def test_schema_four_round_trip_stores_one_png_per_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "animation.5graft"
            project = Project.create(width=2, height=2)
            animation = project.add_animation(width=2, height=2)
            animation.active_frame.drawing.set_pixel(1, 1, (12, 34, 56, 78))
            animation.active_frame.drawing.set_pixel(0, 0, (7, 8, 9, 0))
            animation.add_frame(duplicate=True)
            animation.audio = AudioClip(new_id(), "audio/wav", b"RIFFdata", volume=80)
            save_project(path, project)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                members = {name: archive.read(name) for name in archive.namelist()}
            self.assertEqual(manifest["schema_version"], 4)
            self.assertEqual(len(manifest["animations"][0]["frames"]), 2)
            self.assertNotIn("sources", manifest["animations"][0])
            self.assertEqual(len([name for name in members if "/frames/" in name]), 2)
            loaded = load_project(path)
            self.assertFalse(loaded.dirty)
            self.assertEqual(loaded.active_animation.frames[1].drawing.pixel(1, 1), (12, 34, 56, 78))
            self.assertEqual(loaded.active_animation.frames[0].drawing.pixel(0, 0), (7, 8, 9, 0))
            self.assertEqual(loaded.active_animation.audio.volume, 80)
            del members[f"animations/{animation.id}/frames/{animation.frames[0].id}.png"]
            with zipfile.ZipFile(path, "w") as archive:
                for name, payload in members.items():
                    archive.writestr(name, payload)
            with self.assertRaises(ProjectFormatError):
                load_project(path)

    def test_schema_three_sprite_motion_is_flattened_to_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.5graft"
            project = Project.create(width=2, height=2)
            image = project.active_image
            image.document.set_pixel(0, 0, (250, 10, 20, 255))
            animation_id, shot_id, source_id, instance_id = (new_id() for _ in range(4))

            def png(document):
                output = BytesIO()
                Image.frombytes("RGBA", (document.width, document.height),
                                bytes(document.pixels)).save(output, "PNG")
                return output.getvalue()

            manifest = {
                "format": "5graft-project", "schema_version": 3, "name": "old",
                "active_image_id": image.id, "active_animation_id": animation_id,
                "images": [{"id": image.id, "name": image.name, "visible": True,
                            "width": 2, "height": 2, "path": f"images/{image.id}.png"}],
                "animations": [{
                    "id": animation_id, "name": "Moving", "width": 2, "height": 2,
                    "fps": 12, "loop": 0, "active_shot_id": shot_id,
                    "shots": [{"id": shot_id, "hold_ticks": 2,
                               "path": f"animations/{animation_id}/shots/{shot_id}.png"}],
                    "sources": [{"id": source_id, "name": "Dot", "image_id": image.id}],
                    "instances": [{"id": instance_id, "source_id": source_id,
                                   "first_tick": 0, "last_tick": 2,
                                   "x": 0, "y": 0, "tracks": {"x": [
                                       {"tick": 0, "value": 0, "easing": "linear"},
                                       {"tick": 1, "value": 1, "easing": "linear"}]}}],
                    "audio": None}],
            }
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr(f"images/{image.id}.png", png(image.document))
                archive.writestr(f"animations/{animation_id}/shots/{shot_id}.png",
                                 png(PixelDocument(2, 2)))
            loaded = load_project(path)
            self.assertEqual(loaded.active_animation.frame_count, 2)
            self.assertEqual(loaded.active_animation.frames[0].drawing.pixel(0, 0),
                             (250, 10, 20, 255))
            self.assertEqual(loaded.active_animation.frames[1].drawing.pixel(1, 0),
                             (250, 10, 20, 255))
            self.assertFalse(loaded.dirty)


if __name__ == "__main__":
    unittest.main()
