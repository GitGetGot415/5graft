"""Pixel data and drawing operations, independent of the user interface."""

from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
import math
import re

from PIL import Image, ImageChops

RGBA = tuple[int, int, int, int]
DocumentState = tuple[int, int, bytes]
TRANSPARENT: RGBA = (0, 0, 0, 0)
MAX_SIZE = 8192
DEFAULT_SIZE = 256
DEFAULT_STAGE_SIZE = 512
_VISIBLE_ALPHA_RUN = re.compile(rb"[^\x00]+")


def rotation_quarter_turns(degrees: float) -> int | None:
    turns = round(degrees / 90)
    return turns % 4 if math.isclose(degrees, turns * 90, abs_tol=1e-6) else None


@dataclass(frozen=True)
class PixelBlock:
    width: int
    height: int
    pixels: bytes

    def _image(self) -> Image.Image:
        return Image.frombuffer("RGBA", (self.width, self.height), self.pixels)

    def flipped(self, horizontal: bool) -> "PixelBlock":
        transpose = Image.Transpose.FLIP_LEFT_RIGHT if horizontal else Image.Transpose.FLIP_TOP_BOTTOM
        return PixelBlock(self.width, self.height, self._image().transpose(transpose).tobytes())

    def trim_transparent_edges(self) -> tuple["PixelBlock", int, int]:
        """Return the visible bounds and their offset within this block."""
        image = self._image()
        bounds = image.getbbox(alpha_only=True)
        if bounds is None or bounds == (0, 0, self.width, self.height):
            return self, 0, 0
        left, top, right, bottom = bounds
        return PixelBlock(right - left, bottom - top, image.crop(bounds).tobytes()), left, top

    def resized(self, width: int, height: int) -> "PixelBlock":
        """Scale with nearest-neighbor sampling and no color conversion."""
        if width < 1 or height < 1:
            raise ValueError("Block dimensions must be positive")
        if (width, height) == (self.width, self.height):
            return self
        stride = self.width * 4
        columns = [x * self.width // width * 4 for x in range(width)] if width != self.width else None
        rows = []
        previous_y = -1
        for y in range(height):
            source_y = y * self.height // height
            if source_y == previous_y:
                rows.append(rows[-1])
                continue
            start = source_y * stride
            source_row = self.pixels[start:start + stride]
            row = source_row if columns is None else b"".join(source_row[x:x + 4] for x in columns)
            rows.append(row)
            previous_y = source_y
        return PixelBlock(width, height, b"".join(rows))

    def rotated(self, clockwise: bool = True) -> "PixelBlock":
        transpose = Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90
        return PixelBlock(self.height, self.width, self._image().transpose(transpose).tobytes())

    def rotated_degrees(self, degrees: float) -> "PixelBlock":
        """Rotate clockwise around the block center using nearest neighbors."""
        turns = rotation_quarter_turns(degrees)
        if turns is not None:
            if turns == 0:
                return self
            if turns == 2:
                image = self._image().transpose(Image.Transpose.ROTATE_180)
                return PixelBlock(self.width, self.height, image.tobytes())
            return self.rotated(clockwise=turns == 1)
        radians = math.radians(degrees)
        cosine, sine = math.cos(radians), math.sin(radians)
        width = math.ceil(abs(self.width * cosine) + abs(self.height * sine) - 1e-9)
        height = math.ceil(abs(self.width * sine) + abs(self.height * cosine) - 1e-9)
        # Copy whole RGBA pixels while keeping the original sampling and rounding.
        result = bytearray(width * height * 4)
        source = memoryview(self.pixels).cast("I")
        target = memoryview(result).cast("I")
        source_width, source_height = self.width, self.height
        half_width, half_height = source_width / 2, source_height / 2
        columns = [x + 0.5 - width / 2 for x in range(width)]
        x_terms = [(cosine * x, -sine * x) for x in columns]
        for y in range(height):
            relative_y = y + 0.5 - height / 2
            y_sine, y_cosine = sine * relative_y, cosine * relative_y
            start = y * width
            for x, (x_cosine, x_sine) in enumerate(x_terms):
                source_x = math.floor(x_cosine + y_sine + half_width)
                source_y = math.floor(x_sine + y_cosine + half_height)
                if 0 <= source_x < source_width and 0 <= source_y < source_height:
                    target[start + x] = source[source_y * source_width + source_x]
        return PixelBlock(width, height, bytes(result))


def composite_over(source: RGBA, destination: RGBA) -> RGBA:
    """Composite one straight-alpha RGBA pixel over another."""
    source_alpha = source[3]
    if source_alpha == 0:
        return destination
    if source_alpha == 255 or destination[3] == 0:
        return source

    inverse_alpha = 255 - source_alpha
    alpha_numerator = source_alpha * 255 + destination[3] * inverse_alpha
    output_alpha = (alpha_numerator + 127) // 255
    channels = tuple(
        (source[channel] * source_alpha * 255 +
         destination[channel] * destination[3] * inverse_alpha + alpha_numerator // 2) // alpha_numerator
        for channel in range(3)
    )
    return channels[0], channels[1], channels[2], output_alpha


def line_points(x0: int, y0: int, x1: int, y1: int) -> Iterator[tuple[int, int]]:
    """Yield both endpoints and every intervening integer pixel."""
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    step_x = 1 if x0 < x1 else -1
    step_y = 1 if y0 < y1 else -1
    error = dx + dy
    while True:
        yield x0, y0
        if x0 == x1 and y0 == y1:
            return
        twice = 2 * error
        if twice >= dy:
            error += dy
            x0 += step_x
        if twice <= dx:
            error += dx
            y0 += step_y


# A horizontal run of covered pixels: row, first column, last column (inclusive).
# Spans may extend past the canvas; drawing and previews clip them.
Span = tuple[int, int, int]


def thick_line_spans(start: tuple[int, int], end: tuple[int, int], size: int) -> Iterator[Span]:
    """Rows covered by a size-by-size square stamped at every line pixel, without overlaps."""
    if size < 1:
        raise ValueError("Stroke size must be positive")
    before = (size - 1) // 2
    # A line's pixels on one row are consecutive, so their squares form one run per row.
    centers: dict[int, list[int]] = {}
    for center_x, center_y in line_points(*start, *end):
        columns = centers.get(center_y)
        if columns is None:
            centers[center_y] = [center_x, center_x]
        else:
            columns[0] = min(columns[0], center_x)
            columns[1] = max(columns[1], center_x)
    rows: dict[int, list[tuple[int, int]]] = {}
    for center_y, (first, last) in centers.items():
        run = (first - before, last - before + size - 1)
        for y in range(center_y - before, center_y - before + size):
            rows.setdefault(y, []).append(run)
    for y in sorted(rows):
        runs = sorted(rows[y])
        left, right = runs[0]
        for run_left, run_right in runs[1:]:
            if run_left <= right + 1:
                right = max(right, run_right)
            else:
                yield y, left, right
                left, right = run_left, run_right
        yield y, left, right


def outlined_rectangle_spans(start: tuple[int, int], end: tuple[int, int], size: int) -> Iterator[Span]:
    if size < 1:
        raise ValueError("Outline size must be positive")
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))
    for y in range(top, bottom + 1):
        if y - top < size or bottom - y < size or left + size > right - size:
            yield y, left, right
        else:
            yield y, left, left + size - 1
            yield y, right - size + 1, right


