"""Project state for one editable frame animation."""

from __future__ import annotations

from datetime import datetime, timezone

from .animation import ProjectAnimation, new_id
from .model import DEFAULT_SIZE, PixelDocument

MAX_NAME_LENGTH = 255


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
    """One animation and its save state."""

    def __init__(self, name: str, animation: ProjectAnimation,
                 created_at: str | None = None, modified_at: str | None = None,
                 *, initially_saved: bool = False):
        self.name = _validate_name(name, "Project")
        if not isinstance(animation, ProjectAnimation):
            raise ValueError("A project needs one animation")
        animation.validate()
        self.animation = animation
        self.created_at = created_at or utc_timestamp()
        self.modified_at = modified_at or self.created_at
        self._saved_structure: tuple[object, ...] | None = None
        if initially_saved:
            self.mark_saved()

    @classmethod
    def create(cls, name: str = "Untitled", width: int = DEFAULT_SIZE,
               height: int = DEFAULT_SIZE, *, initially_saved: bool = False) -> "Project":
        return cls(name, ProjectAnimation(new_id(), name, width, height),
                   initially_saved=initially_saved)

    @property
    def active_document(self) -> PixelDocument:
        return self.animation.active_frame.drawing

    @property
    def width(self) -> int:
        return self.animation.width

    @property
    def height(self) -> int:
        return self.animation.height

    @property
    def dirty(self) -> bool:
        return (self._saved_structure is None or self._structure() != self._saved_structure or
                any(frame.drawing.dirty for frame in self.animation.frames))

    def _structure(self) -> tuple[object, ...]:
        animation = self.animation
        audio = animation.audio
        return (self.name, animation.id, animation.width, animation.height,
                animation.fps, animation.loop, animation.active_frame_id,
                tuple(frame.id for frame in animation.frames),
                None if audio is None else
                (audio.id, audio.media_type, audio.data, audio.start_tick, audio.trim_ms,
                 audio.volume, audio.muted))

    def mark_saved(self) -> None:
        for frame in self.animation.frames:
            frame.drawing.mark_saved()
        self._saved_structure = self._structure()

    def replace_animation(self, animation: ProjectAnimation) -> None:
        if not isinstance(animation, ProjectAnimation):
            raise ValueError("A project needs one animation")
        animation.validate()
        animation.name = self.name
        self.animation = animation
