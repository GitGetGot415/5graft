"""Shared bounded sampling of decoded animation frames into independent costumes."""

from fractions import Fraction
from pathlib import Path

from .animation import Costume, Sprite, new_id
from .media_io import MediaError, _check_decoded_limits, import_mp4_timing
from .model import PixelDocument
from .project import TICKS_PER_SECOND


def validate_sampling(sample_ticks):
    if type(sample_ticks) is not int or not 1 <= sample_ticks <= TICKS_PER_SECOND:
        raise MediaError("Sampling interval must be 1–120 ticks")


def animation_info(image, frames, *, format, frame_count):
    duration = sum((delay for _, delay in frames), Fraction())
    if not 0 < duration <= 256:
        raise MediaError(f"{format} duration must be between 0 and 256 seconds")
    return {"width": image.width, "height": image.height, "duration": float(duration),
            "fps": min(120, max(1, round(frame_count / float(duration))))}


def sample_costumes(path, info, frames, *, format, sample_ticks, start_tick, progress):
    """Consume frames while their decoder is open; timing and decoding stay format-specific."""
    width, height = int(info["width"]), int(info["height"])
    duration = Fraction(str(info["duration"])).limit_denominator(120000)
    estimated = (duration * TICKS_PER_SECOND / sample_ticks).__ceil__()
    _check_decoded_limits(estimated, width, height, estimated=True, format=format)
    sprite = Sprite(new_id(), Path(path).stem or f"Imported {format}", width, height)
    sprite.costumes.clear()
    elapsed = sample = Fraction()
    step = Fraction(sample_ticks, TICKS_PER_SECOND)
    for frame, delay in frames:
        end = elapsed + delay
        if sample < end:
            payload = frame.convert("RGBA").tobytes()
            while sample < end:
                _check_decoded_limits(len(sprite.costumes) + 1, width, height, format=format)
                sprite.costumes.append(Costume(new_id(), PixelDocument(width, height, payload),
                                              f"Costume {len(sprite.costumes) + 1}"))
                if progress is not None and not progress(len(sprite.costumes), estimated):
                    raise MediaError(f"{format} import was canceled")
                sample += step
        elapsed = end
    if not sprite.costumes:
        raise MediaError(f"{format} contains no frames")
    sprite.active_costume_id = sprite.costumes[0].id
    import_mp4_timing(sprite, sample_ticks, elapsed, start_tick=start_tick)
    return sprite
