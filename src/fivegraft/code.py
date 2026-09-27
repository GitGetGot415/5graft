"""Small, deterministic timeline programs. No Qt or mutable runtime state."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from bisect import bisect_right
from functools import lru_cache
import json
import re
from uuid import uuid4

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
LOOKS_KINDS = ("switch_costume", "hide", "show")
COMMAND_KINDS = (*MOTION_KINDS, "wait", *LOOKS_KINDS)


def new_id() -> str:
    return uuid4().hex


def integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")


@dataclass
class MotionCommand:
    id: str
    kind: str
    value: int


@dataclass
class WaitCommand:
    id: str
    ticks: int = 0
    kind: str = field(default="wait", init=False)


@dataclass
class CostumeCommand:
    id: str
    costume_id: str
    kind: str = field(default="switch_costume", init=False)


@dataclass
class VisibilityCommand:
    id: str
    kind: str


Command = MotionCommand | WaitCommand | CostumeCommand | VisibilityCommand


def operand(command):
    if isinstance(command, MotionCommand):
        return command.value
    if isinstance(command, WaitCommand):
        return command.ticks
    if isinstance(command, CostumeCommand):
        return command.costume_id
    return None


def command_payload(command):
    result = {"id": command.id, "kind": command.kind}
    if isinstance(command, MotionCommand):
        result["value"] = command.value
    elif isinstance(command, WaitCommand):
        result["ticks"] = command.ticks
    elif isinstance(command, CostumeCommand):
        result["costume_id"] = command.costume_id
    return result


@dataclass
class EventHat:
    id: str
    tick: int = 0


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

    def ids(self):
        for stack in self.stacks:
            yield stack.id
            if stack.event is not None:
                yield stack.event.id
            yield from (command.id for command in stack.commands)

    def validate(self, costume_ids=None):
        if type(self.stacks) is not list or len(self.stacks) > MAX_STACKS:
            raise ValueError(f"Code exceeds {MAX_STACKS} stacks")
        count = 0
        for stack in self.stacks:
            if not isinstance(stack, CodeStack) or type(stack.commands) is not list:
                raise ValueError("Invalid code stack")
            integer(stack.x, "Workspace X", -MAX_WORKSPACE_COORDINATE, MAX_WORKSPACE_COORDINATE)
            integer(stack.y, "Workspace Y", -MAX_WORKSPACE_COORDINATE, MAX_WORKSPACE_COORDINATE)
            if stack.event is not None:
                if not isinstance(stack.event, EventHat):
                    raise ValueError("Invalid timeline event")
                integer(stack.event.tick, "Timeline tick", 0, MAX_PROJECT_TICK - 1)
            elif not stack.commands:
                raise ValueError("A disconnected stack needs a block")
            scheduled_tick = stack.event.tick if stack.event else 0
            for command in stack.commands:
                if isinstance(command, MotionCommand) and command.kind in MOTION_KINDS:
                    integer(command.value, "Motion operand", MIN_POSITION, MAX_POSITION)
                elif isinstance(command, WaitCommand) and command.kind == "wait":
                    integer(command.ticks, "Wait ticks", 0, MAX_PROJECT_TICK)
                    scheduled_tick += command.ticks
                elif isinstance(command, CostumeCommand) and command.kind == "switch_costume":
                    if (not isinstance(command.costume_id, str)
                            or not ID_PATTERN.fullmatch(command.costume_id)
                            or costume_ids is not None and command.costume_id not in costume_ids):
                        raise ValueError("Switch costume references a missing costume in this sprite")
                elif not isinstance(command, VisibilityCommand) or command.kind not in ("hide", "show"):
                    raise ValueError("Unknown code block")
                integer(scheduled_tick, "Cumulative scheduled tick", 0,
                        MAX_PROJECT_TICK if isinstance(command, WaitCommand) else MAX_PROJECT_TICK - 1)
            count += len(stack.commands)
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
             "event": None if stack.event is None else {"id": stack.event.id, "tick": stack.event.tick},
             "commands": [command_payload(c) for c in stack.commands]}
            for stack in self.stacks]}

    def byte_size(self):
        return len(json.dumps(self.payload(), indent=2).encode("utf-8"))

    def content(self):
        return (tuple(self.execution_order), tuple(
            (s.id, s.x, s.y, None if s.event is None else (s.event.id, s.event.tick),
             tuple((c.id, c.kind, operand(c)) for c in s.commands)) for s in self.stacks))

    @classmethod
    def from_payload(cls, data):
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
                fields(event, ("id", "tick"))
                event = EventHat(**event)
            if type(value["commands"]) is not list:
                raise ValueError("Invalid saved code blocks")
            count += len(value["commands"])
            if count > MAX_COMMANDS:
                raise ValueError("Too many saved code blocks")
            commands = []
            for command in value["commands"]:
                kind = command.get("kind") if type(command) is dict else None
                if kind in MOTION_KINDS:
                    fields(command, ("id", "kind", "value"))
                    commands.append(MotionCommand(**command))
                elif kind == "wait":
                    fields(command, ("id", "kind", "ticks"))
                    commands.append(WaitCommand(command["id"], command["ticks"]))
                elif kind == "switch_costume":
                    fields(command, ("id", "kind", "costume_id"))
                    commands.append(CostumeCommand(command["id"], command["costume_id"]))
                elif kind in ("hide", "show"):
                    fields(command, ("id", "kind"))
                    commands.append(VisibilityCommand(**command))
                else:
                    raise ValueError("Unknown saved code block")
            stacks.append(CodeStack(value["id"], value["x"], value["y"], event, commands))
        result = cls(stacks, data["execution_order"])
        result.validate()
        return result

    def duplicate(self, costume_mapping=None):
        result = deepcopy(self)
        mapping = {value: new_id() for value in self.ids()}
        result.execution_order = [mapping[value] for value in result.execution_order]
        for stack in result.stacks:
            stack.id = mapping[stack.id]
            if stack.event:
                stack.event.id = mapping[stack.event.id]
            for command in stack.commands:
                command.id = mapping[command.id]
                if isinstance(command, CostumeCommand):
                    command.costume_id = (costume_mapping or {})[command.costume_id]
        return result

    def schedule(self):
        return _compile(self.content())

    def event_ticks(self):
        return {action[0] for action in self.schedule().actions}

    def costume_references(self, costume_id):
        return [c.id for s in self.stacks for c in s.commands
                if isinstance(c, CostumeCommand) and c.costume_id == costume_id]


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
    x: int
    y: int
    costume_id: str | None = None
    visible: bool = True


@lru_cache(maxsize=128)
def _states(x, y, schedule):
    ticks, states = [-1], [SpriteState(x, y)]
    costume_id, visible = None, True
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
            costume_id = value
        elif kind == "hide":
            visible = False
        elif kind == "show":
            visible = True
        ticks.append(tick)
        states.append(SpriteState(x, y, costume_id, visible))
    return ticks, states


def evaluate_sprite(sprite_or_track, tick: int) -> SpriteState:
    return sprite_evaluator(sprite_or_track)(tick)


def sprite_evaluator(sprite_or_track):
    """Capture a pure schedule for a rendering batch; later edits use a new capture.

    Direct evaluation keys caches by saved content, so edits and restoration
    cannot reuse stale schedules. Batch consumers avoid rehashing code per tick.
    """
    sprite = getattr(sprite_or_track, "sprite", sprite_or_track)
    ticks, states = _states(sprite.x, sprite.y, sprite.program.schedule())

    def evaluate(tick):
        integer(tick, "Evaluation tick", 0, MAX_PROJECT_TICK)
        return states[bisect_right(ticks, tick) - 1]

    return evaluate


def evaluate_position(sprite_or_track, tick: int) -> tuple[int, int]:
    """Reconstruct from the saved start, even when timer callbacks skip events."""
    state = evaluate_sprite(sprite_or_track, tick)
    return state.x, state.y


def translation_limits(sprite, axis):
    values = [getattr(sprite, axis)] + [
        c.value for s in sprite.program.stacks for c in s.commands if c.kind == f"set_{axis}"]
    return MIN_POSITION - min(values), MAX_POSITION - max(values)


def clamp_translation(sprite, dx, dy):
    return tuple(max(low, min(high, delta)) for delta, (low, high) in zip(
        (dx, dy), (translation_limits(sprite, "x"), translation_limits(sprite, "y"))))


def translate_path(sprite, dx, dy):
    """Translate the whole path atomically; callers can clamp a drag beforehand."""
    if (dx, dy) != clamp_translation(sprite, dx, dy):
        raise ValueError("Translated motion path exceeds the coordinate limit")
    sprite.set_position(sprite.x + dx, sprite.y + dy)
    for stack in sprite.program.stacks:
        for command in stack.commands:
            if command.kind == "set_x":
                command.value += dx
            elif command.kind == "set_y":
                command.value += dy
