from copy import deepcopy

import pytest

from fivegraft.code import (Block, CodeStack, CustomHat, EventHat, Program, add_chain_input,
                            block_input_specs, make_block as b, new_id, remove_chain_input, validate_block)
from fivegraft.custom_blocks import make_call
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.runtime import Invocation, MAX_INSTRUCTIONS, ProjectEvaluator, RuntimeDiagnostic
from fivegraft.values import MAX_TEXT


@pytest.mark.parametrize("expr, expected", [
    (b("length"), 5),
    (b("length", text="a🙂é"), 3),
    (b("length", text=True), 4),
    (b("join", value_0="apple", value_1="banana", value_2=12, value_3=True), "applebanana12true"),
    (b("contains"), True),
    (b("contains", text="Apple", search="apple"), False),
    (b("contains", text="", search=""), True),
    (b("letter"), "s"),
    (b("letter", index=2, text="a🙂é"), "🙂"),
    (b("letter", index=0), ""),
    (b("letter", index=-1), ""),
    (b("letter", index=99), ""),
    (b("letter", index=1, text=True), "t"),
    (b("extract"), "sus"),
    (b("extract", start=2, end=3, text="a🙂éz"), "🙂é"),
    (b("extract", start=-4, end=100, text="apple"), "apple"),
    (b("extract", start=4, end=2, text="apple"), ""),
    (b("extract", start=99, end=100, text="apple"), ""),
    (b("replace"), "5graft is brilliant!"),
    (b("replace", text="a a a", search="a", replacement="b"), "b a a"),
    (b("replace", mode="last", text="a a a", search="a", replacement="b"), "a a b"),
    (b("replace", mode="last", text="ababa", search="aba", replacement="x"), "abx"),
    (b("replace", mode="last", text="apple", search="z", replacement="x"), "apple"),
    (b("replace", mode="last", text="apple", search="", replacement="x"), "apple"),
    (b("replace", mode="last", text="é🙂é", search="é", replacement=""), "é🙂"),
    (b("replace", mode="all", text="a a a", search="a", replacement="b"), "b b b"),
    (b("replace", mode="all", text="aAa", search="a", replacement=""), "A"),
    (b("replace", mode="all", text="apple", search="", replacement="x"), "apple"),
    (b("index"), 11),
    (b("index", search="é", text="a🙂é"), 3),
    (b("index", search="Apple", text="apple"), 0),
    (b("index", search="", text="apple"), 1),
    (b("get_item"), "banana"),
    (b("get_item", index=2, text="apple||banana"), ""),
    (b("get_item", index=3, text="apple||banana"), "banana"),
    (b("get_item", index=2, text="a🙂é", separator=""), "🙂"),
    (b("get_item", index=2, text="apple::banana::pear", separator="::"), "banana"),
    (b("get_item", index=0), ""),
    (b("get_item", index=1e100), ""),
    (b("convert"), "APPLE"),
    (b("convert", mode="uppercase", text="straße"), "STRASSE"),
    (b("convert", mode="lowercase", text="APPLE"), "apple"),
    (b("convert", mode="reversed", text="a🙂é"), "é🙂a"),
    (b("is"), True),
    (b("is", value=12, type="text"), False),
    (b("is", value="12", type="text"), True),
    (b("is", value=" -12.5 ", type="number"), True),
    (b("is", value=12.5, type="number"), True),
    (b("is", value=True, type="number"), False),
    (b("is", value="nan", type="number"), False),
    (b("is", value="inf", type="number"), False),
    (b("is", value="", type="number"), False),
    (b("is", value="ÉCOLE 12!", type="uppercase"), True),
    (b("is", value="Apple", type="uppercase"), False),
    (b("is", value="école 12!", type="lowercase"), True),
    (b("is", value="123!", type="lowercase"), False),
])
def test_text_reporter_values(expr, expected):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    stack = CodeStack(new_id(), commands=[deepcopy(expr)])
    sprite.program = Program([stack], [stack.id])
    project.validate()
    evaluator = ProjectEvaluator(project)
    evaluator.budget = MAX_INSTRUCTIONS
    actual = evaluator.expression(expr, Invocation(1, sprite.id, stack.id, [], 0))
    assert actual == expected and type(actual) is type(expected)


