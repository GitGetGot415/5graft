"""Small, deterministic timeline programs. No Qt or mutable runtime state."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from uuid import uuid4

ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
MIN_POSITION = -(2 ** 31)
MAX_POSITION = 2 ** 31 - 1
CLOCK_FPS = 120
MAX_START_TICK = CLOCK_FPS * 24 * 60 * 60
# Latest possible project boundary: a 24-hour row offset and 4096 holds of
# 4096 intervals at one FPS. Shared by persistence and the event editor.
MAX_PROJECT_TICK = MAX_START_TICK + 4096 * 4096 * CLOCK_FPS
MAX_STACKS = 128
MAX_COMMANDS = 512
MAX_WORKSPACE_COORDINATE = 100_000
# Leave room for frame metadata in the existing 1 MiB manifest.
MAX_PROGRAM_BYTES = 128_000
MAX_PROJECT_CODE_BYTES = 512_000
MOTION_KINDS = ("set_x", "set_y", "change_x", "change_y")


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
class EventHat:
    id: str
    tick: int = 0


@dataclass
class CodeStack:
    id: str
    x: int = 30
    y: int = 30
    event: EventHat | None = None
    commands: list[MotionCommand] = field(default_factory=list)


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

    def validate(self):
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
                integer(stack.event.tick, "Timeline tick", 0, MAX_PROJECT_TICK)
            elif not stack.commands:
                raise ValueError("A disconnected stack needs a motion block")
            for command in stack.commands:
                if not isinstance(command, MotionCommand) or command.kind not in MOTION_KINDS:
                    raise ValueError("Unknown motion block")
                integer(command.value, "Motion operand", MIN_POSITION, MAX_POSITION)
            count += len(stack.commands)
        if count > MAX_COMMANDS:
            raise ValueError(f"Code exceeds {MAX_COMMANDS} motion blocks")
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
            raise ValueError("Animation code exceeds the manifest code limit")

    def payload(self):
        return {"execution_order": list(self.execution_order), "stacks": [
            {"id": stack.id, "x": stack.x, "y": stack.y,
             "event": None if stack.event is None else {"id": stack.event.id, "tick": stack.event.tick},
             "commands": [{"id": c.id, "kind": c.kind, "value": c.value} for c in stack.commands]}
            for stack in self.stacks]}

    def byte_size(self):
        return len(json.dumps(self.payload(), indent=2).encode("utf-8"))

    def content(self):
        return (tuple(self.execution_order), tuple(
            (s.id, s.x, s.y, None if s.event is None else (s.event.id, s.event.tick),
             tuple((c.id, c.kind, c.value) for c in s.commands)) for s in self.stacks))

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
                raise ValueError("Invalid saved motion blocks")
            count += len(value["commands"])
            if count > MAX_COMMANDS:
                raise ValueError("Too many saved motion blocks")
            commands = []
            for command in value["commands"]:
                fields(command, ("id", "kind", "value"))
                commands.append(MotionCommand(**command))
            stacks.append(CodeStack(value["id"], value["x"], value["y"], event, commands))
        result = cls(stacks, data["execution_order"])
        result.validate()
        return result

    def duplicate(self):
        result = deepcopy(self)
        mapping = {value: new_id() for value in self.ids()}
        result.execution_order = [mapping[value] for value in result.execution_order]
        for stack in result.stacks:
            stack.id = mapping[stack.id]
            if stack.event:
                stack.event.id = mapping[stack.event.id]
            for command in stack.commands:
                command.id = mapping[command.id]
        return result

    def schedule(self):
        order = {value: index for index, value in enumerate(self.execution_order)}
        return sorted((s for s in self.stacks if s.event is not None),
                      key=lambda s: (s.event.tick, order[s.id]))

    def event_ticks(self):
        return {s.event.tick for s in self.stacks if s.event is not None}


def evaluate_position(animation_or_track, tick: int) -> tuple[int, int]:
    """Reconstruct from the saved start, even when timer callbacks skip events."""
    if type(tick) is not int or tick < 0:
        raise ValueError("Evaluation tick must be nonnegative")
    animation = getattr(animation_or_track, "animation", animation_or_track)
    x, y = animation.x, animation.y
    for stack in animation.program.schedule():
        if stack.event.tick > tick:
            break
        for command in stack.commands:
            if command.kind == "set_x":
                x = command.value
            elif command.kind == "set_y":
                y = command.value
            elif command.kind == "change_x":
                x += command.value
            else:
                y += command.value
    return x, y


def translation_limits(animation, axis):
    values = [getattr(animation, axis)] + [
        c.value for s in animation.program.stacks for c in s.commands if c.kind == f"set_{axis}"]
    return MIN_POSITION - min(values), MAX_POSITION - max(values)


def clamp_translation(animation, dx, dy):
    return tuple(max(low, min(high, delta)) for delta, (low, high) in zip(
        (dx, dy), (translation_limits(animation, "x"), translation_limits(animation, "y"))))


def translate_path(animation, dx, dy):
    """Translate the whole path atomically; callers can clamp a drag beforehand."""
    if (dx, dy) != clamp_translation(animation, dx, dy):
        raise ValueError("Translated motion path exceeds the coordinate limit")
    animation.set_position(animation.x + dx, animation.y + dy)
    for stack in animation.program.stacks:
        for command in stack.commands:
            if command.kind == "set_x":
                command.value += dx
            elif command.kind == "set_y":
                command.value += dy
