import json
import zipfile

import pytest

from fivegraft.code import CodeStack, EventHat, Program, SpriteState, evaluate_sprite, make_block, new_id
from fivegraft.project import Project
from fivegraft.project_io import ProjectFormatError, load_project, save_project
from fivegraft.media_io import save_mp4
from fivegraft.timeline_export import save_timeline_mp4


@pytest.mark.parametrize("dynamic", [False, True])
def test_initial_state_precedes_code_in_both_evaluators(dynamic):
    project = Project.create(width=2, height=1)
    sprite = project.active_track.sprite
    first = sprite.active_costume
    second = sprite.add_costume()
    sprite.x, sprite.y = 4, -2
    sprite.initial_costume_id, sprite.initial_visible = first.id, False
    commands = [make_block("show"), make_block("switch_costume", costume_id=second.id)]
    if dynamic:
        branch = make_block("if", condition=True)
        branch.bodies["body"] = commands
        commands = [branch]
    stack = CodeStack(new_id(), event=EventHat(new_id(), 5), commands=commands)
    sprite.program = Program([stack], [stack.id])
    for tick in (0, 5, 19, 4, 0):
        expected = SpriteState(4, -2, first.id if tick < 5 else second.id, tick >= 5)
        assert evaluate_sprite(sprite, tick) == expected
        assert project.state_at(sprite, tick) == expected
    assert project.active_track.spans(20) == [(0, 5, first.id, False), (5, 20, second.id, True)]


def test_initialization_invalidates_caches_and_survives_save_and_duplication(tmp_path):
    project = Project.create(width=2, height=1, initially_saved=True)
    sprite = project.active_track.sprite
    assert project.state_at(sprite, 0).costume_id is None
    assert project.active_track.spans(10, project)[0][2] is None
    sprite.initial_costume_id = sprite.active_costume_id
    sprite.initial_visible = False
    assert project.dirty
    assert project.state_at(sprite, 0) == SpriteState(0, 0, sprite.initial_costume_id, False)
    assert project.active_track.spans(10, project)[0][2:] == (sprite.initial_costume_id, False)
    duplicate = project.duplicate_sprite(project.active_track.id).sprite
    assert duplicate.initial_costume_id == duplicate.active_costume_id
    assert duplicate.initial_costume_id != sprite.initial_costume_id
    assert not duplicate.initial_visible
    path = tmp_path / "initialization.5graft"
    save_project(path, project)
    loaded = load_project(path)
    for before, after in zip(project.visual_tracks, loaded.visual_tracks):
        assert after.sprite.initial_costume_id == before.sprite.initial_costume_id
        assert after.sprite.initial_visible == before.sprite.initial_visible
    assert not loaded.dirty


def test_initial_costume_drives_exports_independently_of_editor_selection(tmp_path, monkeypatch):
    project = Project.create(width=1, height=1)
    project.set_duration_ticks(12)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing.set_pixel(0, 0, (10, 20, 30, 255))
    sprite.initial_costume_id = sprite.active_costume_id
    sprite.add_costume()
    frames = []
    monkeypatch.setattr("fivegraft.media_io._save_mp4_frames",
                        lambda path, width, height, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    monkeypatch.setattr("fivegraft.timeline_export._save_mp4_frames",
                        lambda path, width, height, fps, count, drawings, *args, **kwargs:
                        frames.extend(bytes(d.pixels) for d in drawings))
    save_mp4(tmp_path / "sprite.mp4", sprite, duration_ticks=12)
    save_timeline_mp4(tmp_path / "project.mp4", project)
    assert frames == [bytes((10, 20, 30, 255))] * 24
    with pytest.raises(ValueError, match="initialization"):
        sprite.delete_costume(sprite.initial_costume_id)
    sprite.initial_costume_id = None
    sprite.delete_costume(sprite.costumes[0].id)


@pytest.mark.parametrize("field,value", [("initial_visible", 1), ("initial_visible", None),
                                         ("initial_costume_id", "missing"), ("initial_costume_id", [])])
def test_invalid_initialization_is_rejected_on_load(tmp_path, field, value):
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
