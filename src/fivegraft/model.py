"""Pixel data and drawing operations, independent of the user interface."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
import math
import re

RGBA = tuple[int, int, int, int]
DocumentState = tuple[int, int, bytes]
TRANSPARENT: RGBA = (0, 0, 0, 0)
MAX_SIZE = 8192
DEFAULT_SIZE = 256
DEFAULT_STAGE_SIZE = 512
_VISIBLE_ALPHA_RUN = re.compile(rb"[^\x00]+")


@dataclass(frozen=True)
class PixelBlock:
    width: int
    height: int
    pixels: bytes

    def flipped(self, horizontal: bool) -> "PixelBlock":
        result = bytearray(len(self.pixels))
        for y in range(self.height):
            for x in range(self.width):
                source = (y * self.width + x) * 4
                target_x = self.width - 1 - x if horizontal else x
                target_y = y if horizontal else self.height - 1 - y
                target = (target_y * self.width + target_x) * 4
                result[target:target + 4] = self.pixels[source:source + 4]
        return PixelBlock(self.width, self.height, bytes(result))

    def trim_transparent_edges(self) -> tuple["PixelBlock", int, int]:
        """Return the visible bounds and their offset within this block."""
        left, top = self.width, self.height
        right = bottom = -1
        for y in range(self.height):
            for x in range(self.width):
                if self.pixels[(y * self.width + x) * 4 + 3] != 0:
                    left, top = min(left, x), min(top, y)
                    right, bottom = max(right, x), max(bottom, y)
        if right < 0 or (left, top, right, bottom) == (0, 0, self.width - 1, self.height - 1):
            return self, 0, 0
        width = right - left + 1
        rows = []
        for y in range(top, bottom + 1):
            start = (y * self.width + left) * 4
            rows.append(self.pixels[start:start + width * 4])
        return PixelBlock(width, bottom - top + 1, b"".join(rows)), left, top

    def resized(self, width: int, height: int) -> "PixelBlock":
        """Scale with nearest-neighbor sampling and no color conversion."""
        if width < 1 or height < 1:
            raise ValueError("Block dimensions must be positive")
        result = bytearray(width * height * 4)
        for y in range(height):
            source_y = y * self.height // height
            for x in range(width):
                source = (source_y * self.width + x * self.width // width) * 4
                target = (y * width + x) * 4
                result[target:target + 4] = self.pixels[source:source + 4]
        return PixelBlock(width, height, bytes(result))

    def rotated(self, clockwise: bool = True) -> "PixelBlock":
        result = bytearray(len(self.pixels))
        for y in range(self.height):
            for x in range(self.width):
                target_x, target_y = ((self.height - 1 - y, x) if clockwise
                                      else (y, self.width - 1 - x))
                source = (y * self.width + x) * 4
                target = (target_y * self.height + target_x) * 4
                result[target:target + 4] = self.pixels[source:source + 4]
        return PixelBlock(self.height, self.width, bytes(result))

    def rotated_degrees(self, degrees: float) -> "PixelBlock":
        """Rotate clockwise around the block center using nearest neighbors."""
        quarter_turns = round(degrees / 90)
        if math.isclose(degrees, quarter_turns * 90, abs_tol=1e-6):
            block = self
            for _ in range(quarter_turns % 4):
                block = block.rotated()
            return block
        radians = math.radians(degrees)
        cosine, sine = math.cos(radians), math.sin(radians)
        width = math.ceil(abs(self.width * cosine) + abs(self.height * sine) - 1e-9)
        height = math.ceil(abs(self.width * sine) + abs(self.height * cosine) - 1e-9)
        result = bytearray(width * height * 4)
        for y in range(height):
            relative_y = y + 0.5 - height / 2
            for x in range(width):
                relative_x = x + 0.5 - width / 2
                source_x = math.floor(cosine * relative_x + sine * relative_y + self.width / 2)
                source_y = math.floor(-sine * relative_x + cosine * relative_y + self.height / 2)
                if 0 <= source_x < self.width and 0 <= source_y < self.height:
                    source = (source_y * self.width + source_x) * 4
                    target = (y * width + x) * 4
                    result[target:target + 4] = self.pixels[source:source + 4]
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


def thick_line_points(start: tuple[int, int], end: tuple[int, int], size: int) -> Iterator[tuple[int, int]]:
    if size < 1:
        raise ValueError("Stroke size must be positive")
    before = (size - 1) // 2
    for center_x, center_y in line_points(*start, *end):
        for y in range(center_y - before, center_y - before + size):
            for x in range(center_x - before, center_x - before + size):
                yield x, y


def outlined_rectangle_points(start: tuple[int, int], end: tuple[int, int],
                              size: int) -> Iterator[tuple[int, int]]:
    if size < 1:
        raise ValueError("Outline size must be positive")
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            if min(x - left, right - x, y - top, bottom - y) < size:
                yield x, y


def ellipse_points(start: tuple[int, int], end: tuple[int, int],
                   outline_size: int = 0) -> Iterator[tuple[int, int]]:
    """Yield pixel centers inside an ellipse, optionally excluding its interior."""
    if outline_size < 0:
        raise ValueError("Outline size cannot be negative")
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))

    def inside(x: int, y: int, x0: int, y0: int, x1: int, y1: int) -> bool:
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return False
        if x1 - x0 < 2 or y1 - y0 < 2:
            return True
        center_x, center_y = (x0 + x1) / 2, (y0 + y1) / 2
        radius_x = max(0.75, (x1 - x0 + 1) / 2 - 0.25)
        radius_y = max(0.75, (y1 - y0 + 1) / 2 - 0.25)
        return ((x - center_x) / radius_x) ** 2 + ((y - center_y) / radius_y) ** 2 <= 1

    inner_left, inner_top = left + outline_size, top + outline_size
    inner_right, inner_bottom = right - outline_size, bottom - outline_size
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            if inside(x, y, left, top, right, bottom) and (
                outline_size == 0 or inner_left > inner_right or inner_top > inner_bottom or
                not inside(x, y, inner_left, inner_top, inner_right, inner_bottom)
            ):
                yield x, y


SHAPE_TOOLS = ("line", "rectangle", "outlined_rectangle", "filled_ellipse", "outlined_ellipse")


def shape_points(tool: str, start: tuple[int, int], end: tuple[int, int], size: int) -> Iterator[tuple[int, int]]:
    """Pixels covered by a shape tool other than the filled rectangle."""
    if tool == "line":
        return thick_line_points(start, end, size)
    if tool == "outlined_rectangle":
        return outlined_rectangle_points(start, end, size)
    if tool in ("filled_ellipse", "outlined_ellipse"):
        return ellipse_points(start, end, size if tool == "outlined_ellipse" else 0)
    raise ValueError(f"{tool} has no shape points")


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

    def visible_bounds(self) -> tuple[int, int, int, int] | None:
        """Return the inclusive bounds of pixels with nonzero alpha."""
        left, top = self.width, self.height
        right = bottom = -1
        for y in range(self.height):
            row_start = y * self.width * 4
            alpha = self.pixels[row_start + 3:row_start + self.width * 4:4]
            if not any(alpha):
                continue
            first = next(x for x, value in enumerate(alpha) if value)
            last = self.width - 1 - next(x for x, value in enumerate(reversed(alpha)) if value)
            left, top = min(left, first), min(top, y)
            right, bottom = max(right, last), y
        return None if right < 0 else (left, top, right, bottom)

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
        if len(color) != 4 or any(not 0 <= channel <= 255 for channel in color):
            raise ValueError("Color must be four 8-bit RGBA channels")
        index = (y * self.width + x) * 4
        self._writable_pixels()[index:index + 4] = bytes(color)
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

    def draw_line(self, start: tuple[int, int], end: tuple[int, int], color: RGBA,
                  size: int = 1) -> None:
        for x, y in thick_line_points(start, end, size):
            self.set_pixel(x, y, color)

    def draw_rectangle(self, start: tuple[int, int], end: tuple[int, int], color: RGBA) -> None:
        left, right = sorted((start[0], end[0]))
        top, bottom = sorted((start[1], end[1]))
        for y in range(max(0, top), min(self.height - 1, bottom) + 1):
            for x in range(max(0, left), min(self.width - 1, right) + 1):
                self.set_pixel(x, y, color)

    def draw_shape(self, tool: str, start: tuple[int, int], end: tuple[int, int],
                   color: RGBA, size: int = 1) -> None:
        """Draw a shape tool's drag; previews use the same shape_points."""
        if tool == "rectangle":
            self.draw_rectangle(start, end, color)
            return
        for x, y in shape_points(tool, start, end, size):
            self.set_pixel(x, y, color)

    def copy_region(self, left: int, top: int, right: int, bottom: int) -> PixelBlock:
        if not (0 <= left <= right < self.width and 0 <= top <= bottom < self.height):
            raise ValueError("Selection must be inside the canvas")
        width = right - left + 1
        rows = []
        for y in range(top, bottom + 1):
            start = (y * self.width + left) * 4
            rows.append(bytes(self.pixels[start:start + width * 4]))
        return PixelBlock(width, bottom - top + 1, b"".join(rows))

    def delete_region(self, selection: tuple[int, int, int, int]) -> bool:
        left, top, right, bottom = selection
        self.copy_region(*selection)
        self.begin_action()
        row = bytes((right - left + 1) * 4)
        pixels = self._writable_pixels()
        for y in range(top, bottom + 1):
            start = (y * self.width + left) * 4
            pixels[start:start + len(row)] = row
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
        old_left, old_top, old_right, old_bottom = selection
        self.copy_region(*selection)  # validate the source before changing pixels
        if not (0 <= left and 0 <= top and left + block.width <= self.width and
                top + block.height <= self.height):
            raise ValueError("Transformed block must fit inside the canvas")
        self.begin_action()
        for y in range(old_top, old_bottom + 1):
            for x in range(old_left, old_right + 1):
                self.set_pixel(x, y, TRANSPARENT)
        self._place_block(block, left, top)
        return self.commit_action()

    def move_region(self, left: int, top: int, right: int, bottom: int, dx: int, dy: int) -> bool:
        """Clear the original rectangle and composite its visible pixels at the destination."""
        if not (0 <= left <= right < self.width and 0 <= top <= bottom < self.height):
            raise ValueError("Selection must be inside the canvas")
        if not (0 <= left + dx and right + dx < self.width and
                0 <= top + dy and bottom + dy < self.height):
            raise ValueError("Moved selection must stay inside the canvas")
        if dx == 0 and dy == 0:
            return False

        self.begin_action()
        # Read from the original even when the two rectangles overlap.
        original = self.pixel_bytes()
        pixels = self._writable_pixels()
        width = right - left + 1
        row_bytes = width * 4
        blank = bytes(row_bytes)
        stride = self.width * 4
        source_rows = range(top * stride + left * 4, (bottom + 1) * stride + left * 4, stride)
        for start in source_rows:
            pixels[start:start + row_bytes] = blank
        rows = (original[start:start + row_bytes] for start in source_rows)
        self._place_rows(rows, width, left + dx, top + dy, copy_hidden_rgb=False)
        return self.commit_action()

    def fill(self, x: int, y: int, color: RGBA) -> bool:
        if not self.in_bounds(x, y):
            return False
        target = self.pixel(x, y)
        if target == color:
            return False
        self.begin_action()
        queue = deque([(x, y)])
        while queue:
            px, py = queue.popleft()
            if not self.in_bounds(px, py) or self.pixel(px, py) != target:
                continue
            self.set_pixel(px, py, color)
            queue.extend(((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)))
        return self.commit_action()
