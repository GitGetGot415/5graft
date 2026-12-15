"""Bounded GIF sampling and streamed, atomic animation export."""

from fractions import Fraction
from pathlib import Path

from PIL import GifImagePlugin, Image, UnidentifiedImageError

from .values import size_text
from .files import atomic_path
from .media_io import MAX_VIDEO_FILE_BYTES, MediaError, export_frames, export_range
from .model import PixelDocument
from .animation_sampling import animation_info, sample_costumes, validate_sampling
from .project import TICKS_PER_SECOND

GIF_FPS = 50  # Use 20 ms frames; common GIF readers stretch shorter delays.


def _open_gif(path):
    source = Path(path)
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_VIDEO_FILE_BYTES:
        raise MediaError(f"GIF input must be an existing file of at most {size_text(MAX_VIDEO_FILE_BYTES)}")
    image = Image.open(source)
    try:
        if image.format != "GIF":
            raise MediaError("Choose a valid GIF image")
        PixelDocument._validate_size(*image.size)
        return image
    except Exception:
        image.close()
        raise


def _frames(image):
    for index in range(image.n_frames):
        image.seek(index)
        milliseconds = image.info.get("duration", 0) or 100
        yield image, Fraction(milliseconds, 1000)


def probe_gif(path):
    try:
        with _open_gif(path) as image:
            return animation_info(image, _frames(image), format="GIF", frame_count=image.n_frames)
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, ValueError) as error:
        raise MediaError(f"Could not read GIF: {error}") from error


def load_gif(path, *, sample_ticks=1, start_tick=0, progress=None):
    validate_sampling(sample_ticks)
    info = probe_gif(path)
    try:
        with _open_gif(path) as image:
            return sample_costumes(path, info, _frames(image), format="GIF",
                                   sample_ticks=sample_ticks, start_tick=start_tick, progress=progress)
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise MediaError(f"Could not decode GIF: {error}") from error


def _palette_frame(payload, size, enlarge):
    rgba = Image.frombytes("RGBA", size, payload)
    if enlarge != 1:
        rgba = rgba.resize((size[0] * enlarge, size[1] * enlarge), Image.Resampling.NEAREST)
    # Reserve index 255 for transparent pixels. GIF cannot store partial alpha.
    indexed = rgba.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT,
                                           dither=Image.Dither.NONE)
    palette = indexed.getpalette()
    indexed.putpalette(palette + [0] * (768 - len(palette)))
    indexed.paste(255, mask=rgba.getchannel("A").point(lambda alpha: 255 if alpha < 128 else 0))
    return indexed


def _save_frames(path, width, height, count, frames, *, enlarge=1, progress=None):
    if type(enlarge) is not int or not 1 <= enlarge <= 8:
        raise MediaError("GIF enlargement must be an integer from 1 to 8")
    output_width, output_height = width * enlarge, height * enlarge
    try:
        PixelDocument._validate_size(output_width, output_height)
    except ValueError as error:
        raise MediaError(str(error)) from error
    try:
        with atomic_path(path, ".gif") as temporary, open(temporary, "wb") as stream:
            started = False

            def write_frame(payload, delay):
                nonlocal started
                frame = _palette_frame(payload, (width, height), enlarge)
                if not started:
                    header, _ = GifImagePlugin.getheader(frame, info={"loop": 0, "background": 255,
                                                                    "transparency": 255})
                    stream.writelines(header)
                    started = True
                stream.writelines(GifImagePlugin.getdata(frame, duration=delay * 10, disposal=2,
                                                        transparency=255, include_color_table=True))

            pending, delay, written = None, 0, 0
            for index, frame in enumerate(frames):
                payload = bytes(frame.pixels)
                if pending is not None and (payload != pending or delay >= 65534):
                    write_frame(pending, delay)
                    delay = 0
                pending = payload
                delay += 100 // GIF_FPS
                written += 1
                if progress is not None and not progress(index + 1, count):
                    raise MediaError("GIF export was canceled")
            if pending is None or written != count:
                raise MediaError("GIF export did not produce the expected frames")
            write_frame(pending, delay)
            stream.write(b";")
        return output_width, output_height
    except OSError as error:
        raise MediaError(f"GIF export failed: {error}") from error


def _sample_ticks(start, end):
    duration = end - start
    count = max(1, (duration * GIF_FPS + TICKS_PER_SECOND // 2) // TICKS_PER_SECOND)
    return count, (start + min(duration - 1, index * TICKS_PER_SECOND // GIF_FPS) for index in range(count))


def save_gif(path, project, sprite=None, *, enlarge=1, trim_visible=False, progress=None):
    """Export the stage, or one sprite at its local origin, sampled at GIF_FPS."""
    start, end = export_range(project, sprite, trim_visible=trim_visible, progress=progress, format="GIF")
    count, ticks = _sample_ticks(start, end)
    (width, height), frames = export_frames(project, sprite, ticks)
    return _save_frames(path, width, height, count, frames, enlarge=enlarge, progress=progress)
