import tempfile
from pathlib import Path
import unittest
import zipfile

from fivegraft.animation import AudioClip, easing, new_id
from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_io import ProjectFormatError, load_project, save_project


class AnimationTests(unittest.TestCase):
    def test_stages_shots_sources_and_linkage_are_independent(self):
        project = Project.create(width=2, height=2)
        project.active_document.set_pixel(0, 0, (255, 0, 0, 255))
        small = project.add_animation("Small", 3, 3, 12)
        large = project.add_animation("Large", 5, 4, 24)
        source = small.add_source("Linked", image_id=project.active_image_id)
        small.add_instance(source.id, x=2, y=2)
        self.assertEqual(small.render(project, 0).pixel(2, 2), (255, 0, 0, 255))
        project.active_document.set_pixel(0, 0, (0, 255, 0, 255))
        self.assertEqual(small.render(project, 0).pixel(2, 2), (0, 255, 0, 255))
        copy = small.add_source("Copy", document=PixelDocument(1, 1, bytes((0, 0, 255, 255))))
        small.add_instance(copy.id, x=1, y=1)
        shot = small.add_shot()
        shot.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        self.assertEqual(small.shots[0].drawing.pixel(0, 0), (0, 0, 0, 0))
        self.assertEqual(small.render(project, 1).pixel(1, 1), (0, 0, 255, 255))
        small.resize_stage(4, 2)
        self.assertEqual([(s.drawing.width, s.drawing.height) for s in small.shots], [(4, 2), (4, 2)])
        self.assertEqual((large.width, large.height), (5, 4))
        self.assertEqual((project.width, project.height), (2, 2))

    def test_transform_clipping_and_tick_evaluation(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=4, height=4, fps=10)
        animation.set_hold(animation.active_shot_id, 3)
        source = animation.add_source("Pair", document=PixelDocument(
            2, 1, bytes((255, 0, 0, 255, 0, 0, 255, 255))))
        instance = animation.add_instance(source.id, x=-1, y=1)
        self.assertEqual(animation.render(project, 0).pixel(0, 1), (0, 0, 255, 255))
        instance.x = 1
        instance.rotation = 1
        instance.scale = 2
        self.assertEqual(animation.render(project, 0).pixel(1, 1), (255, 0, 0, 255))
        instance.rotation = 0
        instance.scale = 1
        instance.x = 0
        instance.keyframe("x", 0, 0, "linear")
        instance.keyframe("x", 2, 2)
        self.assertEqual(instance.value("x", 1), 1)
        self.assertEqual(animation.render(project, 1).pixel(1, 1), (255, 0, 0, 255))
        self.assertEqual(easing("bounce in", 0), 0)
        self.assertEqual(easing("bounce in", 1), 1)

    def test_keyframes_shift_when_shots_insert_delete_and_move(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=1, height=1)
        first = animation.active_shot.id
        second = animation.add_shot().id
        source = animation.add_source("Dot", document=PixelDocument(1, 1))
        instance = animation.add_instance(source.id)
        instance.keyframe("x", 1, 7)
        animation.active_shot_id = first
        inserted = animation.add_shot().id
        self.assertEqual(instance.tracks["x"].keyframes[0].tick, 2)
        animation.delete_shot(inserted)
        self.assertEqual(instance.tracks["x"].keyframes[0].tick, 1)
        animation.move_shot(second, -1)
        self.assertEqual(instance.tracks["x"].keyframes[0].tick, 0)
        animation.validate()

    def test_shortening_hold_removes_tail_keys_and_shifts_later_keys(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=1, height=1)
        first = animation.active_shot.id
        animation.set_hold(first, 3)
        animation.add_shot()
        source = animation.add_source("Dot", document=PixelDocument(1, 1))
        instance = animation.add_instance(source.id)
        instance.keyframe("x", 2, 2)
        instance.keyframe("x", 3, 3)
        animation.set_hold(first, 2)
        self.assertEqual([key.tick for key in instance.tracks["x"].keyframes], [2])
        self.assertEqual(instance.tracks["x"].keyframes[0].value, 3)
        animation.validate()

    def test_moving_shot_keeps_local_instances_and_valid_spanning_lifetimes(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=1, height=1)
        first = animation.active_shot.id
        animation.set_hold(first, 2)
        middle = animation.add_shot().id
        animation.set_hold(middle, 3)
        last = animation.add_shot().id
        source = animation.add_source("Dot", document=PixelDocument(1, 1))
        animation.active_shot_id = middle
        local = animation.add_instance(source.id, current_shot_only=True)
        spanning = animation.add_instance(source.id)
        spanning.first_tick = 1
        spanning.last_tick = 5
        spanning.keyframe("x", 3, 9)
        animation.move_shot(last, -2)
        self.assertEqual((local.first_tick, local.last_tick), (3, 6))
        self.assertEqual((spanning.first_tick, spanning.last_tick), (1, 5))
        self.assertEqual(spanning.tracks["x"].keyframes[0].tick, 4)
        animation.validate()

    def test_split_hold_and_bake_sprite_only_affect_selected_shot(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=2, height=1)
        animation.set_hold(animation.active_shot_id, 2)
        source = animation.add_source("Dot", document=PixelDocument(
            1, 1, bytes((200, 10, 20, 255))))
        instance = animation.add_instance(source.id)
        shots = animation.split_hold_into_shots(animation.active_shot_id)
        self.assertEqual([shot.hold_ticks for shot in shots], [1, 1])
        self.assertEqual(animation.total_ticks, 2)
        self.assertTrue(animation.bake_instance_on_shot(project, instance.id, shots[0].id))
        self.assertEqual(shots[0].drawing.pixel(0, 0), (200, 10, 20, 255))
        self.assertEqual(shots[1].drawing.pixel(0, 0), (0, 0, 0, 0))
        self.assertEqual(animation.render(project, 0).pixel(0, 0), (200, 10, 20, 255))
        self.assertEqual(animation.render(project, 1).pixel(0, 0), (200, 10, 20, 255))

    def test_v3_round_trip_and_rejects_missing_animation_member(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "animation.5graft"
            project = Project.create(width=2, height=2)
            animation = project.add_animation(width=3, height=2, fps=12)
            animation.active_shot.drawing.set_pixel(1, 1, (12, 34, 56, 78))
            source = animation.add_source("Independent", document=PixelDocument(
                1, 1, bytes((90, 80, 70, 60))))
            instance = animation.add_instance(source.id)
            instance.keyframe("x", 0, 2, "ease in")
            animation.audio = AudioClip(new_id(), "audio/wav", b"RIFFdata", volume=80)
            save_project(path, project)
            loaded = load_project(path)
            self.assertFalse(loaded.dirty)
            self.assertEqual(loaded.active_animation.render(loaded, 0).pixel(2, 0), (90, 80, 70, 60))
            self.assertEqual(loaded.active_animation.active_shot.drawing.pixel(1, 1), (12, 34, 56, 78))
            self.assertEqual(loaded.active_animation.audio.data, b"RIFFdata")
            self.assertEqual(loaded.active_animation.audio.volume, 80)
            with zipfile.ZipFile(path) as archive:
                members = {name: archive.read(name) for name in archive.namelist()}
            source_path = f"animations/{animation.id}/sources/{source.id}.png"
            del members[source_path]
            with zipfile.ZipFile(path, "w") as archive:
                for name, payload in members.items():
                    archive.writestr(name, payload)
            with self.assertRaises(ProjectFormatError):
                load_project(path)


if __name__ == "__main__":
    unittest.main()
