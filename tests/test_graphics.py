import pytest

from fivegraft.animation import Sprite, new_id
from fivegraft.code import make_block
from fivegraft.media_io import MediaError, load_mp4, save_mp4
from fivegraft.model import PixelDocument
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator, RuntimeDiagnostic
from fivegraft.easing import eased_progress
from fivegraft.timeline_export import save_timeline_mp4
from script_helpers import script_costumes
from test_sound_runtime import add_stack


def graphics_project():
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(12)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing = PixelDocument(2, 2, bytes((20, 100, 240, 128)) * 4)
    script_costumes(sprite)
    return project, sprite


@pytest.mark.parametrize("amount, expected", [(256 / 3, (0, 255, 0)),
                                             (-256 / 3, (0, 0, 255)),
                                             (256, (255, 0, 0)), (-256, (255, 0, 0)),
                                             (1792, (255, 0, 0))])
def test_color_rotates_hue_without_changing_brightness_or_alpha(amount, expected):
    project, sprite = graphics_project()
    sprite.active_costume.drawing = PixelDocument(2, 2, bytes((255, 0, 0, 128)) * 4)
    add_stack(sprite, make_block("graphics", value=amount))
    result = sprite.render_local(0).pixel(0, 0)
    assert result == (*expected, 128)
    assert max(result[:3]) == 255
    assert sprite.active_costume.drawing.pixel(0, 0) == (255, 0, 0, 128)
    sprite.active_costume.drawing.set_pixel(0, 0, (90, 90, 90, 255))
    assert sprite.render_local(0).pixel(0, 0) == (90, 90, 90, 255)


@pytest.mark.parametrize("amount, expected", [(64, (128, 255, 0)), (128, (0, 255, 255)),
                                             (192, (128, 0, 255))])
def test_color_uses_a_256_step_cycle(amount, expected):
    project, sprite = graphics_project()
    sprite.active_costume.drawing = PixelDocument(2, 2, bytes((255, 0, 0, 128)) * 4)
    add_stack(sprite, make_block("graphics", mode="change", value=amount))
    actual = sprite.render_local(0).pixel(0, 0)
    assert all(abs(channel - target) <= 3 for channel, target in zip(actual[:3], expected))
    assert actual[3] == 128


def test_positive_opacity_changes_increase_transparency_and_reset_restores_alpha():
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", mode="change", effect="opacity", value=25))
    add_stack(sprite, make_block("graphics", mode="change", effect="opacity", value=25), tick=1)
    add_stack(sprite, make_block("graphics", mode="change", effect="opacity", value=-10), tick=2)
    add_stack(sprite, make_block("graphics", mode="reset"), tick=3)
    assert [sprite.render_local(tick).pixel(0, 0)[3] for tick in range(4)] == [96, 64, 77, 128]


@pytest.mark.parametrize("amount, expected", [(-100, (0, 0, 0)), (-20, (0, 49, 189)),
                                             (0, (20, 100, 240)), (20, (71, 151, 255)),
                                             (100, (255, 255, 255))])
def test_brightness_changes_lightness_without_changing_alpha(amount, expected):
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", effect="brightness", value=amount))
    assert sprite.render_local(0).pixel(0, 0) == (*expected, 128)


def test_graphics_set_change_reset_and_random_seek_preserve_pixels_and_sprite_state(tmp_path):
    project, sprite = graphics_project()
    original = sprite.active_costume.drawing.pixel_bytes()
    add_stack(sprite, make_block("graphics", effect="brightness", value=20.5),
              make_block("graphics", value=256),
              make_block("graphics", effect="opacity", value=50), tick=2)
    add_stack(sprite, make_block("graphics", mode="change", effect="brightness", value=-30.5),
              make_block("graphics", mode="change", effect="opacity", value=25), tick=4)
    add_stack(sprite, make_block("graphics", mode="reset"), tick=6)
    add_stack(sprite, make_block("graphics", effect="brightness", value=make_block("add", a=5, b=10)), tick=8)
    evaluator = ProjectEvaluator(project)
    for tick in (5, 0, 8, 2, 6, 4):
        state = evaluator.evaluate(tick).sprites[sprite.id]
        assert state == ProjectEvaluator(project, reference=True).evaluate(tick).sprites[sprite.id]
        expected = ((0, 0, 0) if tick < 2 or 6 <= tick < 8 else
                    (256, 20.5, 50) if tick < 4 else (256, -10, 75) if tick < 6 else (0, 15, 0))
        assert (state.color_effect, state.brightness_effect, state.opacity_effect) == expected
        assert (state.x, state.y, state.costume_id, state.visible) == (0, 0, sprite.active_costume_id, True)
    assert sprite.render_local(2).pixel(0, 0) == (72, 152, 255, 64)
    assert sprite.render_local(4).pixel(0, 0) == (0, 75, 215, 32)
    assert sprite.render_local(6).pixel_bytes() == original
    assert sprite.active_costume.drawing.pixel_bytes() == original
    path = tmp_path / "graphics.5graft"
    save_project(path, project)
    loaded = load_project(path)
    for tick in (2, 4, 6, 8):
        assert loaded.state_at(loaded.active_track.sprite, tick) == project.state_at(sprite, tick)


