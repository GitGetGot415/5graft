"""APNG import and export using Pillow's displayed-frame decoder."""

from __future__ import annotations

from pathlib import Path
import os
import tempfile
import struct
import zlib
from collections.abc import Callable, Iterable

from PIL import Image, UnidentifiedImageError

from .animation import MAX_FRAMES, ProjectAnimation, Frame, new_id
from .model import MAX_SIZE, PixelDocument


class AnimationIoError(ValueError):
    pass


def _choose_timing(delays_ms: list[float]) -> tuple[int, list[int], float]:
    """Minimize the worst frame error, then aggregate error, for FPS 1–120."""
    best = None
    for fps in range(1, 121):
        repeats = [max(1, round(delay * fps / 1000)) for delay in delays_ms]
        if sum(repeats) > MAX_FRAMES:
            continue
        errors = [abs(repeat * 1000 / fps - delay)
                  for repeat, delay in zip(repeats, delays_ms)]
        score = (max(errors), sum(errors), fps)
        if best is None or score < best[0]:
            best = score, fps, repeats
    if best is None:
        raise AnimationIoError("APNG timing exceeds the 4096-frame limit")
    _, fps, repeats = best
    return fps, repeats, best[0][0]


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
            if not 1 <= count <= MAX_FRAMES:
                raise AnimationIoError("APNG must contain 1–4096 displayed frames")
            if count * width * height * 4 > 512 * 1024 * 1024:
                raise AnimationIoError("APNG frames would exceed the 512 MiB animation limit")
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
    fps, repeats, error_ms = _choose_timing(delays)
    animation = ProjectAnimation(new_id(), source.stem or "Imported animation", width, height,
                                 fps=fps, loop=loop)
    if sum(repeats) * width * height * 4 > 512 * 1024 * 1024:
        raise AnimationIoError("APNG frames would exceed 512 MiB")
    animation.frames = [
        Frame(new_id(), PixelDocument(width, height, frame))
        for frame, repeat in zip(pixels, repeats) for _ in range(repeat)
    ]
    animation.active_frame_id = animation.frames[0].id
    animation.validate()
    return animation, error_ms


def save_apng(path: str | Path, animation: ProjectAnimation,
              *, loop: int | None = None) -> None:
    """Export each editable frame with its duration in row-FPS intervals."""
    if animation.frame_count > 4096:
        raise AnimationIoError("APNG export is limited to 4096 frames")
    if loop is None:
        loop = animation.loop
    _save_apng_frames(path, animation.width, animation.height, animation.frame_count,
                      ((frame.drawing, frame.duration_frames, animation.fps) for frame in animation.frames), loop=loop)


def _save_apng_frames(path: str | Path, width: int, height: int, frame_count: int,
                      frames: Iterable[tuple[PixelDocument, int, int]], *, loop: int,
                      progress: Callable[[int, int], bool] | None = None) -> None:
    """Stream full RGBA frames with exact rational delays to an atomic APNG file."""
    if not 1 <= frame_count <= MAX_FRAMES:
        raise AnimationIoError("APNG export requires 1–4096 frames")
    if type(loop) is not int or not 0 <= loop <= 65535:
        raise AnimationIoError("APNG loop count must be 0–65535")
    destination = Path(path)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".apng-save-", suffix=".png", dir=destination.parent)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(b"\x89PNG\r\n\x1a\n")
            _chunk(stream, b"IHDR", struct.pack(">IIBBBBB", width, height,
                                                 8, 6, 0, 0, 0))
            _chunk(stream, b"acTL", struct.pack(">II", frame_count, loop))
            sequence = 0
            for tick, (document, delay_numerator, delay_denominator) in enumerate(frames):
                _chunk(stream, b"fcTL", struct.pack(">IIIIIHHBB", sequence,
                                                     width, height, 0, 0,
                                                     delay_numerator, delay_denominator, 0, 0))
                sequence += 1
                row_bytes = width * 4
                raw = bytearray()
                for y in range(height):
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
                if progress is not None and not progress(tick + 1, frame_count):
                    raise AnimationIoError("APNG export was canceled")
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
