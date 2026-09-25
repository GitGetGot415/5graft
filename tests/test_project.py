import unittest

from fivegraft.animation import ProjectAnimation, new_id
from fivegraft.project import Project


class ProjectTests(unittest.TestCase):
    def test_new_project_has_one_editable_animation(self):
        project = Project.create("Walk", width=3, height=2, initially_saved=True)
        self.assertEqual(project.animation.name, "Walk")
        self.assertEqual(project.animation.frame_count, 1)
        self.assertIs(project.active_document, project.animation.active_frame.drawing)
        self.assertEqual((project.width, project.height), (3, 2))
        self.assertFalse(project.dirty)
        project.active_document.set_pixel(1, 1, (1, 2, 3, 4))
        self.assertTrue(project.dirty)
        project.mark_saved()
        self.assertFalse(project.dirty)

    def test_replacing_animation_keeps_only_one_and_marks_dirty(self):
        project = Project.create("Walk", width=2, height=2, initially_saved=True)
        original = project.animation
        imported = ProjectAnimation(new_id(), "Imported", 3, 3)
        imported.active_frame.drawing.set_pixel(1, 1, (9, 8, 7, 6))
        project.replace_animation(imported)
        self.assertIs(project.animation, imported)
        self.assertIsNot(project.animation, original)
        self.assertEqual(project.animation.name, "Walk")
        self.assertEqual(project.active_document.pixel(1, 1), (9, 8, 7, 6))
        self.assertTrue(project.dirty)

    def test_rejects_invalid_animation_and_sizes(self):
        with self.assertRaises(ValueError):
            Project.create(width=0)
        with self.assertRaises(ValueError):
            Project("Bad", None)
        project = Project.create()
        with self.assertRaises(ValueError):
            project.replace_animation(None)


if __name__ == "__main__":
    unittest.main()
