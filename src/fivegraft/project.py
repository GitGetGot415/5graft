"""Project state for editable frame animations."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone

from .animation import MAX_ANIMATIONS, ProjectAnimation, new_id
from .model import DEFAULT_SIZE, PixelDocument

MAX_PROJECT_ANIMATION_RGBA_BYTES = 1024 * 1024 * 1024
MAX_NAME_LENGTH = 255


def animation_artwork_bytes(animation: ProjectAnimation) -> int:
    return len(animation.frames) * animation.width * animation.height * 4


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_name(value: str, kind: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{kind} name cannot be empty")
    value = value.strip()
    if len(value) > MAX_NAME_LENGTH:
        raise ValueError(f"{kind} name cannot exceed {MAX_NAME_LENGTH} characters")
    return value


class Project:
    """An ordered group of animations and its save state."""

    def __init__(self, name: str, animations: list[ProjectAnimation],
                 active_animation_id: str | None = None,
                 created_at: str | None = None, modified_at: str | None = None,
                 *, initially_saved: bool = False):
        self.name = _validate_name(name, "Project")
        if not 1 <= len(animations) <= MAX_ANIMATIONS:
            raise ValueError(f"A project needs 1–{MAX_ANIMATIONS} animations")
        self.animations = list(animations)
        if len({item.id for item in self.animations}) != len(self.animations):
            raise ValueError("Animation IDs must be unique")
        for animation in self.animations:
            animation.validate()
        if sum(animation_artwork_bytes(item) for item in self.animations) > MAX_PROJECT_ANIMATION_RGBA_BYTES:
            raise ValueError("Project animations exceed 1 GiB of RGBA artwork")
        self.active_animation_id = active_animation_id or self.animations[0].id
        if self.active_animation_id not in {item.id for item in self.animations}:
            raise ValueError("Active animation does not exist")
        self.created_at = created_at or utc_timestamp()
        self.modified_at = modified_at or self.created_at
        self._saved_structure: tuple[object, ...] | None = None
        if initially_saved:
            self.mark_saved()

    @classmethod
    def create(cls, name: str = "Untitled", width: int = DEFAULT_SIZE,
               height: int = DEFAULT_SIZE, *, initially_saved: bool = False) -> "Project":
        animation = ProjectAnimation(new_id(), "Animation 1", width, height)
        return cls(name, [animation], animation.id, initially_saved=initially_saved)

    @property
    def active_animation(self) -> ProjectAnimation:
        return self.animation_by_id(self.active_animation_id)

    @property
    def active_document(self) -> PixelDocument:
        return self.active_animation.active_frame.drawing

    @property
    def width(self) -> int:
        return self.active_animation.width

    @property
    def height(self) -> int:
        return self.active_animation.height

    @property
    def dirty(self) -> bool:
        return (self._saved_structure is None or self._structure() != self._saved_structure or
                any(frame.drawing.dirty for animation in self.animations for frame in animation.frames))

    def _structure(self) -> tuple[object, ...]:
        return (self.name, self.active_animation_id,
                tuple((animation.id, animation.name, animation.width, animation.height,
                       animation.fps, animation.loop, animation.active_frame_id,
                       tuple(frame.id for frame in animation.frames),
                       None if animation.audio is None else
                       (animation.audio.id, animation.audio.media_type, animation.audio.data,
                        animation.audio.start_tick, animation.audio.trim_ms,
                        animation.audio.volume, animation.audio.muted))
                      for animation in self.animations))

    def mark_saved(self) -> None:
        for animation in self.animations:
            for frame in animation.frames:
                frame.drawing.mark_saved()
        self._saved_structure = self._structure()

    def animation_by_id(self, animation_id: str) -> ProjectAnimation:
        for animation in self.animations:
            if animation.id == animation_id:
                return animation
        raise ValueError("Animation does not belong to this project")

    def add_animation(self, name: str | None = None, width: int | None = None,
                      height: int | None = None, fps: int = 12) -> ProjectAnimation:
        animation = ProjectAnimation(new_id(), name or f"Animation {len(self.animations) + 1}",
                                     width or self.width, height or self.height, fps)
        self.attach_animation(animation)
        return animation

    def attach_animation(self, animation: ProjectAnimation) -> None:
        if len(self.animations) >= MAX_ANIMATIONS:
            raise ValueError("Animation limit reached")
        if animation.id in {item.id for item in self.animations}:
            raise ValueError("Animation ID already exists")
        animation.validate()
        if (sum(animation_artwork_bytes(item) for item in self.animations) +
                animation_artwork_bytes(animation) > MAX_PROJECT_ANIMATION_RGBA_BYTES):
            raise ValueError("Project animations would exceed 1 GiB of RGBA artwork")
        self.animations.append(animation)
        self.active_animation_id = animation.id

    def duplicate_animation(self, animation_id: str) -> ProjectAnimation:
        original = self.animation_by_id(animation_id)
        copy = deepcopy(original)
        copy.id = new_id()
        copy.name = _validate_name(f"{copy.name} copy", "Animation")
        frame_ids = {frame.id: new_id() for frame in copy.frames}
        for frame in copy.frames:
            frame.id = frame_ids[frame.id]
        copy.active_frame_id = frame_ids[copy.active_frame_id]
        if copy.audio:
            copy.audio.id = new_id()
        self.attach_animation(copy)
        self.animations.remove(copy)
        self.animations.insert(self.animations.index(original) + 1, copy)
        return copy

    def delete_animation(self, animation_id: str) -> ProjectAnimation:
        if len(self.animations) == 1:
            raise ValueError("The final animation cannot be deleted")
        animation = self.animation_by_id(animation_id)
        index = self.animations.index(animation)
        self.animations.remove(animation)
        if self.active_animation_id == animation_id:
            self.active_animation_id = self.animations[min(index, len(self.animations) - 1)].id
        return animation

    def move_animation(self, animation_id: str, offset: int) -> bool:
        animation = self.animation_by_id(animation_id)
        old = self.animations.index(animation)
        new = max(0, min(len(self.animations) - 1, old + offset))
        if new == old:
            return False
        self.animations.pop(old)
        self.animations.insert(new, animation)
        return True
