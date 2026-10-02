import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from fivegraft.block_registry import REPORTERS
from fivegraft.code import Block, CodeStack, EventHat, Program, make_block, new_id, node_inputs, locate_node
from test_code_ui import window, reset, flush
from test_nested_code_ui import socket_point


@pytest.mark.parametrize("kind,name", [
    ("go_to", "mode"), ("go_to", "curve"), ("go_to", "easing"),
    ("get", "property"), ("get", "sprite_id"), ("math", "function"),
    ("add", "_selector"), ("compare", "operator_0"), ("logic", "operator_0"),
    ("if", "_selector"), ("wait", "_selector"), ("switch_costume", "costume_id"),
    ("var", "variable"), ("var", "mode"), ("broadcast", "broadcast"),
    ("sound", "sound_id"), ("sound", "mode"), ("replace", "mode"),
    ("convert", "mode"), ("is", "type"), ("event", "mode"), ("event", "broadcast"),
])
def test_dropdown_accepts_dragged_reporter_and_undo_restores_selection(window, kind, name):
    reset(window)
    editor = window.code_panel
    if kind == "event":
        node = EventHat(new_id(), mode="receive" if name == "broadcast" else "tick")
        stack = CodeStack(new_id(), event=node)
    else:
        node = make_block(kind, **({"mode": "tween"} if kind == "go_to" else {}))
        if kind == "switch_costume":
            node.inputs["costume_id"] = window.project.active_track.sprite.active_costume_id
        stack = CodeStack(new_id(), event=None if kind in REPORTERS else EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    original = editor.program.payload()
    editor.create_block("join", socket_point(editor, node.id, name))
    flush()
    target = locate_node(editor.program, node.id)[3]
    assert isinstance(node_inputs(target)[name], Block)
    reporter = node_inputs(target)[name]
    assert reporter.kind == "join"
    assert any(n == reporter.id for n, spec, widget in editor.sockets)
    window.undo()
    flush()
    assert editor.program.payload() == original
    window.redo()
    flush()
    assert isinstance(node_inputs(locate_node(editor.program, node.id)[3])[name], Block)
    editor.delete_node(reporter.id)
    flush()
    assert not isinstance(node_inputs(locate_node(editor.program, node.id)[3]).get(name), Block)
    assert any(n == node.id and spec.name == name for n, spec, widget in editor.sockets)
