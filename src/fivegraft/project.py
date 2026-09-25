"""Project-domain state for ordered, independently editable images."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from uuid import uuid4

from .model import DEFAULT_SIZE, MAX_SIZE, PixelDocument
from .animation import MAX_ANIMATIONS, ProjectAnimation, new_id

MAX_PROJECT_ANIMATION_RGBA_BYTES = 1024 * 1024 * 1024


def animation_artwork_bytes(animation: ProjectAnimation) -> int:
    return (len(animation.shots) * animation.width * animation.height * 4 +
            sum(len(source.document.pixels) for source in animation.sources
                if source.document is not None))

MAX_IMAGES = 256
MAX_NAME_LENGTH = 255
IMAGE_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_name(value: str, kind: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{kind} name cannot be empty")
    value = value.strip()
    if len(value) > MAX_NAME_LENGTH:
        raise ValueError(f"{kind} name cannot exceed {MAX_NAME_LENGTH} characters")
    return value


@dataclass
class ProjectImage:
    id: str
    name: str
    visible: bool
    document: PixelDocument

    def __post_init__(self) -> None:
        if not IMAGE_ID_PATTERN.fullmatch(self.id):
            raise ValueError("Image ID must contain only letters, digits, underscores, or hyphens")
        self.name = _validate_name(self.name, "Image")
        if not isinstance(self.visible, bool):
            raise ValueError("Image visibility must be true or false")


class Project:
    """An ordered group of independently sized images and its save state."""

    def __init__(self, name: str, width: int, height: int,
                 images: list[ProjectImage], active_image_id: str,
                 created_at: str | None = None, modified_at: str | None = None,
                 *, initially_saved: bool = False,
                 animations: list[ProjectAnimation] | None = None,
                 active_animation_id: str | None = None):
        PixelDocument._validate_size(width, height)
        self.name = _validate_name(name, "Project")
        if not images:
            raise ValueError("A project must contain at least one image")
        if len(images) > MAX_IMAGES:
            raise ValueError(f"A project cannot contain more than {MAX_IMAGES} images")
        ids = [image.id for image in images]
        if len(ids) != len(set(ids)):
            raise ValueError("Image IDs must be unique")
        if active_image_id not in ids:
            raise ValueError("The active image ID does not exist")
        active_document = next(image.document for image in images if image.id == active_image_id)
        if (active_document.width, active_document.height) != (width, height):
            raise ValueError("Initial dimensions must match the active image")
        self.images = list(images)
        self.active_image_id = active_image_id
        self.animations = list(animations or [])
        if len(self.animations) > MAX_ANIMATIONS or len({item.id for item in self.animations}) != len(self.animations):
            raise ValueError("Animation limit exceeded or animation IDs are duplicated")
        for animation in self.animations:
            animation.validate(set(ids))
        if sum(animation_artwork_bytes(item) for item in self.animations) > MAX_PROJECT_ANIMATION_RGBA_BYTES:
            raise ValueError("Project animations exceed 1 GiB of RGBA artwork")
        if active_animation_id is not None and active_animation_id not in {item.id for item in self.animations}:
            raise ValueError("Active animation does not exist")
        self.active_animation_id = active_animation_id
        self.created_at = created_at or utc_timestamp()
        self.modified_at = modified_at or self.created_at
        self._saved_structure: tuple[object, ...] | None = None
        if initially_saved:
            self.mark_saved()

    @classmethod
    def create(cls, name: str = "Untitled", width: int = DEFAULT_SIZE,
               height: int = DEFAULT_SIZE, *, initially_saved: bool = False) -> "Project":
        image = ProjectImage(uuid4().hex, "Image 1", True, PixelDocument(width, height))
        return cls(name, width, height, [image], image.id, initially_saved=initially_saved)

    @property
    def active_image(self) -> ProjectImage:
        return next(image for image in self.images if image.id == self.active_image_id)

    @property
    def active_document(self) -> PixelDocument:
        return self.active_image.document

    @property
    def width(self) -> int:
        return self.active_document.width

    @property
    def height(self) -> int:
        return self.active_document.height

    @property
    def dirty(self) -> bool:
        return (self._saved_structure is None or self._structure() != self._saved_structure or
                any(image.document.dirty for image in self.images) or
                any(shot.drawing.dirty for animation in self.animations for shot in animation.shots) or
                any(source.document is not None and source.document.dirty
                    for animation in self.animations for source in animation.sources))

    def _structure(self) -> tuple[object, ...]:
        return (self.name, self.active_image_id,
                tuple((image.id, image.name, image.visible) for image in self.images),
                self.active_animation_id,
                tuple((animation.id, animation.name, animation.width, animation.height,
                       animation.fps, animation.loop, animation.active_shot_id,
                       tuple((shot.id, shot.hold_ticks) for shot in animation.shots),
                       tuple((source.id, source.name, source.image_id) for source in animation.sources),
                       tuple((instance.id, instance.source_id, instance.first_tick, instance.last_tick,
                              instance.x, instance.y, instance.pivot_x, instance.pivot_y,
                              instance.scale, instance.rotation, instance.flip_x, instance.flip_y,
                              instance.opacity, instance.visible, instance.layer,
                              tuple((name, tuple((key.tick, key.value, key.easing)
                                                 for key in track.keyframes))
                                    for name, track in sorted(instance.tracks.items())))
                             for instance in animation.instances),
                       None if animation.audio is None else
                       (animation.audio.id, animation.audio.media_type, animation.audio.data,
                        animation.audio.start_tick, animation.audio.trim_ms,
                        animation.audio.volume, animation.audio.muted))
                      for animation in self.animations))

    def mark_saved(self) -> None:
        for image in self.images:
            image.document.mark_saved()
        for animation in self.animations:
            for shot in animation.shots:
                shot.drawing.mark_saved()
            for source in animation.sources:
                if source.document is not None:
                    source.document.mark_saved()
        self._saved_structure = self._structure()

    @property
    def active_animation(self) -> ProjectAnimation | None:
        return next((item for item in self.animations if item.id == self.active_animation_id), None)

    def animation_by_id(self, animation_id: str) -> ProjectAnimation:
        for animation in self.animations:
            if animation.id == animation_id:
                return animation
        raise ValueError("Animation does not belong to this project")

    def add_animation(self, name: str | None = None, width: int | None = None,
                      height: int | None = None, fps: int = 12) -> ProjectAnimation:
        if len(self.animations) >= MAX_ANIMATIONS:
            raise ValueError("Animation limit reached")
        if (sum(animation_artwork_bytes(item) for item in self.animations) +
                (width or self.width) * (height or self.height) * 4 > MAX_PROJECT_ANIMATION_RGBA_BYTES):
            raise ValueError("Project animations would exceed 1 GiB of RGBA artwork")
        animation = ProjectAnimation(new_id(), name or f"Animation {len(self.animations) + 1}",
                                     width or self.width, height or self.height, fps)
        self.attach_animation(animation)
        return animation

    def attach_animation(self, animation: ProjectAnimation) -> None:
        if len(self.animations) >= MAX_ANIMATIONS:
            raise ValueError("Animation limit reached")
        if animation.id in {item.id for item in self.animations}:
            raise ValueError("Animation ID already exists")
        animation.validate({image.id for image in self.images})
        if (sum(animation_artwork_bytes(item) for item in self.animations) +
                animation_artwork_bytes(animation) > MAX_PROJECT_ANIMATION_RGBA_BYTES):
            raise ValueError("Project animations would exceed 1 GiB of RGBA artwork")
        self.animations.append(animation)
        self.active_animation_id = animation.id

    def duplicate_animation(self, animation_id: str) -> ProjectAnimation:
        from copy import deepcopy
        if len(self.animations) >= MAX_ANIMATIONS:
            raise ValueError("Animation limit reached")
        if (sum(animation_artwork_bytes(item) for item in self.animations) +
                animation_artwork_bytes(self.animation_by_id(animation_id)) > MAX_PROJECT_ANIMATION_RGBA_BYTES):
            raise ValueError("Project animations would exceed 1 GiB of RGBA artwork")
        copy = deepcopy(self.animation_by_id(animation_id))
        copy.id = new_id()
        copy.name = _validate_name(f"{copy.name} copy", "Animation")
        shot_ids = {shot.id: new_id() for shot in copy.shots}
        for shot in copy.shots:
            shot.id = shot_ids[shot.id]
        copy.active_shot_id = shot_ids[copy.active_shot_id]
        source_ids = {source.id: new_id() for source in copy.sources}
        for source in copy.sources:
            source.id = source_ids[source.id]
        for instance in copy.instances:
            instance.id = new_id()
            instance.source_id = source_ids[instance.source_id]
        if copy.audio:
            copy.audio.id = new_id()
        self.animations.insert(self.animations.index(self.animation_by_id(animation_id)) + 1, copy)
        self.active_animation_id = copy.id
        return copy

    def delete_animation(self, animation_id: str) -> ProjectAnimation:
        animation = self.animation_by_id(animation_id)
        index = self.animations.index(animation)
        self.animations.remove(animation)
        if self.active_animation_id == animation_id:
            self.active_animation_id = (self.animations[min(index, len(self.animations) - 1)].id
                                        if self.animations else None)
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

    def set_active(self, image_id: str) -> bool:
        if image_id == self.active_image_id:
            return False
        if not any(image.id == image_id for image in self.images):
            raise ValueError("Image does not belong to this project")
        self.active_image_id = image_id
        return True

    def add_image(self, name: str | None = None, document: PixelDocument | None = None,
                  *, make_active: bool = True) -> ProjectImage:
        if len(self.images) >= MAX_IMAGES:
            raise ValueError(f"A project cannot contain more than {MAX_IMAGES} images")
        if document is None:
            document = PixelDocument(self.width, self.height)
        image = ProjectImage(uuid4().hex, name or f"Image {len(self.images) + 1}", True, document)
        self.images.append(image)
        if make_active:
            self.active_image_id = image.id
        return image

    def duplicate_image(self, image_id: str | None = None) -> ProjectImage:
        source = self.image_by_id(image_id or self.active_image_id)
        document = PixelDocument(source.document.width, source.document.height,
                                 bytes(source.document.pixels))
        duplicate = self.add_image(f"{source.name} copy", document)
        duplicate.visible = source.visible
        return duplicate

    def delete_image(self, image_id: str | None = None) -> ProjectImage:
        if len(self.images) == 1:
            raise ValueError("The final image cannot be deleted")
        target = self.image_by_id(image_id or self.active_image_id)
        if any(source.image_id == target.id for animation in self.animations
               for source in animation.sources):
            raise ValueError("Image is linked by an animation sprite; unlink or copy its sources first")
        index = self.images.index(target)
        self.images.remove(target)
        if target.id == self.active_image_id:
            self.active_image_id = self.images[min(index, len(self.images) - 1)].id
        return target

    def rename_image(self, image_id: str, name: str) -> bool:
        image = self.image_by_id(image_id)
        name = _validate_name(name, "Image")
        if image.name == name:
            return False
        image.name = name
        return True

    def set_image_visible(self, image_id: str, visible: bool) -> bool:
        image = self.image_by_id(image_id)
        if image.visible == visible:
            return False
        image.visible = visible
        return True

    def move_image(self, image_id: str, offset: int) -> bool:
        image = self.image_by_id(image_id)
        old_index = self.images.index(image)
        new_index = max(0, min(len(self.images) - 1, old_index + offset))
        if new_index == old_index:
            return False
        self.images.pop(old_index)
        self.images.insert(new_index, image)
        return True

    def image_by_id(self, image_id: str) -> ProjectImage:
        for image in self.images:
            if image.id == image_id:
                return image
        raise ValueError("Image does not belong to this project")

    def resize_canvas(self, width: int, height: int) -> bool:
        return self.active_document.resize_canvas(width, height)

