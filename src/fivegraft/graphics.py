"""Display-only sprite graphics effects, shared by preview and export."""

from collections import OrderedDict
import math
import weakref

from PIL import Image

from .model import PixelDocument

COLOR_CYCLE = 256
MAX_SHAPE_CACHE_BYTES = 16 * 1024 * 1024
MAX_HSV_CACHE_BYTES = 32 * 1024 * 1024
_shape_cache = OrderedDict()
_hsv_cache = OrderedDict()


def _shape_parameters(state):
    return (max(0, state.fisheye_effect / 100 + 1), math.radians(state.whirl_effect),
            max(1, abs(state.pixelate_effect) / 10),
            min(512, math.floor(abs(state.mosaic_effect) / 10 + 1.5)))


def _unchanged(state):
    return (state.color_effect % COLOR_CYCLE == 0 and state.opacity_effect == 0 and state.brightness_effect == 0
            and _shape_parameters(state) == (1, 0, 1, 1))


def _coordinates(size, block_size, tiles):
    """Sample pixel centers, repeat tiles, then quantize into larger pixels."""
    result = []
    for index in range(size):
        coordinate = ((index + 0.5) / size * tiles) % 1
        if block_size > 1:
            coordinate = (math.floor(coordinate * size / block_size) + 0.5) * block_size / size
        result.append(coordinate)
    return result


def _pixel_index(coordinate, size):
    return min(size - 1, int(max(0, min(1, coordinate)) * size))


def _sample_axes(image, columns, rows):
    """Use Pillow's native strip copies for the separable pixelate/mosaic case."""
    width, height = image.size
    result = Image.new("RGBA", image.size)
    for target, source in enumerate(columns):
        result.paste(image.crop((source, 0, source + 1, height)), (target, 0))
    image = result
    result = Image.new("RGBA", image.size)
    for target, source in enumerate(rows):
        result.paste(image.crop((0, source, width, source + 1)), (0, target))
    return result


def _shape_image(image, parameters):
    """Inverse-map all shape effects once, preserving exact sampled RGBA bytes."""
    power, whirl, block_size, tiles = parameters
    width, height = image.size
    columns = _coordinates(width, block_size, tiles)
    rows = _coordinates(height, block_size, tiles)
    if power == 1 and whirl == 0:
        return _sample_axes(image, [_pixel_index(x, width) for x in columns],
                            [_pixel_index(y, height) for y in rows])
    source = image.tobytes()
    result = bytearray(width * height * 4)
    unique_columns = tuple(dict.fromkeys(columns))
    # Coarse pixelation can repeat many coordinates; calculate each sample only once.
    row_targets = {}
    for target, coordinate in enumerate(rows):
        row_targets.setdefault(coordinate, []).append(target)
    for y, targets in row_targets.items():
        samples = {}
        for x in unique_columns:
            dx, dy = x - 0.5, y - 0.5
            radius = math.hypot(dx, dy)
            if whirl and radius < 0.5:
                angle = whirl * (1 - radius * 2) ** 2
                sine, cosine = math.sin(angle), math.cos(angle)
                dx, dy = dx * cosine - dy * sine, dx * sine + dy * cosine
            if power != 1 and radius > 0:
                distance = radius * 2
                scale = min(distance, 1) ** power * max(1, distance) / distance
                dx, dy = dx * scale, dy * scale
            offset = (_pixel_index(dy + 0.5, height) * width + _pixel_index(dx + 0.5, width)) * 4
            samples[x] = source[offset:offset + 4]
        band = b"".join(samples[x] for x in columns)
        for target in targets:
            start = target * width * 4
            result[start:start + width * 4] = band
    return Image.frombytes("RGBA", image.size, bytes(result))


def _remember(cache, key, image, size, limit):
    """Keep a full-costume image until its drawing changes, within a byte budget."""
    if size > limit:
        return
    for old in list(cache):
        if old[0]() is None:
            del cache[old]
    while cache and (len(cache) >= 8 or size + sum(
            cached.width * cached.height * 4 for cached in cache.values()) > limit):
        cache.popitem(last=False)
    cache[key] = image


def _distort(document, image, state):
    parameters = _shape_parameters(state)
    if parameters == (1, 0, 1, 1):
        return image
    key = (weakref.ref(document), document.revision, parameters)
    if key in _shape_cache:
        _shape_cache.move_to_end(key)
        return _shape_cache[key].copy()
    result = _shape_image(image, parameters)
    _remember(_shape_cache, key, result.copy(), document.width * document.height * 4, MAX_SHAPE_CACHE_BYTES)
    return result


def _hsv_image(document, image, region):
    """The undistorted costume (or its region) in HSV.

    Whole-costume conversions are kept per drawing revision. A region reuses one when present,
    but converts only its own pixels otherwise, since a cropped stage view is usually much smaller.
    The conversion works pixel by pixel, so cropping before or after it gives the same bytes.
    """
    key = (weakref.ref(document), document.revision)
    hsv = _hsv_cache.get(key)
    if hsv is not None:
        _hsv_cache.move_to_end(key)
        # Cached images are shared; every later step returns a new image.
        return hsv.crop(region) if region is not None else hsv
    hsv = image.convert("HSV")
    if region is None:
        _remember(_hsv_cache, key, hsv, document.width * document.height * 4, MAX_HSV_CACHE_BYTES)
    return hsv


def graphics_image(document, state, *, expand_rotation=False, region=None):
    """Apply a sprite's graphics effects and rotation to a costume.

    region optionally keeps only a (left, top, right, bottom) box of an unrotated costume.
    Shape effects still sample the whole costume; the per-pixel effects then run on the box.
    """
    if region is not None and state.rotation % 360:
        raise ValueError("Crop a rotated costume after rendering it")
    size = (document.width, document.height)
    distorted = _shape_parameters(state) != (1, 0, 1, 1)
    if distorted or region is None:
        image = _distort(document, Image.frombytes("RGBA", size, document.pixel_bytes()), state)
        if region is not None:
            image = image.crop(region)
    else:
        image = Image.frombuffer("RGBA", size, document.pixel_bytes(), "raw", "RGBA", 0, 1).crop(region)
    if state.color_effect % COLOR_CYCLE or state.brightness_effect or state.opacity_effect:
        if state.color_effect % COLOR_CYCLE:
            alpha = image.getchannel("A")
            shift = state.color_effect % COLOR_CYCLE * 255 / COLOR_CYCLE
            hue = [int(channel + shift + 0.5) % 255 for channel in range(256)]
            hsv = image.convert("HSV") if distorted else _hsv_image(document, image, region)
            image = hsv.point(hue + list(range(256)) * 2).convert("RGBA")
            image.putalpha(alpha)
        offset = state.brightness_effect * 255 / 100
        rgb = [max(0, min(255, int(channel + offset + 0.5))) for channel in range(256)]
        alpha = [int(channel * (100 - state.opacity_effect) / 100 + 0.5) for channel in range(256)]
        image = image.point(rgb * 3 + alpha)
    if state.rotation % 360:
        image = image.rotate(-state.rotation, resample=Image.Resampling.NEAREST, expand=expand_rotation)
    return image


def render_graphics(document, state):
    if _unchanged(state) and state.rotation % 360 == 0:
        return document
    return PixelDocument(document.width, document.height, graphics_image(document, state).tobytes())
