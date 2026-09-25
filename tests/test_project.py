import unittest

from fivegraft.animation import ProjectAnimation, new_id
from fivegraft.project import Project


class ProjectTests(unittest.TestCase):
    def test_new_project_starts_with_one_editable_animation(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        self.assertEqual(len(project.animations), 1)
        self.assertEqual(project.active_animation.frame_count, 1)
        self.assertIs(project.active_document, project.active_animation.active_frame.drawing)
        self.assertEqual((project.width, project.height), (3, 2))
        self.assertFalse(project.dirty)
        project.active_document.set_pixel(1, 1, (1, 2, 3, 4))
        self.assertTrue(project.dirty)
        project.mark_saved()
        self.assertFalse(project.dirty)

    def test_animations_are_ordered_independent_and_final_animation_is_protected(self):
        project = Project.create(width=2, height=2)
        first = project.active_animation
        first.active_frame.drawing.set_pixel(0, 0, (9, 8, 7, 6))
        second = project.add_animation("Second", 3, 3)
        self.assertIs(project.active_animation, second)
        self.assertEqual(second.active_frame.drawing.pixel(0, 0), (0, 0, 0, 0))
        copy = project.duplicate_animation(first.id)
        self.assertNotEqual(copy.id, first.id)
        self.assertEqual(copy.active_frame.drawing.pixel(0, 0), (9, 8, 7, 6))
        copy.active_frame.drawing.set_pixel(0, 0, (1, 1, 1, 1))
        self.assertEqual(first.active_frame.drawing.pixel(0, 0), (9, 8, 7, 6))
        project.move_animation(second.id, -2)
        self.assertEqual(project.animations[0].id, second.id)
        project.delete_animation(second.id)
        project.delete_animation(copy.id)
        with self.assertRaisesRegex(ValueError, "final animation"):
            project.delete_animation(first.id)

    def test_rejects_invalid_structure_and_sizes(self):
        with self.assertRaisesRegex(ValueError, "1"):
            Project("Empty", [])
        with self.assertRaises(ValueError):
            Project.create(width=0)
        with self.assertRaises(ValueError):
            Project("Bad", [ProjectAnimation(new_id(), "One", 2, 2)], "missing")


if __name__ == "__main__":
    unittest.main()
