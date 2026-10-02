import json
import zipfile

import pytest

from fivegraft.code import CodeStack, EventHat, Program, SpriteState, evaluate_sprite, make_block, new_id
from fivegraft.project import Project
from fivegraft.project_io import ProjectFormatError, load_project, save_project
from fivegraft.runtime import ProjectEvaluator


@pytest.mark.parametrize("dynamic", [False, True])
def test_first_costume_and_visibility_precede_code_in_both_evaluators(dynamic):
    project = Project.create(width=2, height=1)
    sprite = project.active_track.sprite
    first = sprite.active_costume_id
    sprite.add_costume()
    commands = [make_block("graphics", mode="show"), make_block("switch_costume", costume_id=first),
                make_block("go_to", x=4, y=-2)]
    if not dynamic:
        from fivegraft.code import Block
        commands = [Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0}), Block(new_id(), "switch_costume", {"costume_id": first}),
                    Block(new_id(), "set_x", {"value": 4}), Block(new_id(), "set_y", {"value": -2})]
    stack = CodeStack(new_id(), event=EventHat(new_id(), 5), commands=commands)
    sprite.program = Program([stack], [stack.id])
    for tick in (0, 5, 19, 4, 0):
        expected = SpriteState(0, 0, first, True) if tick < 5 else SpriteState(4, -2, first, True)
        assert evaluate_sprite(sprite, tick) == expected
        assert project.state_at(sprite, tick) == expected
        assert ProjectEvaluator(project, reference=True).evaluate(tick).sprites[sprite.id] == expected


def test_visible_first_costume_survives_save_and_duplication(tmp_path):
    project = Project.create(width=2, height=1)
    sprite = project.active_track.sprite
    duplicate = project.duplicate_sprite(project.active_track.id).sprite
    path = tmp_path / "visible-start.5graft"
    save_project(path, project)
    loaded = load_project(path)
    for item in (sprite, duplicate, *(t.sprite for t in loaded.visual_tracks)):
        assert evaluate_sprite(item, 0) == SpriteState(0, 0, item.costumes[0].id, True)
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert all(not {"x", "y", "initial_visible", "initial_costume_id"} & row.keys()
               for row in manifest["visual_tracks"])
    assert not loaded.dirty


@pytest.mark.parametrize("operation", ["hide", "switch_costume"])
def test_visibility_and_costume_commands_change_independent_defaults(operation):
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    first = sprite.costumes[0]
    first.drawing.set_pixel(0, 0, (1, 2, 3, 255))
    second = sprite.add_costume()
    second.drawing.set_pixel(0, 0, (4, 5, 6, 255))
    block = (make_block("switch_costume", costume_id=second.id) if operation == "switch_costume"
             else make_block("graphics", mode="hide"))
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[block])
    sprite.program = Program([stack], [stack.id])
    state = project.state_at(sprite, 0)
    assert state.visible == (operation != "hide")
    assert state.costume_id == (second.id if operation == "switch_costume" else first.id)
    assert project.composite(0).visible_bounds() == (None if operation == "hide" else (0, 0, 0, 0))


@pytest.mark.parametrize("field,value", [("initial_visible", True), ("initial_costume_id", None), ("x", 1), ("y", 1)])
def test_removed_starting_fields_are_rejected_on_load(tmp_path, field, value):
    path = tmp_path / "invalid.5graft"
    save_project(path, Project.create(width=1, height=1))
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(members["manifest.json"])
    manifest["visual_tracks"][0][field] = value
    members["manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    with pytest.raises(ProjectFormatError):
        load_project(path)