@pytest.mark.parametrize("amount, expected", [(-200, 0), (150, 100), (37.5, 37.5)])
def test_opacity_clamps_and_change_uses_current_opacity(amount, expected):
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", effect="opacity", value=amount))
    assert project.state_at(sprite, 0).opacity_effect == expected
    add_stack(sprite, make_block("graphics", mode="change", effect="opacity", value=-10), tick=1)
    assert project.state_at(sprite, 1).opacity_effect == max(0, expected - 10)


def test_brightness_clamps_output_channels_and_effects_belong_to_each_sprite():
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", effect="brightness", value=-1000))
    add_stack(sprite, make_block("graphics", mode="change", effect="brightness", value=900), tick=2)
    other = Sprite(new_id(), "Other", 2, 2)
    other.active_costume.drawing = PixelDocument(2, 2, bytes((80, 90, 100, 255)) * 4)
    script_costumes(other)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other))
    assert sprite.render_local(0).pixel(0, 0) == (0, 0, 0, 128)
    assert sprite.render_local(2).pixel(0, 0) == (255, 255, 255, 128)
    assert project.state_at(other, 0).brightness_effect == 0
    assert project.composite(0).pixel(0, 0) == (80, 90, 100, 255)
    assert other.render_local(0).pixel(0, 0) == (80, 90, 100, 255)


def test_graphics_survive_costume_switches_and_hide_show():
    project, sprite = graphics_project()
    second = sprite.add_costume(PixelDocument(2, 2, bytes((50, 70, 90, 255)) * 4))
    add_stack(sprite, make_block("graphics", effect="brightness", value=10),
              make_block("graphics", effect="opacity", value=50))
    add_stack(sprite, make_block("graphics", mode="hide"),
              make_block("switch_costume", costume_id=second.id), tick=2)
    add_stack(sprite, make_block("graphics", mode="show"), tick=3)
    assert sprite.render_local(2).pixel(0, 0)[3] == 0
    assert sprite.render_local(3).pixel(0, 0) == (76, 96, 116, 128)
    assert sprite.costumes[0].drawing.pixel(0, 0) == (20, 100, 240, 128)
    assert second.drawing.pixel(0, 0) == (50, 70, 90, 255)


def test_effect_compositing_markers_bounds_and_time_trim_respect_full_transparency(tmp_path):
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", effect="opacity", value=100))
    add_stack(sprite, make_block("graphics", effect="opacity", value=50), tick=3)
    add_stack(sprite, make_block("graphics", effect="opacity", value=100), tick=7)
    assert project.composite(0).pixel(0, 0)[3] == 0
    assert project.composite(3).pixel(0, 0) == (20, 100, 240, 64)
    spans, markers = project.timeline_data()[sprite.id]
    assert [span[:2] for span in spans] == [(0, 12)]
    assert markers == [0, 3, 7]
    frames = list(project.render_sprite_ticks(sprite, range(8)))
    assert [frame.pixel(0, 0)[3] for frame in frames] == [0, 0, 0, 64, 64, 64, 64, 0]
    assert project.visible_bounds() == (0, 0, 1, 1)
    add_stack(sprite, make_block("graphics", effect="opacity", value=100), tick=3)
    assert project.visible_bounds() is None
    with pytest.raises(MediaError, match="never visible"):
        save_mp4(tmp_path / "invisible.mp4", sprite, project=project, trim_visible=True)


def test_graphics_reject_nonfinite_inputs_and_overflow():
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", value=1e308),
              make_block("graphics", mode="change", value=1e308))
    with pytest.raises(RuntimeDiagnostic, match="finite"):
        project.state_at(sprite, 0)


def test_sprite_and_timeline_mp4_include_all_graphics_effects(tmp_path):
    project, sprite = graphics_project()
    sprite.active_costume.drawing = PixelDocument(2, 2, bytes((255, 0, 0, 255)) * 4)
    add_stack(sprite, make_block("graphics", value=256 / 3),
              make_block("graphics", effect="brightness", value=-20),
              make_block("graphics", effect="opacity", value=50))
    for name in ("sprite", "timeline"):
        path = tmp_path / f"{name}.mp4"
        if name == "sprite":
            save_mp4(path, sprite, project=project)
        else:
            save_timeline_mp4(path, project)
        decoded, _ = load_mp4(path, sample_ticks=12)
        assert all(abs(actual - expected) < 8 for actual, expected in
                   zip(decoded.costumes[0].drawing.pixel(0, 0)[:3], (127, 229, 127)))


