"""Multitrack project state, timing, limits, and stage composition."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from PIL import Image

from .animation import AudioClip, Frame, ID_PATTERN, ProjectAnimation, new_id
from .model import DEFAULT_SIZE, DEFAULT_STAGE_SIZE, PixelDocument
from .code import (CLOCK_FPS, MAX_START_TICK, MAX_PROJECT_CODE_BYTES,
                   evaluate_position, clamp_translation, translate_path)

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
    if type(track.start_tick) is not int or not 0 <= track.start_tick <= MAX_START_TICK:
        raise ValueError(f"{kind} start tick is outside the project clock limit")


def frame_start_tick(index: int, fps: int) -> int:
    return index * CLOCK_FPS // fps


def frame_at_tick(tick: int, fps: int) -> int:
    return tick * fps // CLOCK_FPS


def animation_duration_ticks(animation: ProjectAnimation) -> int:
    return (animation.duration_frames * CLOCK_FPS + animation.fps - 1) // animation.fps


@dataclass
class AnimationTrack:
    id: str
    name: str
    animation: ProjectAnimation
    enabled: bool = True
    start_tick: int = 0

    def __post_init__(self) -> None:
        _track_common(self, "Visual track")
        if not isinstance(self.animation, ProjectAnimation):
            raise ValueError("Visual track needs an animation")
        self.animation.validate()

    @property
    def duration_ticks(self) -> int:
        return animation_duration_ticks(self.animation)

    def frame_at_tick(self, tick: int):
        local = tick - self.start_tick
        if local < 0 or local >= self.duration_ticks:
            return None
        index = frame_at_tick(local, self.animation.fps)
        return self.animation.frame_at_interval(index)


@dataclass
class AudioTrack:
    id: str
    name: str
    clip: AudioClip
    enabled: bool = True
    start_tick: int = 0

    def __post_init__(self) -> None:
        _track_common(self, "Audio track")
        if not isinstance(self.clip, AudioClip):
            raise ValueError("Audio track needs a clip")
        self.clip.__post_init__()

    @property
    def duration_ticks(self) -> int:
        return (max(0, self.clip.duration_ms - self.clip.trim_ms) * CLOCK_FPS + 999) // 1000


class Project:
    def __init__(self, name: str, width: int, height: int,
                 visual_tracks: list[AnimationTrack], audio_tracks: list[AudioTrack] | None = None,
                 active_visual_track_id: str | None = None, playhead_tick: int = 0,
                 created_at: str | None = None, modified_at: str | None = None,
                 *, initially_saved: bool = False, timeline_order: list[str] | None = None):
        self.name = _name(name, "Project")
        PixelDocument._validate_size(width, height)
        self.width, self.height = width, height
        self.visual_tracks = list(visual_tracks)
        self.audio_tracks = list(audio_tracks or [])
        self.timeline_order = ([t.id for t in [*reversed(self.visual_tracks), *self.audio_tracks]]
                               if timeline_order is None else list(timeline_order))
        self.active_visual_track_id = (self.visual_tracks[0].id if self.visual_tracks else None) if active_visual_track_id is None else active_visual_track_id
        self.playhead_tick = playhead_tick
        self.created_at = created_at or utc_timestamp()
        self.modified_at = modified_at or self.created_at
        self._saved_content = None
        self.validate()
        if initially_saved:
            self.mark_saved()

    @classmethod
    def create(cls, name: str = "Untitled", width: int | None = None,
               height: int | None = None, *, initially_saved: bool = False,
               animation_width: int | None = None, animation_height: int | None = None) -> "Project":
        # Explicit dimensions size both stage and animation unless overridden.
        animation_width = (DEFAULT_SIZE if width is None else width) if animation_width is None else animation_width
        animation_height = (DEFAULT_SIZE if height is None else height) if animation_height is None else animation_height
        width = DEFAULT_STAGE_SIZE if width is None else width
        height = DEFAULT_STAGE_SIZE if height is None else height
        animation = ProjectAnimation(new_id(), name, animation_width, animation_height)
        return cls(name, width, height, [AnimationTrack(new_id(), name, animation)],
                   initially_saved=initially_saved)

    @property
    def active_track(self) -> AnimationTrack:
        return next(track for track in self.visual_tracks if track.id == self.active_visual_track_id)

    @property
    def active_document(self) -> PixelDocument:
        return self.active_track.animation.active_frame.drawing

    @property
    def duration_ticks(self) -> int:
        return max((track.start_tick + track.duration_ticks for track in
                    [*self.visual_tracks, *self.audio_tracks]), default=0)

    def validate(self) -> None:
        _name(self.name, "Project")
        PixelDocument._validate_size(self.width, self.height)
        for label, timestamp in (("Created", self.created_at), ("Modified", self.modified_at)):
            if not isinstance(timestamp, str) or not timestamp or len(timestamp) > 64:
                raise ValueError(f"{label} timestamp is invalid")
        if not 1 <= len(self.visual_tracks) <= MAX_VISUAL_TRACKS:
            raise ValueError("Project needs 1–64 visual tracks")
        if len(self.audio_tracks) > MAX_AUDIO_TRACKS:
            raise ValueError("Project exceeds the 64 audio track limit")
        ids = []
        rgba_bytes = audio_bytes = 0
        for track in self.visual_tracks:
            track.__post_init__()
            rgba_bytes += track.animation.frame_count * track.animation.width * track.animation.height * 4
            ids.extend([track.id, track.animation.id, *(frame.id for frame in track.animation.frames)])
            ids.extend(track.animation.program.ids())
        if sum(t.animation.program.byte_size() for t in self.visual_tracks) > MAX_PROJECT_CODE_BYTES:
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
            raise ValueError("Project RGBA frames exceed 512 MiB")
        if audio_bytes > MAX_PROJECT_AUDIO_BYTES:
            raise ValueError("Project embedded audio exceeds 64 MiB")
        if self.active_visual_track_id not in {track.id for track in self.visual_tracks}:
            raise ValueError("Active visual track is missing")
        if type(self.playhead_tick) is not int or not 0 <= self.playhead_tick <= self.duration_ticks:
            raise ValueError("Playhead tick is invalid")

    def add_visual_track(self, track: AnimationTrack, *, select: bool = True) -> None:
        if len(self.visual_tracks) >= MAX_VISUAL_TRACKS:
            raise ValueError("Project exceeds the 64 visual track limit")
        track.__post_init__()
        previous = self.active_visual_track_id
        self.visual_tracks.append(track)
        self.timeline_order.insert(0, track.id)
        if select:
            self.active_visual_track_id = track.id
        try:
            self.validate()
        except ValueError:
            self.visual_tracks.pop()
            self.timeline_order.pop(0)
            self.active_visual_track_id = previous
            raise

    def duplicate_animation(self, track_id: str) -> AnimationTrack:
        """Select an independent copy directly above its source in the timeline."""
        source = self.visual_tracks[self._visual_index(track_id)]
        animation = source.animation
        if len(self.visual_tracks) >= MAX_VISUAL_TRACKS:
            raise ValueError("Project exceeds the 64 visual track limit")
        if self.rgba_bytes + animation.frame_count * animation.width * animation.height * 4 > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Duplicated animation would exceed the project 512 MiB RGBA limit")
        names = {track.name for track in self.visual_tracks}
        number = 1
        while True:
            suffix = " copy" if number == 1 else f" copy {number}"
            name = source.name[:MAX_NAME_LENGTH - len(suffix)] + suffix
            if name not in names:
                break
            number += 1
        frames = [Frame(new_id(), PixelDocument(animation.width, animation.height, bytes(frame.drawing.pixels)),
                        frame.duration_frames) for frame in animation.frames]
        selected = animation.frame_index(animation.active_frame_id)
        duplicate = ProjectAnimation(new_id(), name, animation.width, animation.height,
                                     fps=animation.fps, loop=animation.loop, frames=frames,
                                     active_frame_id=frames[selected].id, x=animation.x, y=animation.y,
                                     program=animation.program.duplicate())
        track = AnimationTrack(new_id(), name, duplicate, enabled=source.enabled, start_tick=source.start_tick)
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

    def remove_visual_track(self, track_id: str) -> AnimationTrack:
        if len(self.visual_tracks) == 1:
            raise ValueError("The final visual track cannot be removed")
        index = self._visual_index(track_id)
        removed = self.visual_tracks.pop(index)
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

    def select_visual_track(self, track_id: str, frame_id: str | None = None) -> None:
        track = self.visual_tracks[self._visual_index(track_id)]
        if frame_id is not None:
            track.animation.frame_index(frame_id)
            track.animation.active_frame_id = frame_id
        self.active_visual_track_id = track_id

    def track(self, track_id: str) -> AnimationTrack | AudioTrack:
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
        if isinstance(track, AnimationTrack):
            track.animation.name = name

    def set_start_tick(self, track_id: str, tick: int) -> None:
        if type(tick) is not int or not 0 <= tick <= MAX_START_TICK:
            raise ValueError("Track start tick is outside the project clock limit")
        self.track(track_id).start_tick = tick

    def set_audio_trim(self, track_id: str, trim_ms: int) -> None:
        track = self.audio_tracks[self._audio_index(track_id)]
        if type(trim_ms) is not int or not 0 <= trim_ms <= 86_400_000:
            raise ValueError("Audio trim is outside the 24 hour limit")
        track.clip.trim_ms = trim_ms

    def set_audio_volume(self, track_id: str, volume: int) -> None:
        track = self.audio_tracks[self._audio_index(track_id)]
        if type(volume) is not int or not 0 <= volume <= 200:
            raise ValueError("Audio volume must be 0–200 percent")
        track.clip.volume = volume

    def resize_stage(self, width: int, height: int) -> bool:
        """Change the output stage without modifying animations or their placement."""
        PixelDocument._validate_size(width, height)
        if (width, height) == (self.width, self.height):
            return False
        self.width, self.height = width, height
        return True

    @property
    def rgba_bytes(self) -> int:
        return sum(t.animation.frame_count * t.animation.width * t.animation.height * 4
                   for t in self.visual_tracks)

    def resize_animation(self, track_id: str, width: int, height: int) -> bool:
        PixelDocument._validate_size(width, height)
        animation = self.visual_tracks[self._visual_index(track_id)].animation
        total = self.rgba_bytes + animation.frame_count * (width * height - animation.width * animation.height) * 4
        if total > MAX_PROJECT_RGBA_BYTES:
            raise ValueError("Resized project RGBA frames exceed 512 MiB")
        return animation.resize_canvas(width, height)

    def visible_bounds(self) -> tuple[int, int, int, int] | None:
        """Union of visible pixels at costume/motion boundaries, inclusive."""
        bounds = []
        for track in self.visual_tracks:
            if not track.enabled:
                continue
            animation = track.animation
            for tick in self.track_visual_boundaries(track):
                frame = track.frame_at_tick(tick)
                if frame is None:
                    continue
                x, y = evaluate_position(animation, tick)
                left, top = max(0, x), max(0, y)
                right = min(self.width, x + animation.width)
                bottom = min(self.height, y + animation.height)
                if left >= right or top >= bottom:
                    continue
                image = Image.frombytes("RGBA", (animation.width, animation.height), bytes(frame.drawing.pixels))
                alpha = image.getchannel("A").crop((left - x, top - y, right - x, bottom - y))
                bound = alpha.getbbox()
                if bound is not None:
                    bounds.append((left + bound[0], top + bound[1],
                                   left + bound[2] - 1, top + bound[3] - 1))
        if not bounds:
            return None
        return (min(b[0] for b in bounds), min(b[1] for b in bounds),
                max(b[2] for b in bounds), max(b[3] for b in bounds))

    @staticmethod
    def track_visual_boundaries(track: AnimationTrack) -> set[int]:
        boundaries = {track.start_tick}
        interval = 0
        for frame in track.animation.frames:
            interval += frame.duration_frames
            boundaries.add(track.start_tick + (interval * CLOCK_FPS + track.animation.fps - 1)
                           // track.animation.fps)
        boundaries.update(track.animation.program.event_ticks())
        return boundaries

    def visual_boundaries(self) -> list[int]:
        boundaries = {0, self.duration_ticks}
        for track in self.visual_tracks:
            if track.enabled:
                boundaries.update(t for t in self.track_visual_boundaries(track)
                                  if 0 <= t < self.duration_ticks)
        return sorted(boundaries)

    def crop_to_content(self) -> bool:
        """Trim stage borders, translating rows without cropping their pixels."""
        left, top, right, bottom = self.visible_bounds() or (0, 0, 0, 0)
        width, height = right - left + 1, bottom - top + 1
        if (left, top, width, height) == (0, 0, self.width, self.height):
            return False
        for track in self.visual_tracks:
            animation = track.animation
            if clamp_translation(animation, -left, -top) != (-left, -top):
                raise ValueError("Cropped motion path exceeds the coordinate limit")
        for track in self.visual_tracks:
            animation = track.animation
            translate_path(animation, -left, -top)
        self.width, self.height = width, height
        return True

    def composite(self, tick: int, *, position_overrides=None) -> PixelDocument:
        if type(tick) is not int or tick < 0:
            raise ValueError("Composite tick must be nonnegative")
        output = Image.new("RGBA", (self.width, self.height))
        for track in self.visual_tracks:
            frame = track.frame_at_tick(tick) if track.enabled else None
            if frame is None:
                continue
            animation = track.animation
            x, y = ((position_overrides or {}).get(track.id)
                    or evaluate_position(animation, tick))
            left, top = max(0, x), max(0, y)
            right = min(self.width, x + animation.width)
            bottom = min(self.height, y + animation.height)
            if left >= right or top >= bottom:
                continue
            source = Image.frombytes("RGBA", (animation.width, animation.height), bytes(frame.drawing.pixels))
            source = source.crop((left - x, top - y, right - x, bottom - y))
            output.alpha_composite(source, (left, top))
        return PixelDocument(self.width, self.height, output.tobytes())

    def _content(self):
        return (self.name, self.width, self.height,
                tuple((t.id, t.name, t.enabled, t.start_tick,
                       t.animation.id, t.animation.fps, t.animation.loop,
                       t.animation.width, t.animation.height, t.animation.x, t.animation.y,
                       t.animation.program.content(),
                       tuple((f.id, f.duration_frames, bytes(f.drawing.pixels)) for f in t.animation.frames))
                      for t in self.visual_tracks),
                tuple((t.id, t.name, t.enabled, t.start_tick, t.clip.id,
                       t.clip.media_type, t.clip.data, t.clip.duration_ms,
                       t.clip.trim_ms, t.clip.volume) for t in self.audio_tracks),
                tuple(self.timeline_order))

    @property
    def dirty(self) -> bool:
        return self._saved_content is None or self._content() != self._saved_content

    def mark_saved(self) -> None:
        for track in self.visual_tracks:
            for frame in track.animation.frames:
                frame.drawing.mark_saved()
        self._saved_content = self._content()

    def snapshot(self):
        return deepcopy((self.width, self.height, self.visual_tracks, self.audio_tracks,
                         self.active_visual_track_id, self.playhead_tick, self.timeline_order))

    def restore(self, snapshot) -> None:
        (self.width, self.height, self.visual_tracks, self.audio_tracks,
         self.active_visual_track_id, self.playhead_tick, self.timeline_order) = deepcopy(snapshot)
        self.validate()
