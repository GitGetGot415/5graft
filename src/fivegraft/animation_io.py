"""APNG import and export using Pillow's displayed-frame decoder."""

from __future__ import annotations

from pathlib import Path
from fractions import Fraction
import os
import tempfile
import struct
import zlib
from collections.abc import Callable, Iterable

from PIL import Image, UnidentifiedImageError

from .animation import MAX_COSTUMES, Sprite, Costume, new_id
from .model import MAX_SIZE, PixelDocument
from .code import (CodeStack, CostumeCommand, EventHat, Program, WaitCommand, VisibilityCommand,
                   TICKS_PER_SECOND, MAX_PROJECT_TICK, NEXT_COSTUME, integer, make_block)


class SpriteIoError(ValueError):
    pass


def import_timing(sprite, boundaries, *, start_tick=0):
    """Quantize source boundaries and loop consecutive equal-duration costumes."""
    integer(start_tick, "Insertion tick", 0, MAX_PROJECT_TICK - 1)
    ticks = [round(Fraction(t) * TICKS_PER_SECOND) for t in boundaries]
    integer(start_tick + ticks[-1], "Final hide tick", start_tick, MAX_PROJECT_TICK - 1)
    commands = []
    scheduled = 0
    current = None
    index = 0
    while index < len(ticks) - 1:
        start, end = ticks[index:index + 2]
        if start == end:
            index += 1
            continue
        if start > scheduled:
            commands.append(WaitCommand(new_id(), start - scheduled))
        duration = end - start
        stop = index + 1
        while stop < len(ticks) - 1 and ticks[stop + 1] - ticks[stop] == duration:
            stop += 1
        if stop - index > 1:
            previous = (index - 1) % sprite.costume_count
            if current != previous:
                # Seed wraparound, or jump past zero-duration source frames.
                commands.append(CostumeCommand(new_id(), sprite.costumes[previous].id))
            loop = make_block("repeat", count=stop - index)
            # Repeat adds one tick after every iteration, including the last.
            loop.bodies["body"] = [CostumeCommand(new_id(), NEXT_COSTUME),
                                   WaitCommand(new_id(), duration - 1)]
            commands.append(loop)
        else:
            target = NEXT_COSTUME if current == index - 1 else sprite.costumes[index].id
            commands.extend([CostumeCommand(new_id(), target), WaitCommand(new_id(), duration)])
        current, scheduled, index = stop - 1, ticks[stop], stop
    commands.append(VisibilityCommand(new_id(), "hide"))
    stack = CodeStack(new_id(), event=EventHat(new_id(), start_tick), commands=commands)
    sprite.program = Program([stack], [stack.id])
    sprite.validate()
    return max(abs(Fraction(tick, TICKS_PER_SECOND) - Fraction(time)) * 1000
               for tick, time in zip(ticks, boundaries))


