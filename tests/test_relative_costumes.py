from fractions import Fraction

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

from fivegraft.code import (CodeStack, CostumeCommand, EventHat, Program, WaitCommand,
                            NEXT_COSTUME, PREVIOUS_COSTUME, MAX_PROJECT_TICK, make_block, new_id)
from fivegraft.code_ui import CostumeInput
from fivegraft.media_io import import_mp4_timing
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import ProjectEvaluator
from test_code_ui import window, flush


def project_with_costumes(count=3):
    project = Project.create(width=1, height=1)
    sprite = project.active_track.sprite
    for _ in range(count - 1):
        sprite.add_costume()
    for index, costume in enumerate(sprite.costumes):
        costume.drawing.set_pixel(0, 0, (index % 256, index // 256, 0, 255))
    return project, sprite


@pytest.mark.parametrize("rich", [False, True])
def test_relative_costumes_wrap_replay_and_follow_browser_order(rich):
    project, sprite = project_with_costumes()
    ids = [c.id for c in sprite.costumes]
    commands = []
    for choice in (NEXT_COSTUME, NEXT_COSTUME, PREVIOUS_COSTUME, PREVIOUS_COSTUME, NEXT_COSTUME):
        commands.extend([make_block("switch_costume", costume_id=choice) if rich else CostumeCommand(new_id(), choice),
                         WaitCommand(new_id(), 1)])
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=commands)
    sprite.program = Program([stack], [stack.id])
    project.validate()
    expected = [ids[i] for i in (1, 2, 1, 0, 1)]
    for evaluator in (project.evaluator(), ProjectEvaluator(project, reference=True)):
        for tick in (0, 1, 2, 3, 4, 2, 0, 4):
            assert evaluator.evaluate(tick).sprites[sprite.id].costume_id == expected[tick]
    assert sprite.active_costume_id == ids[-1]  # Editor selection is independent.
    sprite.move_costume(ids[-1], -2)
    assert project.state_at(sprite, 0).costume_id == ids[0]
    assert project.state_at(sprite, 1).costume_id == ids[1]


@pytest.mark.parametrize("count", [1, 3])
@pytest.mark.parametrize("choice", [NEXT_COSTUME, PREVIOUS_COSTUME])
def test_relative_costumes_from_first_costume_keep_visibility(count, choice):
    project, sprite = project_with_costumes(count)
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[CostumeCommand(new_id(), choice)])
    sprite.program = Program([stack], [stack.id])
    state = project.state_at(sprite, 0)
    assert state.costume_id == sprite.costumes[1 % count if choice == NEXT_COSTUME else -1].id
    assert state.visible


def test_relative_choices_save_duplicate_and_validate(tmp_path):
    project, sprite = project_with_costumes()
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[
        CostumeCommand(new_id(), NEXT_COSTUME), make_block("switch_costume", costume_id=PREVIOUS_COSTUME)])
    sprite.program = Program([stack], [stack.id])
    duplicate = project.duplicate_sprite(project.active_track.id).sprite
    assert duplicate.program.stacks[0].commands[0].costume_id == NEXT_COSTUME
    assert duplicate.program.stacks[0].commands[1].inputs["costume_id"] == PREVIOUS_COSTUME
    path = tmp_path / "relative.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.state_at(loaded.active_track.sprite, 0).costume_id == duplicate.costumes[0].id
    stack.commands[0].costume_id = "@unknown"
    with pytest.raises(ValueError):
        project.validate()
    stack.commands[0].costume_id = NEXT_COSTUME
    stack.commands[1].inputs["costume_id"] = "@unknown"
    with pytest.raises(ValueError):
        project.validate()


