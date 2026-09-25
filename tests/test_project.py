import unittest

from fivegraft.model import PixelDocument, TRANSPARENT
from fivegraft.project import Project


class ProjectTests(unittest.TestCase):
    def test_images_are_ordered_independent_and_dirty(self):
        project = Project.create("Sprites", 3, 2, initially_saved=True)
        first = project.active_image
        first.document.begin_action()
        first.document.set_pixel(0, 0, (1, 2, 3, 4))
        first.document.commit_action()
        second = project.add_image("Second")
        second.document.begin_action()
        second.document.set_pixel(2, 1, (5, 6, 7, 8))
        second.document.commit_action()
        self.assertTrue(project.dirty)
        self.assertEqual(first.document.pixel(2, 1), TRANSPARENT)
        self.assertEqual(second.document.pixel(0, 0), TRANSPARENT)
        project.set_active(first.id)
        self.assertIs(project.active_document, first.document)
        project.move_image(second.id, -1)
        self.assertEqual([image.id for image in project.images], [second.id, first.id])
        project.rename_image(first.id, "First renamed")
        project.set_image_visible(second.id, False)
        project.mark_saved()
        self.assertFalse(project.dirty)

    def test_duplicate_delete_and_final_image_guard(self):
        project = Project.create("Test", 2, 2, initially_saved=True)
        project.active_document.set_pixel(1, 1, (9, 8, 7, 6))
        duplicate = project.duplicate_image()
        self.assertEqual(duplicate.document.pixel(1, 1), (9, 8, 7, 6))
        project.active_document.set_pixel(1, 1, (1, 1, 1, 1))
        self.assertEqual(project.images[0].document.pixel(1, 1), (9, 8, 7, 6))
        project.delete_image(duplicate.id)
        with self.assertRaisesRegex(ValueError, "final image"):
            project.delete_image()

    def test_resize_only_active_image_and_independent_undo(self):
        project = Project.create("Resize", 2, 2, initially_saved=True)
        first = project.active_document
        first.set_pixel(1, 1, (10, 20, 30, 40))
        first.mark_saved()
        second = project.add_image("Other", PixelDocument(2, 2), make_active=False)
        project.mark_saved()
        self.assertTrue(project.resize_canvas(4, 3))
        self.assertEqual((first.width, first.height), (4, 3))
        self.assertEqual((second.document.width, second.document.height), (2, 2))
        self.assertEqual(first.pixel(1, 1), (10, 20, 30, 40))
        self.assertTrue(first.undo())
        self.assertEqual((project.width, project.height), (2, 2))
        self.assertEqual((second.document.width, second.document.height), (2, 2))
        self.assertFalse(project.dirty)
        self.assertTrue(first.redo())
        self.assertEqual((project.width, project.height), (4, 3))

    def test_dimension_and_document_validation(self):
        with self.assertRaises(ValueError):
            Project.create("Bad", 0, 1)
        project = Project.create("Good", 2, 2)
        smaller = project.add_image(document=PixelDocument(1, 2))
        self.assertEqual((project.width, project.height), (1, 2))
        self.assertEqual((smaller.document.width, smaller.document.height), (1, 2))
        duplicate = project.duplicate_image()
        self.assertEqual((duplicate.document.width, duplicate.document.height), (1, 2))


if __name__ == "__main__":
    unittest.main()

