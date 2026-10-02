from copy import deepcopy

import pytest

from fivegraft.code import CodeStack, CustomHat, EventHat, Program, make_block as b, new_id, validate_block
from fivegraft.custom_blocks import make_call
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import Invocation, MAX_INSTRUCTIONS, ProjectEvaluator, RuntimeDiagnostic
from fivegraft.values import MAX_TEXT


@pytest.mark.parametrize("expr, expected", [
    (b("array_length"), 4),
    (b("array_item"), 1),
    (b("array_items"), "[2,3]"),
    (b("array_insert"), '["love","fav","follow"]'),
    (b("array_replace"), '["love","fav","follow"]'),
    (b("array_delete"), '["scratch","TurboWarp"]'),
    (b("array_delete_all"), '["scratch","TurboWarp"]'),
    (b("array_index"), 1),
    (b("array_from_text"), '["a","b","c","d"]'),
    (b("array_reverse"), '["f","e","d","c","b","a"]'),
    (b("array_flat"), "[1,2,3,4,5,6]"),
    (b("array_concat"), '["a","b","c","d"]'),
    (b("array_create"), '["a","b","c"]'),
    (b("array_length", array="[]"), 0),
    (b("array_item", index=-1), 4),
    (b("array_item", index=-4), 1),
    (b("array_item", index=0), ""),
    (b("array_item", index=5), ""),
    (b("array_item", index=-5), ""),
    (b("array_item", index=1e100), ""),
    (b("array_item", array='[null]'), ""),
    (b("array_item", array='[true]'), True),
    (b("array_item", array='["2"]'), "2"),
    (b("array_item", array='[[1,2]]'), "[1,2]"),
    (b("array_item", array='[{"name":"é"}]'), '{"name":"é"}'),
    (b("array_items", start=1, end=99), "[1,2,3,4]"),
    (b("array_items", start=4, end=2), "[]"),
    (b("array_items", start=-1, end=4), "[3,4]"),
    (b("array_insert", array="[]", index=99, item=7), "[7]"),
    (b("array_insert", array="[1,2]", index=0, item=3), "[1,3,2]"),
    (b("array_insert", array="[]", index=1, item="[1,2]"), "[[1,2]]"),
    (b("array_insert", array="[]", index=1, item="[broken]"), '["[broken]"]'),
    (b("array_replace", array="[1]", index=3, item=False), "[1,null,false]"),
    (b("array_replace", array="[1]", index=0, item=2), "[1]"),
    (b("array_delete", array="[1,2]", index=99), "[1,2]"),
    (b("array_delete", array="[1,2]", index=0), "[1]"),
    (b("array_delete_all", array='[1,true,"1",1.0]', item=1), '[true,"1"]'),
    (b("array_delete_all", array='["A","a"]', item="a"), '["A"]'),
    (b("array_delete_all", array='[[1],[1]]', item="[1]"), '[[1],[1]]'),
    (b("array_index", array='[1,true,"1"]', item="1"), 3),
    (b("array_index", array='[1,true,"1"]', item=True), 2),
    (b("array_index", array='["A"]', item="a"), 0),
    (b("array_from_text", text="a🙂é"), '["a","🙂","é"]'),
    (b("array_from_text", text=""), "[]"),
    (b("array_flat", depth=1), "[1,2,3,4,5,[6]]"),
    (b("array_flat", depth=0), "[[1],2,[3,4],[5,[6]]]"),
    (b("array_flat", depth=-1), "[[1],2,[3,4],[5,[6]]]"),
    (b("array_flat", depth=1e100), "[1,2,3,4,5,6]"),
    (b("array_create", text="a||b|", delimiter="|"), '["a","","b",""]'),
    (b("array_create", text="a🙂é", delimiter=""), '["a","🙂","é"]'),
    (b("array_create", text=True, delimiter="r"), '["t","ue"]'),
])
def test_array_reporter_values(expr, expected):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    stack = CodeStack(new_id(), commands=[deepcopy(expr)])
    sprite.program = Program([stack], [stack.id])
    project.validate()
    evaluator = ProjectEvaluator(project)
    evaluator.budget = MAX_INSTRUCTIONS
    actual = evaluator.expression(expr, Invocation(1, sprite.id, stack.id, [], 0))
    assert actual == expected and type(actual) is type(expected)


@pytest.mark.parametrize("kind, name", [("array_item", "index"), ("array_items", "start"),
    ("array_items", "end"), ("array_insert", "index"), ("array_replace", "index"),
    ("array_delete", "index"), ("array_flat", "depth")])
def test_fractional_array_positions_reject_literals_and_diagnose_reporters(kind, name):
    with pytest.raises(ValueError):
        validate_block(b(kind, **{name: 1.5}))
    expr = b(kind, **{name: b("divide", a=3, b=2)})
    assert_runtime_diagnostic(expr)


@pytest.mark.parametrize("expr", [
    b("array_length", array="broken"), b("array_length", array='{"a":1}'),
    b("array_length", array="[NaN]"), b("array_length", array="[1e999]"),
    b("array_item", array='["\\ud800"]'), b("array_concat", other="1"),
    b("array_replace", index=1e100),
    b("array_from_text", text="a" * (MAX_TEXT // 3)),
    b("array_concat", array='["' + "a" * (MAX_TEXT // 2) + '"]', other='["' + "b" * (MAX_TEXT // 2) + '"]'),
])
def test_array_runtime_errors_report_the_failing_block(expr):
    assert_runtime_diagnostic(expr)


def assert_runtime_diagnostic(expr):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[b("go_to", x=b("length", text=expr))])
    sprite.program = Program([stack], [stack.id])
    with pytest.raises(RuntimeDiagnostic) as error:
        project.evaluator().evaluate(0)
    assert error.value.block_id == expr.id


def test_nested_arrays_with_waiting_custom_return_save_and_replay(tmp_path):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    custom = CodeStack(new_id(), event=CustomHat(new_id(), [{"id": new_id(), "kind": "label", "text": "array"}]),
        commands=[b("wait", ticks=2), b("return", value=b("array_create", text="1,2,3"))])
    array = b("array_concat", array=make_call(custom), other=b("array_from_text", text="45"))
    item = b("array_item", array=b("array_reverse", array=array), index=2)
    event = CodeStack(new_id(), event=EventHat(new_id()), commands=[b("go_to", x=item, y=8)])
    sprite.program = Program([custom, event], [custom.id, event.id])
    project.validate()
    evaluator = project.evaluator()
    expected = [evaluator.evaluate(tick) for tick in range(6)]
    assert expected[1].sprites[sprite.id].x == 0
    assert (expected[2].sprites[sprite.id].x, expected[2].sprites[sprite.id].y) == (4, 8)
    for tick in (5, 0, 2, 1, 5):
        assert evaluator.evaluate(tick) == expected[tick]
    destination = tmp_path / "arrays.5graft"
    save_project(destination, project)
    loaded = load_project(destination)
    assert loaded.active_track.sprite.program.content() == sprite.program.content()
    assert loaded.evaluator().evaluate(5) == expected[5]
