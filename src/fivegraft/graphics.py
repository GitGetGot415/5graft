"""Display-only sprite graphics effects, shared by preview and export."""

from PIL import Image

from .model import PixelDocument

COLOR_CYCLE = 256


def _unchanged(state):
    return state.color_effect % COLOR_CYCLE == 0 and state.opacity_effect == 0 and state.brightness_effect == 0


def graphics_image(document, state):
    image = Image.frombytes("RGBA", (document.width, document.height), document.pixel_bytes())
    if _unchanged(state):
        return image
    if state.color_effect % COLOR_CYCLE:
        alpha = image.getchannel("A")
        shift = state.color_effect % COLOR_CYCLE * 255 / COLOR_CYCLE
        hue = [int(channel + shift + 0.5) % 255 for channel in range(256)]
        image = image.convert("HSV").point(hue + list(range(256)) * 2).convert("RGBA")
        image.putalpha(alpha)
    offset = state.brightness_effect * 255 / 100
    rgb = [max(0, min(255, int(channel + offset + 0.5))) for channel in range(256)]
    alpha = [int(channel * (100 - state.opacity_effect) / 100 + 0.5) for channel in range(256)]
    return image.point(rgb * 3 + alpha)


def render_graphics(document, state):
    if _unchanged(state):
        return document
    return PixelDocument(document.width, document.height, graphics_image(document, state).tobytes())