def test_join_expansion_validation_and_removal():
    node = b("join")
    assert remove_chain_input(node) is None
    add_chain_input(node)
    node.inputs["value_2"] = nested = b("convert", text="c")
    add_chain_input(node)
    assert [spec.name for spec in block_input_specs(node)] == [f"value_{i}" for i in range(4)]
    assert remove_chain_input(node) == ""
    assert remove_chain_input(node) is nested
    validate_block(node)
    for inputs in ({"value_0": "a"}, {"value_0": "a", "value_2": "b"},
                   {"value_0": "a", "value_1": "b", "operator_0": "+"}):
        with pytest.raises(ValueError):
            validate_block(Block(new_id(), "join", inputs))


@pytest.mark.parametrize("node", [b("letter", index=1.5), b("extract", start=1.5), b("extract", end=2.5), b("get_item", index=1.5),
                                  b("convert", mode="unknown"), b("is", type="unknown"), b("replace", mode="unknown")])
def test_invalid_text_inputs_are_rejected(node):
    with pytest.raises(ValueError):
        validate_block(node)


@pytest.mark.parametrize("expr", [
    b("join", value_0="é" * (MAX_TEXT // 2), value_1="x"),
    b("replace", mode="all", text="a" * 1024, search="a", replacement="b" * MAX_TEXT),
    b("convert", text="İ" * (MAX_TEXT // 2), mode="lowercase"),
    b("get_item", index=b("divide", a=3, b=2)),
    b("extract", start=b("divide", a=3, b=2)),
    b("letter", index=b("divide", a=3, b=2)),
])
def test_text_runtime_limits_report_the_failing_block(expr):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[b("set_x", value=b("length", text=expr))])
    sprite.program = Program([stack], [stack.id])
    with pytest.raises(RuntimeDiagnostic) as error:
        project.evaluator().evaluate(0)
    assert error.value.block_id == expr.id


def test_nested_text_blocks_custom_returns_roundtrip_and_replay(tmp_path):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    custom = CodeStack(new_id(), event=CustomHat(new_id(), [{"id": new_id(), "kind": "label", "text": "fruit"}]),
                       commands=[b("wait", ticks=2), b("return", value=b("convert", text="apple"))])
    expression = b("join", value_0=make_call(custom), value_1="|banana", value_2="|pear")
    extracted = b("extract", text=b("get_item", text=expression, index=2), start=3, end=5)
    changed = b("replace", text=extracted, search="nan", replacement="NAN")
    condition = b("logic", value_0=b("contains", text=changed, search="NAN"),
                  value_1=b("is", value=deepcopy_with_new_ids(changed), type="uppercase"))
    conditional = b("if", condition=condition)
    conditional.bodies["body"] = [b("set_x", value=b("length", text=b("join", value_0="a", value_1="b"))),
                                  b("set_y", value=b("index", text="banana", search="nan"))]
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[conditional])
    sprite.program = Program([custom, stack], [custom.id, stack.id])
    project.validate()
    evaluator = project.evaluator()
    expected = [evaluator.evaluate(tick) for tick in range(8)]
    assert expected[1].sprites[sprite.id].x == 0
    assert (expected[4].sprites[sprite.id].x, expected[4].sprites[sprite.id].y) == (2, 3)
    for tick in (7, 0, 3, 1, 7):
        assert evaluator.evaluate(tick) == expected[tick]
    destination = tmp_path / "text-blocks.5graft"
    save_project(destination, project)
    loaded = load_project(destination)
    assert loaded.active_track.sprite.program.content() == sprite.program.content()
    assert loaded.evaluator().evaluate(7) == expected[7]


def deepcopy_with_new_ids(node):
    from fivegraft.code import walk_nodes
    result = deepcopy(node)
    for child in walk_nodes([result]):
        child.id = new_id()
    return result