@pytest.mark.parametrize("rich", [False, True])
def test_relative_dropdown_choices_and_undo(window, rich):
    editor = window.code_panel
    sprite = window.project.active_track.sprite
    node = (make_block("switch_costume", costume_id=sprite.costumes[0].id) if rich else
            CostumeCommand(new_id(), sprite.costumes[0].id))
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    def selector():
        item = editor.items[node.id]
        return item.header.findChild(CostumeInput) if rich else item.input
    assert [selector().itemText(i) for i in range(2)] == ["Next costume", "Prev costume"]
    control = selector()
    control.showPopup()
    flush()
    view = control.view()
    for row in range(control.count()):
        index = control.model().index(row, 0)
        option = QStyleOptionViewItem()
        option.initFrom(view)
        option.widget = view
        option.rect = view.visualRect(index)
        view.itemDelegate().initStyleOption(option, index)
        text_rect = view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, view)
        assert text_rect.left() - option.rect.left() <= 4
        assert option.fontMetrics.horizontalAdvance(control.itemText(row)) <= text_rect.width() - 6
    control.hidePopup()
    flush()
    for choice in (NEXT_COSTUME, PREVIOUS_COSTUME):
        control = selector()
        index = control.findData(choice)
        history = len(window._sprite_undo)
        control.setCurrentIndex(index)
        control.activated.emit(index)
        flush()
        assert selector().currentData() == choice
        assert len(window._sprite_undo) == history + 1
        editor.select(node.id)
        editor.copy_selected()
        editor.paste_blocks(QPointF(700, 400))
        flush()
        copied = editor.program.stacks[-1].commands[0]
        assert (copied.inputs["costume_id"] if rich else copied.costume_id) == choice
        window.undo()
        flush()
        window.undo()
        flush()
        assert selector().currentData() == sprite.costumes[0].id


@pytest.mark.parametrize("sample_ticks", [1, 4, 120])
@pytest.mark.parametrize("frames,tail", [(1, 0), (4, 0), (3, 1)])
def test_compact_mp4_code_matches_original_timing(sample_ticks, frames, tail):
    project, sprite = project_with_costumes(frames + bool(tail))
    end = Fraction(frames * sample_ticks + tail, 120)
    import_mp4_timing(sprite, sample_ticks, end, start_tick=7)
    final = round(end * 120) + 7
    project.set_duration_ticks(final + 2)
    commands = sprite.program.stacks[0].commands
    assert commands[0].kind == "graphics" and commands[0].inputs["mode"] == "show"
    assert commands[2].kind == "repeat"
    assert commands[2].bodies["body"][0].costume_id == NEXT_COSTUME
    assert commands[2].bodies["body"][1].ticks == sample_ticks - 1
    assert len(list(sprite.program.nodes())) <= 9
    assert sprite.program.stacks[1].commands[0].inputs["mode"] == "hide"
    expected = [(0, 0, 0, 0) if tick < 7 or tick >= final else
                sprite.costumes[min((tick - 7) // sample_ticks, sprite.costume_count - 1)].drawing.pixel(0, 0)
                for tick in range(final + 2)]
    for tick in (*range(final + 2), final - 1, 7, 0, final):
        assert project.composite(tick).pixel(0, 0) == expected[tick]


def test_compact_mp4_limits_and_export_round_trip(tmp_path):
    project, sprite = project_with_costumes(4096)
    import_mp4_timing(sprite, 1, Fraction(4096, 120))
    assert len(list(sprite.program.nodes())) == 6
    assert sprite.program.stacks[0].commands[2].inputs["count"] == 4096
    assert sprite.render_local(4095).pixel(0, 0) == (255, 15, 0, 255)
    assert sprite.render_local(4096).pixel(0, 0) == (0, 0, 0, 0)
    with pytest.raises(ValueError):
        import_mp4_timing(sprite, 1, Fraction(1, 120), start_tick=MAX_PROJECT_TICK - 1)
    project, sprite = project_with_costumes()
    import_mp4_timing(sprite, 4, Fraction(10, 120), start_tick=2)
    project.set_duration_ticks(13)
    path = tmp_path / "movie.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert [loaded.composite(t).pixels for t in range(13)] == [project.composite(t).pixels for t in range(13)]
