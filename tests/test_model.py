import unittest

from fivegraft.model import DEFAULT_SIZE, HISTORY_LIMIT, MAX_SIZE, PixelDocument, TRANSPARENT


class PixelDocumentTests(unittest.TestCase):
    def test_new_canvas_and_size_limits(self):
        document = PixelDocument()
        self.assertEqual((document.width, document.height), (DEFAULT_SIZE, DEFAULT_SIZE))
        self.assertEqual(document.pixel(0, 0), TRANSPARENT)
        self.assertFalse(document.dirty)
        PixelDocument(1, MAX_SIZE)
        for width, height in ((0, 1), (1, 0), (MAX_SIZE + 1, 1), (1, MAX_SIZE + 1)):
            with self.assertRaises(ValueError):
                PixelDocument(width, height)

    def test_fast_stroke_and_undo_redo_are_one_action(self):
        document = PixelDocument(12, 4)
        purple = (153, 102, 255, 80)
        document.begin_action()
        document.draw_line((0, 0), (11, 3), purple)
        self.assertTrue(document.commit_action())
        self.assertEqual(len(document.undo_stack), 1)
        self.assertEqual(document.pixel(0, 0), purple)
        self.assertEqual(document.pixel(11, 3), purple)
        self.assertTrue(document.dirty)
        self.assertTrue(document.undo())
        self.assertFalse(document.dirty)
        self.assertEqual(document.pixel(11, 3), TRANSPARENT)
        self.assertTrue(document.redo())
        self.assertEqual(document.pixel(11, 3), purple)

    def test_resize_preserves_pixels_without_scaling_and_is_undoable(self):
        document = PixelDocument(3, 2)
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 128)
        document.set_pixel(0, 0, red)
        document.set_pixel(2, 1, blue)
        document.mark_saved()

        self.assertTrue(document.resize_canvas(5, 3))
        self.assertEqual((document.width, document.height), (5, 3))
        self.assertEqual(document.pixel(0, 0), red)
        self.assertEqual(document.pixel(2, 1), blue)
        self.assertEqual(document.pixel(4, 2), TRANSPARENT)
        self.assertTrue(document.dirty)
        self.assertTrue(document.undo())
        self.assertEqual((document.width, document.height), (3, 2))
        self.assertFalse(document.dirty)
        self.assertTrue(document.redo())
        self.assertEqual((document.width, document.height), (5, 3))

        self.assertTrue(document.resize_canvas(2, 1))
        self.assertEqual((document.width, document.height), (2, 1))
        self.assertEqual(document.pixel(0, 0), red)
        with self.assertRaises(IndexError):
            document.pixel(2, 1)

    def test_equal_area_resize_is_still_a_change(self):
        document = PixelDocument(2, 3)
        document.mark_saved()
        self.assertTrue(document.resize_canvas(3, 2))
        self.assertTrue(document.dirty)

    def test_crop_to_content_moves_visible_bounds_and_undoes_as_one_change(self):
        document = PixelDocument(8, 7)
        red = (255, 0, 0, 1)
        blue = (0, 0, 255, 255)
        hidden = (10, 20, 30, 0)
        document.set_pixel(3, 2, red)
        document.set_pixel(6, 5, blue)
        document.set_pixel(4, 4, hidden)
        document.mark_saved()

        self.assertTrue(document.crop_to_content())
        self.assertEqual((document.width, document.height), (4, 4))
        self.assertEqual(document.pixel(0, 0), red)
        self.assertEqual(document.pixel(3, 3), blue)
        self.assertEqual(document.pixel(1, 2), hidden)
        self.assertEqual(len(document.undo_stack), 1)
        self.assertFalse(document.crop_to_content())
        self.assertTrue(document.undo())
        self.assertEqual((document.width, document.height), (8, 7))
        self.assertEqual(document.pixel(3, 2), red)
        self.assertFalse(document.dirty)
        self.assertTrue(document.redo())
        self.assertEqual((document.width, document.height), (4, 4))
        self.assertEqual(document.pixel(3, 3), blue)

    def test_crop_empty_image_uses_minimum_canvas_size(self):
        document = PixelDocument(5, 4)
        document.set_pixel(0, 0, (10, 20, 30, 0))
        document.mark_saved()
        self.assertTrue(document.crop_to_content())
        self.assertEqual((document.width, document.height), (1, 1))
        self.assertEqual(document.pixel(0, 0), (10, 20, 30, 0))
        self.assertFalse(document.crop_to_content())
        self.assertTrue(document.undo())
        self.assertEqual((document.width, document.height), (5, 4))

    def test_center_image_rounds_half_pixels_up_and_is_undoable(self):
        document = PixelDocument(8, 6)
        red = (255, 0, 0, 128)
        blue = (1, 2, 3, 255)
        hidden = (10, 20, 30, 0)
        document.set_pixel(0, 0, red)
        document.set_pixel(1, 1, hidden)
        document.set_pixel(2, 2, blue)
        document.mark_saved()

        self.assertTrue(document.center_image())
        self.assertEqual(document.pixel(3, 2), red)
        self.assertEqual(document.pixel(4, 3), hidden)
        self.assertEqual(document.pixel(5, 4), blue)
        self.assertEqual(document.pixel(0, 0), TRANSPARENT)
        self.assertEqual(len(document.undo_stack), 1)
        self.assertFalse(document.center_image())
        self.assertEqual(len(document.undo_stack), 1)
        self.assertTrue(document.undo())
        self.assertFalse(document.dirty)
        self.assertEqual(document.pixel(0, 0), red)
        self.assertTrue(document.redo())
        self.assertEqual(document.pixel(5, 4), blue)

    def test_center_image_ignores_empty_canvas_and_transparent_padding(self):
        document = PixelDocument(5, 5)
        self.assertFalse(document.center_image())
        self.assertFalse(document.can_undo)
        document.set_pixel(0, 0, (99, 88, 77, 0))
        document.set_pixel(2, 2, (255, 255, 255, 255))
        document.mark_saved()
        self.assertFalse(document.center_image())
        self.assertFalse(document.can_undo)

    def test_align_image_supports_all_nine_canvas_anchors(self):
        expected_positions = {
            ("left", "top"): (0, 0),
            ("center", "top"): (2, 0),
            ("right", "top"): (4, 0),
            ("left", "center"): (0, 2),
            ("center", "center"): (2, 2),
            ("right", "center"): (4, 2),
            ("left", "bottom"): (0, 3),
            ("center", "bottom"): (2, 3),
            ("right", "bottom"): (4, 3),
        }
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 128)
        for (horizontal, vertical), (target_left, target_top) in expected_positions.items():
            with self.subTest(horizontal=horizontal, vertical=vertical):
                document = PixelDocument(6, 5)
                document.set_pixel(1, 1, red)
                document.set_pixel(2, 2, blue)
                document.mark_saved()
                self.assertTrue(document.align_image(horizontal, vertical))
                self.assertEqual(document.pixel(target_left, target_top), red)
                self.assertEqual(document.pixel(target_left + 1, target_top + 1), blue)
                self.assertEqual(len(document.undo_stack), 1)

    def test_align_image_rejects_unknown_anchor(self):
        document = PixelDocument(3, 3)
        with self.assertRaises(ValueError):
            document.align_image("middle", "top")
        with self.assertRaises(ValueError):
            document.align_image("left", "middle")

    def test_fill_matches_full_rgba_and_rectangle_is_inclusive(self):
        document = PixelDocument(4, 4)
        hidden_red = (255, 0, 0, 0)
        blue = (0, 0, 255, 255)
        document.set_pixel(0, 0, hidden_red)
        document.set_pixel(1, 0, hidden_red)
        document.mark_saved()
        self.assertTrue(document.fill(0, 0, blue))
        self.assertEqual(document.pixel(0, 0), blue)
        self.assertEqual(document.pixel(1, 0), blue)
        self.assertEqual(document.pixel(2, 0), TRANSPARENT)
        document.begin_action()
        document.draw_rectangle((2, 2), (3, 3), blue)
        self.assertTrue(document.commit_action())
        self.assertEqual(document.pixel(3, 3), blue)
        self.assertEqual(document.pixel(1, 3), TRANSPARENT)

    def test_history_cap_and_new_edit_clears_redo(self):
        document = PixelDocument(1, 1)
        for index in range(HISTORY_LIMIT + 4):
            document.begin_action()
            document.set_pixel(0, 0, (index, 0, 0, 255))
            document.commit_action()
        self.assertEqual(len(document.undo_stack), HISTORY_LIMIT)
        self.assertTrue(document.undo())
        self.assertTrue(document.can_redo)
        document.begin_action()
        document.set_pixel(0, 0, (200, 0, 0, 255))
        document.commit_action()
        self.assertFalse(document.can_redo)

    def test_outlined_rectangle_draws_only_border_for_reverse_and_thin_drags(self):
        document = PixelDocument(6, 6)
        purple = (153, 102, 255, 255)
        document.begin_action()
        document.draw_outlined_rectangle((4, 4), (1, 1), purple)
        self.assertTrue(document.commit_action())
        for y in range(6):
            for x in range(6):
                expected = purple if 1 <= x <= 4 and 1 <= y <= 4 and (x in (1, 4) or y in (1, 4)) else TRANSPARENT
                self.assertEqual(document.pixel(x, y), expected)
        self.assertTrue(document.undo())
        self.assertEqual(document.pixel(1, 1), TRANSPARENT)
        document.draw_outlined_rectangle((2, 0), (2, 3), purple)
        self.assertEqual([document.pixel(2, y) for y in range(4)], [purple] * 4)
        document.draw_outlined_rectangle((-2, -2), (0, 0), purple)
        self.assertEqual(document.pixel(0, 0), purple)

    def test_move_region_preserves_pixels_beneath_transparency_as_one_action(self):
        document = PixelDocument(5, 3)
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 255)
        document.set_pixel(1, 1, red)
        document.set_pixel(3, 1, blue)
        document.mark_saved()

        self.assertTrue(document.move_region(1, 1, 2, 1, 1, 0))
        self.assertEqual(document.pixel(1, 1), TRANSPARENT)
        self.assertEqual(document.pixel(2, 1), red)
        self.assertEqual(document.pixel(3, 1), blue)
        self.assertEqual(len(document.undo_stack), 1)
        self.assertTrue(document.undo())
        self.assertEqual(document.pixel(1, 1), red)
        self.assertEqual(document.pixel(3, 1), blue)

        with self.assertRaises(ValueError):
            document.move_region(0, 0, 1, 1, -1, 0)

    def test_move_region_composites_partially_transparent_pixels(self):
        document = PixelDocument(3, 1)
        document.set_pixel(0, 0, (255, 0, 0, 128))
        document.set_pixel(1, 0, (0, 0, 255, 255))

        self.assertTrue(document.move_region(0, 0, 0, 0, 1, 0))
        self.assertEqual(document.pixel(0, 0), TRANSPARENT)
        self.assertEqual(document.pixel(1, 0), (128, 0, 127, 255))

    def test_selection_resize_rotate_and_paste_preserve_rgba_and_undo(self):
        document = PixelDocument(6, 6)
        red = (255, 3, 4, 255)
        hidden = (7, 8, 9, 0)
        blue = (1, 2, 255, 128)
        document.set_pixel(1, 1, red)
        document.set_pixel(2, 1, hidden)
        document.set_pixel(1, 2, blue)
        document.mark_saved()
        block = document.copy_region(1, 1, 2, 2)
        stretched = block.resized(4, 2)
        self.assertEqual(tuple(stretched.pixels[4:8]), red)
        self.assertEqual(tuple(stretched.pixels[8:12]), hidden)
        self.assertTrue(document.replace_region((1, 1, 2, 2), stretched, 1, 1))
        self.assertEqual(document.pixel(4, 1), hidden)
        self.assertEqual(document.pixel(2, 2), blue)
        self.assertEqual(len(document.undo_stack), 1)
        self.assertTrue(document.undo())
        self.assertEqual(document.pixel(2, 1), hidden)
        self.assertEqual(document.pixel(4, 1), TRANSPARENT)

        turned = block.rotated()
        self.assertEqual((turned.width, turned.height), (2, 2))
        self.assertEqual(tuple(turned.pixels[:4]), blue)
        self.assertEqual(tuple(turned.pixels[4:8]), red)
        self.assertTrue(document.paste_region(turned, 3, 3))
        self.assertEqual(document.pixel(3, 3), blue)
        self.assertEqual(document.pixel(4, 3), red)
        self.assertEqual(len(document.undo_stack), 1)
        self.assertTrue(document.undo())
        self.assertEqual(document.pixel(3, 3), TRANSPARENT)

    def test_rotation_of_non_square_selection_and_resize_of_one_pixel(self):
        document = PixelDocument(4, 4)
        colors = [(i, 10, 20, 255) for i in range(6)]
        for y in range(3):
            for x in range(2):
                document.set_pixel(x, y, colors[y * 2 + x])
        block = document.copy_region(0, 0, 1, 2)
        clockwise = block.rotated()
        self.assertEqual((clockwise.width, clockwise.height), (3, 2))
        self.assertEqual(tuple(clockwise.pixels[:4]), colors[4])
        self.assertEqual(tuple(clockwise.pixels[8:12]), colors[0])
        self.assertEqual(block.rotated(False).rotated(), block)
        one = document.copy_region(1, 1, 1, 1)
        self.assertEqual(one.resized(3, 2).pixels, one.pixels * 6)
        self.assertEqual(block.rotated_degrees(90), clockwise)
        self.assertEqual(block.rotated_degrees(-90), block.rotated(False))
        self.assertEqual(block.rotated_degrees(180), clockwise.rotated())
        angled = block.rotated_degrees(45)
        self.assertEqual((angled.width, angled.height), (4, 4))
        angled_pixels = [tuple(angled.pixels[index:index + 4])
                          for index in range(0, len(angled.pixels), 4)]
        self.assertTrue(set(angled_pixels) <= set(colors) | {TRANSPARENT})

    def test_trim_transparent_edges_preserves_visible_rgba_and_offset(self):
        document = PixelDocument(5, 4)
        document.set_pixel(0, 0, (7, 8, 9, 0))
        document.set_pixel(2, 1, (10, 20, 30, 1))
        document.set_pixel(3, 2, (40, 50, 60, 128))
        block = document.copy_region(0, 0, 4, 3)
        trimmed, dx, dy = block.trim_transparent_edges()
        self.assertEqual((dx, dy), (2, 1))
        self.assertEqual(trimmed, document.copy_region(2, 1, 3, 2))

        blank = document.copy_region(0, 0, 1, 0)
        self.assertEqual(blank.trim_transparent_edges(), (blank, 0, 0))


if __name__ == "__main__":
    unittest.main()
