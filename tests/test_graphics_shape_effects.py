"""Exact RGBA sampling and shared runtime behavior for sprite distortions."""

from dataclasses import replace
from unittest.mock import patch

from PIL import Image
import pytest

from fivegraft.animation import Sprite, new_id
from fivegraft.block_registry import GRAPHICS_EFFECTS, GET_PROPERTIES, INPUT_CHOICES
from fivegraft.code import SpriteState, make_block as b
from fivegraft.graphics import graphics_image, render_graphics
from fivegraft.model import PixelDocument
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator, pixel_position
from fivegraft.media_io import save_mp4
from test_sound_runtime import add_stack


SHAPE_EFFECTS = ("fisheye", "whirl", "pixelate", "mosaic")


def pattern(width=8, height=8):
    return PixelDocument(width, height, bytes(channel for y in range(height) for x in range(width)
        for channel in (x * 23 % 256, y * 31 % 256, (x + y) * 13 % 256, (x * 17 + y * 19) % 256)))


def shape_project():
    project = Project.create(width=8, height=8)
    project.set_duration_ticks(12)
    sprite = project.active_track.sprite
    sprite.resize_canvas(8, 8)
    sprite.active_costume.drawing = pattern()
    return project, sprite


def test_effect_and_reporter_choices_have_the_requested_order():
    expected = ("color", "fisheye", "whirl", "pixelate", "mosaic", "brightness", "opacity")
    assert GRAPHICS_EFFECTS == INPUT_CHOICES["graphics_effect"] == expected
    assert GET_PROPERTIES == ("x position", "y position", "costume name", "layer", *expected)


@pytest.mark.parametrize("effect, amount, source", [("fisheye", 100, (4, 3)), ("fisheye", -50, (6, 3)),
                                                  ("whirl", 90, (5, 4)), ("whirl", -90, (4, 2))])
def test_radial_effects_sample_known_pixels_and_preserve_corners(effect, amount, source):
    document = pattern()
    original = document.pixel_bytes()
    state = SpriteState(0, 0, **{effect + "_effect": amount})
    result = render_graphics(document, state)
    assert result.pixel(5, 3) == document.pixel(*source)
    assert result.pixel(0, 0) == document.pixel(0, 0)
    assert result.pixel_bytes() != original
    assert document.pixel_bytes() == original


