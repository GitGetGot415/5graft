"""Bounded GIF sampling and streamed, atomic animation export."""

from fractions import Fraction
from pathlib import Path
import os
import tempfile

from PIL import GifImagePlugin, Image, UnidentifiedImageError

from .animation import Costume, Sprite, new_id
from .media_io import (MAX_EXPORT_TICKS, MAX_VIDEO_FILE_BYTES, MediaError,
                       _check_decoded_limits, _sprite_visible_range, import_mp4_timing)
from .model import PixelDocument
from .project import TICKS_PER_SECOND

GIF_FPS = 50  # Use 20 ms frames; common GIF readers stretch shorter delays.


def _open_gif(path):
    source = Path(path)
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_VIDEO_FILE_BYTES:
        raise MediaError("GIF input must be an existing file of at most 256 MiB")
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
            duration = sum((delay for _, delay in _frames(image)), Fraction())
            if not 0 < duration <= 256:
                raise MediaError("GIF duration must be between 0 and 256 seconds")
            return {"width": image.width, "height": image.height, "duration": float(duration),
                    "fps": min(120, max(1, round(image.n_frames / float(duration))))}
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, ValueError) as error:
        raise MediaError(f"Could not read GIF: {error}") from error


def load_gif(path, *, sample_ticks=1, start_tick=0, progress=None):
    if type(sample_ticks) is not int or not 1 <= sample_ticks <= 120:
        raise MediaError("Sampling interval must be 1–120 ticks")
    info = probe_gif(path)
    width, height = info["width"], info["height"]
    estimated = (Fraction(str(info["duration"])) * TICKS_PER_SECOND / sample_ticks).__ceil__()
    _check_decoded_limits(estimated, width, height, estimated=True, format="GIF")
    sprite = Sprite(new_id(), Path(path).stem or "Imported GIF", width, height)
    sprite.costumes.clear()
    elapsed = sample = Fraction()
    step = Fraction(sample_ticks, TICKS_PER_SECOND)
    try:
        with _open_gif(path) as image:
            for frame, duration in _frames(image):
                end = elapsed + duration
                if sample < end:
                    payload = frame.convert("RGBA").tobytes()
                    while sample < end:
                        _check_decoded_limits(len(sprite.costumes) + 1, width, height, format="GIF")
                        sprite.costumes.append(Costume(new_id(), PixelDocument(width, height, payload),
                                                      f"Costume {len(sprite.costumes) + 1}"))
                        if progress is not None and not progress(len(sprite.costumes), estimated):
                            raise MediaError("GIF import was canceled")
                        sample += step
                elapsed = end
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise MediaError(f"Could not decode GIF: {error}") from error
    sprite.active_costume_id = sprite.costumes[0].id
    import_mp4_timing(sprite, sample_ticks, elapsed, start_tick=start_tick)
    return sprite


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
    destination = Path(path)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".gif-save-", suffix=".gif", dir=destination.parent)
        with os.fdopen(descriptor, "wb") as stream:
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
        os.replace(temporary, destination)
        temporary = None
        return output_width, output_height
    except OSError as error:
        raise MediaError(f"GIF export failed: {error}") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _sample_ticks(start, end):
    duration = end - start
    count = max(1, (duration * GIF_FPS + TICKS_PER_SECOND // 2) // TICKS_PER_SECOND)
    return count, (start + min(duration - 1, index * TICKS_PER_SECOND // GIF_FPS) for index in range(count))


def save_gif(path, sprite, *, duration_ticks=None, project=None, enlarge=1, trim_visible=False, progress=None):
    if duration_ticks is None and project is None and not sprite.program.is_static:
        raise MediaError("Dynamic sprite export requires the project's End (duration_ticks)")
    duration = (project.duration_ticks if project is not None else max(1, sprite.program.schedule().end_tick)) if duration_ticks is None else duration_ticks
    if type(duration) is not int or not 1 <= duration <= MAX_EXPORT_TICKS:
        raise MediaError("GIF export is limited to one hour (432000 ticks)")
    start, end = (_sprite_visible_range(sprite, duration, project, progress, format="GIF")
                  if trim_visible else (0, duration))
    count, ticks = _sample_ticks(start, end)
    frames = project.render_sprite_ticks(sprite, ticks) if project is not None else sprite.render_ticks(ticks)
    return _save_frames(path, sprite.width, sprite.height, count, frames, enlarge=enlarge, progress=progress)


def save_timeline_gif(path, project, *, enlarge=1, progress=None):
    duration = project.duration_ticks
    if type(duration) is not int or not 1 <= duration <= MAX_EXPORT_TICKS:
        raise MediaError("GIF export is limited to one hour (432000 ticks)")
    count, ticks = _sample_ticks(0, duration)
    return _save_frames(path, project.width, project.height, count, project.render_ticks(ticks),
                        enlarge=enlarge, progress=progress)
