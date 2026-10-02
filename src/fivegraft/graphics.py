"""Display-only sprite graphics effects, shared by preview and export."""

from collections import OrderedDict
import math
import weakref

from PIL import Image

from .model import PixelDocument

COLOR_CYCLE = 256
MAX_SHAPE_CACHE_BYTES = 16 * 1024 * 1024
_shape_cache = OrderedDict()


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


def _distort(document, image, state):
    parameters = _shape_parameters(state)
    if parameters == (1, 0, 1, 1):
        return image
    key = (weakref.ref(document), document.revision, parameters)
    if key in _shape_cache:
        _shape_cache.move_to_end(key)
        return _shape_cache[key].copy()
    result = _shape_image(image, parameters)
    size = document.width * document.height * 4
    if size <= MAX_SHAPE_CACHE_BYTES:
        for old in list(_shape_cache):
            if old[0]() is None:
                del _shape_cache[old]
        while _shape_cache and (len(_shape_cache) >= 8 or size + sum(
                cached.width * cached.height * 4 for cached in _shape_cache.values()) > MAX_SHAPE_CACHE_BYTES):
            _shape_cache.popitem(last=False)
        _shape_cache[key] = result.copy()
    return result


def graphics_image(document, state, *, expand_rotation=False):
    image = Image.frombytes("RGBA", (document.width, document.height), document.pixel_bytes())
    image = _distort(document, image, state)
    if state.color_effect % COLOR_CYCLE or state.brightness_effect or state.opacity_effect:
        if state.color_effect % COLOR_CYCLE:
            alpha = image.getchannel("A")
            shift = state.color_effect % COLOR_CYCLE * 255 / COLOR_CYCLE
            hue = [int(channel + shift + 0.5) % 255 for channel in range(256)]
            image = image.convert("HSV").point(hue + list(range(256)) * 2).convert("RGBA")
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