@pytest.mark.parametrize("amount", [20, -20])
def test_pixelate_produces_two_pixel_blocks_with_exact_rgba(amount):
    document = pattern()
    result = render_graphics(document, SpriteState(0, 0, pixelate_effect=amount))
    for y in range(8):
        for x in range(8):
            assert result.pixel(x, y) == document.pixel(x // 2 * 2 + 1, y // 2 * 2 + 1)


@pytest.mark.parametrize("amount", [10, -10])
def test_mosaic_repeats_the_costume_twice_on_each_axis(amount):
    document = pattern()
    result = render_graphics(document, SpriteState(0, 0, mosaic_effect=amount))
    for y in range(8):
        for x in range(8):
            assert result.pixel(x, y) == document.pixel(x % 4 * 2 + 1, y % 4 * 2 + 1)


@pytest.mark.parametrize("width,height", [(1, 1), (1, 7), (9, 1), (9, 5)])
@pytest.mark.parametrize("effect", SHAPE_EFFECTS)
def test_shape_effects_handle_single_pixels_and_non_square_costumes(width, height, effect):
    document = pattern(width, height)
    original = document.pixel_bytes()
    assert render_graphics(document, SpriteState(0, 0)) is document
    result = render_graphics(document, SpriteState(0, 0, **{effect + "_effect": -100}))
    assert (result.width, result.height) == (width, height)
    palette = {original[i:i + 4] for i in range(0, len(original), 4)}
    assert all(result.pixel_bytes()[i:i + 4] in palette for i in range(0, len(original), 4))
    assert document.pixel_bytes() == original
    if effect in ("fisheye", "whirl"):
        assert result.pixel(width // 2, height // 2) == document.pixel(width // 2, height // 2)


@pytest.mark.parametrize("effect", SHAPE_EFFECTS)
def test_shape_values_get_from_other_sprite_set_change_tween_reset_and_save(effect, tmp_path):
    project, sprite = shape_project()
    original = sprite.active_costume.drawing.pixel_bytes()
    observer = Sprite(new_id(), "Observer", 1, 1)
    project.add_visual_track(SpriteTrack(new_id(), observer.name, observer))
    add_stack(sprite, b("graphics", effect=effect, value=10.5), b("wait", ticks=2),
              b("graphics", mode="change", effect=effect, value=-3.25), b("wait", ticks=2),
              b("graphics", mode="tween", effect=effect, value=20.5, ticks=4), b("set_y", value=1))
    add_stack(sprite, b("graphics", mode="reset"), tick=10)
    loop = b("forever")
    loop.bodies["body"] = [b("set_x", value=b("get", property=effect, sprite_id=sprite.id)),
                           b("set_y", value=b("get", property=effect))]
    add_stack(observer, loop)
    evaluator = project.evaluator()
    for tick in (0, 3, 6, 8, 10, 5, 0, 9):
        states = evaluator.evaluate(tick).sprites
        expected = (10.5 if tick < 2 else 7.25 if tick <= 4 else
                    7.25 + (20.5 - 7.25) * (tick - 4) / 4 if tick < 8 else 20.5 if tick < 10 else 0)
        assert getattr(states[sprite.id], effect + "_effect") == states[observer.id].x == expected
        assert getattr(states[observer.id], effect + "_effect") == states[observer.id].y == 0
        assert states[sprite.id].y == (1 if tick >= 8 else 0)
        assert states == ProjectEvaluator(project, reference=True).evaluate(tick).sprites
    assert sprite.active_costume.drawing.pixel_bytes() == original
    path = tmp_path / f"{effect}.5graft"
    save_project(path, project)
    loaded = load_project(path)
    for tick in (0, 3, 6, 8, 10):
        assert loaded.evaluator().evaluate(tick).sprites == project.evaluator().evaluate(tick).sprites


def test_reset_cancels_all_effect_tweens_and_later_write_cancels_only_one():
    project, sprite = shape_project()
    for effect in GRAPHICS_EFFECTS:
        add_stack(sprite, b("graphics", mode="tween", effect=effect, value=80, ticks=8))
    add_stack(sprite, b("graphics", mode="change", effect="fisheye", value=5), tick=4)
    state = project.state_at(sprite, 6)
    assert state.fisheye_effect == 45
    assert all(getattr(state, effect + "_effect") == 60 for effect in GRAPHICS_EFFECTS if effect != "fisheye")
    add_stack(sprite, b("graphics", mode="reset"), tick=7)
    for tick in (7, 8, 11):
        state = project.state_at(sprite, tick)
        assert all(getattr(state, effect + "_effect") == 0 for effect in GRAPHICS_EFFECTS)


@pytest.mark.parametrize("effect, amount", [("fisheye", 100), ("whirl", 180), ("pixelate", 40), ("mosaic", 20)])
def test_shape_tween_preview_exports_and_save_share_exact_frames(effect, amount, monkeypatch, tmp_path):
    project, sprite = shape_project()
    add_stack(sprite, b("graphics", mode="tween", effect=effect, value=amount, ticks=8))
    stage = [project.composite(tick).pixel_bytes() for tick in range(12)]
    local = [drawing.pixel_bytes() for drawing in project.render_sprite_ticks(sprite, range(12))]
    assert stage[0] != stage[8]
    for name, source, expected in [("timeline", None, stage), ("sprite", sprite, local)]:
        frames = []
        monkeypatch.setattr("fivegraft.media_io._save_mp4_frames",
            lambda path, width, height, fps, count, drawings, *args, **kwargs:
                frames.extend(drawing.pixel_bytes() for drawing in drawings))
        save_mp4(tmp_path / f"{name}.mp4", project, source)
        assert frames == expected
    path = tmp_path / "shapes.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert [loaded.composite(tick).pixel_bytes() for tick in range(12)] == stage
    spans, markers = project.timeline_data()[sprite.id]
    assert spans == [(0, 12, sprite.active_costume_id, True)]
    assert markers == list(range(9))


def test_distortion_cache_tracks_painting_and_does_not_expose_cached_images():
    document = pattern()
    state = SpriteState(0, 0, pixelate_effect=20)
    image = graphics_image(document, state)
    image.putpixel((0, 0), (1, 2, 3, 4))
    assert graphics_image(document, state).getpixel((0, 0)) == document.pixel(1, 1)
    document.set_pixel(1, 1, (77, 88, 99, 123))
    assert graphics_image(document, replace(state, brightness_effect=10)).getpixel((0, 0)) == (103, 114, 125, 123)
    assert graphics_image(document, state).getpixel((0, 0)) == (77, 88, 99, 123)


def test_shape_effects_combine_before_color_adjustments_and_rotation():
    document = pattern()
    state = SpriteState(0, 0, fisheye_effect=100, whirl_effect=90)
    assert render_graphics(document, state).pixel(5, 3) == document.pixel(4, 4)
    state = SpriteState(0, 0, fisheye_effect=100, brightness_effect=10, opacity_effect=50, rotation=90)
    assert render_graphics(document, state).pixel(4, 5) == (118, 119, 117, 63)


@pytest.mark.parametrize("effect", SHAPE_EFFECTS)
@pytest.mark.parametrize("amount", [1e308, -1e308])
def test_extreme_finite_effects_remain_renderable(effect, amount):
    document = pattern()
    state = SpriteState(0, 0, **{effect + "_effect": amount})
    assert len(render_graphics(document, state).pixel_bytes()) == 8 * 8 * 4


def test_distortion_cache_keeps_a_bounded_raster_budget(monkeypatch):
    import fivegraft.graphics as graphics
    monkeypatch.setattr(graphics, "MAX_SHAPE_CACHE_BYTES", 512)
    graphics._shape_cache.clear()
    documents = [pattern() for _ in range(5)]
    try:
        for document in documents:
            graphics_image(document, SpriteState(0, 0, whirl_effect=90))
        assert sum(image.width * image.height * 4 for image in graphics._shape_cache.values()) <= 512
        # A raster larger than the budget is rendered without being retained.
        large = pattern(16, 16)
        graphics_image(large, SpriteState(0, 0, fisheye_effect=100))
        assert all(key[0]() is not large for key in graphics._shape_cache)
    finally:
        graphics._shape_cache.clear()


@pytest.mark.parametrize("effects", [
    {}, {"color_effect": 70}, {"brightness_effect": -35, "opacity_effect": 40},
    {"color_effect": 200, "brightness_effect": 20}, {"whirl_effect": 90, "color_effect": 30},
    {"pixelate_effect": 25, "opacity_effect": 60}, {"mosaic_effect": 15, "color_effect": 128},
])
def test_rendering_a_region_matches_cropping_the_full_render(effects):
    document = pattern(13, 9)
    state = SpriteState(0, 0, **effects)
    full = graphics_image(document, state)
    for region in ((0, 0, 13, 9), (2, 1, 11, 8), (12, 8, 13, 9), (0, 4, 5, 5)):
        assert graphics_image(document, state, region=region).tobytes() == full.crop(region).tobytes()
    with pytest.raises(ValueError):
        graphics_image(document, replace(state, rotation=30), region=(0, 0, 2, 2))


def test_color_conversion_cache_follows_painting_and_restored_documents():
    from copy import deepcopy
    import fivegraft.graphics as graphics
    graphics._hsv_cache.clear()
    try:
        document = pattern()
        state = SpriteState(0, 0, color_effect=90)
        first = graphics_image(document, state).tobytes()
        assert len(graphics._hsv_cache) == 1
        assert graphics_image(document, state).tobytes() == first
        assert len(graphics._hsv_cache) == 1
        restored = deepcopy(document)
        document.set_pixel(3, 3, (250, 10, 10, 255))
        edited = graphics_image(document, state)
        expected = graphics_image(PixelDocument(8, 8, document.pixel_bytes()), state)
        assert edited.tobytes() == expected.tobytes() != first
        assert graphics_image(restored, state).tobytes() == first
    finally:
        graphics._hsv_cache.clear()


def test_composite_crops_unrotated_sprites_to_the_stage_before_effects():
    project = Project.create(width=6, height=5, sprite_width=8, sprite_height=8)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing = pattern()
    add_stack(sprite, b("go_to", mode="set", x=-3, y=-2), b("graphics", mode="set", effect="color", value=50))
    project.set_duration_ticks(2)
    state = project.state_at(sprite, 0)
    x, y = pixel_position(state)
    assert x < 0 and y < 0
    # Reference: render the whole costume, then keep the part on the stage.
    full = graphics_image(sprite.active_costume.drawing, state)
    box = (-x, -y, min(8, 6 - x), min(8, 5 - y))
    expected = Image.new("RGBA", (6, 5))
    expected.alpha_composite(full.crop(box), (0, 0))
    with patch("fivegraft.project.graphics_image", wraps=graphics_image) as render:
        composite = project.composite(0)
    assert render.call_args.kwargs["region"] == box
    assert composite.pixel_bytes() == expected.tobytes()
    left, top, right, bottom = expected.getchannel("A").getbbox()
    assert project.visible_bounds() == (left, top, right - 1, bottom - 1)


def test_shape_effects_update_composite_bounds_and_timeline_markers():
    project, sprite = shape_project()
    document = PixelDocument(8, 8)
    document.set_pixel(1, 1, (50, 60, 70, 255))
    sprite.active_costume.drawing = document
    add_stack(sprite, b("graphics", effect="mosaic", value=10), tick=3)
    add_stack(sprite, b("graphics", mode="reset"), tick=5)
    assert project.composite(3).pixel(4, 4) == (50, 60, 70, 255)
    assert project.composite(2).pixel(4, 4) == (0, 0, 0, 0)
    assert project.visible_bounds() == (0, 0, 4, 4)
    assert project.timeline_data()[sprite.id][1] == [0, 3, 5]