def _ellipse_row(x0: int, y0: int, x1: int, y1: int, y: int) -> tuple[int, int] | None:
    """The columns of row y whose pixel centers lie inside the ellipse fitted to a box."""
    if not y0 <= y <= y1:
        return None
    if x1 - x0 < 2 or y1 - y0 < 2:
        return x0, x1
    center_x, center_y = (x0 + x1) / 2, (y0 + y1) / 2
    radius_x = max(0.75, (x1 - x0 + 1) / 2 - 0.25)
    radius_y = max(0.75, (y1 - y0 + 1) / 2 - 0.25)
    row_term = ((y - center_y) / radius_y) ** 2

    def inside(x: int) -> bool:
        return ((x - center_x) / radius_x) ** 2 + row_term <= 1

    # The test grows with distance from the center, so a row's pixels are one run,
    # symmetric about the center. Estimate its edge, then settle it with the exact test.
    middle = math.ceil(center_x)
    if not inside(middle):
        return None
    right = min(x1, max(middle, math.floor(center_x + radius_x * math.sqrt(max(0.0, 1 - row_term)))))
    while right < x1 and inside(right + 1):
        right += 1
    while not inside(right):
        right -= 1
    return x0 + x1 - right, right


def ellipse_spans(start: tuple[int, int], end: tuple[int, int], outline_size: int = 0) -> Iterator[Span]:
    """Rows whose pixel centers lie inside an ellipse, optionally excluding its interior."""
    if outline_size < 0:
        raise ValueError("Outline size cannot be negative")
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))
    inner = (left + outline_size, top + outline_size, right - outline_size, bottom - outline_size)
    hollow = outline_size > 0 and inner[0] <= inner[2] and inner[1] <= inner[3]
    for y in range(top, bottom + 1):
        outer = _ellipse_row(left, top, right, bottom, y)
        if outer is None:
            continue
        hole = _ellipse_row(*inner, y) if hollow else None
        if hole is None:
            yield y, *outer
            continue
        if outer[0] <= min(outer[1], hole[0] - 1):
            yield y, outer[0], min(outer[1], hole[0] - 1)
        if max(outer[0], hole[1] + 1) <= outer[1]:
            yield y, max(outer[0], hole[1] + 1), outer[1]


