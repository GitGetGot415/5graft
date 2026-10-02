"""Nested animation programs, recursive validation, and static schedule optimization."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from bisect import bisect_right
from functools import lru_cache
import json
import re
from uuid import uuid4
from .block_registry import (BLOCKS, REPORTERS, STATEMENTS, accepts, INPUT_CHOICES, CONDITIONALS,
                             CHAIN_KINDS, CALCULATE_KINDS, CALCULATE_SYMBOLS, C_BLOCK_KINDS, Input)
from .values import value, number, boolean, whole

ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
MIN_POSITION = -(2 ** 31)
MAX_POSITION = 2 ** 31 - 1
TICKS_PER_SECOND = 120
MAX_START_TICK = TICKS_PER_SECOND * 24 * 60 * 60
# Explicit finite bounds, independent of costume count or media sampling.
MAX_PROJECT_TICK = 2 ** 31 - 1
MAX_STACKS = 128
MAX_COMMANDS = 8193  # 4096 imported switches/waits plus a final hide
MAX_WORKSPACE_COORDINATE = 100_000
MAX_PROGRAM_BYTES = 2_000_000
MAX_PROJECT_CODE_BYTES = 8_000_000
MOTION_KINDS = ("set_x", "set_y", "change_x", "change_y")
LOOKS_KINDS = ("switch_costume", "graphics")
NEXT_COSTUME = "@next"
PREVIOUS_COSTUME = "@previous"
COSTUME_CHOICES = (("Next costume", NEXT_COSTUME), ("Prev costume", PREVIOUS_COSTUME))
RELATIVE_COSTUMES = (NEXT_COSTUME, PREVIOUS_COSTUME)
ALL_SOUNDS = "@all"
COMMAND_KINDS = STATEMENTS
MAX_DEPTH = 32


@dataclass
class Block:
    id: str
    kind: str
    inputs: dict = field(default_factory=dict)
    bodies: dict = field(default_factory=dict)


def make_block(kind, **inputs):
    definition = BLOCKS[kind]
    node = Block(new_id(), kind, {i.name: inputs.get(i.name, deepcopy(i.default)) for i in definition.inputs},
                 {b: [] for b in definition.bodies})
    if "_selector" in inputs:
        node.inputs["_selector"] = inputs["_selector"]
        for spec in block_input_specs(node):
            node.inputs.setdefault(spec.name, deepcopy(inputs.get(spec.name, spec.default)))
    if kind in CHAIN_KINDS:
        node.inputs.update(inputs)
        validate_block(node)
    return node


def node_inputs(node):
    if isinstance(node, Block):
        return node.inputs
    if isinstance(node, MotionCommand):
        return {"value": node.value}
    if isinstance(node, WaitCommand):
        return {"ticks": node.ticks}
    if isinstance(node, CostumeCommand):
        return {"costume_id": node.costume_id}
    if isinstance(node, EventHat) and not isinstance(node, CustomHat):
        return {"mode": node.mode, "tick": node.tick, "broadcast": node.broadcast}
    return {}


def conditional_branches(node):
    """Ordered condition/body pairs for a validated conditional node."""
    return (("condition", "body"),) + tuple(
        (f"condition_{i}", f"else_if_{i}") for i in range(1, 1 + sum(key.startswith("condition_") for key in node.inputs)))


def selector_spec(node):
    if node.kind in CALCULATE_KINDS:
        return Input("_selector", "calculate_operator", CALCULATE_SYMBOLS[node.kind], optional=True)
    if node.kind in C_BLOCK_KINDS:
        return Input("_selector", "c_block_mode", "if" if node.kind == "if_else" else node.kind, optional=True)
    if node.kind in ("wait", "wait_until"):
        return Input("_selector", "wait_mode", node.kind, optional=True)
    return None


def block_input_specs(node):
    if isinstance(node, Block) and "_selector" in node.inputs:
        selector = selector_spec(node)
        if selector is None:
            raise ValueError("This block has no operation dropdown")
        inputs = {key: v for key, v in node.inputs.items() if key != "_selector"}
        if node.kind in C_BLOCK_KINDS:
            if node.kind in CONDITIONALS:
                inputs = {key: v for key, v in inputs.items() if key.startswith("condition")}
            else:
                inputs = {key: v for key, v in inputs.items() if key in {spec.name for spec in BLOCKS[node.kind].inputs}}
        elif node.kind in ("wait", "wait_until"):
            inputs = {key: v for key, v in inputs.items() if key in {spec.name for spec in BLOCKS[node.kind].inputs}}
        base = block_input_specs(Block(node.id, node.kind, inputs, node.bodies))
        extras = ([Input("count", default=10, optional=True), Input("condition", "boolean", False, optional=True)]
                  if node.kind in C_BLOCK_KINDS else
                  [Input("ticks", default=30, optional=True), Input("condition", "boolean", False, optional=True)]
                  if node.kind in ("wait", "wait_until") else [])
        return (*base, *(spec for spec in extras if spec.name not in {item.name for item in base}), selector)
    if node.kind in ("custom_call", "custom_reporter"):
        return (Input("definition", "custom_reference", ""), *(
            Input(key, "value", 0) for key in node.inputs if key.startswith("arg_")))
    if node.kind in ("custom_argument", "custom_boolean"):
        return (Input("definition", "custom_reference", ""), Input("parameter", "custom_reference", ""))
    if node.kind in CONDITIONALS:
        return tuple(Input(condition, "boolean", False) for condition, _ in conditional_branches(node))
    if node.kind in CHAIN_KINDS:
        count = len(node.inputs)
        if node.kind == "join":
            if not 2 <= count <= MAX_COMMANDS:
                raise ValueError("Invalid expandable reporter inputs")
            return tuple(Input(f"value_{index}", "value", "") for index in range(count))
        calculate = node.kind in CALCULATE_KINDS
        minimum = 2 if calculate else 3
        if count < minimum or count % 2 != minimum % 2 or chain_input_count(node) > MAX_COMMANDS:
            raise ValueError("Invalid expandable reporter inputs")
        if calculate:
            specs = list(BLOCKS[node.kind].inputs)
            for index in range(1, count // 2):
                specs.extend((Input(f"operator_{index}", "calculate_operator", CALCULATE_SYMBOLS[node.kind]),
                              Input(f"value_{index + 1}", "number", 1)))
            return tuple(specs)
        socket, default = ("boolean", False) if node.kind == "logic" else ("value", 0)
        operation = "and" if node.kind == "logic" else "<"
        specs = [Input("value_0", socket, default)]
        for index in range((count - 1) // 2):
            specs.extend((Input(f"operator_{index}", node.kind + "_operator", operation),
                          Input(f"value_{index + 1}", socket, default)))
        return tuple(specs)
    return BLOCKS[node.kind].inputs


def chain_input_count(node):
    if node.kind == "join":
        return len(node.inputs)
    return (len(node.inputs) - ("_selector" in node.inputs) + (2 if node.kind in CALCULATE_KINDS else 1)) // 2


def add_chain_input(node):
    if node.kind not in CHAIN_KINDS:
        raise ValueError("Only expandable reporters can gain inputs")
    index = chain_input_count(node)
    if index >= MAX_COMMANDS:
        raise ValueError("Too many reporter inputs")
    if node.kind == "join":
        node.inputs[f"value_{index}"] = ""
        return
    operation = (CALCULATE_SYMBOLS[node.kind] if node.kind in CALCULATE_KINDS and index == 2 else
                 node.inputs[f"operator_{index - 2}"])
    node.inputs[f"operator_{index - 1}"] = operation
    node.inputs[f"value_{index}"] = (1 if node.kind in CALCULATE_KINDS else False if node.kind == "logic" else 0)


def remove_chain_input(node):
    """Remove the final operand and any operator, retaining at least two operands."""
    if node.kind not in CHAIN_KINDS:
        raise ValueError("Only expandable reporters can lose inputs")
    if chain_input_count(node) <= 2:
        return None
    index = chain_input_count(node) - 1
    if node.kind != "join":
        node.inputs.pop(f"operator_{index - 1}")
    return node.inputs.pop(f"value_{index}")


def block_body_names(node):
    if node.kind in CONDITIONALS:
        names = tuple(body for _, body in conditional_branches(node))
        return names + (("else",) if "else" in node.bodies or node.kind == "if_else" or len(names) > 1 else ())
    return BLOCKS[node.kind].bodies


def add_conditional_branch(node):
    if node.kind not in CONDITIONALS:
        raise ValueError("Only an if block can gain an else branch")
    if "else" not in node.bodies:
        node.bodies["else"] = []
    else:
        index = len(conditional_branches(node))
        node.inputs[f"condition_{index}"] = False
        node.bodies[f"else_if_{index}"] = []
        node.bodies = {name: node.bodies[name] for name in block_body_names(node)}


def remove_conditional_branch(node):
    """Remove the last else-if, then else, returning its condition and statements."""
    if node.kind not in CONDITIONALS:
        raise ValueError("Only an if block can lose an else branch")
    if len(conditional_branches(node)) > 1:
        index = len(conditional_branches(node)) - 1
        return node.inputs.pop(f"condition_{index}"), node.bodies.pop(f"else_if_{index}")
    if "else" in node.bodies:
        node.kind = "if"
        return None, node.bodies.pop("else")
    return None, []


def set_input(node, name, v):
    if isinstance(node, Block):
        node.inputs[name] = v
    else:
        setattr(node, name, v)


def walk_nodes(nodes, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("Code nesting exceeds 32 levels")
    for node in nodes:
        yield node
        for v in node_inputs(node).values():
            if isinstance(v, Block):
                yield from walk_nodes([v], depth + 1)
        for body in getattr(node, "bodies", {}).values():
            yield from walk_nodes(body, depth + 1)


def locate_node(program, node_id):
    """Return (stack, containing list/dict, key, node), including reporter sockets."""
    def search(container):
        for key in range(len(container)) if isinstance(container, list) else container:
            node = container[key]
            if not hasattr(node, "id"):
                continue
            if node.id == node_id:
                return container, key, node
            if isinstance(node, Block):
                found = search(node.inputs)
                if found:
                    return found
            else:
                for name, child in node_inputs(node).items():
                    if isinstance(child, Block):
                        if child.id == node_id:
                            return node, name, child
                        found = search(child.inputs)
                        if found:
                            return found
            for body in getattr(node, "bodies", {}).values():
                found = search(body)
                if found:
                    return found
        return None
    for stack in program.stacks:
        if stack.event and stack.event.id == node_id:
            return stack, None, -1, stack.event
        found = search(stack.commands)
        if not found and stack.event:
            found = search([stack.event])
        if found:
            return stack, *found
    return None


def new_id() -> str:
    return uuid4().hex


def integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")


@dataclass
class MotionCommand:
    id: str
    kind: str
    value: int | Block


@dataclass
class WaitCommand:
    id: str
    ticks: int | Block = 0
    kind: str = field(default="wait", init=False)


@dataclass
class CostumeCommand:
    id: str
    costume_id: str
    kind: str = field(default="switch_costume", init=False)


Command = MotionCommand | WaitCommand | CostumeCommand | Block


def operand(command):
    if isinstance(command, MotionCommand):
        return command.value
    if isinstance(command, WaitCommand):
        return command.ticks
    if isinstance(command, CostumeCommand):
        return command.costume_id
    if isinstance(command, Block) and command.kind == "graphics" and command.inputs["mode"] in ("show", "hide"):
        return command.inputs["mode"]
    return None


def command_payload(command):
    result = {"id": command.id, "kind": command.kind}
    def saved(v):
        return command_payload(v) if isinstance(v, Block) else v
    if isinstance(command, Block):
        result["inputs"] = {k: saved(v) for k, v in command.inputs.items()}
        result["bodies"] = {k: [command_payload(c) for c in v] for k, v in command.bodies.items()}
    elif isinstance(command, MotionCommand):
        result["value"] = saved(command.value)
    elif isinstance(command, WaitCommand):
        result["ticks"] = saved(command.ticks)
    elif isinstance(command, CostumeCommand):
        result["costume_id"] = saved(command.costume_id)
    return result


@dataclass
class EventHat:
    id: str
    tick: int = 0
    mode: str = "tick"
    broadcast: str = ""


@dataclass
class CustomHat(EventHat):
    tick: int = field(default=0, init=False)
    mode: str = field(default="custom", init=False)
    broadcast: str = field(default="", init=False)
    parts: list[dict[str, str]] = field(default_factory=list)
    global_scope: bool = False
    kind: str = field(default="custom_define", init=False)

    def validate(self):
        if type(self.global_scope) is not bool or type(self.parts) is not list or not 1 <= len(self.parts) <= 64:
            raise ValueError("A custom block needs 1–64 labels and inputs")
        seen = set()
        for part in self.parts:
            if (type(part) is not dict or set(part) != {"id", "kind", "text"} or
                    not isinstance(part["id"], str) or not ID_PATTERN.fullmatch(part["id"]) or
                    part["id"] in seen or part["kind"] not in ("label", "value", "boolean") or
                    not isinstance(part["text"], str) or not part["text"].strip() or len(part["text"]) > 255):
                raise ValueError("Custom block labels and input names must contain 1–255 characters")
            seen.add(part["id"])
        if not any(part["kind"] == "label" for part in self.parts):
            raise ValueError("A custom block needs at least one text label")


def event_payload(event):
    if event is None:
        return None
    if isinstance(event, CustomHat):
        return {"id": event.id, "mode": "custom", "parts": deepcopy(event.parts), "global_scope": event.global_scope}
    return {"id": event.id, "tick": command_payload(event.tick) if isinstance(event.tick, Block) else event.tick,
            "mode": command_payload(event.mode) if isinstance(event.mode, Block) else event.mode,
            "broadcast": command_payload(event.broadcast) if isinstance(event.broadcast, Block) else event.broadcast}


@dataclass
class CodeStack:
    id: str
    x: int = 30
    y: int = 30
    event: EventHat | None = None
    commands: list[Command] = field(default_factory=list)


@dataclass
class Program:
    stacks: list[CodeStack] = field(default_factory=list)
    execution_order: list[str] = field(default_factory=list)

    def nodes(self):
        for stack in self.stacks:
            yield from walk_nodes([v for v in node_inputs(stack.event).values() if isinstance(v, Block)])
            yield from walk_nodes(stack.commands)

    @property
    def is_static(self):
        return all(s.event is None or s.event.mode == "tick" for s in self.stacks) and all(not isinstance(n, Block) or
                   n.kind == "graphics" and n.inputs.get("mode") in ("show", "hide") for n in self.nodes())

    def ids(self):
        for stack in self.stacks:
            yield stack.id
            if stack.event is not None:
                yield stack.event.id
                if isinstance(stack.event, CustomHat):
                    yield from (part["id"] for part in stack.event.parts)
                yield from (node.id for node in walk_nodes([v for v in node_inputs(stack.event).values() if isinstance(v, Block)]))
            yield from (command.id for command in walk_nodes(stack.commands))

    def validate(self, costume_ids=None, sound_ids=None):
        if type(self.stacks) is not list or len(self.stacks) > MAX_STACKS:
            raise ValueError(f"Code exceeds {MAX_STACKS} stacks")
        count = 0
        static = self.is_static
        for stack in self.stacks:
            if not isinstance(stack, CodeStack) or type(stack.commands) is not list:
                raise ValueError("Invalid code stack")
            integer(stack.x, "Workspace X", -MAX_WORKSPACE_COORDINATE, MAX_WORKSPACE_COORDINATE)
            integer(stack.y, "Workspace Y", -MAX_WORKSPACE_COORDINATE, MAX_WORKSPACE_COORDINATE)
            if stack.event is not None:
                if not isinstance(stack.event, EventHat):
                    raise ValueError("Invalid timeline event")
                if isinstance(stack.event, CustomHat):
                    stack.event.validate()
                else:
                    if isinstance(stack.event.tick, Block):
                        validate_socket(stack.event.tick, "number")
                    else:
                        integer(stack.event.tick, "Timeline tick", 0, MAX_PROJECT_TICK - 1)
                if not isinstance(stack.event, CustomHat):
                    validate_socket(stack.event.mode, "event_mode")
                    validate_socket(stack.event.broadcast, "broadcast")
            elif not stack.commands:
                raise ValueError("A disconnected stack needs a block")
            scheduled_tick = stack.event.tick if stack.event and not isinstance(stack.event.tick, Block) else 0
            for command in walk_nodes([v for v in node_inputs(stack.event).values() if isinstance(v, Block)] + stack.commands):
                count += 1
                if count > MAX_COMMANDS:
                    raise ValueError(f"Code exceeds {MAX_COMMANDS} blocks")
                if isinstance(command, Block):
                    validate_block(command, costume_ids, sound_ids)
                elif isinstance(command, MotionCommand) and command.kind in MOTION_KINDS:
                    if not isinstance(command.value, Block):
                        integer(command.value, "Motion operand", MIN_POSITION, MAX_POSITION)
                    else:
                        validate_socket(command.value, "number")
                elif isinstance(command, WaitCommand) and command.kind == "wait":
                    if not isinstance(command.ticks, Block):
                        integer(command.ticks, "Wait ticks", 0, MAX_PROJECT_TICK)
                        if static:
                            scheduled_tick += command.ticks
                    else:
                        validate_socket(command.ticks, "number")
                elif isinstance(command, CostumeCommand) and command.kind == "switch_costume":
                    if isinstance(command.costume_id, Block):
                        validate_socket(command.costume_id, "costume")
                    elif (not isinstance(command.costume_id, str)
                            or command.costume_id not in RELATIVE_COSTUMES and (
                                not ID_PATTERN.fullmatch(command.costume_id)
                                or costume_ids is not None and command.costume_id not in costume_ids)):
                        raise ValueError("Costume references a missing costume in this sprite")
                else:
                    raise ValueError("Unknown code block")
                integer(scheduled_tick, "Cumulative scheduled tick", 0,
                        MAX_PROJECT_TICK if isinstance(command, WaitCommand) else MAX_PROJECT_TICK - 1)
            for command in stack.commands:
                if isinstance(command, Block) and command.kind in REPORTERS and (stack.event or len(stack.commands) != 1):
                    raise ValueError("Reporters belong in sockets or in a detached single-block stack")
        if count > MAX_COMMANDS:
            raise ValueError(f"Code exceeds {MAX_COMMANDS} blocks")
        ids = list(self.ids())
        if any(not isinstance(value, str) or not ID_PATTERN.fullmatch(value) for value in ids):
            raise ValueError("Invalid code ID")
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate code ID")
        if (type(self.execution_order) is not list
                or any(not isinstance(value, str) for value in self.execution_order)
                or len(self.execution_order) != len(self.stacks)
                or set(self.execution_order) != {stack.id for stack in self.stacks}):
            raise ValueError("Code execution order must contain each stack exactly once")
        if self.byte_size() > MAX_PROGRAM_BYTES:
            raise ValueError("Sprite code exceeds the manifest code limit")

    def payload(self):
        return {"execution_order": list(self.execution_order), "stacks": [
            {"id": stack.id, "x": stack.x, "y": stack.y,
             "event": event_payload(stack.event),
             "commands": [command_payload(c) for c in stack.commands]}
            for stack in self.stacks]}

    def byte_size(self):
        return len(json.dumps(self.payload(), indent=2).encode("utf-8"))

    def content(self):
        return json.dumps(self.payload(), sort_keys=True, ensure_ascii=False, allow_nan=False)

    def evaluation_content(self):
        """Execution cache key without workspace positions or disconnected code."""
        stacks = [{"id": s.id, "event": event_payload(s.event),
                   "commands": [command_payload(c) for c in s.commands]}
                  for s in self.stacks if s.event is not None]
        ids = {s["id"] for s in stacks}
        payload = {"execution_order": [sid for sid in self.execution_order if sid in ids],
                   "stacks": stacks}
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)

    def static_content(self):
        return (tuple(self.execution_order), tuple(
            (s.id, s.x, s.y, None if s.event is None else (s.event.id, s.event.tick, s.event.mode, s.event.broadcast),
             tuple((c.id, c.kind, operand(c)) for c in s.commands)) for s in self.stacks))

    @classmethod
    def from_payload(cls, data):
        check_tree_limits(data)
        def fields(value, expected):
            if type(value) is not dict or set(value) != set(expected):
                raise ValueError("Invalid saved code fields")
        fields(data, ("stacks", "execution_order"))
        if type(data["stacks"]) is not list or len(data["stacks"]) > MAX_STACKS:
            raise ValueError("Invalid saved code stacks")
        stacks = []
        count = 0
        for value in data["stacks"]:
            fields(value, ("id", "x", "y", "event", "commands"))
            event = value["event"]
            if event is not None:
                if isinstance(event, dict) and event.get("mode") == "custom":
                    fields(event, ("id", "mode", "parts", "global_scope"))
                    event = CustomHat(event["id"], event["parts"], event["global_scope"])
                else:
                    fields(event, ("id", "tick", "mode", "broadcast"))
                    event = EventHat(event["id"], input_from_payload(event["tick"]), input_from_payload(event["mode"]),
                                     input_from_payload(event["broadcast"]))
            if type(value["commands"]) is not list:
                raise ValueError("Invalid saved code blocks")
            count += len(value["commands"])
            if count > MAX_COMMANDS:
                raise ValueError("Too many saved code blocks")
            commands = []
            for command in value["commands"]:
                if type(command) is dict and "inputs" in command:
                    commands.append(node_from_payload(command))
                    continue
                kind = command.get("kind") if type(command) is dict else None
                if kind in MOTION_KINDS:
                    fields(command, ("id", "kind", "value"))
                    commands.append(MotionCommand(command["id"], kind, input_from_payload(command["value"])))
                elif kind == "wait":
                    fields(command, ("id", "kind", "ticks"))
                    commands.append(WaitCommand(command["id"], input_from_payload(command["ticks"])))
                elif kind == "switch_costume":
                    fields(command, ("id", "kind", "costume_id"))
                    commands.append(CostumeCommand(command["id"], input_from_payload(command["costume_id"])))
                else:
                    raise ValueError("Unknown saved code block")
            stacks.append(CodeStack(value["id"], value["x"], value["y"], event, commands))
        result = cls(stacks, data["execution_order"])
        result.validate()
        return result

    def duplicate(self, costume_mapping=None, sound_mapping=None):
        result = deepcopy(self)
        mapping = {value: new_id() for value in self.ids()}
        result.execution_order = [mapping[value] for value in result.execution_order]
        for stack in result.stacks:
            stack.id = mapping[stack.id]
            if stack.event:
                stack.event.id = mapping[stack.event.id]
                if isinstance(stack.event, CustomHat):
                    for part in stack.event.parts:
                        part["id"] = mapping[part["id"]]
            for command in walk_nodes([v for v in node_inputs(stack.event).values() if isinstance(v, Block)] + stack.commands):
                command.id = mapping[command.id]
                if command.kind in ("custom_call", "custom_reporter", "custom_argument", "custom_boolean"):
                    command.inputs = {("arg_" + mapping.get(key[4:], key[4:]) if key.startswith("arg_") else key):
                                      mapping.get(v, v) if key in ("definition", "parameter") else v
                                      for key, v in command.inputs.items()}
                if isinstance(command, CostumeCommand) and not isinstance(command.costume_id, Block):
                    command.costume_id = (costume_mapping or {}).get(command.costume_id, command.costume_id)
                for name, v in node_inputs(command).items():
                    if name == "costume_id":
                        if not isinstance(v, Block):
                            set_input(command, name, (costume_mapping or {}).get(v, v))
                    elif name == "sound_id":
                        if not isinstance(v, Block):
                            set_input(command, name, (sound_mapping or {}).get(v, v))
        return result

    def schedule(self):
        if self.is_static:
            return _compile(self.static_content())
        raise ValueError("Dynamic code requires the project evaluator and an explicit End")

    def event_ticks(self):
        return ({action[0] for action in self.schedule().actions} if self.is_static else
                {0 if isinstance(s.event.tick, Block) else s.event.tick for s in self.stacks
                 if s.event and (s.event.mode == "tick" or isinstance(s.event.mode, Block))})

    def costume_references(self, costume_id):
        return [c.id for c in self.nodes() if node_inputs(c).get("costume_id") == costume_id]


@dataclass(frozen=True)
class Schedule:
    actions: tuple
    end_tick: int


@lru_cache(maxsize=128)
def _compile(content):
    execution_order, stacks = content
    priority = {value: index for index, value in enumerate(execution_order)}
    actions = []
    end = 0
    for stack_id, _x, _y, event, commands in stacks:
        if event is None:
            continue
        tick = event[1]
        for index, (_id, kind, value) in enumerate(commands):
            if kind == "wait":
                tick += value
                end = max(end, tick)
            else:
                actions.append((tick, priority[stack_id], index, kind, value))
                end = max(end, tick + 1)
    return Schedule(tuple(sorted(actions)), end)


@dataclass(frozen=True)
class SpriteState:
    x: int | float
    y: int | float
    costume_id: str | None = None
    visible: bool = False
    color_effect: int | float = 0
    opacity_effect: int | float = 0
    brightness_effect: int | float = 0
    rotation: int | float = 0
    layer: int = 1
    fisheye_effect: int | float = 0
    whirl_effect: int | float = 0
    pixelate_effect: int | float = 0
    mosaic_effect: int | float = 0


@lru_cache(maxsize=128)
def _states(schedule, costume_order):
    x, y, costume_id, visible = 0, 0, costume_order[0], True
    ticks, states = [-1], [SpriteState(x, y, costume_id, visible)]
    for tick, _priority, _index, kind, value in schedule.actions:
        if kind == "set_x":
            x = value
        elif kind == "set_y":
            y = value
        elif kind == "change_x":
            x += value
        elif kind == "change_y":
            y += value
        elif kind == "switch_costume":
            costume_id = resolve_costume(value, costume_id, costume_order)
        elif kind == "graphics":
            visible = value == "show"
        ticks.append(tick)
        states.append(SpriteState(x, y, costume_id, visible))
    return ticks, states


def resolve_costume(target, current, costume_order):
    """Resolve relative choices against playback state, never editor selection."""
    if target not in RELATIVE_COSTUMES:
        return target
    try:
        index = costume_order.index(current)
    except ValueError:
        return costume_order[0 if target == NEXT_COSTUME else -1]
    step = 1 if target == NEXT_COSTUME else -1
    return costume_order[(index + step) % len(costume_order)]


def evaluate_sprite(sprite_or_track, tick: int) -> SpriteState:
    return sprite_evaluator(sprite_or_track)(tick)


def sprite_evaluator(sprite_or_track):
    """Capture a pure schedule for a rendering batch; later edits use a new capture.

    Direct evaluation keys caches by saved content, so edits and restoration
    cannot reuse stale schedules. Batch consumers avoid rehashing code per tick.
    """
    sprite = getattr(sprite_or_track, "sprite", sprite_or_track)
    if not sprite.program.is_static:
        from .runtime import ProjectEvaluator
        evaluator = ProjectEvaluator.for_sprite(sprite)
        return lambda tick: evaluator.evaluate(tick).sprites[sprite.id]
    ticks, states = _states(sprite.program.schedule(), tuple(c.id for c in sprite.costumes))

    def evaluate(tick):
        integer(tick, "Evaluation tick", 0, MAX_PROJECT_TICK)
        return states[bisect_right(ticks, tick) - 1]

    return evaluate


def evaluate_position(sprite_or_track, tick: int) -> tuple[int | float, int | float]:
    """Reconstruct from saved code, even when timer callbacks skip events."""
    state = evaluate_sprite(sprite_or_track, tick)
    return state.x, state.y


def translation_limits(sprite, axis):
    if any(isinstance(v, Block) for n in sprite.program.nodes()
           if n.kind in (*MOTION_KINDS, "go_to") for v in node_inputs(n).values()):
        raise ValueError("Whole-path translation is unavailable for expression-driven motion. Edit its inputs instead.")
    values = [getattr(sprite, axis)] + [
        node_inputs(c)["value"] for c in sprite.program.nodes() if c.kind == f"set_{axis}"] + [
        node_inputs(c)[axis] for c in sprite.program.nodes()
        if c.kind == "go_to" and c.inputs["mode"] in ("set", "tween")]
    return MIN_POSITION - min(values), MAX_POSITION - max(values)


def clamp_translation(sprite, dx, dy):
    return tuple(max(low, min(high, delta)) for delta, (low, high) in zip(
        (dx, dy), (translation_limits(sprite, "x"), translation_limits(sprite, "y"))))


def translate_path(sprite, dx, dy):
    """Translate the whole path atomically; callers can clamp a drag beforehand."""
    if (dx, dy) != clamp_translation(sprite, dx, dy):
        raise ValueError("Translated motion path exceeds the coordinate limit")
    if dx == dy == 0:
        return
    from copy import copy, deepcopy
    original = sprite
    sprite = copy(sprite)
    sprite.program = deepcopy(sprite.program)
    for command in sprite.program.nodes():
        if command.kind in ("set_x", "set_y"):
            set_input(command, "value", node_inputs(command)["value"] + (dx if command.kind == "set_x" else dy))
        elif command.kind == "go_to" and command.inputs["mode"] in ("set", "tween"):
            command.inputs["x"] += dx
            command.inputs["y"] += dy
    # Apply the origin shift before tick-zero code, so tweens capture it too.
    first = next((s for s in sprite.program.stacks if s.id == sprite.program.execution_order[0]), None) if sprite.program.execution_order else None
    if (first is not None and first.event is not None and first.event.tick == 0 and
            len(first.commands) == 2 and all(isinstance(c, MotionCommand) for c in first.commands) and
            [c.kind for c in first.commands] == ["change_x", "change_y"]):
        first.commands[0].value += dx
        first.commands[1].value += dy
    else:
        workspace_x = min(MAX_POSITION, max((s.x for s in sprite.program.stacks), default=-570) + 600)
        offset = CodeStack(new_id(), x=workspace_x, event=EventHat(new_id()), commands=[
            MotionCommand(new_id(), "change_x", dx), MotionCommand(new_id(), "change_y", dy)])
        sprite.program.stacks.insert(0, offset)
        sprite.program.execution_order.insert(0, offset.id)
    sprite.program.validate({c.id for c in sprite.costumes}, {s.id for s in sprite.sounds})
    original.program = sprite.program


def validate_socket(v, socket):
    socket_label = {"costume": "costume"}.get(socket, socket)
    if isinstance(v, Block):
        if v.kind not in REPORTERS or not accepts(socket, BLOCKS[v.kind].result):
            raise ValueError(f"Reporter does not fit {socket_label} socket")
    elif socket == "boolean":
        boolean(v)
    elif socket == "number":
        number(v)
    elif socket == "temp_variable":
        if not isinstance(v, str) or not v.strip() or len(v) > 255:
            raise ValueError("Temporary variable names must contain 1–255 characters")
    elif socket == "sound" and v in ("", ALL_SOUNDS):
        return
    elif socket in ("sprite", "variable", "broadcast"):
        if not isinstance(v, str) or len(v) > 255:
            raise ValueError(f"Invalid {socket} reference")
    elif socket == "custom_reference":
        if not isinstance(v, str) or not ID_PATTERN.fullmatch(v):
            raise ValueError("Invalid custom block reference")
    elif socket in ("costume", "sound"):
        if not isinstance(v, str) or (not ID_PATTERN.fullmatch(v)
                                     and not (socket == "costume" and v in RELATIVE_COSTUMES)):
            raise ValueError(f"Missing {socket_label} reference")
    elif socket in INPUT_CHOICES:
        if v not in INPUT_CHOICES[socket]:
            raise ValueError(f"Unknown {socket.replace('_', ' ')}")
    else:
        value(v)


def validate_block(node, costume_ids=None, sound_ids=None):
    definition = BLOCKS.get(node.kind)
    if definition is None or node.kind in ("event", "custom_define"):
        raise ValueError("Unknown code block")
    if type(node.inputs) is not dict:
        raise ValueError("Invalid block inputs")
    specs = block_input_specs(node)
    required = {i.name for i in specs if not i.optional}
    if not required <= set(node.inputs) <= {i.name for i in specs}:
        raise ValueError("Invalid block inputs")
    if type(node.bodies) is not dict or set(node.bodies) != set(block_body_names(node)):
        raise ValueError("Invalid block bodies")
    for i in specs:
        v = node.inputs.get(i.name, i.default)
        validate_socket(v, i.type)
        if i.type == "costume" and not isinstance(v, Block) and costume_ids is not None and v not in costume_ids and v not in RELATIVE_COSTUMES:
            raise ValueError("Costume references a missing costume in this sprite")
        if i.type == "sound" and not isinstance(v, Block) and v not in ("", ALL_SOUNDS) and sound_ids is not None and v not in sound_ids:
            raise ValueError("Sound block references a missing sound in this sprite")
        if not isinstance(v, Block) and i.name in ("ticks", "count"):
            whole(v, i.name, 0, MAX_PROJECT_TICK)
        if not isinstance(v, Block) and (node.kind == "extract" and i.name in ("start", "end") or
                                        node.kind in ("get_item", "letter") and i.name == "index"):
            whole(v, "Text position")
        if not isinstance(v, Block) and node.kind.startswith("array_") and i.name in ("index", "start", "end", "depth"):
            whole(v, "Array position" if i.name != "depth" else "Flatten depth")
    for body in node.bodies.values():
        if type(body) is not list or any(getattr(n, "kind", None) not in STATEMENTS for n in body):
            raise ValueError("A control body needs statements")


def check_tree_limits(data):
    pending, count = [(data, 0)], 0
    while pending:
        v, depth = pending.pop()
        if depth > MAX_DEPTH * 3 + 8:
            raise ValueError("Code nesting exceeds 32 levels")
        if isinstance(v, dict):
            count += "kind" in v and "id" in v
            pending.extend((child, depth + 1) for child in v.values())
        elif isinstance(v, list):
            if len(v) > max(MAX_COMMANDS, 10000):
                raise ValueError("Oversized code tree")
            pending.extend((child, depth + 1) for child in v)
        if count > MAX_COMMANDS:
            raise ValueError("Too many saved code blocks")


def input_from_payload(v, depth=0):
    return node_from_payload(v, depth) if isinstance(v, dict) else v


def node_from_payload(data, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("Code nesting exceeds 32 levels")
    if type(data) is not dict:
        raise ValueError("Invalid saved code node")
    if "inputs" not in data:
        kind = data.get("kind")
        fields = {"id", "kind"}
        if kind in MOTION_KINDS:
            fields.add("value")
            result = MotionCommand(data.get("id"), kind, input_from_payload(data.get("value"), depth + 1))
        elif kind == "wait":
            fields.add("ticks")
            result = WaitCommand(data.get("id"), input_from_payload(data.get("ticks"), depth + 1))
        elif kind == "switch_costume":
            fields.add("costume_id")
            result = CostumeCommand(data.get("id"), input_from_payload(data.get("costume_id"), depth + 1))
        else:
            raise ValueError("Unknown saved code block")
        if set(data) != fields:
            raise ValueError("Invalid saved code fields")
        return result
    if set(data) != {"id", "kind", "inputs", "bodies"} or type(data["inputs"]) is not dict or type(data["bodies"]) is not dict:
        raise ValueError("Invalid saved block fields")
    if any(type(body) is not list for body in data["bodies"].values()):
        raise ValueError("Invalid saved control body")
    return Block(data["id"], data["kind"],
                 {k: input_from_payload(v, depth + 1) for k, v in data["inputs"].items()},
                 {k: [node_from_payload(v, depth + 1) for v in body] for k, body in data["bodies"].items()})