@pytest.mark.parametrize("effect, first, target", [("color", 32, 128), ("opacity", 10, 80), ("brightness", 20, -40)])
@pytest.mark.parametrize("curve", ["linear", "quad", "elastic"])
def test_graphics_glide_uses_current_value_easing_and_exact_completion(effect, first, target, curve):
    project, sprite = graphics_project()
    original = sprite.active_costume.drawing.pixel_bytes()
    add_stack(sprite, make_block("graphics", effect=effect, value=first), make_block("wait", ticks=2),
              make_block("graphics", mode="glide", effect=effect, value=target, ticks=8, curve=curve, easing="out"),
              make_block("set_x", value=9))
    evaluator = ProjectEvaluator(project)
    for tick in (0, 2, 6, 10, 3, 9, 10):
        state = evaluator.evaluate(tick).sprites[sprite.id]
        expected = (first if tick <= 2 else target if tick >= 10 else
                    first + (target - first) * eased_progress((tick - 2) / 8, curve, "out"))
        if effect == "opacity":
            expected = max(0, min(100, expected))
        elif effect == "brightness":
            expected = max(-100, min(100, expected))
        assert getattr(state, effect + "_effect") == pytest.approx(expected)
        assert state.x == (9 if tick >= 10 else 0)
        assert state == ProjectEvaluator(project, reference=True).evaluate(tick).sprites[sprite.id]
        assert sprite.active_costume.drawing.pixel_bytes() == original


@pytest.mark.parametrize("reset", [False, True])
def test_graphics_glides_are_independent_and_later_writes_cancel_interpolation(reset):
    project, sprite = graphics_project()
    for effect, amount in (("color", 128), ("brightness", 80), ("opacity", 80)):
        add_stack(sprite, make_block("graphics", mode="glide", effect=effect, value=amount, ticks=8),
                  make_block("change_x", value=1))
    add_stack(sprite, make_block("go_to", mode="glide", x=8, y=8, ticks=8))
    add_stack(sprite, make_block("graphics", mode="reset") if reset else
              make_block("graphics", mode="change", effect="opacity", value=10), tick=4)
    state = project.state_at(sprite, 6)
    assert (state.color_effect, state.brightness_effect, state.opacity_effect) == ((0, 0, 0) if reset else (96, 60, 50))
    assert (state.x, state.y) == (6, 6)
    state = project.state_at(sprite, 8)
    assert (state.color_effect, state.brightness_effect, state.opacity_effect) == ((0, 0, 0) if reset else (128, 80, 50))
    assert (state.x, state.y) == (11, 8)


def test_zero_graphics_glide_is_instantaneous_and_hidden_duration_is_ignored():
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", mode="glide", effect="opacity", value=200, ticks=0),
              make_block("graphics", mode="set", effect="brightness", value=200,
                         ticks=make_block("divide", a=1, b=0)),
              make_block("set_x", value=9))
    state = project.state_at(sprite, 0)
    assert (state.opacity_effect, state.brightness_effect, state.x) == (100, 100, 9)


def test_graphics_reset_ignores_inactive_reporters_and_continues_immediately():
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", effect="color", value=64),
              make_block("graphics", effect="opacity", value=80),
              make_block("graphics", effect="brightness", value=20))
    add_stack(sprite, make_block("graphics", mode="reset", effect="opacity",
                                 value=make_block("divide", a=1, b=0),
                                 ticks=make_block("divide", a=1, b=0)),
              make_block("set_x", value=9), tick=2)
    state = project.state_at(sprite, 2)
    assert (state.color_effect, state.opacity_effect, state.brightness_effect, state.x) == (0, 0, 0, 9)


def test_graphics_show_hide_ignore_inactive_inputs_and_preserve_effect_glides():
    project, sprite = graphics_project()
    add_stack(sprite, make_block("graphics", mode="glide", effect="opacity", value=80, ticks=8))
    for tick, mode in ((2, "hide"), (4, "show")):
        add_stack(sprite, make_block("graphics", mode=mode, effect="brightness",
                                     value=make_block("divide", a=1, b=0),
                                     ticks=make_block("divide", a=1, b=0)),
                  make_block("set_x", value=tick), tick=tick)
    evaluator = ProjectEvaluator(project)
    for tick in (0, 2, 4, 8, 3, 5):
        state = evaluator.evaluate(tick).sprites[sprite.id]
        assert state == ProjectEvaluator(project, reference=True).evaluate(tick).sprites[sprite.id]
        assert state.visible == (tick < 2 or tick >= 4)
        assert state.opacity_effect == tick * 10
        assert (state.x, state.y) == (0 if tick < 2 else 2 if tick < 4 else 4, 0)
        assert state.costume_id == sprite.active_costume_id
        assert (state.color_effect, state.brightness_effect) == (0, 0)


@pytest.mark.parametrize("effect", ["color", "opacity", "brightness"])
def test_graphics_glide_preview_and_export_share_frames_and_save(tmp_path, monkeypatch, effect):
    project, sprite = graphics_project()
    project.set_duration_ticks(9)
    add_stack(sprite, make_block("graphics", mode="glide", effect=effect, value=80, ticks=8))
    expected = [project.composite(tick).pixel_bytes() for tick in range(9)]
    assert expected[0] != expected[4] != expected[8]
    frames = []
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames",
                        lambda path, w, h, fps, count, drawings, *args, **kwargs:
                        frames.extend(d.pixel_bytes() for d in drawings))
    save_timeline_mp4(tmp_path / "graphics.mp4", project)
    assert frames == expected
    path = tmp_path / "graphics-glide.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert [loaded.composite(tick).pixel_bytes() for tick in range(9)] == expected
