import json
import tempfile
from pathlib import Path
import unittest
import zipfile

from fivegraft.animation import AudioClip, ProjectAnimation, new_id
from fivegraft.model import PixelDocument
from fivegraft.project import AudioTrack, Project
from fivegraft.project_io import ProjectFormatError, load_project, save_project


class AnimationTests(unittest.TestCase):
    def test_each_frame_owns_exact_pixels_and_reordering_changes_playback(self):
        project = Project.create(width=2, height=2)
        animation = project.active_track.animation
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

    def test_imported_frame_pixels_are_independent(self):
        project = Project.create(width=2, height=2)
        project.active_document.set_pixel(0, 0, (255, 0, 0, 255))
        animation = project.active_track.animation
        animation.resize_canvas(3, 3)
        source = PixelDocument(3, 3, bytes((1, 2, 3, 4)) * 9)
        frame = animation.add_frame(source)
        source.set_pixel(0, 0, (9, 9, 9, 9))
        frame.drawing.set_pixel(1, 1, (8, 7, 6, 5))
        self.assertEqual(frame.drawing.pixel(0, 0), (1, 2, 3, 4))
        self.assertEqual(animation.frames[0].drawing.pixel(0, 0), (255, 0, 0, 255))
        self.assertEqual(project.active_document.pixel(1, 1), (8, 7, 6, 5))
        animation.resize_canvas(2, 2)
        self.assertEqual([(item.drawing.width, item.drawing.height) for item in animation.frames],
                         [(2, 2), (2, 2)])

    def test_schema_nine_round_trip_stores_one_png_per_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "animation.5graft"
            project = Project.create(width=2, height=2)
            animation = project.active_track.animation
            animation.active_frame.drawing.set_pixel(1, 1, (12, 34, 56, 78))
            animation.active_frame.drawing.set_pixel(0, 0, (7, 8, 9, 0))
            animation.add_frame(duplicate=True)
            project.add_audio_track(AudioTrack(new_id(), "Sound",
                                                AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000,
                                                          volume=80)))
            save_project(path, project)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                members = {name: archive.read(name) for name in archive.namelist()}
            self.assertEqual(manifest["schema_version"], 9)
            self.assertEqual(len(manifest["visual_tracks"][0]["frames"]), 2)
            self.assertEqual(len([name for name in members if name.startswith("tracks/")]), 2)
            loaded = load_project(path)
            self.assertFalse(loaded.dirty)
            self.assertEqual(loaded.active_track.animation.frames[1].drawing.pixel(1, 1), (12, 34, 56, 78))
            self.assertEqual(loaded.active_track.animation.frames[0].drawing.pixel(0, 0), (7, 8, 9, 0))
            self.assertEqual(loaded.audio_tracks[0].clip.volume, 80)
            del members[f"tracks/{project.active_track.id}/frames/{animation.frames[0].id}.png"]
            with zipfile.ZipFile(path, "w") as archive:
                for name, payload in members.items():
                    archive.writestr(name, payload)
            with self.assertRaises(ProjectFormatError):
                load_project(path)

    def test_position_is_integral_and_independent_of_canvas_size(self):
        animation = ProjectAnimation(new_id(), "Offset", 2, 3, x=-10, y=5000)
        self.assertTrue(animation.set_position(6000, -20))
        self.assertFalse(animation.set_position(6000, -20))
        animation.active_frame.drawing.set_pixel(1, 2, (3, 4, 5, 0))
        animation.add_frame(duplicate=True)
        animation.resize_canvas(4, 4)
        self.assertEqual((animation.x, animation.y), (6000, -20))
        for frame in animation.frames:
            self.assertEqual(frame.drawing.pixel(1, 2), (3, 4, 5, 0))
            self.assertEqual(frame.drawing.pixel(3, 3), (0, 0, 0, 0))
        for value in (True, 1.5, None, "2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                animation.set_position(value, 0)
            self.assertEqual((animation.x, animation.y), (6000, -20))
            with self.assertRaises(ValueError):
                ProjectAnimation(new_id(), "Bad", 1, 1, y=value)


if __name__ == "__main__":
    unittest.main()
