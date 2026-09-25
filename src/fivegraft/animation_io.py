"""APNG import and export using Pillow's displayed-frame decoder."""

from __future__ import annotations

from pathlib import Path
import os
import tempfile
import struct
import zlib

from PIL import Image, UnidentifiedImageError

from .animation import MAX_SHOTS, MAX_TICKS, ProjectAnimation, Shot, SpriteInstance, new_id
from .model import MAX_SIZE, PixelDocument


class AnimationIoError(ValueError):
    pass


def _choose_timing(delays_ms: list[float]) -> tuple[int, list[int], float]:
    """Minimize the worst frame error, then aggregate error, for FPS 1–120."""
    best = None
    for fps in range(1, 121):
        holds = [max(1, round(delay * fps / 1000)) for delay in delays_ms]
        if any(hold > 4096 for hold in holds) or sum(holds) > MAX_TICKS:
            continue
        errors = [abs(hold * 1000 / fps - delay) for hold, delay in zip(holds, delays_ms)]
        score = (max(errors), sum(errors), fps)
        if best is None or score < best[0]:
            best = score, fps, holds
    if best is None:
        raise AnimationIoError("APNG timing exceeds the 32,768 tick limit")
    _, fps, holds = best
    return fps, holds, best[0][0]


def load_apng(path: str | Path) -> tuple[ProjectAnimation, float]:
    """Return an animation and maximum per-frame timing error in milliseconds."""
    source = Path(path)
    try:
        if source.stat().st_size > 128 * 1024 * 1024:
            raise AnimationIoError("APNG file exceeds the 128 MiB import limit")
        with Image.open(source) as image:
            if image.format != "PNG" or image.get_format_mimetype() != "image/apng":
                raise AnimationIoError("Choose an animated PNG file")
            width, height = image.size
            if not 1 <= width <= MAX_SIZE or not 1 <= height <= MAX_SIZE:
                raise AnimationIoError("APNG stage dimensions must be 1–4096 pixels")
            first = 1 if image.info.get("default_image", False) else 0
            count = image.n_frames - first
            if not 1 <= count <= MAX_SHOTS:
                raise AnimationIoError("APNG must contain 1–256 displayed frames")
            if count * width * height * 8 > 512 * 1024 * 1024:
                raise AnimationIoError("APNG would exceed the 512 MiB animation artwork limit")
            loop = image.info.get("loop", 0)
            if type(loop) is not int or not 0 <= loop <= 65535:
                raise AnimationIoError("APNG loop count is invalid")
            pixels = []
            delays = []
            for frame_index in range(first, image.n_frames):
                image.seek(frame_index)
                delay = image.info.get("duration", 0)
                if not isinstance(delay, (int, float)) or not 0 <= delay <= 60_000:
                    raise AnimationIoError("APNG frame delay is invalid or exceeds 60 seconds")
                delays.append(float(delay))
                displayed = image.convert("RGBA")
                if displayed.size != (width, height):
                    raise AnimationIoError("APNG displayed frame has the wrong stage size")
                pixels.append(displayed.tobytes())
    except (OSError, UnidentifiedImageError, EOFError) as error:
        raise AnimationIoError(f"Could not decode APNG: {error}") from error
    fps, holds, error_ms = _choose_timing(delays)
    animation = ProjectAnimation(new_id(), source.stem or "Imported animation", width, height,
                                 fps=fps, loop=loop)
    animation.shots.clear()
    tick = 0
    for index, (frame, hold) in enumerate(zip(pixels, holds), 1):
        shot = Shot(new_id(), PixelDocument(width, height), hold)
        animation.shots.append(shot)
        sprite = animation.add_source(f"Frame {index}", document=PixelDocument(width, height, frame))
        animation.instances.append(SpriteInstance(new_id(), sprite.id, tick, tick + hold,
                                                  layer=index - 1))
        tick += hold
    animation.active_shot_id = animation.shots[0].id
    animation.validate()
    return animation, error_ms


def save_apng(path: str | Path, animation: ProjectAnimation, project: object,
              *, loop: int | None = None) -> None:
    """Export every tick so tween samples and edited holds match playback."""
    if animation.total_ticks > 4096:
        raise AnimationIoError("APNG export is limited to 4096 rendered ticks")
    if loop is None:
        loop = animation.loop
    if type(loop) is not int or not 0 <= loop <= 65535:
        raise AnimationIoError("APNG loop count must be 0–65535")
    destination = Path(path)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".apng-save-", suffix=".png", dir=destination.parent)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(b"\x89PNG\r\n\x1a\n")
            _chunk(stream, b"IHDR", struct.pack(">IIBBBBB", animation.width, animation.height,
                                                 8, 6, 0, 0, 0))
            _chunk(stream, b"acTL", struct.pack(">II", animation.total_ticks, loop))
            sequence = 0
            for tick in range(animation.total_ticks):
                document = animation.render(project, tick)
                _chunk(stream, b"fcTL", struct.pack(">IIIIIHHBB", sequence,
                                                     animation.width, animation.height, 0, 0,
                                                     1, animation.fps, 0, 0))
                sequence += 1
                row_bytes = animation.width * 4
                raw = bytearray()
                for y in range(animation.height):
                    raw.append(0)  # PNG filter 0; preserve exact RGBA bytes
                    start = y * row_bytes
                    raw.extend(document.pixels[start:start + row_bytes])
                compressed = zlib.compress(raw, level=6)
                if tick == 0:
                    _chunk(stream, b"IDAT", compressed)
                else:
                    _chunk(stream, b"fdAT", struct.pack(">I", sequence) + compressed)
                    sequence += 1
                if stream.tell() > 512 * 1024 * 1024:
                    raise AnimationIoError("APNG export exceeds the 512 MiB output limit")
            _chunk(stream, b"IEND", b"")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = None
    except OSError as error:
        raise AnimationIoError(f"Could not export APNG: {error}") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _chunk(stream, kind: bytes, data: bytes) -> None:
    stream.write(struct.pack(">I", len(data)))
    stream.write(kind)
    stream.write(data)
    stream.write(struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
