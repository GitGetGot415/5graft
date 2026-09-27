"""Multitrack project state, timing, limits, and stage composition."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from PIL import Image

from .animation import AudioClip, Costume, ID_PATTERN, Sprite, new_id
from .model import DEFAULT_SIZE, DEFAULT_STAGE_SIZE, PixelDocument
from .code import (TICKS_PER_SECOND, MAX_START_TICK, MAX_PROJECT_TICK, MAX_PROJECT_CODE_BYTES,
                   evaluate_sprite, sprite_evaluator, clamp_translation, translate_path, node_inputs)
from .values import validate_definitions, validate_storage
from .runtime import ProjectEvaluator, pixel_position
import json

MAX_NAME_LENGTH = 255
MAX_VISUAL_TRACKS = 64
MAX_AUDIO_TRACKS = 64
MAX_PROJECT_RGBA_BYTES = 512 * 1024 * 1024
MAX_PROJECT_AUDIO_BYTES = 64 * 1024 * 1024


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _name(value: str, kind: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_NAME_LENGTH:
        raise ValueError(f"{kind} name must contain 1–{MAX_NAME_LENGTH} characters")
    return value.strip()


def _track_common(track: object, kind: str) -> None:
    if not isinstance(track.id, str) or not ID_PATTERN.fullmatch(track.id):
        raise ValueError(f"{kind} has an invalid ID")
    track.name = _name(track.name, kind)
    if type(track.enabled) is not bool:
        raise ValueError(f"{kind} enabled must be boolean")


@dataclass
class SpriteTrack:
    id: str
    name: str
    sprite: Sprite
    enabled: bool = True

    def __post_init__(self) -> None:
        _track_common(self, "Sprite track")
        if not isinstance(self.sprite, Sprite):
            raise ValueError("Visual track needs an sprite")
        self.sprite.validate()

    @property
    def duration_ticks(self) -> int:
        return self.sprite.program.schedule().end_tick

    def costume_at_tick(self, tick: int, project=None):
        state = project.state_at(self.sprite, tick) if project is not None else evaluate_sprite(self.sprite, tick)
        if not state.visible or state.costume_id is None:
            return None
        return self.sprite.costumes[self.sprite.costume_index(state.costume_id)]

    def spans(self, duration: int, project=None):
        """Merge adjacent equal costume/visibility states without expanding ticks."""
        if project is not None:
            return project.timeline_data()[self.sprite.id][0]
        evaluator = project.evaluator() if project is not None else ProjectEvaluator.for_sprite(self.sprite, duration)
        boundaries = evaluator.change_ticks()
        spans = []
        for start in boundaries:
            state = evaluator.evaluate(start).sprites[self.sprite.id]
            key = (state.costume_id, state.visible)
            if spans and spans[-1][2:] == key:
                continue
            else:
                if spans:
                    spans[-1] = (spans[-1][0], start, *spans[-1][2:])
                spans.append((start, duration, *key))
                if len(spans) > 4096:
                    raise ValueError("Timeline exceeds 4096 visible spans")
        return spans


@dataclass
class AudioTrack:
    id: str
    name: str
    clip: AudioClip
    enabled: bool = True
    start_tick: int = 0

    def __post_init__(self) -> None:
        _track_common(self, "Audio track")
        if type(self.start_tick) is not int or not 0 <= self.start_tick <= MAX_START_TICK:
            raise ValueError("Audio start tick is outside the project clock limit")
        if not isinstance(self.clip, AudioClip):
            raise ValueError("Audio track needs a clip")
        self.clip.__post_init__()

    @property
    def duration_ticks(self) -> int:
        return (max(0, self.clip.duration_ms - self.clip.trim_ms) * TICKS_PER_SECOND + 999) // 1000


class Project:
    def __init__(self, name: str, width: int, height: int,
                 visual_tracks: list[SpriteTrack], audio_tracks: list[AudioTrack] | None = None,
                 active_visual_track_id: str | None = None, playhead_tick: int = 0,
                 created_at: str | None = None, modified_at: str | None = None,
                 *, initially_saved: bool = False, timeline_order: list[str] | None = None,
                 duration_ticks: int = 5 * TICKS_PER_SECOND, definitions=None,
                 execution_order=None, random_seed: int = 0):
        self.name = _name(name, "Project")
        PixelDocument._validate_size(width, height)
        self.width, self.height = width, height
        self.visual_tracks = list(visual_tracks)
        self.audio_tracks = list(audio_tracks or [])
        self.definitions = list(definitions or [])
        self.execution_order = ([t.sprite.id for t in self.visual_tracks] if execution_order is None else list(execution_order))
        self.random_seed = random_seed
        self._evaluation_cache = None
        self._timeline_cache = None
        self.timeline_order = ([t.id for t in [*reversed(self.visual_tracks), *self.audio_tracks]]
                               if timeline_order is None else list(timeline_order))
        self.active_visual_track_id = (self.visual_tracks[0].id if self.visual_tracks else None) if active_visual_track_id is None else active_visual_track_id
        self.playhead_tick = playhead_tick
        self._duration_ticks = duration_ticks
        self.created_at = created_at or utc_timestamp()
        self.modified_at = modified_at or self.created_at
        self._saved_content = None
        self.validate()
        if initially_saved:
            self.mark_saved()

    @classmethod
    def create(cls, name: str = "Untitled", width: int | None = None,
               height: int | None = None, *, initially_saved: bool = False,
               sprite_width: int | None = None, sprite_height: int | None = None) -> "Project":
        # Explicit dimensions size both stage and sprite unless overridden.
        sprite_width = (DEFAULT_SIZE if width is None else width) if sprite_width is None else sprite_width
        sprite_height = (DEFAULT_SIZE if height is None else height) if sprite_height is None else sprite_height
        width = DEFAULT_STAGE_SIZE if width is None else width
        height = DEFAULT_STAGE_SIZE if height is None else height
        sprite = Sprite(new_id(), name, sprite_width, sprite_height)
        return cls(name, width, height, [SpriteTrack(new_id(), name, sprite)],
                   initially_saved=initially_saved)

    @property
    def active_track(self) -> SpriteTrack:
        return next(track for track in self.visual_tracks if track.id == self.active_visual_track_id)

    @property
    def active_document(self) -> PixelDocument:
        return self.active_track.sprite.active_costume.drawing

    @property
    def duration_ticks(self) -> int:
        return self._duration_ticks

    def set_duration_ticks(self, tick: int) -> bool:
        if type(tick) is not int or not 1 <= tick <= MAX_PROJECT_TICK:
            raise ValueError("Project duration is outside the project clock limit")
        if tick == self._duration_ticks:
            return False
        self._duration_ticks = tick
        self.playhead_tick = min(self.playhead_tick, tick)
        return True

    def validate(self) -> None:
        validate_definitions(self.definitions, messages=True)
        if type(self.random_seed) is not int or not 0 <= self.random_seed <= 2 ** 63 - 1:
            raise ValueError("Random seed must be an integer from 0 to 2^63−1")
        sprite_ids = {t.sprite.id for t in self.visual_tracks}
        if (type(self.execution_order) is not list or len(self.execution_order) != len(sprite_ids)
                or any(type(s) is not str for s in self.execution_order) or set(self.execution_order) != sprite_ids):
            raise ValueError("Project execution order must contain every sprite exactly once")
        if type(self._duration_ticks) is not int or not 1 <= self._duration_ticks <= MAX_PROJECT_TICK:
            raise ValueError("Project duration is outside the project clock limit")
        _name(self.name, "Project")
        PixelDocument._validate_size(self.width, self.height)
        for label, timestamp in (("Created", self.created_at), ("Modified", self.modified_at)):
            if not isinstance(timestamp, str) or not timestamp or len(timestamp) > 64:
                raise ValueError(f"{label} timestamp is invalid")
        if not 1 <= len(self.visual_tracks) <= MAX_VISUAL_TRACKS:
            raise ValueError("Project needs 1–64 visual tracks")
        if len(self.audio_tracks) > MAX_AUDIO_TRACKS:
            raise ValueError("Project exceeds the 64 audio track limit")
        ids = [d.id for d in self.definitions]
        rgba_bytes = audio_bytes = 0
        for track in self.visual_tracks:
            track.__post_init__()
            rgba_bytes += track.sprite.costume_count * track.sprite.width * track.sprite.height * 4
            ids.extend([track.id, track.sprite.id, *(costume.id for costume in track.sprite.costumes)])
            ids.extend(track.sprite.program.ids())
            definitions = {d.id: d.kind for d in [*self.definitions, *track.sprite.program.definitions]}
            for stack in track.sprite.program.stacks:
                if stack.event and stack.event.message_id is not None and definitions.get(stack.event.message_id) != "message":
                    raise ValueError("Receiver references a missing message")
            for node in track.sprite.program.nodes():
                for name, v in node_inputs(node).items():
                    expected = {"variable_id": "variable", "list_id": "list", "message_id": "message"}.get(name)
                    if expected and (not isinstance(v, str) or definitions.get(v) != expected):
                        raise ValueError(f"Block {node.id} references a missing {expected} in this scope")
        validate_storage({d.id: d.initial for d in [*self.definitions,
                         *(d for t in self.visual_tracks for d in t.sprite.program.definitions)] if d.kind != "message"})
        if sum(t.sprite.program.byte_size() for t in self.visual_tracks) > MAX_PROJECT_CODE_BYTES:
            raise ValueError("Project code exceeds the manifest code limit")
        for track in self.audio_tracks:
            track.__post_init__()
            audio_bytes += len(track.clip.data)
            ids.extend([track.id, track.clip.id])
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate project ID")
        visual_ids = [t.id for t in self.visual_tracks]
        audio_ids = [t.id for t in self.audio_tracks]
        track_ids = set(visual_ids + audio_ids)
        if (any(not isinstance(tid, str) for tid in self.timeline_order)
                or len(self.timeline_order) != len(track_ids)
                or set(self.timeline_order) != track_ids):
            raise ValueError("Timeline order must contain every track exactly once")
        if ([tid for tid in reversed(self.timeline_order) if tid in visual_ids] != visual_ids
                or [tid for tid in self.timeline_order if tid in audio_ids] != audio_ids):
            raise ValueError("Timeline order differs from track order")
        if rgba_bytes > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Project RGBA costumes exceed 512 MiB")
        if audio_bytes > MAX_PROJECT_AUDIO_BYTES:
            raise ValueError("Project embedded audio exceeds 64 MiB")
        if self.active_visual_track_id not in {track.id for track in self.visual_tracks}:
            raise ValueError("Active visual track is missing")
        if type(self.playhead_tick) is not int or not 0 <= self.playhead_tick <= self.duration_ticks:
            raise ValueError("Playhead tick is invalid")

    def add_visual_track(self, track: SpriteTrack, *, select: bool = True) -> None:
        if len(self.visual_tracks) >= MAX_VISUAL_TRACKS:
            raise ValueError("Project exceeds the 64 visual track limit")
        track.__post_init__()
        previous = self.active_visual_track_id
        self.visual_tracks.append(track)
        self.execution_order.append(track.sprite.id)
        self.timeline_order.insert(0, track.id)
        if select:
            self.active_visual_track_id = track.id
        try:
            self.validate()
        except ValueError:
            self.visual_tracks.pop()
            self.execution_order.pop()
            self.timeline_order.pop(0)
            self.active_visual_track_id = previous
            raise

    def duplicate_sprite(self, track_id: str) -> SpriteTrack:
        """Select an independent copy directly above its source in the timeline."""
        source = self.visual_tracks[self._visual_index(track_id)]
        sprite = source.sprite
        if len(self.visual_tracks) >= MAX_VISUAL_TRACKS:
            raise ValueError("Project exceeds the 64 visual track limit")
        if self.rgba_bytes + sprite.costume_count * sprite.width * sprite.height * 4 > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Duplicated sprite would exceed the project 512 MiB RGBA limit")
        names = {track.name for track in self.visual_tracks}
        number = 1
        while True:
            suffix = " copy" if number == 1 else f" copy {number}"
            name = source.name[:MAX_NAME_LENGTH - len(suffix)] + suffix
            if name not in names:
                break
            number += 1
        costumes = [Costume(new_id(), PixelDocument(sprite.width, sprite.height, bytes(costume.drawing.pixels)),
                        costume.name) for costume in sprite.costumes]
        costume_mapping = {original.id: copied.id for original, copied in zip(sprite.costumes, costumes)}
        selected = sprite.costume_index(sprite.active_costume_id)
        duplicate = Sprite(new_id(), name, sprite.width, sprite.height,
                           costumes=costumes, active_costume_id=costumes[selected].id,
                           x=sprite.x, y=sprite.y, program=sprite.program.duplicate(costume_mapping))
        track = SpriteTrack(new_id(), name, duplicate, enabled=source.enabled)
        destination = self.timeline_order.index(source.id)
        self.add_visual_track(track)
        self.move_track(track.id, destination)
        return track

    def add_audio_track(self, track: AudioTrack) -> None:
        if len(self.audio_tracks) >= MAX_AUDIO_TRACKS:
            raise ValueError("Project exceeds the 64 audio track limit")
        track.__post_init__()
        self.audio_tracks.append(track)
        self.timeline_order.append(track.id)
        try:
            self.validate()
        except ValueError:
            self.audio_tracks.pop()
            self.timeline_order.pop()
            raise

    def _visual_index(self, track_id: str) -> int:
        for index, track in enumerate(self.visual_tracks):
            if track.id == track_id:
                return index
        raise ValueError("Visual track is missing")

    def _audio_index(self, track_id: str) -> int:
        for index, track in enumerate(self.audio_tracks):
            if track.id == track_id:
                return index
        raise ValueError("Audio track is missing")

    def remove_visual_track(self, track_id: str) -> SpriteTrack:
        if len(self.visual_tracks) == 1:
            raise ValueError("The final visual track cannot be removed")
        index = self._visual_index(track_id)
        removed = self.visual_tracks.pop(index)
        self.execution_order.remove(removed.sprite.id)
        self.timeline_order.remove(track_id)
        if self.active_visual_track_id == track_id:
            self.active_visual_track_id = self.visual_tracks[min(index, len(self.visual_tracks) - 1)].id
        self.playhead_tick = min(self.playhead_tick, self.duration_ticks)
        return removed

    def remove_audio_track(self, track_id: str) -> AudioTrack:
        index = self._audio_index(track_id)
        removed = self.audio_tracks.pop(index)
        self.timeline_order.remove(track_id)
        self.playhead_tick = min(self.playhead_tick, self.duration_ticks)
        return removed

    def move_visual_track(self, track_id: str, destination: int) -> bool:
        if not 0 <= destination < len(self.visual_tracks):
            raise ValueError("Visual track destination is invalid")
        index = self._visual_index(track_id)
        if index == destination:
            return False
        return self.move_track(track_id, self.timeline_order.index(self.visual_tracks[destination].id))

    def move_audio_track(self, track_id: str, destination: int) -> bool:
        if not 0 <= destination < len(self.audio_tracks):
            raise ValueError("Audio track destination is invalid")
        index = self._audio_index(track_id)
        if index == destination:
            return False
        return self.move_track(track_id, self.timeline_order.index(self.audio_tracks[destination].id))

    def move_track(self, track_id: str, destination: int) -> bool:
        """Move a row in the top-to-bottom timeline, preserving visual stacking."""
        if not 0 <= destination < len(self.timeline_order):
            raise ValueError("Track destination is invalid")
        index = self.timeline_order.index(track_id)
        if index == destination:
            return False
        self.timeline_order.insert(destination, self.timeline_order.pop(index))
        positions = {tid: index for index, tid in enumerate(self.timeline_order)}
        self.visual_tracks.sort(key=lambda track: positions[track.id], reverse=True)
        self.audio_tracks.sort(key=lambda track: positions[track.id])
        return True

    def select_visual_track(self, track_id: str, costume_id: str | None = None) -> None:
        track = self.visual_tracks[self._visual_index(track_id)]
        if costume_id is not None:
            track.sprite.costume_index(costume_id)
            track.sprite.active_costume_id = costume_id
        self.active_visual_track_id = track_id

    def track(self, track_id: str) -> SpriteTrack | AudioTrack:
        for track in [*self.visual_tracks, *self.audio_tracks]:
            if track.id == track_id:
                return track
        raise ValueError("Project track is missing")

    def set_enabled(self, track_id: str, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ValueError("Track enabled must be boolean")
        self.track(track_id).enabled = enabled

    def rename_track(self, track_id: str, name: str) -> None:
        name = _name(name, "Track")
        track = self.track(track_id)
        track.name = name
        if isinstance(track, SpriteTrack):
            track.sprite.name = name

    def set_start_tick(self, track_id: str, tick: int) -> None:
        if type(tick) is not int or not 0 <= tick <= MAX_START_TICK:
            raise ValueError("Track start tick is outside the project clock limit")
        track = self.track(track_id)
        if not isinstance(track, AudioTrack):
            raise ValueError("Sprite timing is controlled by code")
        track.start_tick = tick
        self.playhead_tick = min(self.playhead_tick, self.duration_ticks)

    def set_audio_trim(self, track_id: str, trim_ms: int) -> None:
        track = self.audio_tracks[self._audio_index(track_id)]
        if type(trim_ms) is not int or not 0 <= trim_ms <= 86_400_000:
            raise ValueError("Audio trim is outside the 24 hour limit")
        track.clip.trim_ms = trim_ms
        self.playhead_tick = min(self.playhead_tick, self.duration_ticks)

    def set_audio_volume(self, track_id: str, volume: int) -> None:
        track = self.audio_tracks[self._audio_index(track_id)]
        if type(volume) is not int or not 0 <= volume <= 200:
            raise ValueError("Audio volume must be 0–200 percent")
        track.clip.volume = volume

    def resize_stage(self, width: int, height: int) -> bool:
        """Change the output stage without modifying sprites or their placement."""
        PixelDocument._validate_size(width, height)
        if (width, height) == (self.width, self.height):
            return False
        self.width, self.height = width, height
        return True

    @property
    def rgba_bytes(self) -> int:
        return sum(t.sprite.costume_count * t.sprite.width * t.sprite.height * 4
                   for t in self.visual_tracks)

    def resize_sprite(self, track_id: str, width: int, height: int) -> bool:
        PixelDocument._validate_size(width, height)
        sprite = self.visual_tracks[self._visual_index(track_id)].sprite
        total = self.rgba_bytes + sprite.costume_count * (width * height - sprite.width * sprite.height) * 4
        if total > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Resized project RGBA costumes exceed 512 MiB")
        return sprite.resize_canvas(width, height)

    def visible_bounds(self) -> tuple[int, int, int, int] | None:
        """Union of visible pixels at costume/motion boundaries, inclusive."""
        bounds = None
        evaluator = self.evaluator(fresh=True)
        tracks = [t for t in self.visual_tracks if t.enabled]
        costumes = {c.id: c for t in tracks for c in t.sprite.costumes}
        for tick in evaluator.change_ticks():
            states = evaluator.evaluate(tick).sprites
            for track in tracks:
                sprite = track.sprite
                state = states[sprite.id]
                if not state.visible or state.costume_id is None:
                    continue
                costume = costumes[state.costume_id]
                x, y = pixel_position(state)
                left, top = max(0, x), max(0, y)
                right = min(self.width, x + sprite.width)
                bottom = min(self.height, y + sprite.height)
                if left >= right or top >= bottom:
                    continue
                image = Image.frombytes("RGBA", (sprite.width, sprite.height), bytes(costume.drawing.pixels))
                alpha = image.getchannel("A").crop((left - x, top - y, right - x, bottom - y))
                bound = alpha.getbbox()
                if bound is not None:
                    current = (left + bound[0], top + bound[1], left + bound[2] - 1, top + bound[3] - 1)
                    bounds = current if bounds is None else (min(bounds[0], current[0]), min(bounds[1], current[1]),
                                                             max(bounds[2], current[2]), max(bounds[3], current[3]))
        return bounds

    @staticmethod
    def track_visual_boundaries(track: SpriteTrack) -> set[int]:
        return {0, *track.sprite.program.event_ticks()}

    def visual_boundaries(self, *, cancel=None) -> list[int]:
        evaluator = self.evaluator(fresh=True)
        boundaries = []
        for tick in evaluator.change_ticks(cancel=cancel):
            boundaries.append(tick)
            if len(boundaries) > 432000:
                raise ValueError("Animation sampling exceeds 432000 boundaries")
        return [*boundaries, self.duration_ticks]

    def evaluation_key(self):
        return (self.width, self.height, self.duration_ticks, self.random_seed, tuple(self.execution_order),
                json.dumps([d.payload() for d in self.definitions], sort_keys=True),
                tuple((t.sprite.id, t.sprite.x, t.sprite.y, t.sprite.program.content(),
                       tuple((c.id, c.name) for c in t.sprite.costumes)) for t in self.visual_tracks))

    def evaluator(self, *, fresh=False):
        key = self.evaluation_key()
        if fresh:
            return ProjectEvaluator(self)
        if self._evaluation_cache is None or self._evaluation_cache[0] != key:
            self._evaluation_cache = key, ProjectEvaluator(self)
        return self._evaluation_cache[1]

    def timeline_data(self):
        key = self.evaluation_key()
        if self._timeline_cache is not None and self._timeline_cache[0] == key:
            return self._timeline_cache[1]
        evaluator = self.evaluator(fresh=True)
        result = {sid: ([], []) for sid in self.execution_order}
        previous = {}
        for tick in evaluator.change_ticks():
            states = evaluator.evaluate(tick).sprites
            for sid, state in states.items():
                spans, markers = result[sid]
                appearance = state.costume_id, state.visible
                visual = (*pixel_position(state), *appearance)
                if not spans or spans[-1][2:] != appearance:
                    if spans:
                        spans[-1] = (spans[-1][0], tick, *spans[-1][2:])
                    spans.append((tick, self.duration_ticks, *appearance))
                    if len(spans) > 4096:
                        raise ValueError("Timeline exceeds 4096 visible spans")
                if visual != previous.get(sid) and len(markers) < 4096:
                    markers.append(tick)
                previous[sid] = visual
        self._timeline_cache = key, result
        return result

    def state_at(self, sprite_or_track, tick, *, cancel=None):
        sprite = getattr(sprite_or_track, "sprite", sprite_or_track)
        return self.evaluator().evaluate(tick, cancel=cancel).sprites[sprite.id]

    def render_sprite_ticks(self, sprite, ticks):
        evaluator = self.evaluator(fresh=True)
        costumes = {c.id: c.drawing for c in sprite.costumes}
        blank = PixelDocument(sprite.width, sprite.height)
        for tick in ticks:
            state = evaluator.evaluate(tick).sprites[sprite.id]
            yield costumes[state.costume_id] if state.visible and state.costume_id else blank

    def crop_to_content(self) -> bool:
        """Trim stage borders, translating rows without cropping their pixels."""
        for track in self.visual_tracks:
            clamp_translation(track.sprite, 0, 0)
            if any(n.kind in ("stage_width", "stage_height") for n in track.sprite.program.nodes()):
                raise ValueError("Crop is unavailable while code reads stage dimensions. Edit those inputs first.")
        left, top, right, bottom = self.visible_bounds() or (0, 0, 0, 0)
        width, height = right - left + 1, bottom - top + 1
        if (left, top, width, height) == (0, 0, self.width, self.height):
            return False
        for track in self.visual_tracks:
            sprite = track.sprite
            if clamp_translation(sprite, -left, -top) != (-left, -top):
                raise ValueError("Cropped motion path exceeds the coordinate limit")
        for track in self.visual_tracks:
            sprite = track.sprite
            translate_path(sprite, -left, -top)
        self.width, self.height = width, height
        return True

    def render_ticks(self, ticks):
        """Stream a fixed code schedule without retaining one image per tick."""
        evaluator = self.evaluator(fresh=True)
        costumes = {t.id: {c.id: c for c in t.sprite.costumes} for t in self.visual_tracks if t.enabled}
        for tick in ticks:
            yield self.composite(tick, _evaluation=evaluator.evaluate(tick), _costumes=costumes)

    def composite(self, tick: int, *, position_overrides=None, _evaluation=None, _costumes=None) -> PixelDocument:
        if type(tick) is not int or tick < 0:
            raise ValueError("Composite tick must be nonnegative")
        output = Image.new("RGBA", (self.width, self.height))
        evaluation = _evaluation or self.evaluator().evaluate(tick)
        for track in self.visual_tracks:
            if not track.enabled:
                continue
            sprite = track.sprite
            state = evaluation.sprites[sprite.id]
            if not state.visible or state.costume_id is None:
                continue
            costume = (_costumes[track.id][state.costume_id] if _costumes is not None else
                       sprite.costumes[sprite.costume_index(state.costume_id)])
            x, y = ((position_overrides or {}).get(track.id)
                    or pixel_position(state))
            left, top = max(0, x), max(0, y)
            right = min(self.width, x + sprite.width)
            bottom = min(self.height, y + sprite.height)
            if left >= right or top >= bottom:
                continue
            source = Image.frombytes("RGBA", (sprite.width, sprite.height), bytes(costume.drawing.pixels))
            source = source.crop((left - x, top - y, right - x, bottom - y))
            output.alpha_composite(source, (left, top))
        return PixelDocument(self.width, self.height, output.tobytes())

    def _content(self):
        return (self.name, self.width, self.height, self.duration_ticks,
                tuple((t.id, t.name, t.enabled,
                       t.sprite.id,
                       t.sprite.width, t.sprite.height, t.sprite.x, t.sprite.y,
                       t.sprite.program.content(),
                       tuple((f.id, f.name, bytes(f.drawing.pixels)) for f in t.sprite.costumes))
                      for t in self.visual_tracks),
                tuple((t.id, t.name, t.enabled, t.start_tick, t.clip.id,
                       t.clip.media_type, t.clip.data, t.clip.duration_ms,
                       t.clip.trim_ms, t.clip.volume) for t in self.audio_tracks),
                tuple(self.timeline_order), tuple(self.execution_order), self.random_seed,
                json.dumps([d.payload() for d in self.definitions], sort_keys=True))

    @property
    def dirty(self) -> bool:
        return self._saved_content is None or self._content() != self._saved_content

    def mark_saved(self) -> None:
        for track in self.visual_tracks:
            for costume in track.sprite.costumes:
                costume.drawing.mark_saved()
        self._saved_content = self._content()

    def snapshot(self):
        return deepcopy((self.width, self.height, self.visual_tracks, self.audio_tracks,
                         self.active_visual_track_id, self.playhead_tick, self.timeline_order,
                         self._duration_ticks, self.execution_order, self.random_seed, self.definitions))

    def restore(self, snapshot) -> None:
        (self.width, self.height, self.visual_tracks, self.audio_tracks,
         self.active_visual_track_id, self.playhead_tick, self.timeline_order,
         self._duration_ticks, self.execution_order, self.random_seed, self.definitions) = deepcopy(snapshot)
        self._evaluation_cache = None
        self.validate()
