import pytest
from fivegraft.model import (DEFAULT_SIZE, MAX_SIZE, SHAPE_TOOLS, PixelBlock, PixelDocument, TRANSPARENT,
                             line_points, shape_spans)


class TestPixelDocument:
    def test_new_canvas_and_size_limits(self):
        document = PixelDocument()
        assert (document.width, document.height) == (DEFAULT_SIZE, DEFAULT_SIZE)
        assert document.pixel(0, 0) == TRANSPARENT
        PixelDocument(1, MAX_SIZE)
        for width, height in ((0, 1), (1, 0), (MAX_SIZE + 1, 1), (1, MAX_SIZE + 1)):
            with pytest.raises(ValueError):
                PixelDocument(width, height)

    def test_fast_stroke_is_one_action(self):
        document = PixelDocument(12, 4)
        purple = (153, 102, 255, 80)
        document.begin_action()
        document.draw_line((0, 0), (11, 3), purple)
        assert document.commit_action()
        assert not document.commit_action()
        assert document.pixel(0, 0) == purple
        assert document.pixel(11, 3) == purple

    def test_unchanged_or_cancelled_actions_do_not_commit(self):
        document = PixelDocument(2, 1)
        document.begin_action()
        assert not document.commit_action()
        document.begin_action()
        document.set_pixel(0, 0, (1, 2, 3, 255))
        document.cancel_action()
        assert document.pixel(0, 0) == TRANSPARENT
        assert not document.commit_action()

    def test_resize_preserves_pixels_without_scaling(self):
        document = PixelDocument(3, 2)
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 128)
        document.set_pixel(0, 0, red)
        document.set_pixel(2, 1, blue)

        assert document.resize_canvas(5, 3)
        assert (document.width, document.height) == (5, 3)
        assert document.pixel(0, 0) == red
        assert document.pixel(2, 1) == blue
        assert document.pixel(4, 2) == TRANSPARENT
        assert not document.resize_canvas(5, 3)

        assert document.resize_canvas(2, 1)
        assert (document.width, document.height) == (2, 1)
        assert document.pixel(0, 0) == red
        with pytest.raises(IndexError):
            document.pixel(2, 1)

    def test_equal_area_resize_is_still_a_change(self):
        document = PixelDocument(2, 3)
        assert document.resize_canvas(3, 2)

    def test_crop_to_content_moves_visible_bounds(self):
        document = PixelDocument(8, 7)
        red = (255, 0, 0, 1)
        blue = (0, 0, 255, 255)
        hidden = (10, 20, 30, 0)
        document.set_pixel(3, 2, red)
        document.set_pixel(6, 5, blue)
        document.set_pixel(4, 4, hidden)

        assert document.crop_to_content()
        assert (document.width, document.height) == (4, 4)
        assert document.pixel(0, 0) == red
        assert document.pixel(3, 3) == blue
        assert document.pixel(1, 2) == hidden
        assert not document.crop_to_content()

    def test_crop_empty_image_uses_minimum_canvas_size(self):
        document = PixelDocument(5, 4)
        document.set_pixel(0, 0, (10, 20, 30, 0))
        assert document.crop_to_content()
        assert (document.width, document.height) == (1, 1)
        assert document.pixel(0, 0) == (10, 20, 30, 0)
        assert not document.crop_to_content()

    def test_center_image_rounds_half_pixels_up(self):
        document = PixelDocument(8, 6)
        red = (255, 0, 0, 128)
        blue = (1, 2, 3, 255)
        hidden = (10, 20, 30, 0)
        document.set_pixel(0, 0, red)
        document.set_pixel(1, 1, hidden)
        document.set_pixel(2, 2, blue)

        assert document.center_image()
        assert document.pixel(3, 2) == red
        assert document.pixel(4, 3) == hidden
        assert document.pixel(5, 4) == blue
        assert document.pixel(0, 0) == TRANSPARENT
        assert not document.center_image()

    def test_center_image_ignores_empty_canvas_and_transparent_padding(self):
        document = PixelDocument(5, 5)
        assert not document.center_image()
        document.set_pixel(0, 0, (99, 88, 77, 0))
        document.set_pixel(2, 2, (255, 255, 255, 255))
        assert not document.center_image()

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
            document = PixelDocument(6, 5)
            document.set_pixel(1, 1, red)
            document.set_pixel(2, 2, blue)
            assert document.align_image(horizontal, vertical)
            assert document.pixel(target_left, target_top) == red
            assert document.pixel(target_left + 1, target_top + 1) == blue

    def test_align_image_rejects_unknown_anchor(self):
        document = PixelDocument(3, 3)
        with pytest.raises(ValueError):
            document.align_image("middle", "top")
        with pytest.raises(ValueError):
            document.align_image("left", "middle")

    def test_fill_matches_full_rgba_and_rectangle_is_inclusive(self):
        document = PixelDocument(4, 4)
        hidden_red = (255, 0, 0, 0)
        blue = (0, 0, 255, 255)
        document.set_pixel(0, 0, hidden_red)
        document.set_pixel(1, 0, hidden_red)
        assert document.fill(0, 0, blue)
        assert document.pixel(0, 0) == blue
        assert document.pixel(1, 0) == blue
        assert document.pixel(2, 0) == TRANSPARENT
        document.begin_action()
        document.draw_rectangle((2, 2), (3, 3), blue)
        assert document.commit_action()
        assert document.pixel(3, 3) == blue
        assert document.pixel(1, 3) == TRANSPARENT

    def test_fill_spreads_through_four_neighbors_around_holes_and_concave_edges(self):
        rows = ["..#.....",
                ".##.###.",
                "....#.#.",
                "#####.#.",
                ".......#",
                "##.#####"]
        wall = (40, 40, 40, 255)
        document = PixelDocument(8, 6)
        for y, row in enumerate(rows):
            for x, cell in enumerate(row):
                if cell == "#":
                    document.set_pixel(x, y, wall)
        document.set_pixel(5, 2, (0, 0, 0, 1))  # A different RGBA blocks the fill.
        red = (255, 0, 0, 255)
        revision = document.revision
        assert document.fill(1, 0, red)
        assert document.revision > revision

        # Reference flood fill: orthogonal neighbors with exactly the clicked RGBA.
        expected, pending = set(), [(1, 0)]
        while pending:
            x, y = pending.pop()
            if (x, y) in expected or not (0 <= x < 8 and 0 <= y < 6) or rows[y][x] == "#" or (x, y) == (5, 2):
                continue
            expected.add((x, y))
            pending += [(x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)]
        for y, row in enumerate(rows):
            for x, cell in enumerate(row):
                if (x, y) in expected:
                    assert document.pixel(x, y) == red
                elif (x, y) == (5, 2):
                    assert document.pixel(x, y) == (0, 0, 0, 1)
                else:
                    assert document.pixel(x, y) == (wall if cell == "#" else TRANSPARENT)
        assert not document.fill(1, 0, red)
        assert not document.fill(8, 0, red)

    def test_fill_covers_a_large_empty_costume_as_one_action(self):
        document = PixelDocument(2048, 2048)
        green = (20, 200, 90, 255)
        assert document.fill(1000, 7, green)
        assert document.pixel_bytes() == bytes(green) * (2048 * 2048)

    @staticmethod
    def _covered(document):
        return {(x, y) for y in range(document.height) for x in range(document.width)
                if document.pixel(x, y) != TRANSPARENT}

    def test_thick_lines_cover_the_square_at_every_line_pixel_within_the_canvas(self):
        for start, end, size in (((1, 1), (14, 6), 3), ((12, 0), (2, 11), 4), ((-3, 5), (20, 5), 5),
                                 ((7, 7), (7, 7), 6), ((0, 0), (0, 0), 1)):
            document = PixelDocument(16, 12)
            document.begin_action()
            document.draw_line(start, end, (1, 2, 3, 255), size)
            document.commit_action()
            before = (size - 1) // 2
            expected = {(cx - before + dx, cy - before + dy)
                        for cx, cy in line_points(*start, *end) for dx in range(size) for dy in range(size)}
            assert self._covered(document) == {(x, y) for x, y in expected if document.in_bounds(x, y)}

    def test_each_stroke_segment_is_a_new_display_revision(self):
        document = PixelDocument(10, 10)
        document.begin_action()
        revisions = [document.revision]
        for end in ((4, 4), (8, 2), (20, 20)):
            document.draw_line((0, 0), end, (9, 9, 9, 255), 2)
            revisions.append(document.revision)
        assert revisions == sorted(set(revisions))
        document.draw_line((-5, -5), (-9, -2), (9, 9, 9, 255), 2)
        assert document.revision == revisions[-1]
        assert document.commit_action()

    def test_ellipses_cover_pixel_centers_inside_the_fitted_ellipse(self):
        def inside(x, y, x0, y0, x1, y1):
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                return False
            if x1 - x0 < 2 or y1 - y0 < 2:
                return True
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            rx, ry = max(0.75, (x1 - x0 + 1) / 2 - 0.25), max(0.75, (y1 - y0 + 1) / 2 - 0.25)
            return ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1

        for start, end in (((2, 3), (27, 18)), ((27, 18), (2, 3)), ((5, 5), (5, 5)), ((1, 2), (2, 19)),
                           ((-6, -4), (12, 9)), ((0, 0), (29, 21))):
            left, right = sorted((start[0], end[0]))
            top, bottom = sorted((start[1], end[1]))
            for tool, size in (("filled_ellipse", 1), ("outlined_ellipse", 1), ("outlined_ellipse", 3)):
                document = PixelDocument(30, 22)
                document.draw_shape(tool, start, end, (4, 5, 6, 255), size)
                inner = (left + size, top + size, right - size, bottom - size)
                hollow = tool == "outlined_ellipse" and inner[0] <= inner[2] and inner[1] <= inner[3]
                expected = {(x, y) for y in range(22) for x in range(30)
                            if inside(x, y, left, top, right, bottom) and not (hollow and inside(x, y, *inner))}
                assert self._covered(document) == expected, (tool, start, end, size)

    def test_shape_spans_never_overlap_so_translucent_previews_stay_uniform(self):
        for tool in SHAPE_TOOLS:
            for start, end, size in (((0, 0), (40, 17), 6), ((30, 2), (3, 25), 9), ((4, 4), (4, 4), 3)):
                covered = [(x, y) for y, left, right in shape_spans(tool, start, end, size)
                           for x in range(left, right + 1)]
                assert len(covered) == len(set(covered)), (tool, start, end, size)

    def test_visible_bounds_can_be_limited_to_a_region(self):
        document = PixelDocument(9, 7)
        document.set_pixel(1, 1, (1, 1, 1, 255))
        document.set_pixel(6, 5, (1, 1, 1, 1))
        document.set_pixel(4, 3, (200, 200, 200, 0))
        assert document.visible_bounds() == (1, 1, 6, 5)
        assert document.visible_bounds((2, 0, 8, 6)) == (6, 5, 6, 5)
        assert document.visible_bounds((2, 2, 5, 4)) is None
        assert document.visible_bounds((0, 0, 8, 6)) == (1, 1, 6, 5)
        with pytest.raises(ValueError):
            document.visible_bounds((0, 0, 9, 6))

    def test_outlined_rectangle_draws_only_border_for_reverse_and_thin_drags(self):
        document = PixelDocument(6, 6)
        purple = (153, 102, 255, 255)
        document.begin_action()
        document.draw_shape("outlined_rectangle", (4, 4), (1, 1), purple)
        assert document.commit_action()
        for y in range(6):
            for x in range(6):
                expected = purple if 1 <= x <= 4 and 1 <= y <= 4 and (x in (1, 4) or y in (1, 4)) else TRANSPARENT
                assert document.pixel(x, y) == expected
        document.draw_shape("outlined_rectangle", (2, 0), (2, 3), purple)
        assert [document.pixel(2, y) for y in range(4)] == [purple] * 4
        document.draw_shape("outlined_rectangle", (-2, -2), (0, 0), purple)
        assert document.pixel(0, 0) == purple

    def test_move_region_preserves_pixels_beneath_transparency(self):
        document = PixelDocument(5, 3)
        red = (255, 0, 0, 255)
        blue = (0, 0, 255, 255)
        document.set_pixel(1, 1, red)
        document.set_pixel(3, 1, blue)

        assert document.move_region(1, 1, 2, 1, 1, 0)
        assert document.pixel(1, 1) == TRANSPARENT
        assert document.pixel(2, 1) == red
        assert document.pixel(3, 1) == blue

        with pytest.raises(ValueError):
            document.move_region(0, 0, 1, 1, -1, 0)

    def test_move_region_composites_partially_transparent_pixels(self):
        document = PixelDocument(3, 1)
        document.set_pixel(0, 0, (255, 0, 0, 128))
        document.set_pixel(1, 0, (0, 0, 255, 255))

        assert document.move_region(0, 0, 0, 0, 1, 0)
        assert document.pixel(0, 0) == TRANSPARENT
        assert document.pixel(1, 0) == (128, 0, 127, 255)

    def test_overlapping_move_copies_original_rows_and_preserves_destination_alpha(self):
        document = PixelDocument(4, 5)
        red, blue, green = (255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255)
        partial_red = (255, 0, 0, 128)
        hidden = (8, 9, 10, 0)
        for x, color in enumerate((red, blue, green), start=1):
            document.set_pixel(x, 1, color)
        document.set_pixel(1, 2, (20, 30, 40, 0))
        document.set_pixel(2, 2, partial_red)
        document.set_pixel(3, 2, green)
        document.set_pixel(0, 3, hidden)
        document.set_pixel(1, 3, (20, 30, 40, 0))
        document.set_pixel(2, 3, partial_red)
        for x, color in enumerate((hidden, blue, green)):
            document.set_pixel(x, 4, color)

        assert document.move_region(1, 1, 3, 3, -1, 1)
        assert [document.pixel(x, 1) for x in range(4)] == [TRANSPARENT] * 4
        assert [document.pixel(x, 2) for x in range(4)] == [red, blue, green, TRANSPARENT]
        assert [document.pixel(x, 3) for x in range(4)] == [hidden, partial_red, green, TRANSPARENT]
        assert [document.pixel(x, 4) for x in range(4)] == [hidden, (128, 0, 127, 255), green, TRANSPARENT]

    def test_selection_resize_rotate_and_paste_preserve_rgba(self):
        document = PixelDocument(6, 6)
        red = (255, 3, 4, 255)
        hidden = (7, 8, 9, 0)
        blue = (1, 2, 255, 128)
        document.set_pixel(1, 1, red)
        document.set_pixel(2, 1, hidden)
        document.set_pixel(1, 2, blue)
        block = document.copy_region(1, 1, 2, 2)
        stretched = block.resized(4, 2)
        assert tuple(stretched.pixels[4:8]) == red
        assert tuple(stretched.pixels[8:12]) == hidden
        assert document.replace_region((1, 1, 2, 2), stretched, 1, 1)
        assert document.pixel(4, 1) == hidden
        assert document.pixel(2, 2) == blue

        turned = block.rotated()
        assert (turned.width, turned.height) == (2, 2)
        assert tuple(turned.pixels[:4]) == blue
        assert tuple(turned.pixels[4:8]) == red
        assert document.paste_region(turned, 3, 3)
        assert document.pixel(3, 3) == blue
        assert document.pixel(4, 3) == red

    def test_rotation_of_non_square_selection_and_resize_of_one_pixel(self):
        document = PixelDocument(4, 4)
        colors = [(i, 10, 20, 255) for i in range(6)]
        for y in range(3):
            for x in range(2):
                document.set_pixel(x, y, colors[y * 2 + x])
        block = document.copy_region(0, 0, 1, 2)
        clockwise = block.rotated()
        assert (clockwise.width, clockwise.height) == (3, 2)
        assert tuple(clockwise.pixels[:4]) == colors[4]
        assert tuple(clockwise.pixels[8:12]) == colors[0]
        assert block.rotated(False).rotated() == block
        one = document.copy_region(1, 1, 1, 1)
        assert one.resized(3, 2).pixels == one.pixels * 6
        assert block.rotated_degrees(90) == clockwise
        assert block.rotated_degrees(-90) == block.rotated(False)
        assert block.rotated_degrees(180) == clockwise.rotated()
        angled = block.rotated_degrees(45)
        assert (angled.width, angled.height) == (4, 4)
        angled_pixels = [tuple(angled.pixels[index:index + 4])
                          for index in range(0, len(angled.pixels), 4)]
        assert set(angled_pixels) <= set(colors) | {TRANSPARENT}

    def test_resize_and_flip_preserve_exact_pixel_order_and_hidden_rgb(self):
        a, b = bytes((10, 20, 30, 0)), bytes((83, 2, 19, 255))
        c, d = bytes((4, 9, 53, 128)), bytes((42, 81, 9, 1))
        block = PixelBlock(2, 2, a + b + c + d)
        assert block.resized(3, 3).pixels == (a + a + b) * 2 + c + c + d
        assert block.flipped(horizontal=True).pixels == b + a + d + c
        assert block.flipped(horizontal=False).pixels == c + d + a + b
        assert block.rotated_degrees(90).pixels == c + a + d + b

    def test_trim_transparent_edges_preserves_visible_rgba_and_offset(self):
        document = PixelDocument(5, 4)
        document.set_pixel(0, 0, (7, 8, 9, 0))
        document.set_pixel(2, 1, (10, 20, 30, 1))
        document.set_pixel(3, 2, (40, 50, 60, 128))
        block = document.copy_region(0, 0, 4, 3)
        trimmed, dx, dy = block.trim_transparent_edges()
        assert (dx, dy) == (2, 1)
        assert trimmed == document.copy_region(2, 1, 3, 2)

        blank = document.copy_region(0, 0, 1, 0)
        assert blank.trim_transparent_edges() == (blank, 0, 0)