SHAPE_TOOLS = ("line", "rectangle", "outlined_rectangle", "filled_ellipse", "outlined_ellipse")


def shape_spans(tool: str, start: tuple[int, int], end: tuple[int, int], size: int) -> Iterator[Span]:
    """Rows covered by a shape tool's drag, shared by canvas previews and commits."""
    if tool == "rectangle":
        left, right = sorted((start[0], end[0]))
        top, bottom = sorted((start[1], end[1]))
        return ((y, left, right) for y in range(top, bottom + 1))
    if tool == "line":
        return thick_line_spans(start, end, size)
    if tool == "outlined_rectangle":
        return outlined_rectangle_spans(start, end, size)
    if tool in ("filled_ellipse", "outlined_ellipse"):
        return ellipse_spans(start, end, size if tool == "outlined_ellipse" else 0)
    raise ValueError(f"{tool} is not a shape tool")


def _color_bytes(color: RGBA) -> bytes:
    if len(color) != 4 or any(not 0 <= channel <= 255 for channel in color):
        raise ValueError("Color must be four 8-bit RGBA channels")
    return bytes(color)


class PixelDocument:
    def __init__(self, width: int = DEFAULT_SIZE, height: int = DEFAULT_SIZE, pixels: bytes | None = None):
        self._validate_size(width, height)
        if pixels is None:
            pixels = bytes(width * height * 4)
        if len(pixels) != width * height * 4:
            raise ValueError("RGBA byte length does not match canvas dimensions")
        self.width = width
        self.height = height
        # Read-only buffers can be shared by saved states, costumes, and project
        # history. Drawing operations detach them before the first write.
        self.pixels: bytes | bytearray = bytes(pixels)
        self.revision = 0
        self._pending: DocumentState | None = None

    @staticmethod
    def _validate_size(width: int, height: int) -> None:
        if type(width) is not int or type(height) is not int or not 1 <= width <= MAX_SIZE or not 1 <= height <= MAX_SIZE:
            raise ValueError(f"Canvas dimensions must each be between 1 and {MAX_SIZE} pixels")

    def _snapshot(self) -> DocumentState:
        return self.width, self.height, self.pixel_bytes()

    def pixel_bytes(self) -> bytes:
        """Return a stable RGBA buffer, shared until this document is edited."""
        if isinstance(self.pixels, bytearray):
            self.pixels = bytes(self.pixels)
        return self.pixels

    def __deepcopy__(self, memo):
        # A project checkpoint copies metadata, but never duplicates the pixel
        # payload of an unchanged costume.
        self._snapshot()
        result = type(self).__new__(type(self))
        memo[id(self)] = result
        result.__dict__ = deepcopy(self.__dict__, memo)
        return result

    def _writable_pixels(self) -> bytearray:
        if isinstance(self.pixels, bytes):
            self.pixels = bytearray(self.pixels)
        return self.pixels

    def _restore(self, state: DocumentState) -> None:
        self.width, self.height, pixels = state
        self.pixels = pixels
        self.revision += 1

    def resize_canvas(self, width: int, height: int) -> bool:
        """Resize without scaling, keeping the top-left pixels in place."""
        self._validate_size(width, height)
        if self._pending is not None:
            raise RuntimeError("Cannot resize during an active edit action")
        if (width, height) == (self.width, self.height):
            return False

        resized = bytearray(width * height * 4)
        copy_width = min(self.width, width)
        for y in range(min(self.height, height)):
            old_start = y * self.width * 4
            new_start = y * width * 4
            resized[new_start:new_start + copy_width * 4] = self.pixels[old_start:old_start + copy_width * 4]
        self.width = width
        self.height = height
        self.pixels = resized
        self.revision += 1
        return True

    def _image(self) -> Image.Image:
        """A read-only view of the current pixels; do not keep it across edits."""
        return Image.frombuffer("RGBA", (self.width, self.height), self.pixels, "raw", "RGBA", 0, 1)

    def visible_bounds(self, region: tuple[int, int, int, int] | None = None
                       ) -> tuple[int, int, int, int] | None:
        """Return the inclusive bounds of pixels with nonzero alpha, optionally within a region."""
        image = self._image()
        left = top = 0
        if region is not None:
            self._validate_region(*region)
            left, top, right, bottom = region
            image = image.crop((left, top, right + 1, bottom + 1))
        bounds = image.getbbox(alpha_only=True)
        if bounds is None:
            return None
        return left + bounds[0], top + bounds[1], left + bounds[2] - 1, top + bounds[3] - 1

    def crop_to_content(self) -> bool:
        """Move visible pixels to the top left and trim all transparent borders."""
        if self._pending is not None:
            raise RuntimeError("Cannot crop during an active edit action")
        bounds = self.visible_bounds()
        if bounds is None:
            left = top = 0
            width = height = 1
        else:
            left, top, right, bottom = bounds
            width, height = right - left + 1, bottom - top + 1
        if (left, top, width, height) == (0, 0, self.width, self.height):
            return False

        cropped = bytearray(width * height * 4)
        row_bytes = width * 4
        for y in range(height):
            source = ((top + y) * self.width + left) * 4
            target = y * row_bytes
            cropped[target:target + row_bytes] = self.pixels[source:source + row_bytes]
        self.width, self.height, self.pixels = width, height, cropped
        self.revision += 1
        return True

    def pixel(self, x: int, y: int) -> RGBA:
        if not self.in_bounds(x, y):
            raise IndexError("Pixel is outside the canvas")
        index = (y * self.width + x) * 4
        return tuple(self.pixels[index:index + 4])  # type: ignore[return-value]

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def set_pixel(self, x: int, y: int, color: RGBA) -> None:
        if not self.in_bounds(x, y):
            return
        value = _color_bytes(color)
        index = (y * self.width + x) * 4
        self._writable_pixels()[index:index + 4] = value
        self.revision += 1

    def begin_action(self) -> None:
        if self._pending is not None:
            raise RuntimeError("An edit action is already active")
        self._pending = self._snapshot()

    def commit_action(self) -> bool:
        if self._pending is None:
            return False
        before = self._pending
        self._pending = None
        if before == self._snapshot():
            return False
        self.revision += 1
        return True

    def cancel_action(self) -> None:
        if self._pending is not None:
            self._restore(self._pending)
            self._pending = None

    def _fill_spans(self, spans: Iterator[Span], color: RGBA) -> None:
        """Replace the on-canvas part of each span with one color."""
        value = _color_bytes(color)
        width, height = self.width, self.height
        pixels = None
        for y, left, right in spans:
            left, right = max(0, left), min(width - 1, right)
            if not 0 <= y < height or left > right:
                continue
            if pixels is None:
                pixels = self._writable_pixels()
            start = (y * width + left) * 4
            pixels[start:start + (right - left + 1) * 4] = value * (right - left + 1)
        if pixels is not None:
            # Each drawn segment is a new display state, even within one action.
            self.revision += 1

    def draw_line(self, start: tuple[int, int], end: tuple[int, int], color: RGBA,
                  size: int = 1) -> None:
        self._fill_spans(thick_line_spans(start, end, size), color)

    def draw_rectangle(self, start: tuple[int, int], end: tuple[int, int], color: RGBA) -> None:
        self._fill_spans(shape_spans("rectangle", start, end, 1), color)

    def draw_shape(self, tool: str, start: tuple[int, int], end: tuple[int, int],
                   color: RGBA, size: int = 1) -> None:
        """Draw a shape tool's drag; previews use the same shape_spans."""
        self._fill_spans(shape_spans(tool, start, end, size), color)

    def _validate_region(self, left: int, top: int, right: int, bottom: int) -> None:
        if not (0 <= left <= right < self.width and 0 <= top <= bottom < self.height):
            raise ValueError("Selection must be inside the canvas")

    def copy_region(self, left: int, top: int, right: int, bottom: int) -> PixelBlock:
        self._validate_region(left, top, right, bottom)
        width = right - left + 1
        rows = []
        for y in range(top, bottom + 1):
            start = (y * self.width + left) * 4
            rows.append(bytes(self.pixels[start:start + width * 4]))
        return PixelBlock(width, bottom - top + 1, b"".join(rows))

    def _clear_region(self, left: int, top: int, right: int, bottom: int) -> None:
        row = bytes((right - left + 1) * 4)
        pixels = self._writable_pixels()
        for y in range(top, bottom + 1):
            start = (y * self.width + left) * 4
            pixels[start:start + len(row)] = row

    def delete_region(self, selection: tuple[int, int, int, int]) -> bool:
        self._validate_region(*selection)
        self.begin_action()
        self._clear_region(*selection)
        return self.commit_action()

    def flip_region(self, selection: tuple[int, int, int, int], horizontal: bool) -> bool:
        left, top, _, _ = selection
        block = self.copy_region(*selection).flipped(horizontal)
        self.begin_action()
        pixels = self._writable_pixels()
        for y in range(block.height):
            target = ((top + y) * self.width + left) * 4
            source = y * block.width * 4
            pixels[target:target + block.width * 4] = block.pixels[source:source + block.width * 4]
        return self.commit_action()

    def align_image(self, horizontal: str, vertical: str) -> bool:
        """Align the nontransparent pixel bounds to a canvas anchor."""
        if horizontal not in {"left", "center", "right"}:
            raise ValueError("Horizontal alignment must be left, center, or right")
        if vertical not in {"top", "center", "bottom"}:
            raise ValueError("Vertical alignment must be top, center, or bottom")

        bounds = self.visible_bounds()
        if bounds is None:
            return False
        left, top, right, bottom = bounds

        content_width = right - left + 1
        content_height = bottom - top + 1
        horizontal_positions = {
            "left": 0,
            "center": (self.width - content_width + 1) // 2,
            "right": self.width - content_width,
        }
        vertical_positions = {
            "top": 0,
            "center": (self.height - content_height + 1) // 2,
            "bottom": self.height - content_height,
        }
        target_left = horizontal_positions[horizontal]
        target_top = vertical_positions[vertical]
        if (target_left, target_top) == (left, top):
            return False

        self.begin_action()
        centered = bytearray(len(self.pixels))
        row_bytes = content_width * 4
        for y in range(content_height):
            source = ((top + y) * self.width + left) * 4
            target = ((target_top + y) * self.width + target_left) * 4
            centered[target:target + row_bytes] = self.pixels[source:source + row_bytes]
        self.pixels = centered
        return self.commit_action()

    def center_image(self) -> bool:
        """Center the nontransparent pixel bounds, rounding half-pixel offsets up."""
        return self.align_image("center", "center")

    def _place_rows(self, rows: Iterator[bytes], width: int, left: int, top: int,
                    *, copy_hidden_rgb: bool) -> None:
        pixels = self._writable_pixels()
        row_bytes = width * 4
        opaque_alpha = b"\xff" * width
        clear_alpha = bytes(width)
        for y, row in enumerate(rows, start=top):
            start = (y * self.width + left) * 4
            end = start + row_bytes
            alpha = row[3::4]
            if not copy_hidden_rgb and alpha == clear_alpha:
                continue
            if alpha == opaque_alpha:
                pixels[start:end] = row
                continue
            if pixels[start + 3:end:4] == clear_alpha:
                if copy_hidden_rgb or 0 not in alpha:
                    pixels[start:end] = row
                else:
                    for run in _VISIBLE_ALPHA_RUN.finditer(alpha):
                        first, last = run.start() * 4, run.end() * 4
                        pixels[start + first:start + last] = row[first:last]
                continue
            for column, source_alpha in enumerate(alpha):
                if source_alpha == 0 and not copy_hidden_rgb:
                    continue
                offset = column * 4
                target = start + offset
                target_alpha = pixels[target + 3]
                if source_alpha == 255 or target_alpha == 0:
                    pixels[target:target + 4] = row[offset:offset + 4]
                elif source_alpha != 0:
                    source_rgba: RGBA = tuple(row[offset:offset + 4])  # type: ignore[assignment]
                    target_rgba: RGBA = tuple(pixels[target:target + 4])  # type: ignore[assignment]
                    pixels[target:target + 4] = bytes(composite_over(source_rgba, target_rgba))

    def _place_block(self, block: PixelBlock, left: int, top: int) -> None:
        row_bytes = block.width * 4
        rows = (block.pixels[y * row_bytes:(y + 1) * row_bytes] for y in range(block.height))
        self._place_rows(rows, block.width, left, top, copy_hidden_rgb=True)

    def paste_region(self, block: PixelBlock, left: int, top: int) -> bool:
        if not (0 <= left and 0 <= top and left + block.width <= self.width and
                top + block.height <= self.height):
            raise ValueError("Pasted block must fit inside the canvas")
        self.begin_action()
        self._place_block(block, left, top)
        return self.commit_action()

    def replace_region(self, selection: tuple[int, int, int, int], block: PixelBlock,
                       left: int, top: int) -> bool:
        self._validate_region(*selection)
        if not (0 <= left and 0 <= top and left + block.width <= self.width and
                top + block.height <= self.height):
            raise ValueError("Transformed block must fit inside the canvas")
        self.begin_action()
        self._clear_region(*selection)
        self._place_block(block, left, top)
        return self.commit_action()

    def move_region(self, left: int, top: int, right: int, bottom: int, dx: int, dy: int) -> bool:
        """Clear the original rectangle and composite its visible pixels at the destination."""
        self._validate_region(left, top, right, bottom)
        if not (0 <= left + dx and right + dx < self.width and
                0 <= top + dy and bottom + dy < self.height):
            raise ValueError("Moved selection must stay inside the canvas")
        if dx == 0 and dy == 0:
            return False

        self.begin_action()
        # Read from the original even when the two rectangles overlap.
        original = self.pixel_bytes()
        width = right - left + 1
        row_bytes = width * 4
        stride = self.width * 4
        source_rows = range(top * stride + left * 4, (bottom + 1) * stride + left * 4, stride)
        self._clear_region(left, top, right, bottom)
        rows = (original[start:start + row_bytes] for start in source_rows)
        self._place_rows(rows, width, left + dx, top + dy, copy_hidden_rgb=False)
        return self.commit_action()

    def fill(self, x: int, y: int, color: RGBA) -> bool:
        if not self.in_bounds(x, y):
            return False
        target = self.pixel(x, y)
        if target == color:
            return False
        value = _color_bytes(color)
        # One byte per pixel: 255 where the RGBA exactly matches the clicked pixel
        # and it has not been filled yet. Filling clears it to zero.
        matches = [[255 if level == channel else 0 for level in range(256)] for channel in target]
        bands = [band.point(table) for band, table in zip(self._image().split(), matches)]
        mask_image = bands[0]
        for band in bands[1:]:
            mask_image = ImageChops.darker(mask_image, band)
        mask = bytearray(mask_image.tobytes())
        del bands, mask_image

        self.begin_action()
        pixels = self._writable_pixels()
        width, height = self.width, self.height
        seeds = [(x, y)]
        while seeds:
            seed_x, seed_y = seeds.pop()
            row = seed_y * width
            if not mask[row + seed_x]:
                continue
            # Extend the 4-connected run both ways along the row, then fill it at once.
            gap = mask.rfind(b"\x00", row, row + seed_x)
            left = row if gap < 0 else gap + 1
            right = mask.find(b"\x00", row + seed_x, row + width)
            if right < 0:
                right = row + width
            pixels[left * 4:right * 4] = value * (right - left)
            mask[left:right] = bytes(right - left)
            # Queue one seed for each unfilled run touching this run above or below.
            for neighbor_y in (seed_y - 1, seed_y + 1):
                if not 0 <= neighbor_y < height:
                    continue
                offset = (neighbor_y - seed_y) * width
                position, end = left + offset, right + offset
                while position < end:
                    hit = mask.find(b"\xff", position, end)
                    if hit < 0:
                        break
                    seeds.append((hit - neighbor_y * width, neighbor_y))
                    gap = mask.find(b"\x00", hit, end)
                    if gap < 0:
                        break
                    position = gap + 1
        return self.commit_action()