def load_apng(path: str | Path, *, start_tick: int = 0) -> tuple[Sprite, float]:
    """Import one source cycle and report maximum boundary error in milliseconds."""
    source = Path(path)
    try:
        if source.stat().st_size > 128 * 1024 * 1024:
            raise SpriteIoError("APNG file exceeds the 128 MiB import limit")
        with Image.open(source) as image:
            if image.format != "PNG" or image.get_format_mimetype() != "image/apng":
                raise SpriteIoError("Choose an animated PNG file")
            width, height = image.size
            if not 1 <= width <= MAX_SIZE or not 1 <= height <= MAX_SIZE:
                raise SpriteIoError("APNG stage dimensions must be 1–4096 pixels")
            first = 1 if image.info.get("default_image", False) else 0
            count = image.n_frames - first
            if count < 1:
                raise SpriteIoError("APNG contains no displayed frames")
            problems = []
            if count > MAX_COSTUMES:
                problems.append(f"Frame count: {count:,}; limit: {MAX_COSTUMES:,} frames.")
            decoded_bytes = count * width * height * 4
            if decoded_bytes > 512 * 1024 * 1024:
                problems.append(
                    f"Decoded pixels: {decoded_bytes:,} bytes ({decoded_bytes / 1024**2:,.2f} MiB) "
                    f"for {count:,} frames at {width} x {height}; limit: 512 MiB.")
            if problems:
                raise SpriteIoError("APNG import exceeds these limits:\n" + "\n".join(problems))
            loop = image.info.get("loop", 0)
            if type(loop) is not int or not 0 <= loop <= 65535:
                raise SpriteIoError("APNG loop count is invalid")
            pixels = []
            delays = []
            for frame_index in range(first, image.n_frames):
                image.seek(frame_index)
                delay = image.info.get("duration", 0)
                if not isinstance(delay, (int, float)) or not 0 <= delay <= 60_000:
                    raise SpriteIoError("APNG frame delay is invalid or exceeds 60 seconds")
                delays.append(float(delay))
                displayed = image.convert("RGBA")
                if displayed.size != (width, height):
                    raise SpriteIoError("APNG displayed frame has the wrong stage size")
                pixels.append(displayed.tobytes())
    except (OSError, UnidentifiedImageError, EOFError) as error:
        raise SpriteIoError(f"Could not decode APNG: {error}") from error
    sprite = Sprite(new_id(), source.stem or "Imported sprite", width, height,
                    costumes=[Costume(new_id(), PixelDocument(width, height, pixel), f"Costume {i + 1}")
                              for i, pixel in enumerate(pixels)])
    boundaries = [Fraction(0)]
    for delay in delays:
        boundaries.append(boundaries[-1] + Fraction(str(delay)) / 1000)
    error_ms = import_timing(sprite, boundaries, start_tick=start_tick)
    return sprite, float(error_ms)


def save_apng(path: str | Path, sprite: Sprite, *, duration_ticks: int | None = None,
              loop: int = 1, project=None, progress=None) -> None:
    """Export evaluated local costumes and visibility, without stage position."""
    from .timeline_export import split_spans, evaluated_spans
    if duration_ticks is None and project is None and not sprite.program.is_static:
        raise SpriteIoError("Dynamic sprite export requires the project's End (duration_ticks)")
    duration = (project.duration_ticks if project is not None else max(1, sprite.program.schedule().end_tick)) if duration_ticks is None else duration_ticks
    if project is not None or not sprite.program.is_static:
        spans = evaluated_spans(project, sprite=sprite, duration=duration, progress=progress)
    else:
        spans = split_spans(sorted({0, duration, *(t for t in sprite.program.event_ticks() if t < duration)}))
    drawings = (project.render_sprite_ticks(sprite, (t for t, _ in spans)) if project is not None else
                sprite.render_ticks(t for t, _ in spans))
    _save_apng_frames(path, sprite.width, sprite.height, len(spans),
                      ((drawing, length, TICKS_PER_SECOND) for drawing, (_, length) in zip(drawings, spans)), loop=loop, progress=progress)


def _save_apng_frames(path: str | Path, width: int, height: int, frame_count: int,
                      frames: Iterable[tuple[PixelDocument, int, int]], *, loop: int,
                      progress: Callable[[int, int], bool] | None = None) -> None:
    """Stream full RGBA frames with exact rational delays to an atomic APNG file."""
    if not 1 <= frame_count <= MAX_COSTUMES:
        raise SpriteIoError("APNG export requires 1–4096 frames")
    if type(loop) is not int or not 0 <= loop <= 65535:
        raise SpriteIoError("APNG loop count must be 0–65535")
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
                    raise SpriteIoError("APNG export exceeds the 512 MiB output limit")
                if progress is not None and not progress(tick + 1, frame_count):
                    raise SpriteIoError("APNG export was canceled")
            _chunk(stream, b"IEND", b"")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = None
    except OSError as error:
        raise SpriteIoError(f"Could not export APNG: {error}") from error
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
