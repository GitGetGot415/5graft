"""Bounded APNG import and atomic, RGBA-preserving timeline export."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
import os
import struct
import tempfile
import zlib

from PIL import Image, UnidentifiedImageError

from .animation import Sprite
from .media_io import MAX_EXPORT_TICKS, MAX_VIDEO_FILE_BYTES, MediaError, _sprite_visible_range
from .model import PixelDocument
from .animation_sampling import animation_info, sample_costumes, validate_sampling
from .project import TICKS_PER_SECOND


def _open_apng(path):
    source = Path(path)
    if not source.is_file() or source.stat().st_size > MAX_VIDEO_FILE_BYTES:
        raise MediaError("APNG input must be an existing file of at most 256 MiB")
    image = Image.open(source)
    if image.format != "PNG" or "loop" not in image.info:
        image.close()
        raise MediaError("File is not an animated PNG")
    PixelDocument._validate_size(*image.size)
    return image


def _frames(image):
    first = 1 if image.info.get("default_image") else 0
    for index in range(first, image.n_frames):
        image.seek(index)
        duration = (Fraction(str(image.info.get("duration", 0))) / 1000).limit_denominator(120000)
        if duration <= 0:
            duration = Fraction(1, 10)
        yield image, duration


def probe_apng(path):
    try:
        with _open_apng(path) as image:
            return animation_info(image, _frames(image), format="APNG", frame_count=image.n_frames - bool(image.info.get("default_image")))
    except (OSError, UnidentifiedImageError) as error:
        raise MediaError(f"Could not read APNG: {error}") from error


def load_apng(path, *, sample_ticks=1, start_tick=0, progress=None):
    validate_sampling(sample_ticks)
    info = probe_apng(path)
    try:
        with _open_apng(path) as image:
            return sample_costumes(path, info, _frames(image), format="APNG",
                                   sample_ticks=sample_ticks, start_tick=start_tick, progress=progress)
    except (OSError, UnidentifiedImageError) as error:
        raise MediaError(f"Could not decode APNG: {error}") from error


def _chunk(stream, name: bytes, payload: bytes):
    stream.write(struct.pack(">I", len(payload)))
    stream.write(name)
    stream.write(payload)
    stream.write(struct.pack(">I", zlib.crc32(name + payload) & 0xffffffff))


def _save_frames(path, width, height, count, frames, *, enlarge=1, progress=None):
    if type(count) is not int or not 1 <= count <= MAX_EXPORT_TICKS:
        raise MediaError("APNG export is limited to one hour (432000 ticks)")
    if type(enlarge) is not int or not 1 <= enlarge <= 8:
        raise MediaError("APNG enlargement must be an integer from 1 to 8")
    output_width, output_height = width * enlarge, height * enlarge
    PixelDocument._validate_size(output_width, output_height)
    destination = Path(path)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".apng-save-", suffix=".png", dir=destination.parent)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(b"\x89PNG\r\n\x1a\n")
            _chunk(stream, b"IHDR", struct.pack(">IIBBBBB", output_width, output_height, 8, 6, 0, 0, 0))
            _chunk(stream, b"acTL", struct.pack(">II", count, 0))
            sequence = 0
            for index, frame in enumerate(frames):
                if index >= count:
                    break
                rgba = Image.frombytes("RGBA", (width, height), bytes(frame.pixels))
                if enlarge != 1:
                    rgba = rgba.resize((output_width, output_height), Image.Resampling.NEAREST)
                pixels = rgba.tobytes()
                stride = output_width * 4
                raw = b"".join(b"\0" + pixels[y:y + stride] for y in range(0, len(pixels), stride))
                _chunk(stream, b"fcTL", struct.pack(">IIIIIHHBB", sequence, output_width,
                                                     output_height, 0, 0, 1, 120, 0, 0))
                sequence += 1
                compressed = zlib.compress(raw)
                if index == 0:
                    _chunk(stream, b"IDAT", compressed)
                else:
                    _chunk(stream, b"fdAT", struct.pack(">I", sequence) + compressed)
                    sequence += 1
                if progress is not None and not progress(index + 1, count):
                    raise MediaError("APNG export was canceled")
            _chunk(stream, b"IEND", b"")
        os.replace(temporary, destination)
        temporary = None
        return output_width, output_height
    except OSError as error:
        raise MediaError(f"APNG export failed: {error}") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def save_apng(path, sprite: Sprite, *, duration_ticks=None, project=None, enlarge=1,
              trim_visible=False, progress=None):
    if duration_ticks is None and project is None and not sprite.program.is_static:
        raise MediaError("Dynamic sprite export requires the project's End (duration_ticks)")
    duration = (project.duration_ticks if project is not None else max(1, sprite.program.schedule().end_tick)) if duration_ticks is None else duration_ticks
    if type(duration) is not int or not 1 <= duration <= MAX_EXPORT_TICKS:
        raise MediaError("APNG export is limited to one hour (432000 ticks)")
    start, end = (_sprite_visible_range(sprite, duration, project, progress, format="APNG")
                  if trim_visible else (0, duration))
    frames = (project.render_sprite_ticks(sprite, range(start, end)) if project is not None
              else sprite.render_ticks(range(start, end)))
    return _save_frames(path, sprite.width, sprite.height, end - start, frames,
                        enlarge=enlarge, progress=progress)


def save_timeline_apng(path, project, *, enlarge=1, progress=None):
    count = project.duration_ticks
    return _save_frames(path, project.width, project.height, count,
                        project.render_ticks(range(count)), enlarge=enlarge, progress=progress)
