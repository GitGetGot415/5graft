"""Sprites made from independent, editable RGBA costumes."""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import PixelDocument
from .code import Block, ID_PATTERN, MIN_POSITION, MAX_POSITION, MOTION_KINDS, Program, CodeStack, EventHat, new_id, node_inputs, sprite_evaluator

MAX_COSTUMES = 4096
MAX_AUDIO_BYTES = 64 * 1024 * 1024
MAX_SOUNDS = 64
MAX_SPRITE_RGBA_BYTES = 512 * 1024 * 1024


def _id(value: str, label: str) -> None:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ValueError(f"{label} has an invalid ID")


def _integer(value: object, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


@dataclass
class Costume:
    id: str
    drawing: PixelDocument
    name: str = "Costume 1"

    def __post_init__(self) -> None:
        _id(self.id, "Costume")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 255:
            raise ValueError("Costume name must contain 1–255 characters")


@dataclass
class AudioClip:
    id: str
    media_type: str
    data: bytes
    duration_ms: int
    trim_ms: int = 0
    volume: int = 100
    name: str = "Sound"

    def __post_init__(self) -> None:
        _id(self.id, "Audio clip")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 255:
            raise ValueError("Sound name must contain 1–255 characters")
        if self.media_type not in ("audio/wav", "audio/mpeg", "audio/mp4", "audio/aac"):
            raise ValueError("Unsupported audio media type")
        if type(self.data) is not bytes or not self.data or len(self.data) > MAX_AUDIO_BYTES:
            raise ValueError("Audio clip size is outside the 64 MiB limit")
        _integer(self.duration_ms, "Audio duration", 1, 24 * 60 * 60 * 1000)
        _integer(self.trim_ms, "Audio trim", 0, 24 * 60 * 60 * 1000)
        _integer(self.volume, "Audio volume", 0, 200)


@dataclass
class Sprite:
    id: str
    name: str
    width: int
    height: int
    costumes: list[Costume] = field(default_factory=list)
    active_costume_id: str | None = None
    program: Program = field(default_factory=Program)
    sounds: list[AudioClip] = field(default_factory=list)

    def __post_init__(self) -> None:
        _id(self.id, "Sprite")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name.strip()) > 255:
            raise ValueError("Sprite name must contain 1–255 characters")
        self.name = self.name.strip()
        PixelDocument._validate_size(self.width, self.height)
        if not self.costumes:
            self.costumes = [Costume(new_id(), PixelDocument(self.width, self.height))]
        if self.active_costume_id is None:
            self.active_costume_id = self.costumes[0].id
        self.validate()

    def validate(self) -> None:
        if not isinstance(self.program, Program):
            raise ValueError("Sprite needs a program")
        self.program.validate({costume.id for costume in self.costumes}, {sound.id for sound in self.sounds})
        if len(self.sounds) > MAX_SOUNDS:
            raise ValueError("A sprite can contain at most 64 sounds")
        if len({s.id for s in self.sounds}) != len(self.sounds):
            raise ValueError("Duplicate sound IDs")
        for sound in self.sounds:
            sound.__post_init__()
        _id(self.id, "Sprite")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name.strip()) > 255:
            raise ValueError("Sprite name must contain 1–255 characters")
        PixelDocument._validate_size(self.width, self.height)
        if not 1 <= len(self.costumes) <= MAX_COSTUMES:
            raise ValueError(f"A sprite needs 1–{MAX_COSTUMES} costumes")
        if len(self.costumes) * self.width * self.height * 4 > MAX_SPRITE_RGBA_BYTES:
            raise ValueError("Sprite RGBA costumes exceed the 512 MiB limit")
        ids = [costume.id for costume in self.costumes]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate costume IDs")
        if self.active_costume_id not in ids:
            raise ValueError("Active costume is missing")
        for costume in self.costumes:
            costume.__post_init__()
            if not isinstance(costume.drawing, PixelDocument):
                raise ValueError("Costume needs an RGBA document")
            if (costume.drawing.width, costume.drawing.height) != (self.width, self.height):
                raise ValueError("Costume size differs from sprite size")
            if len(costume.drawing.pixels) != self.width * self.height * 4:
                raise ValueError("Costume has an invalid RGBA payload")

    @property
    def costume_count(self) -> int:
        return len(self.costumes)

    @property
    def active_costume(self) -> Costume:
        return next(costume for costume in self.costumes if costume.id == self.active_costume_id)

    def render_local(self, tick: int) -> PixelDocument:
        return next(self.render_ticks([tick]))

    def render_ticks(self, ticks):
        from .graphics import render_graphics
        evaluate = sprite_evaluator(self)
        costumes = {c.id: c.drawing for c in self.costumes}
        blank = None
        for tick in ticks:
            state = evaluate(tick)
            if state.visible and state.costume_id is not None:
                yield render_graphics(costumes[state.costume_id], state)
            else:
                if blank is None:
                    blank = PixelDocument(self.width, self.height)
                yield blank

    def rename_costume(self, costume_id: str, name: str) -> bool:
        costume = self.costumes[self.costume_index(costume_id)]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
            raise ValueError("Costume name must contain 1–255 characters")
        name = name.strip()
        changed = costume.name != name
        costume.name = name
        return changed

    def delete_sound(self, sound_id: str) -> None:
        if any(node_inputs(n).get("sound_id") == sound_id for n in self.program.nodes()):
            raise ValueError("Sound is used by code. Retarget or remove its sound blocks first.")
        self.sounds.remove(next(s for s in self.sounds if s.id == sound_id))

    def costume_at(self, index: int) -> Costume:
        _integer(index, "Costume", 0, self.costume_count - 1)
        return self.costumes[index]

    def costume_index(self, costume_id: str) -> int:
        for index, costume in enumerate(self.costumes):
            if costume.id == costume_id:
                return index
        raise ValueError("Costume is missing from sprite")

    def add_costume(self, document: PixelDocument | None = None, *, duplicate: bool = False,
                  index: int | None = None) -> Costume:
        if self.costume_count >= MAX_COSTUMES:
            raise ValueError("Sprite costume limit reached")
        if (self.costume_count + 1) * self.width * self.height * 4 > MAX_SPRITE_RGBA_BYTES:
            raise ValueError("Sprite costumes would exceed 512 MiB")
        if index is None:
            index = self.costume_index(self.active_costume_id) + 1
        if not 0 <= index <= self.costume_count:
            raise ValueError("Costume insert position is invalid")
        if document is not None:
            if (document.width, document.height) != (self.width, self.height):
                raise ValueError("Costume size differs from sprite size")
            drawing = PixelDocument(self.width, self.height, bytes(document.pixels))
        elif duplicate:
            drawing = PixelDocument(self.width, self.height, bytes(self.active_costume.drawing.pixels))
        else:
            drawing = PixelDocument(self.width, self.height)
        names = {c.name for c in self.costumes}
        number = 1
        while f"Costume {number}" in names:
            number += 1
        costume = Costume(new_id(), drawing, f"Costume {number}")
        self.costumes.insert(index, costume)
        self.active_costume_id = costume.id
        return costume

    def delete_costume(self, costume_id: str) -> Costume:
        if self.costume_count == 1:
            raise ValueError("The final costume cannot be deleted")
        references = self.program.costume_references(costume_id)
        if references:
            raise ValueError("Costume is referenced by costume blocks: " + ", ".join(references) + ". Retarget or remove these blocks first.")
        index = self.costume_index(costume_id)
        removed = self.costumes.pop(index)
        if self.active_costume_id == costume_id:
            self.active_costume_id = self.costumes[min(index, self.costume_count - 1)].id
        return removed

    def move_costume(self, costume_id: str, offset: int) -> bool:
        old = self.costume_index(costume_id)
        new = max(0, min(self.costume_count - 1, old + offset))
        if new == old:
            return False
        self.costumes.insert(new, self.costumes.pop(old))
        return True

    @property
    def x(self):
        return sprite_evaluator(self)(0).x

    @property
    def y(self):
        return sprite_evaluator(self)(0).y

    def set_position(self, x: int, y: int) -> bool:
        """Place the sprite with editable tick-zero code instructions."""
        _integer(x, "Sprite X", MIN_POSITION, MAX_POSITION)
        _integer(y, "Sprite Y", MIN_POSITION, MAX_POSITION)
        if (x, y) == (self.x, self.y):
            return False
        stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[
            Block(new_id(), "set_x", {"value": x}), Block(new_id(), "set_y", {"value": y})])
        from copy import deepcopy
        program = deepcopy(self.program)
        last = next((s for s in program.stacks if s.id == program.execution_order[-1]), None) if program.execution_order else None
        if (last is not None and last.event is not None and last.event.tick == 0 and
                len(last.commands) == 2 and
                all(c.kind in MOTION_KINDS and "_selector" not in c.inputs and
                    type(c.inputs["value"]) is int for c in last.commands) and
                [c.kind for c in last.commands] == ["set_x", "set_y"]):
            last.commands[0].inputs["value"], last.commands[1].inputs["value"] = x, y
        else:
            program.stacks.append(stack)
            program.execution_order.append(stack.id)
        program.validate({c.id for c in self.costumes}, {s.id for s in self.sounds})
        self.program = program
        return True

    def resize_canvas(self, width: int, height: int) -> bool:
        """Resize every costume without scaling or changing its stage position."""
        PixelDocument._validate_size(width, height)
        if (width, height) == (self.width, self.height):
            return False
        if self.costume_count * width * height * 4 > MAX_SPRITE_RGBA_BYTES:
            raise ValueError("Resized costumes would exceed 512 MiB")
        for costume in self.costumes:
            costume.drawing.resize_canvas(width, height)
        self.width, self.height = width, height
        return True

    def visible_bounds(self) -> tuple[int, int, int, int] | None:
        """Bounds of all visible costume pixels in sprite-local coordinates."""
        bounds = [costume.drawing.visible_bounds() for costume in self.costumes]
        visible = [item for item in bounds if item is not None]
        if not visible:
            return None
        return (min(item[0] for item in visible), min(item[1] for item in visible),
                max(item[2] for item in visible), max(item[3] for item in visible))

    def crop_to_content(self) -> bool:
        """Move every costume by the same offset and trim transparent canvas edges."""
        bounds = self.visible_bounds()
        left, top, right, bottom = bounds if bounds is not None else (0, 0, 0, 0)
        width, height = right - left + 1, bottom - top + 1
        if (left, top, width, height) == (0, 0, self.width, self.height):
            return False
        if self.costume_count * width * height * 4 > MAX_SPRITE_RGBA_BYTES:
            raise ValueError("Cropped costumes would exceed 512 MiB")
        for costume in self.costumes:
            source = costume.drawing
            pixels = bytearray(width * height * 4)
            for y in range(height):
                start = ((top + y) * self.width + left) * 4
                pixels[y * width * 4:(y + 1) * width * 4] = source.pixels[start:start + width * 4]
            costume.drawing = PixelDocument(width, height, pixels)
        self.width, self.height = width, height
        return True
