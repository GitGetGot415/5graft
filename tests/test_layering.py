"""Scripted layers share one evaluated order across the stage and timeline."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QLabel

from fivegraft.animation import Sprite
from fivegraft.block_registry import BLOCKS, GET_PROPERTIES, PALETTE_KINDS, palette_label
from fivegraft.code import Block, CodeStack, EventHat, Program, make_block as b, new_id, locate_node
from fivegraft.block_inputs import ReferenceInput
from fivegraft.block_items import full_preview_parts
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator
from fivegraft.timeline_ui import LayerKeyframe
from fivegraft.values import rounded
from fivegraft.easing import eased_progress
from test_code_ui import window, flush, reset


def script(*commands, tick=0):
    return CodeStack(new_id(), event=EventHat(new_id(), tick), commands=list(commands))


def install(sprite, *stacks):
    sprite.program = Program(list(stacks), [stack.id for stack in stacks])


def project_with_layers():
    project = Project.create(width=1, height=1)
    project.set_duration_ticks(20)
    project.active_track.sprite.resize_canvas(1, 1)
    colors = [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)]
    for name in ("Middle", "Front"):
        project.add_visual_track(SpriteTrack(new_id(), name, Sprite(new_id(), name, 1, 1)))
    for track, color in zip(project.visual_tracks, colors):
        track.sprite.active_costume.drawing.set_pixel(0, 0, color)
    return project, [track.sprite for track in project.visual_tracks], colors


def test_initial_layers_follow_rows_in_static_and_interpreted_playback():
    project, sprites, colors = project_with_layers()
    assert [project.state_at(s, 0).layer for s in sprites] == [1, 2, 3]
    reference = ProjectEvaluator(project, reference=True).evaluate(0)
    assert [reference.sprites[s.id].layer for s in sprites] == [1, 2, 3]
    assert project.composite(0).pixel(0, 0) == colors[2]
    evaluator = project.evaluator()
    execution_order = list(project.execution_order)
    project.move_track(project.visual_tracks[0].id, 0)
    assert project.evaluator() is not evaluator
    assert [project.state_at(s, 0).layer for s in sprites] == [3, 1, 2]
    assert project.composite(0).pixel(0, 0) == colors[0]
    assert project.execution_order == execution_order


def test_layer_changes_hold_across_keyframes_save_scrub_and_export(tmp_path):
    project, (back, middle, front), colors = project_with_layers()
    install(back, script(b("layering", value=4.5), tick=4),
            script(b("layering", mode="change", value=-7), tick=9))
    row_order = list(project.timeline_order)
    expected = [colors[2]] * 4 + [colors[0]] * 5 + [colors[2]] * 11
    evaluator = project.evaluator()
    for tick in (19, 0, 8, 4, 3, 9, 2, 19):
        assert project.composite(tick).pixel(0, 0) == expected[tick]
        assert evaluator.evaluate(tick).sprites == project.evaluator(fresh=True).evaluate(tick).sprites
    assert [drawing.pixel(0, 0) for drawing in project.render_ticks(range(20))] == expected
    assert project.layer_keyframes()[back.id] == [(4, 1, 5), (9, 5, -2)]
    assert project.layer_keyframes()[middle.id] == project.layer_keyframes()[front.id] == []
    assert project.timeline_data()[back.id][0] == [(0, 20, back.active_costume_id, True)]
    assert project.timeline_order == row_order
    assert len(project.visual_tracks) == 3
    path = tmp_path / "Layers.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert [drawing.pixel(0, 0) for drawing in loaded.render_ticks(range(20))] == expected
    assert loaded.layer_keyframes() == project.layer_keyframes()


@pytest.mark.parametrize("target, curve, easing", [(5, "linear", "in out"), (-3.5, "linear", "in"),
                                                    (5.4, "quad", "out"), (5, "back", "out")])
def test_layer_tweens_round_every_tick_and_report_actual_layer(target, curve, easing):
    project, (sprite, other, _), _colors = project_with_layers()
    install(sprite, script(b("layering", mode="tween", value=target, ticks=8, curve=curve, easing=easing),
                           b("set_y", value=99)))
    loop = b("forever")
    loop.bodies["body"] = [b("set_x", value=b("get", property="layer", sprite_id=sprite.id))]
    install(other, script(loop))
    expected = [rounded(1 + (target - 1) * eased_progress(t / 8, curve, easing)) for t in range(8)]
    expected += [rounded(target)] * 12
    for tick in (0, 4, 8, 2, 19, 7, 1):
        states = project.evaluator().evaluate(tick).sprites
        assert states[sprite.id].layer == states[other.id].x == expected[tick]
        assert type(states[sprite.id].layer) is int
        assert states[sprite.id].y == (99 if tick >= 8 else 0)
    keyframes = [(tick, expected[tick - 1], expected[tick]) for tick in range(1, 20)
                 if expected[tick] != expected[tick - 1]]
    assert project.layer_keyframes()[sprite.id] == keyframes


def test_later_layer_write_cancels_tween_but_preserves_wait_and_ties():
    project, (back, _middle, front), colors = project_with_layers()
    install(back, script(b("layering", mode="tween", value=5, ticks=8), b("set_y", value=10)),
            script(b("layering", value=3), tick=3))
    for tick in (2, 3, 7, 1, 8):
        state = project.state_at(back, tick)
        assert state.layer == ([1, 2, 2][tick] if tick < 3 else 3)
        assert state.y == (10 if tick >= 8 else 0)
    # Equal layer values use the original row order, so Front remains in front.
    assert project.composite(7).pixel(0, 0) == colors[2]
    assert project.state_at(front, 7).layer == 3


def test_zero_duration_fractional_negative_and_dynamic_layer_inputs():
    project, (sprite, _middle, _front), _colors = project_with_layers()
    install(sprite, script(b("layering", mode=b("join", value_0="s", value_1="et"), value=-1.5),
                           b("layering", mode="change", value=b("get", property="layer")),
                           b("layering", mode="tween", value=-3.5, ticks=0),
                           b("set_x", value=b("get", property="layer"))))
    state = project.state_at(sprite, 0)
    assert state.layer == state.x == -4
    assert project.layer_keyframes()[sprite.id] == [(0, 1, -4)]


def test_layer_tween_replays_from_checkpoints():
    project, (sprite, observer, _front), _colors = project_with_layers()
    project.set_duration_ticks(300)
    install(sprite, script(b("layering", mode="tween", value=5, ticks=260)))
    loop = b("forever")
    loop.bodies["body"] = [b("set_x", value=b("get", property="layer", sprite_id=sprite.id))]
    install(observer, script(loop))
    evaluator = project.evaluator()
    states = [evaluator.evaluate(tick).sprites for tick in range(300)]
    assert evaluator.checkpoints
    for tick in (299, 140, 0, 255, 130, 3, 299):
        assert evaluator.evaluate(tick).sprites == states[tick]
        assert project.evaluator(fresh=True).evaluate(tick).sprites == states[tick]


def test_layer_tween_defaults_when_optional_controls_are_omitted():
    project, (sprite, _middle, _front), _colors = project_with_layers()
    project.set_duration_ticks(121)
    install(sprite, script(Block(new_id(), "layering", {"mode": "tween", "value": 5})))
    project.validate()
    assert [project.state_at(sprite, tick).layer for tick in (0, 60, 120)] == [1, 3, 5]


def test_layering_palette_workspace_and_reporter_dropdown(window):
    reset(window)
    editor = window.code_panel
    assert [kind for kind in PALETTE_KINDS if BLOCKS[kind].category == "Animation"] == [
        "go_to", "rotation", "switch_costume", "graphics", "layering"]
    assert palette_label("layering") == "layering"
    assert "layering" in editor.palette_blocks
    assert full_preview_parts("layering") == [("label", "layer"), ("input", "position_mode"),
                                              ("label", "to"), ("input", "number")]
    node = b("layering", value=-2.5, ticks=8)
    reporter = b("get", property="layer")
    stack = script(node, b("set_x", value=reporter))
    editor.commit(Program([stack], [stack.id]))
    flush()

    def controls():
        header = editor.items[node.id].header
        return [label.text() for label in header.findChildren(QLabel)], next(
            combo for combo in header.findChildren(ReferenceInput) if combo.input_name == "mode")

    assert controls()[0] == ["layer", "to"]
    assert [controls()[1].itemText(i) for i in range(controls()[1].count())] == ["set", "change", "tween"]
    for mode, labels in [("change", ["layer", "by"]),
                         ("tween", ["layer", "to", "ticks", "type", "easing"]),
                         ("set", ["layer", "to"])]:
        combo = controls()[1]
        combo.setCurrentIndex(combo.findData(mode))
        combo.activated.emit(combo.currentIndex())
        flush()
        assert controls()[0] == labels
    assert locate_node(editor.program, node.id)[3].inputs["ticks"] == 8
    combo = next(widget for sid, spec, widget in editor.sockets if sid == reporter.id and spec.name == "property")
    assert [combo.itemText(i) for i in range(combo.count())] == list(GET_PROPERTIES)
    assert list(GET_PROPERTIES)[1:4] == ["y position", "costume name", "layer"]


def test_layer_keyframe_ui_keeps_one_row_and_seeks_using_runtime_order(window):
    window.timeline.timeline_section.set_expanded(True)
    project, (back, _middle, _front), _colors = project_with_layers()
    install(back, script(b("layering", value=5), tick=4))
    window.project = project
    window.document = project.active_document
    window.canvas.set_document(window.document)
    window._play_tick = 0
    window._refresh_sprite_ui()
    flush()
    assert len([lane for lane in window.timeline._timeline_lanes if not lane.ruler]) == 3
    keyframes = window.timeline.track_scroll.findChildren(LayerKeyframe)
    assert len(keyframes) == 1
    marker = keyframes[0]
    assert marker.parentWidget().accessibleName() == f"Code output for {project.visual_tracks[0].name}"
    assert (marker.tick, marker.before, marker.after) == (4, 1, 5)
    assert marker.isVisible()
    assert "layer 1 to 5 at tick 4" in marker.accessibleName()
    marker.click()
    flush()
    assert window._play_tick == 4
    assert project.active_track.sprite.id == back.id
    # Picking the overlap now selects the sprite drawn on top, even though its row stays at the bottom.
    assert window._pick_stage_sprite(0, 0)
    assert project.active_track.sprite.id == back.id
    window._finish_stage_move(False)
    window.seek(3)
    assert window._pick_stage_sprite(0, 0)
    assert project.active_track.sprite.id != back.id
    window._finish_stage_move(False)
    for appearance, accent in [("Dark", "#12AB34"), ("Light", "#3456EF"), ("Custom", "#AABBCC80")]:
        window.settings.appearance = appearance
        window.settings.custom_primary = accent
        window._apply_appearance()
        window._refresh_sprite_ui()
        flush()
        marker = window.timeline.track_scroll.findChildren(LayerKeyframe)[0]
        image = marker.grab().toImage()
        assert not image.isNull()
        displayed_accent = window.theme.accent
        if len(displayed_accent) == 7:
            assert image.pixelColor(6, 6).getRgb()[:3] == tuple(
                int(displayed_accent[i:i + 2], 16) for i in (1, 3, 5))
        assert marker.isVisible()
        assert len([lane for lane in window.timeline._timeline_lanes if not lane.ruler]) == 3
    # Zooming out merges coincident screen columns, while zooming in reveals both changes again.
    install(back, script(b("layering", value=5), tick=4), script(b("layering", value=1), tick=5))
    project.set_duration_ticks(1_000_000)
    window.timeline.timeline_zoom.setValue(4)
    window._refresh_sprite_ui()
    flush()
    assert len(window.timeline.track_scroll.findChildren(LayerKeyframe)) == 2
    window.timeline.timeline_zoom.setValue(1)
    flush()
    assert len(window.timeline.track_scroll.findChildren(LayerKeyframe)) == 1
    window.timeline.timeline_zoom.setValue(4)
    flush()
    assert len(window.timeline.track_scroll.findChildren(LayerKeyframe)) == 2
