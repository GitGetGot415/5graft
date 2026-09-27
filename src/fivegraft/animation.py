"""Animations made from independent, editable RGBA frames."""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import PixelDocument
from .code import ID_PATTERN, MIN_POSITION, MAX_POSITION, Program, new_id

MAX_FRAMES = 4096
MAX_FRAME_DURATION = 4096
MAX_AUDIO_BYTES = 64 * 1024 * 1024
MAX_ANIMATION_RGBA_BYTES = 512 * 1024 * 1024


def _id(value: str, label: str) -> None:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ValueError(f"{label} has an invalid ID")


def _integer(value: object, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


@dataclass
class Frame:
    id: str
    drawing: PixelDocument
    duration_frames: int = 1

    def __post_init__(self) -> None:
        _id(self.id, "Frame")
        _integer(self.duration_frames, "Frame duration", 1, MAX_FRAME_DURATION)


@dataclass
class AudioClip:
    id: str
    media_type: str
    data: bytes
    duration_ms: int
    trim_ms: int = 0
    volume: int = 100

    def __post_init__(self) -> None:
        _id(self.id, "Audio clip")
        if self.media_type not in ("audio/wav", "audio/mpeg", "audio/mp4", "audio/aac"):
            raise ValueError("Unsupported audio media type")
        if type(self.data) is not bytes or not self.data or len(self.data) > MAX_AUDIO_BYTES:
            raise ValueError("Audio clip size is outside the 64 MiB limit")
        _integer(self.duration_ms, "Audio duration", 1, 24 * 60 * 60 * 1000)
        _integer(self.trim_ms, "Audio trim", 0, 24 * 60 * 60 * 1000)
        _integer(self.volume, "Audio volume", 0, 200)


@dataclass
class ProjectAnimation:
    id: str
    name: str
    width: int
    height: int
    fps: int = 12
    loop: int = 0
    frames: list[Frame] = field(default_factory=list)
    active_frame_id: str | None = None
    x: int = 0
    y: int = 0
    program: Program = field(default_factory=Program)

    def __post_init__(self) -> None:
        _id(self.id, "Animation")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name.strip()) > 255:
            raise ValueError("Animation name must contain 1–255 characters")
        self.name = self.name.strip()
        PixelDocument._validate_size(self.width, self.height)
        _integer(self.fps, "FPS", 1, 120)
        _integer(self.loop, "Loop count", 0, 65535)
        if not self.frames:
            self.frames = [Frame(new_id(), PixelDocument(self.width, self.height))]
        if self.active_frame_id is None:
            self.active_frame_id = self.frames[0].id
        self.validate()

    def validate(self) -> None:
        if not isinstance(self.program, Program):
            raise ValueError("Animation needs a code program")
        self.program.validate()
        _id(self.id, "Animation")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name.strip()) > 255:
            raise ValueError("Animation name must contain 1–255 characters")
        PixelDocument._validate_size(self.width, self.height)
        _integer(self.x, "Animation X", MIN_POSITION, MAX_POSITION)
        _integer(self.y, "Animation Y", MIN_POSITION, MAX_POSITION)
        _integer(self.fps, "FPS", 1, 120)
        _integer(self.loop, "Loop count", 0, 65535)
        if not 1 <= len(self.frames) <= MAX_FRAMES:
            raise ValueError(f"An animation needs 1–{MAX_FRAMES} frames")
        if len(self.frames) * self.width * self.height * 4 > MAX_ANIMATION_RGBA_BYTES:
            raise ValueError("Animation RGBA frames exceed the 512 MiB limit")
        ids = [frame.id for frame in self.frames]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate frame IDs")
        if self.active_frame_id not in ids:
            raise ValueError("Active frame is missing")
        for frame in self.frames:
            frame.__post_init__()
            if not isinstance(frame.drawing, PixelDocument):
                raise ValueError("Frame needs an RGBA document")
            if (frame.drawing.width, frame.drawing.height) != (self.width, self.height):
                raise ValueError("Frame size differs from animation size")
            if len(frame.drawing.pixels) != self.width * self.height * 4:
                raise ValueError("Frame has an invalid RGBA payload")

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    @property
    def duration(self) -> float:
        return self.duration_frames / self.fps

    @property
    def duration_frames(self) -> int:
        return sum(frame.duration_frames for frame in self.frames)

    def frame_start(self, index: int) -> int:
        """Start in row-FPS intervals, including the end boundary at frame_count."""
        _integer(index, "Frame boundary", 0, self.frame_count)
        return sum(frame.duration_frames for frame in self.frames[:index])

    def frame_at_interval(self, interval: int) -> Frame | None:
        if interval < 0:
            return None
        for frame in self.frames:
            if interval < frame.duration_frames:
                return frame
            interval -= frame.duration_frames
        return None

    def set_frame_duration(self, frame_id: str, duration: int) -> bool:
        _integer(duration, "Frame duration", 1, MAX_FRAME_DURATION)
        frame = self.frames[self.frame_index(frame_id)]
        if frame.duration_frames == duration:
            return False
        frame.duration_frames = duration
        return True

    @property
    def active_frame(self) -> Frame:
        return next(frame for frame in self.frames if frame.id == self.active_frame_id)

    def frame_at(self, index: int) -> Frame:
        _integer(index, "Frame", 0, self.frame_count - 1)
        return self.frames[index]

    def frame_index(self, frame_id: str) -> int:
        for index, frame in enumerate(self.frames):
            if frame.id == frame_id:
                return index
        raise ValueError("Frame is missing from animation")

    def add_frame(self, document: PixelDocument | None = None, *, duplicate: bool = False,
                  index: int | None = None) -> Frame:
        if self.frame_count >= MAX_FRAMES:
            raise ValueError("Animation frame limit reached")
        if (self.frame_count + 1) * self.width * self.height * 4 > MAX_ANIMATION_RGBA_BYTES:
            raise ValueError("Animation frames would exceed 512 MiB")
        if index is None:
            index = self.frame_index(self.active_frame_id) + 1
        if not 0 <= index <= self.frame_count:
            raise ValueError("Frame insert position is invalid")
        if document is not None:
            if (document.width, document.height) != (self.width, self.height):
                raise ValueError("Frame size differs from animation size")
            drawing = PixelDocument(self.width, self.height, bytes(document.pixels))
        elif duplicate:
            drawing = PixelDocument(self.width, self.height, bytes(self.active_frame.drawing.pixels))
        else:
            drawing = PixelDocument(self.width, self.height)
        frame = Frame(new_id(), drawing, self.active_frame.duration_frames if duplicate else 1)
        self.frames.insert(index, frame)
        self.active_frame_id = frame.id
        return frame

    def delete_frame(self, frame_id: str) -> Frame:
        if self.frame_count == 1:
            raise ValueError("The final frame cannot be deleted")
        index = self.frame_index(frame_id)
        removed = self.frames.pop(index)
        if self.active_frame_id == frame_id:
            self.active_frame_id = self.frames[min(index, self.frame_count - 1)].id
        return removed

    def move_frame(self, frame_id: str, offset: int) -> bool:
        old = self.frame_index(frame_id)
        new = max(0, min(self.frame_count - 1, old + offset))
        if new == old:
            return False
        self.frames.insert(new, self.frames.pop(old))
        return True

    def set_position(self, x: int, y: int) -> bool:
        _integer(x, "Animation X", MIN_POSITION, MAX_POSITION)
        _integer(y, "Animation Y", MIN_POSITION, MAX_POSITION)
        if (x, y) == (self.x, self.y):
            return False
        self.x, self.y = x, y
        return True

    def resize_canvas(self, width: int, height: int) -> bool:
        """Resize every frame without scaling or changing its stage position."""
        PixelDocument._validate_size(width, height)
        if (width, height) == (self.width, self.height):
            return False
        if self.frame_count * width * height * 4 > MAX_ANIMATION_RGBA_BYTES:
            raise ValueError("Resized frames would exceed 512 MiB")
        for frame in self.frames:
            frame.drawing.resize_canvas(width, height)
        self.width, self.height = width, height
        return True

    def visible_bounds(self) -> tuple[int, int, int, int] | None:
        """Bounds of all visible frame pixels in animation-local coordinates."""
        bounds = [frame.drawing.visible_bounds() for frame in self.frames]
        visible = [item for item in bounds if item is not None]
        if not visible:
            return None
        return (min(item[0] for item in visible), min(item[1] for item in visible),
                max(item[2] for item in visible), max(item[3] for item in visible))

    def crop_to_content(self) -> bool:
        """Move every frame by the same offset and trim transparent canvas edges."""
        bounds = self.visible_bounds()
        left, top, right, bottom = bounds if bounds is not None else (0, 0, 0, 0)
        width, height = right - left + 1, bottom - top + 1
        if (left, top, width, height) == (0, 0, self.width, self.height):
            return False
        if self.frame_count * width * height * 4 > MAX_ANIMATION_RGBA_BYTES:
            raise ValueError("Cropped frames would exceed 512 MiB")
        for frame in self.frames:
            source = frame.drawing
            pixels = bytearray(width * height * 4)
            for y in range(height):
                start = ((top + y) * self.width + left) * 4
                pixels[y * width * 4:(y + 1) * width * 4] = source.pixels[start:start + width * 4]
            frame.drawing = PixelDocument(width, height, pixels)
        self.width, self.height = width, height
        return True
