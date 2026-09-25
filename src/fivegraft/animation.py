"""Animation timeline and deterministic, Qt-free stage rendering."""

from __future__ import annotations

from dataclasses import dataclass, field
from collections import OrderedDict
from math import floor
import re
from uuid import uuid4

from PIL import Image

from .model import PixelDocument

IMAGE_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _validate_name(value: str, kind: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 255:
        raise ValueError(f"{kind} name must contain 1–255 characters")
    return value.strip()

MAX_ANIMATIONS = 32
MAX_SHOTS = 256
MAX_SOURCES = 256
MAX_INSTANCES = 256
MAX_TICKS = 32768
MAX_HOLD = 4096
MIN_FPS = 1
MAX_FPS = 120
MAX_AUDIO_BYTES = 64 * 1024 * 1024
MAX_ANIMATION_RGBA_BYTES = 512 * 1024 * 1024
EASINGS = ("hold", "linear", "ease in", "ease out", "ease in/out",
           "bounce in", "bounce out", "bounce in/out")
NUMERIC_PROPERTIES = ("x", "y", "opacity", "scale", "pivot_x", "pivot_y")
STEP_PROPERTIES = ("visible", "layer")


def new_id() -> str:
    return uuid4().hex


def _id(value: str, label: str) -> None:
    if not isinstance(value, str) or not IMAGE_ID_PATTERN.fullmatch(value):
        raise ValueError(f"{label} has an invalid ID")


def _integer(value: object, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


def easing(name: str, progress: float) -> float:
    """Sample a curve at a tick start. Bounce can overshoot its end position."""
    if name not in EASINGS:
        raise ValueError(f"Unknown easing: {name}")
    t = max(0.0, min(1.0, progress))
    if name == "hold":
        return 0.0 if t < 1 else 1.0
    if name == "linear":
        return t
    if name == "ease in":
        return t * t
    if name == "ease out":
        return 1 - (1 - t) ** 2
    if name == "ease in/out":
        return 2 * t * t if t < .5 else 1 - 2 * (1 - t) ** 2

    def bounce_out(value: float) -> float:
        n = 7.5625
        d = 2.75
        if value < 1 / d:
            return n * value * value
        if value < 2 / d:
            value -= 1.5 / d
            return n * value * value + .75
        if value < 2.5 / d:
            value -= 2.25 / d
            return n * value * value + .9375
        value -= 2.625 / d
        return n * value * value + .984375

    if name == "bounce out":
        return bounce_out(t)
    if name == "bounce in":
        return 1 - bounce_out(1 - t)
    return ((1 - bounce_out(1 - 2 * t)) / 2 if t < .5
            else (1 + bounce_out(2 * t - 1)) / 2)


def pixel_round(value: float) -> int:
    """Round a transformed coordinate to the nearest pixel, ties toward +infinity."""
    return floor(value + .5)


@dataclass
class Keyframe:
    tick: int
    value: int | bool
    easing: str = "linear"  # curve from this keyframe to the next

    def __post_init__(self) -> None:
        _integer(self.tick, "Keyframe tick", 0, MAX_TICKS - 1)
        if self.easing not in EASINGS:
            raise ValueError("Unknown keyframe easing")


@dataclass
class PropertyTrack:
    property: str
    keyframes: list[Keyframe] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.property not in NUMERIC_PROPERTIES + STEP_PROPERTIES:
            raise ValueError("Unknown keyframe property")
        ticks = [key.tick for key in self.keyframes]
        if ticks != sorted(set(ticks)):
            raise ValueError("Keyframe ticks must be unique and ordered")
        for key in self.keyframes:
            validate_property(self.property, key.value)

    def set(self, tick: int, value: int | bool, curve: str = "linear") -> None:
        key = Keyframe(tick, value, curve)
        validate_property(self.property, value)
        self.keyframes = sorted((old for old in self.keyframes if old.tick != tick),
                                key=lambda old: old.tick) + [key]
        self.keyframes.sort(key=lambda old: old.tick)

    def remove(self, tick: int) -> bool:
        before = len(self.keyframes)
        self.keyframes = [key for key in self.keyframes if key.tick != tick]
        return len(self.keyframes) != before

    def evaluate(self, tick: int, default: int | bool) -> int | bool:
        previous = None
        for key in self.keyframes:
            if key.tick == tick:
                return key.value
            if key.tick > tick:
                if previous is None:
                    return default
                if self.property in STEP_PROPERTIES:
                    return previous.value
                fraction = (tick - previous.tick) / (key.tick - previous.tick)
                return pixel_round(int(previous.value) +
                                   (int(key.value) - int(previous.value)) * easing(previous.easing, fraction))
            previous = key
        return previous.value if previous is not None else default


def validate_property(name: str, value: object) -> None:
    if name == "visible":
        if type(value) is not bool:
            raise ValueError("Visibility must be boolean")
    elif name == "opacity":
        _integer(value, "Opacity", 0, 255)
    elif name == "scale":
        _integer(value, "Scale", 1, 32)
    elif name == "layer":
        _integer(value, "Layer", -MAX_INSTANCES, MAX_INSTANCES)
    elif name in ("x", "y", "pivot_x", "pivot_y"):
        _integer(value, name, -131072, 131072)
    else:
        raise ValueError("Unknown sprite property")


@dataclass
class SpriteSource:
    id: str
    name: str
    image_id: str | None = None
    document: PixelDocument | None = None

    def __post_init__(self) -> None:
        _id(self.id, "Source")
        self.name = _validate_name(self.name, "Source")
        if (self.image_id is None) == (self.document is None):
            raise ValueError("A source must link one project image or own pixels")
        if self.image_id is not None:
            _id(self.image_id, "Linked image")


@dataclass
class SpriteInstance:
    id: str
    source_id: str
    first_tick: int = 0
    last_tick: int | None = None  # exclusive; None means through animation end
    x: int = 0
    y: int = 0
    pivot_x: int = 0
    pivot_y: int = 0
    scale: int = 1
    rotation: int = 0  # clockwise quarter turns
    flip_x: bool = False
    flip_y: bool = False
    opacity: int = 255
    visible: bool = True
    layer: int = 0
    tracks: dict[str, PropertyTrack] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _id(self.id, "Instance")
        _id(self.source_id, "Source")
        _integer(self.first_tick, "First active tick", 0, MAX_TICKS - 1)
        if self.last_tick is not None:
            _integer(self.last_tick, "Last active tick", self.first_tick + 1, MAX_TICKS)
        for name in NUMERIC_PROPERTIES + STEP_PROPERTIES:
            validate_property(name, getattr(self, name))
        _integer(self.rotation, "Rotation", 0, 3)
        if type(self.flip_x) is not bool or type(self.flip_y) is not bool:
            raise ValueError("Flip flags must be boolean")
        if any(name != track.property for name, track in self.tracks.items()):
            raise ValueError("Track property mismatch")

    def value(self, name: str, tick: int) -> int | bool:
        default = getattr(self, name)
        track = self.tracks.get(name)
        return track.evaluate(tick, default) if track else default

    def keyframe(self, name: str, tick: int, value: int | bool, curve: str = "linear") -> None:
        track = self.tracks.setdefault(name, PropertyTrack(name))
        track.set(tick, value, curve)


@dataclass
class Shot:
    id: str
    drawing: PixelDocument
    hold_ticks: int = 1

    def __post_init__(self) -> None:
        _id(self.id, "Shot")
        _integer(self.hold_ticks, "Shot hold", 1, MAX_HOLD)


@dataclass
class AudioClip:
    id: str
    media_type: str
    data: bytes
    start_tick: int = 0
    trim_ms: int = 0
    volume: int = 100
    muted: bool = False

    def __post_init__(self) -> None:
        _id(self.id, "Audio clip")
        if self.media_type not in ("audio/wav", "audio/mpeg", "audio/mp4", "audio/aac"):
            raise ValueError("Unsupported audio media type")
        if not self.data or len(self.data) > MAX_AUDIO_BYTES:
            raise ValueError("Audio clip size is outside the 64 MiB limit")
        _integer(self.start_tick, "Audio start", 0, MAX_TICKS - 1)
        _integer(self.trim_ms, "Audio trim", 0, 24 * 60 * 60 * 1000)
        _integer(self.volume, "Audio volume", 0, 200)
        if type(self.muted) is not bool:
            raise ValueError("Audio mute must be boolean")


@dataclass
class ProjectAnimation:
    id: str
    name: str
    width: int
    height: int
    fps: int = 12
    loop: int = 0  # 0 is infinite
    shots: list[Shot] = field(default_factory=list)
    sources: list[SpriteSource] = field(default_factory=list)
    instances: list[SpriteInstance] = field(default_factory=list)
    audio: AudioClip | None = None
    active_shot_id: str | None = None
    _render_cache: OrderedDict = field(default_factory=OrderedDict, init=False, repr=False, compare=False)
    _cache_bytes: int = field(default=0, init=False, repr=False, compare=False)

    def __getstate__(self):
        state = self.__dict__.copy()
        state["_render_cache"] = OrderedDict()
        state["_cache_bytes"] = 0
        return state

    def __post_init__(self) -> None:
        _id(self.id, "Animation")
        self.name = _validate_name(self.name, "Animation")
        PixelDocument._validate_size(self.width, self.height)
        _integer(self.fps, "FPS", MIN_FPS, MAX_FPS)
        _integer(self.loop, "Loop count", 0, 65535)
        if not self.shots:
            self.shots = [Shot(new_id(), PixelDocument(self.width, self.height))]
        self.validate()
        if self.active_shot_id is None:
            self.active_shot_id = self.shots[0].id
        if self.active_shot_id not in {shot.id for shot in self.shots}:
            raise ValueError("Active shot is missing")

    def validate(self, image_ids: set[str] | None = None) -> None:
        if not 1 <= len(self.shots) <= MAX_SHOTS:
            raise ValueError(f"An animation needs 1–{MAX_SHOTS} shots")
        if len(self.sources) > MAX_SOURCES or len(self.instances) > MAX_INSTANCES:
            raise ValueError("Animation source or instance limit exceeded")
        if self.total_ticks > MAX_TICKS:
            raise ValueError(f"Animation cannot exceed {MAX_TICKS} ticks")
        independent_bytes = sum(len(source.document.pixels) for source in self.sources
                                if source.document is not None)
        if len(self.shots) * self.width * self.height * 4 + independent_bytes > MAX_ANIMATION_RGBA_BYTES:
            raise ValueError("Animation RGBA artwork exceeds the 512 MiB limit")
        for items, label in ((self.shots, "shot"), (self.sources, "source"),
                             (self.instances, "instance")):
            ids = [item.id for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"Duplicate {label} IDs")
        if self.active_shot_id is not None and self.active_shot_id not in {shot.id for shot in self.shots}:
            raise ValueError("Active shot is missing")
        source_ids = {source.id for source in self.sources}
        for shot in self.shots:
            if (shot.drawing.width, shot.drawing.height) != (self.width, self.height):
                raise ValueError("Shot drawing size differs from animation stage")
            if len(shot.drawing.pixels) != self.width * self.height * 4:
                raise ValueError("Shot drawing has an invalid RGBA payload")
        for source in self.sources:
            if image_ids is not None and source.image_id is not None and source.image_id not in image_ids:
                raise ValueError("A sprite source links a missing image")
            if source.document is not None and len(source.document.pixels) != source.document.width * source.document.height * 4:
                raise ValueError("Sprite source has an invalid RGBA payload")
        for instance in self.instances:
            instance.__post_init__()
            if instance.source_id not in source_ids:
                raise ValueError("An instance links a missing source")
            if instance.first_tick >= self.total_ticks or (instance.last_tick is not None and
                                                            instance.last_tick > self.total_ticks):
                raise ValueError("Instance lifetime exceeds animation")
            for track in instance.tracks.values():
                if any(key.tick >= self.total_ticks for key in track.keyframes):
                    raise ValueError("Keyframe tick exceeds animation")

    @property
    def total_ticks(self) -> int:
        return sum(shot.hold_ticks for shot in self.shots)

    @property
    def duration(self) -> float:
        return self.total_ticks / self.fps

    @property
    def active_shot(self) -> Shot:
        return next(shot for shot in self.shots if shot.id == self.active_shot_id)

    def shot_start(self, shot_id: str) -> int:
        position = 0
        for shot in self.shots:
            if shot.id == shot_id:
                return position
            position += shot.hold_ticks
        raise ValueError("Shot does not belong to this animation")

    def shot_at(self, tick: int) -> Shot:
        _integer(tick, "Tick", 0, self.total_ticks - 1)
        position = 0
        for shot in self.shots:
            position += shot.hold_ticks
            if tick < position:
                return shot
        raise AssertionError("Unreachable tick")

    def add_shot(self, index: int | None = None, *, duplicate: bool = False) -> Shot:
        if len(self.shots) >= MAX_SHOTS or self.total_ticks >= MAX_TICKS:
            raise ValueError("Animation shot or tick limit reached")
        if ((len(self.shots) + 1) * self.width * self.height * 4 +
                sum(len(source.document.pixels) for source in self.sources if source.document is not None)
                > MAX_ANIMATION_RGBA_BYTES):
            raise ValueError("Animation RGBA artwork would exceed 512 MiB")
        if index is None:
            index = self.shots.index(self.active_shot) + 1
        if not 0 <= index <= len(self.shots):
            raise ValueError("Shot insert position is invalid")
        drawing = (PixelDocument(self.width, self.height, bytes(self.active_shot.drawing.pixels))
                   if duplicate else PixelDocument(self.width, self.height))
        shot = Shot(new_id(), drawing, self.active_shot.hold_ticks if duplicate else 1)
        if self.total_ticks + shot.hold_ticks > MAX_TICKS:
            raise ValueError("Animation tick limit reached")
        insertion_tick = sum(item.hold_ticks for item in self.shots[:index])
        self._shift_ticks(insertion_tick, shot.hold_ticks)
        self.shots.insert(index, shot)
        self.active_shot_id = shot.id
        return shot

    def delete_shot(self, shot_id: str) -> Shot:
        if len(self.shots) == 1:
            raise ValueError("The final shot cannot be deleted")
        index = next(i for i, shot in enumerate(self.shots) if shot.id == shot_id)
        start = sum(shot.hold_ticks for shot in self.shots[:index])
        removed = self.shots.pop(index)
        self._shift_ticks(start, -removed.hold_ticks)
        self._prune_to_duration()
        if self.active_shot_id == shot_id:
            self.active_shot_id = self.shots[min(index, len(self.shots) - 1)].id
        return removed

    def set_hold(self, shot_id: str, ticks: int) -> None:
        _integer(ticks, "Shot hold", 1, MAX_HOLD)
        shot = next(shot for shot in self.shots if shot.id == shot_id)
        delta = ticks - shot.hold_ticks
        if self.total_ticks + delta > MAX_TICKS:
            raise ValueError("Animation tick limit reached")
        old_end = self.shot_start(shot_id) + shot.hold_ticks
        self._shift_ticks(old_end if delta >= 0 else old_end + delta, delta)
        shot.hold_ticks = ticks
        self._prune_to_duration()

    def move_shot(self, shot_id: str, offset: int) -> bool:
        old = next(i for i, shot in enumerate(self.shots) if shot.id == shot_id)
        new = max(0, min(len(self.shots) - 1, old + offset))
        if new == old:
            return False
        starts = {shot.id: self.shot_start(shot.id) for shot in self.shots}
        local_instances = {
            instance.id: next((item.id for item in self.shots
                               if instance.first_tick == starts[item.id] and
                               instance.last_tick == starts[item.id] + item.hold_ticks), None)
            for instance in self.instances if instance.last_tick is not None
        }
        shot = self.shots.pop(old)
        self.shots.insert(new, shot)
        new_starts = {item.id: self.shot_start(item.id) for item in self.shots}

        def moved_tick(tick: int) -> int:
            owner = next(item for item in self.shots
                         if starts[item.id] <= tick < starts[item.id] + item.hold_ticks)
            return tick + new_starts[owner.id] - starts[owner.id]

        for instance in self.instances:
            # A shot-local instance follows its shot. A span across several shots
            # stays on the absolute timeline: reordering can make its old set of
            # shots non-contiguous, which one lifetime interval cannot express.
            owner_id = local_instances.get(instance.id)
            if owner_id is not None:
                instance.first_tick = new_starts[owner_id]
                instance.last_tick = instance.first_tick + next(
                    item.hold_ticks for item in self.shots if item.id == owner_id)
            for track in instance.tracks.values():
                for key in track.keyframes:
                    key.tick = moved_tick(key.tick)
                track.keyframes.sort(key=lambda key: key.tick)
        if self.audio is not None and self.audio.start_tick < self.total_ticks:
            self.audio.start_tick = moved_tick(self.audio.start_tick)
        return True

    def _shift_ticks(self, at: int, delta: int) -> None:
        removed_end = at - delta if delta < 0 else at
        retained = []
        for instance in self.instances:
            if delta >= 0:
                if instance.first_tick >= at:
                    instance.first_tick += delta
                if instance.last_tick is not None and instance.last_tick >= at:
                    instance.last_tick += delta
            else:
                if instance.first_tick >= removed_end:
                    instance.first_tick += delta
                elif instance.first_tick >= at:
                    instance.first_tick = at
                if instance.last_tick is not None:
                    if instance.last_tick >= removed_end:
                        instance.last_tick += delta
                    elif instance.last_tick > at:
                        instance.last_tick = at
            for track in instance.tracks.values():
                track.keyframes = [key for key in track.keyframes
                                   if delta >= 0 or not at <= key.tick < removed_end]
                for key in track.keyframes:
                    if key.tick >= removed_end:
                        key.tick += delta
            if instance.last_tick is None or instance.last_tick > instance.first_tick:
                retained.append(instance)
        self.instances = retained
        if self.audio is not None:
            if delta >= 0 and self.audio.start_tick >= at:
                self.audio.start_tick += delta
            elif delta < 0:
                self.audio.start_tick = (self.audio.start_tick + delta
                                         if self.audio.start_tick >= removed_end else
                                         at if self.audio.start_tick >= at else self.audio.start_tick)

    def _prune_to_duration(self) -> None:
        self.instances = [item for item in self.instances if item.first_tick < self.total_ticks]
        for instance in self.instances:
            if instance.last_tick is not None:
                instance.last_tick = min(instance.last_tick, self.total_ticks)
            for track in instance.tracks.values():
                track.keyframes = [key for key in track.keyframes if key.tick < self.total_ticks]
        if self.audio is not None:
            self.audio.start_tick = min(self.audio.start_tick, self.total_ticks - 1)

    def resize_stage(self, width: int, height: int) -> bool:
        PixelDocument._validate_size(width, height)
        if (len(self.shots) * width * height * 4 +
                sum(len(source.document.pixels) for source in self.sources if source.document is not None)
                > MAX_ANIMATION_RGBA_BYTES):
            raise ValueError("Resized animation would exceed 512 MiB of RGBA artwork")
        if (width, height) == (self.width, self.height):
            return False
        for shot in self.shots:
            shot.drawing.resize_canvas(width, height)
        self.width, self.height = width, height
        return True

    def add_source(self, name: str, *, image_id: str | None = None,
                   document: PixelDocument | None = None) -> SpriteSource:
        if len(self.sources) >= MAX_SOURCES:
            raise ValueError("Source limit reached")
        if (len(self.shots) * self.width * self.height * 4 +
                sum(len(source.document.pixels) for source in self.sources if source.document is not None) +
                (len(document.pixels) if document is not None else 0) > MAX_ANIMATION_RGBA_BYTES):
            raise ValueError("Animation RGBA artwork would exceed 512 MiB")
        source = SpriteSource(new_id(), name, image_id, document)
        self.sources.append(source)
        return source

    def add_instance(self, source_id: str, *, x: int = 0, y: int = 0,
                     current_shot_only: bool = False) -> SpriteInstance:
        if len(self.instances) >= MAX_INSTANCES or source_id not in {item.id for item in self.sources}:
            raise ValueError("Instance limit reached or source is missing")
        start = self.shot_start(self.active_shot_id) if current_shot_only else 0
        end = start + self.active_shot.hold_ticks if current_shot_only else None
        instance = SpriteInstance(new_id(), source_id, start, end, x=x, y=y,
                                  layer=len(self.instances))
        self.instances.append(instance)
        return instance

    def split_hold_into_shots(self, shot_id: str) -> list[Shot]:
        """Turn each tick of one held shot into an independently editable shot."""
        index = next(i for i, shot in enumerate(self.shots) if shot.id == shot_id)
        original = self.shots[index]
        if original.hold_ticks == 1:
            return [original]
        if len(self.shots) + original.hold_ticks - 1 > MAX_SHOTS:
            raise ValueError("Splitting this hold would exceed 256 shots")
        if ((len(self.shots) + original.hold_ticks - 1) * self.width * self.height * 4 +
                sum(len(source.document.pixels) for source in self.sources if source.document is not None)
                > MAX_ANIMATION_RGBA_BYTES):
            raise ValueError("Splitting this hold would exceed 512 MiB of RGBA artwork")
        count = original.hold_ticks
        original.hold_ticks = 1
        added = [Shot(new_id(), PixelDocument(self.width, self.height, bytes(original.drawing.pixels)))
                 for _ in range(count - 1)]
        self.shots[index + 1:index + 1] = added
        return [original, *added]

    def bake_instance_on_shot(self, project: object, instance_id: str, shot_id: str) -> bool:
        """Place one sprite's first-tick pose into this shot's drawing layer."""
        shot = next(shot for shot in self.shots if shot.id == shot_id)
        tick = self.shot_start(shot_id)
        instance = next(item for item in self.instances if item.id == instance_id)
        if shot.hold_ticks > 1:
            raise ValueError("Split the held shot into one-tick shots before baking a moving sprite")
        if tick < instance.first_tick or (instance.last_tick is not None and tick >= instance.last_tick):
            return False
        if not instance.value("visible", tick):
            return False
        sprite = self.render(project, tick, only_instance_id=instance_id, include_drawing=False)
        if not any(sprite.pixels[3::4]):
            return False
        drawing = Image.frombytes("RGBA", (self.width, self.height), bytes(shot.drawing.pixels))
        drawing.alpha_composite(Image.frombytes("RGBA", drawing.size, bytes(sprite.pixels)))
        next_tick = tick + 1
        next_visible = (instance.value("visible", next_tick) if next_tick < self.total_ticks else None)
        shot.drawing.begin_action()
        shot.drawing.pixels[:] = drawing.tobytes()
        shot.drawing.commit_action()
        instance.keyframe("visible", tick, False, "hold")
        if next_visible is not None:
            instance.keyframe("visible", next_tick, bool(next_visible), "hold")
        return True

    def render(self, project: object, tick: int, background: tuple[int, int, int, int] | None = None,
               *, preview_instance_id: str | None = None,
               preview_offset: tuple[int, int] = (0, 0),
               only_instance_id: str | None = None, include_drawing: bool = True) -> PixelDocument:
        """Render one tick; stage drawing lies below sprites, in stable layer order."""
        shot = self.shot_at(tick)
        use_cache = (include_drawing and only_instance_id is None and
                     preview_instance_id is None and preview_offset == (0, 0))
        cache_key = None
        if use_cache:
            source_versions = []
            for source in self.sources:
                document = (project.image_by_id(source.image_id).document if source.image_id is not None
                            else source.document)
                assert document is not None
                source_versions.append((source.id, document.width, document.height,
                                        id(document), document.revision))
            instance_versions = tuple((instance.id, instance.source_id, instance.first_tick,
                                       instance.last_tick, instance.x, instance.y,
                                       instance.pivot_x, instance.pivot_y, instance.scale,
                                       instance.rotation, instance.flip_x, instance.flip_y,
                                       instance.opacity, instance.visible, instance.layer,
                                       tuple((name, tuple((key.tick, key.value, key.easing)
                                                          for key in track.keyframes))
                                             for name, track in sorted(instance.tracks.items())))
                                      for instance in self.instances)
            cache_key = (tick, background, self.width, self.height, shot.id,
                         shot.drawing.revision, tuple(source_versions), instance_versions)
            cached = self._render_cache.get(cache_key)
            if cached is not None:
                self._render_cache.move_to_end(cache_key)
                return PixelDocument(self.width, self.height, cached)
        if not include_drawing:
            stage = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        elif background is None:
            stage = Image.frombytes("RGBA", (self.width, self.height), bytes(shot.drawing.pixels))
        else:
            stage = Image.new("RGBA", (self.width, self.height), background)
            stage.alpha_composite(Image.frombytes("RGBA", stage.size, bytes(shot.drawing.pixels)))
        sources = {source.id: source for source in self.sources}
        ordered = sorted(enumerate(self.instances), key=lambda pair: (int(pair[1].value("layer", tick)), pair[0]))
        for _, instance in ordered:
            if only_instance_id is not None and instance.id != only_instance_id:
                continue
            if tick < instance.first_tick or (instance.last_tick is not None and tick >= instance.last_tick):
                continue
            if not instance.value("visible", tick) or instance.value("opacity", tick) == 0:
                continue
            source = sources[instance.source_id]
            document = (project.image_by_id(source.image_id).document if source.image_id is not None
                        else source.document)
            assert document is not None
            sprite = Image.frombytes("RGBA", (document.width, document.height), bytes(document.pixels))
            pivot_x = int(instance.value("pivot_x", tick))
            pivot_y = int(instance.value("pivot_y", tick))
            if instance.flip_x:
                sprite = sprite.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                pivot_x = document.width - 1 - pivot_x
            if instance.flip_y:
                sprite = sprite.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                pivot_y = document.height - 1 - pivot_y
            if instance.rotation:
                for _ in range(instance.rotation):
                    pivot_x, pivot_y = sprite.height - 1 - pivot_y, pivot_x
                    sprite = sprite.transpose(Image.Transpose.ROTATE_270)
            scale = int(instance.value("scale", tick))
            if scale != 1:
                sprite = sprite.resize((sprite.width * scale, sprite.height * scale), Image.Resampling.NEAREST)
            opacity = int(instance.value("opacity", tick))
            if opacity != 255:
                alpha = sprite.getchannel("A").point(lambda value: (value * opacity + 127) // 255)
                sprite.putalpha(alpha)
            x = int(instance.value("x", tick)) - pivot_x * scale
            y = int(instance.value("y", tick)) - pivot_y * scale
            if instance.id == preview_instance_id:
                x += preview_offset[0]
                y += preview_offset[1]
            left, top = max(0, x), max(0, y)
            right, bottom = min(self.width, x + sprite.width), min(self.height, y + sprite.height)
            if left < right and top < bottom:
                stage.alpha_composite(sprite.crop((left - x, top - y, right - x, bottom - y)),
                                      (left, top))
        output = stage.tobytes()
        if cache_key is not None and len(output) <= 32 * 1024 * 1024:
            while self._cache_bytes + len(output) > 32 * 1024 * 1024 and self._render_cache:
                _, removed = self._render_cache.popitem(last=False)
                self._cache_bytes -= len(removed)
            self._render_cache[cache_key] = output
            self._cache_bytes += len(output)
        return PixelDocument(self.width, self.height, output)
