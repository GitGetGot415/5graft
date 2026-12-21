"""Deterministic, Qt-free project interpreter with bounded execution checkpoints."""

from collections import OrderedDict
from collections.abc import Mapping
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
import math
import operator
import pickle
import random

from .code import (Block, CustomHat, MOTION_KINDS, SpriteState, MAX_PROJECT_TICK, integer, node_inputs,
                   sprite_evaluator, conditional_branches, resolve_costume, ALL_SOUNDS, block_input_specs, COSTUME_CHOICES)
from .values import number, boolean, whole, rounded, comparable, value, text, join_text, replace_text, text_item, text_test
from .array_values import array_reporter
from .easing import eased_progress
from .block_registry import (CALCULATE_KINDS, CALCULATE_SYMBOLS, INPUT_CHOICES, DROPDOWN_TYPES, GRAPHICS_EFFECTS,
                             C_BLOCK_CHOICES, WAIT_MODES)
from .audio_effects import SoundEffects, SoundChange, sound_changes, MAX_SOUND_CHANGES
from .custom_blocks import argument_specs

MAX_INSTRUCTIONS = 100_000
MAX_INVOCATIONS = 2048
MAX_CHECKPOINT_BYTES = 8 * 1024 * 1024
MAX_CHECKPOINTS = 16
MAX_SOUND_EVENTS = 4096
SOUND_EFFECT_LIMITS = {"volume": (0, 200), "pitch": (-36, 36),
                       "highpass": (0, 20000), "lowpass": (0, 20000),
                       "highpass_peak": (.1, 30), "lowpass_peak": (.1, 30)}
COMPARISONS = {"<": operator.lt, "=": operator.eq, ">": operator.gt,
               "≥": operator.ge, "≤": operator.le, "!=": operator.ne}
ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul,
              "/": operator.truediv, "^": math.pow, "mod": operator.mod}
ARITHMETIC_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "mod": 2, "^": 3}


@dataclass(frozen=True)
class SoundEvent:
    id: int
    sprite_id: str
    sound_id: str
    start_tick: int
    end_tick: int
    source_offset: float = 0  # Seconds after the sound's trimmed beginning.
    changes: tuple = ()


class RuntimeDiagnostic(ValueError):
    def __init__(self, sprite, block, tick, message):
        self.sprite_id, self.block_id, self.tick = sprite, block, tick
        super().__init__(f"Sprite {sprite}, block {block}, tick {tick}: {message}")


class EvaluationCancelled(ValueError):
    pass


class CustomPending(Exception):
    """Suspend an expression until its custom invocation returns."""


@dataclass
class Frame:
    body: tuple
    index: int = 0
    loop: str | None = None
    remaining: int = 0
    yielded: bool = False
    loop_kind: str | None = None


@dataclass
class Invocation:
    id: int
    sprite: str
    stack: str
    frames: list
    due: int
    condition: str | None = None
    waiting_sounds: tuple[int, ...] = ()
    parameters: dict = field(default_factory=dict)
    temp_variables: dict = field(default_factory=dict)
    temp_variable_tweens: dict = field(default_factory=dict)
    parent: int | None = None
    return_expression: str | None = None
    waiting_custom: int | None = None
    call_depth: int = 0
    expression_values: dict = field(default_factory=dict)
    read_context: tuple | None = None
    resume_context: tuple | None = None
    retry_frame: Frame | None = None
    event_trigger: tuple | None = None


class DropdownInputs(Mapping):
    """Resolve embedded dropdown reporters only when their input is used."""

    def __init__(self, evaluator, node, task):
        self.evaluator, self.node, self.task = evaluator, node, task
        self.raw = node_inputs(node)
        self.specs = {spec.name: spec for spec in block_input_specs(node)}

    def __getitem__(self, name):
        item = self.raw[name]
        spec = self.specs.get(name)
        if isinstance(item, Block) and spec is not None and spec.type in DROPDOWN_TYPES:
            return self.evaluator.dropdown(item, spec.type, self.task, self.node.id)
        return item

    def __iter__(self):
        return iter(self.raw)

    def __len__(self):
        return len(self.raw)


@dataclass
class Execution:
    tick: int
    sprites: dict
    tasks: dict = field(default_factory=dict)
    starts: int = 0
    serial: int = 0
    tweens: dict = field(default_factory=dict)
    variables: dict = field(default_factory=dict)
    variable_tweens: dict = field(default_factory=dict)
    sounds: list = field(default_factory=list)
    sound_effects: dict = field(default_factory=dict)
    sound_tweens: dict = field(default_factory=dict)
    sound_change_count: int = 0
    rng: random.Random = field(default_factory=lambda: random.Random(0))


@dataclass(frozen=True)
class Evaluation:
    sprites: dict
    variables: dict = field(default_factory=dict)


class ProjectEvaluator:
    """Capture saved code, never raster pixels. Queries return independent values.

    Ready invocations sort by saved sprite/stack priority then invocation serial.
    Checkpoints hold only interpreter state and are bounded in both count and bytes.
    """

    def __init__(self, project, *, reference=False):
        self.progress = getattr(project, "evaluation_progress", None)
        self.end = project.duration_ticks
        self.order = list(project.execution_order)
        self.variable_names = tuple(project.variables)
        self.broadcast_names = tuple(project.broadcasts)
        sprites = {t.sprite.id: t.sprite for t in project.visual_tracks}
        self.initial_layers = {t.sprite.id: index + 1 for index, t in enumerate(project.visual_tracks)}
        self.sprite_names = {t.sprite.id: t.name for t in project.visual_tracks}
        self.programs = {sid: deepcopy(sprites[sid].program) for sid in self.order}
        self.costumes = {sid: {c.id: c.name for c in sprites[sid].costumes} for sid in self.order}
        self.costume_order = {sid: tuple(costumes) for sid, costumes in self.costumes.items()}
        self.sounds = {sid: {s.id: max(0, s.duration_ms - s.trim_ms)
                             for s in sprites[sid].sounds} for sid in self.order}
        self.sound_names = {sid: {s.id: s.name for s in sprites[sid].sounds} for sid in self.order}
        self.nodes = {n.id: n for p in self.programs.values() for n in p.nodes()}
        self.stacks = {s.id: s for p in self.programs.values() for s in p.stacks}
        self.custom_definitions = {s.event.id: (sid, s) for sid, p in self.programs.items()
                                   for s in p.stacks if isinstance(s.event, CustomHat)}
        self.priority = {st: (i, j) for i, sid in enumerate(self.order)
                         for j, st in enumerate(self.programs[sid].execution_order)}
        self.hats = []
        self.receivers = {}
        self.dynamic_receivers = []
        for sid in self.order:
            for st in self.programs[sid].execution_order:
                stack = self.stacks[st]
                if stack.event is None or isinstance(stack.event, CustomHat):
                    continue
                dynamic = isinstance(stack.event.mode, Block) or isinstance(stack.event.broadcast, Block)
                if dynamic and (isinstance(stack.event.mode, Block) or stack.event.mode == "receive"):
                    self.dynamic_receivers.append((self.priority[st], sid, st))
                if stack.event.mode == "receive" and not dynamic:
                    self.receivers.setdefault(stack.event.broadcast, []).append((self.priority[st], sid, st))
                elif stack.event.mode == "tick" or isinstance(stack.event.mode, Block):
                    self.hats.append((0 if isinstance(stack.event.tick, Block) else stack.event.tick, self.priority[st], sid, st))
        self.hats.sort()
        for listeners in self.receivers.values():
            listeners.sort()
        self.initial = Execution(-1, {
            sid: SpriteState(0, 0, self.costume_order[sid][0], True, layer=self.initial_layers[sid])
            for sid in self.order}, variables={name: 0 for name in self.variable_names},
            rng=random.Random(project.random_seed))
        self.state = deepcopy(self.initial)
        self.checkpoints = OrderedDict()
        self.checkpoint_bytes = 0
        self.steps = 0
        safe_static = (all(p.is_static for p in self.programs.values()) and len(self.stacks) <= MAX_INVOCATIONS
                       and len(self.nodes) <= MAX_INSTRUCTIONS)
        self.static = (None if reference or not safe_static else
                       {sid: sprite_evaluator(sprites[sid]) for sid in self.order})

    @classmethod
    def for_sprite(cls, sprite, duration=MAX_PROJECT_TICK):
        from types import SimpleNamespace
        return cls(SimpleNamespace(duration_ticks=duration,
                                   random_seed=0,
                                   variables=[], broadcasts=[],
                                   execution_order=[sprite.id],
                                   visual_tracks=[SimpleNamespace(sprite=sprite, name=sprite.name)]))

    def _spawn(self, sid, stack_id, tick, signal=None):
        if len(self.state.tasks) >= MAX_INVOCATIONS:
            raise ValueError("Concurrent invocation limit (2048) exceeded")
        self.state.serial += 1
        task = Invocation(self.state.serial, sid, stack_id,
                          [Frame(tuple(n.id for n in self.stacks[stack_id].commands))], tick)
        event = self.stacks[stack_id].event
        if any(isinstance(v, Block) for v in node_inputs(event).values()):
            task.event_trigger = ("tick", None) if signal is None else ("receive", signal)
        self.state.tasks[task.id] = task
        return task

    def dropdown(self, reporter, socket, task, owner):
        result = text(self.expression(reporter, task))
        self.context = task.sprite, owner
        if socket in INPUT_CHOICES:
            options = [(item, item) for item in INPUT_CHOICES[socket]]
            aliases = {"event_mode": [("broadcast", "receive")], "sound_mode": [("play", "play until done")],
                       "c_block_mode": C_BLOCK_CHOICES, "wait_mode": WAIT_MODES}
            options += list(aliases.get(socket, ()))
        elif socket == "sprite":
            options = [("this sprite", "@self"), *((name, sid) for sid, name in self.sprite_names.items())]
        elif socket in ("variable", "broadcast"):
            names = self.variable_names if socket == "variable" else self.broadcast_names
            options = [("Choose " + socket, ""), *((name, name) for name in names)]
        elif socket == "costume":
            options = [*COSTUME_CHOICES, *((name, ref) for ref, name in self.costumes[task.sprite].items())]
        else:
            options = [("Choose sound", ""), ("All sounds", ALL_SOUNDS),
                       *((name, ref) for ref, name in self.sound_names[task.sprite].items())]
        for label, option in options:
            if result == label or result == option:
                return option
        raise ValueError(f"Reporter output {result!r} does not match any {socket.replace('_', ' ')} option")

    def _charge(self, node, task):
        self.budget -= 1
        self.context = task.sprite, node.id
        if self.budget < 0:
            raise ValueError("Instruction limit (100000 per tick) exceeded")

    def expression(self, expr, task):
        if isinstance(expr, Block) and expr.id in task.expression_values:
            return task.expression_values[expr.id]
        result = self._expression(expr, task)
        if isinstance(expr, Block):
            task.expression_values[expr.id] = result
        return result

    def _expression(self, expr, task):
        if not isinstance(expr, Block):
            return value(expr)
        self._charge(expr, task)
        kind = expr.kind
        args = DropdownInputs(self, expr, task)
        def read(k):
            result = self.expression(args[k], task)
            self.context = task.sprite, expr.id
            return result

        num = lambda k: number(read(k))
        state = self.state.sprites[task.sprite]
        if kind in ("custom_argument", "custom_boolean"):
            key = args["definition"], args["parameter"]
            if key not in task.parameters:
                raise ValueError("Custom input is outside its invocation")
            result = task.parameters[key]
        elif kind == "custom_reporter":
            self._call_custom(expr, task, expression=expr.id)
            raise CustomPending()
        elif kind == "tick":
            result = self.state.tick
        elif kind == "get":
            property_name = args["property"]
            source = args.get("sprite_id", "@self")
            source = task.sprite if source == "@self" else source
            state = self.state.sprites.get(source)
            if state is None:
                return 0
            if property_name == "costume name":
                result = self.costumes[source].get(state.costume_id, "")
            elif property_name in ("x position", "y position"):
                result = getattr(state, property_name[0])
            elif property_name == "layer":
                result = state.layer
            else:
                result = getattr(state, property_name + "_effect")
        elif kind == "get_var":
            result = self.state.variables.get(args["variable"], 0)
        elif kind == "get_temp_var":
            result = task.temp_variables.get(args["variable"], 0)
        elif kind == "length":
            result = len(text(read("text")))
        elif kind == "join":
            def parts():
                for index in range(len(args)):
                    self._charge(expr, task)
                    yield read(f"value_{index}")
            result = join_text(parts())
        elif kind == "contains":
            source, search = text(read("text")), text(read("search"))
            result = search in source
        elif kind == "letter":
            index = whole(read("index"), "Letter position")
            source = text(read("text"))
            result = source[index - 1:index] if index > 0 else ""
        elif kind == "extract":
            start, end = whole(read("start"), "First position"), whole(read("end"), "Last position")
            result = text(read("text"))[max(0, start - 1):max(0, end)]
        elif kind == "replace":
            search, replacement, source = text(read("search")), text(read("replacement")), text(read("text"))
            result = replace_text(source, search, replacement, args["mode"])
        elif kind == "index":
            search, source = text(read("search")), text(read("text"))
            result = source.find(search) + 1
        elif kind == "get_item":
            index = whole(read("index"), "Item position")
            source, separator = text(read("text")), text(read("separator"))
            result = text_item(source, index, separator)
        elif kind == "convert":
            source, mode = text(read("text")), args["mode"]
            result = source.upper() if mode == "uppercase" else source.lower() if mode == "lowercase" else source[::-1]
        elif kind == "is":
            result = text_test(read("value"), args["type"])
        elif kind.startswith("array_"):
            result = array_reporter(kind, {name: read(name) for name in args})
        elif kind == "compare":
            left = read("value_0")
            result = True
            for index in range((len(args) - 1) // 2):
                self._charge(expr, task)
                right = read(f"value_{index + 1}")
                a, b = comparable(left, right)
                if not COMPARISONS[args[f"operator_{index}"]](a, b):
                    result = False
                    break
                left = right
        elif kind == "logic":
            # AND binds more tightly than OR. Skip failed AND tails and true OR tails.
            result = boolean(read("value_0"))
            for index in range((len(args) - 1) // 2):
                self._charge(expr, task)
                if args[f"operator_{index}"] == "or":
                    if result:
                        break
                    result = boolean(read(f"value_{index + 1}"))
                elif result:
                    result = boolean(read(f"value_{index + 1}"))
        elif kind == "not":
            result = not boolean(read("value"))
        elif kind == "math":
            n, function = num("value"), args["function"]
            funcs = {"abs": abs, "floor": math.floor, "ceiling": math.ceil, "sqrt": math.sqrt,
                     "sin": lambda n: math.sin(math.radians(n)), "cos": lambda n: math.cos(math.radians(n)),
                     "tan": lambda n: math.tan(math.radians(n)),
                     "asin": lambda n: math.degrees(math.asin(n)), "acos": lambda n: math.degrees(math.acos(n)),
                     "atan": lambda n: math.degrees(math.atan(n)), "ln": math.log, "log": math.log10}
            if function == "tan" and abs(math.cos(math.radians(n))) < 1e-15:
                raise ValueError("Tangent is undefined at this angle")
            if function == "random":
                low, high = min(0, n), max(0, n)
                result = (self.state.rng.randint(int(low), int(high)) if n == math.floor(n) else
                          self.state.rng.uniform(low, high))
            else:
                result = funcs[function](n)
        elif kind in CALCULATE_KINDS:
            operands, operators = [num("a")], []

            def reduce_operation():
                right, left = operands.pop(), operands.pop()
                self.context = task.sprite, expr.id
                operands.append(number(ARITHMETIC[operators.pop()](left, right)))

            for index in range((len(args) - ("_selector" in args.raw)) // 2):
                if index:
                    self._charge(expr, task)
                operation = args.get("_selector", CALCULATE_SYMBOLS[kind]) if index == 0 else args[f"operator_{index}"]
                # Powers associate right to left; equal lower precedence associates left to right.
                while operators and (ARITHMETIC_PRECEDENCE[operators[-1]] > ARITHMETIC_PRECEDENCE[operation] or
                        ARITHMETIC_PRECEDENCE[operators[-1]] == ARITHMETIC_PRECEDENCE[operation] and operation != "^"):
                    reduce_operation()
                operators.append(operation)
                operands.append(num("b" if index == 0 else f"value_{index + 1}"))
            while operators:
                reduce_operation()
            result = operands[0]
        else:
            raise ValueError("Unknown reporter")
        return value(result)

    def _tween_duration(self, args, task, *, mode=None):
        mode = args["mode"] if mode is None else mode
        return (whole(self.expression(args.get("ticks", 120), task), "Tween ticks", 0, MAX_PROJECT_TICK)
                if mode == "tween" else 0)

    @staticmethod
    def _put_tween(tweens, key, tick, duration, initial, target, node_id, curve, easing):
        tweens[key] = (tick, tick + duration, initial, target, node_id, curve, easing)

    @staticmethod
    def _wait(task, tick, duration):
        if duration:
            task.due = tick + duration

    def _write_position(self, sid, **axes):
        for axis, v in axes.items():
            value(v)
            self.state.tweens.pop((sid, axis), None)
        self.state.sprites[sid] = replace(self.state.sprites[sid], **axes)

    @staticmethod
    def _graphics_amount(effect, amount):
        amount = number(amount)
        if effect == "opacity_effect":
            return max(0, min(100, amount))
        if effect == "brightness_effect":
            return max(-100, min(100, amount))
        return amount

    def _write_graphics(self, sid, effect, amount):
        self.state.tweens.pop((sid, effect), None)
        self.state.sprites[sid] = replace(self.state.sprites[sid], **{effect: self._graphics_amount(effect, amount)})

    @staticmethod
    def _sound_duration(seconds, effects):
        if seconds <= 0:
            return 0
        remaining = seconds * 120 / effects.speed
        nearest = round(remaining)
        if math.isclose(remaining, nearest, rel_tol=0, abs_tol=1e-9):
            remaining = nearest
        return max(1, math.ceil(remaining))

    def _sound_targets(self, sid, selection):
        if selection == ALL_SOUNDS:
            return tuple(self.sounds[sid])
        return (selection,) if selection in self.sounds[sid] else ()

    def _refresh_sound_waits(self, changed):
        for waiting in self.state.tasks.values():
            if changed.intersection(waiting.waiting_sounds):
                waiting.due = max(self.state.tick, *(self.state.sounds[i].end_tick for i in waiting.waiting_sounds))

    def _sound_effect(self, sid, sound_id, effects):
        if not sound_id or sound_id not in self.sounds[sid]:
            return
        if self.state.sound_effects.get((sid, sound_id), SoundEffects()) == effects:
            return
        tick = self.state.tick
        self.state.sound_effects[sid, sound_id] = effects
        for index, sound in enumerate(self.state.sounds):
            if sound.sprite_id != sid or sound.sound_id != sound_id or sound.end_tick <= tick:
                continue
            changes = sound_changes(sound)
            last = changes[-1]
            offset = last.source_offset + (tick - last.tick) / 120 * last.effects.speed
            duration = self._sound_duration(self.sounds[sid][sound_id] / 1000 - offset, effects)
            change = SoundChange(tick, offset, effects)
            if last.tick == tick:
                changes = changes[:-1] + (change,)
            else:
                self.state.sound_change_count += 1
                if self.state.sound_change_count > MAX_SOUND_CHANGES:
                    raise ValueError("Project exceeds 4096 active sound effect changes")
                changes += (change,)
            self.state.sounds[index] = replace(sound, end_tick=min(self.end, tick + duration), changes=changes)
            self._refresh_sound_waits({sound.id})

    @staticmethod
    def _clamp_sound_effect(effect, amount):
        low, high = SOUND_EFFECT_LIMITS[effect]
        return max(low, min(high, number(amount)))

    def _write_sound_effects(self, sid, sound_id, updates):
        effects = self.state.sound_effects.get((sid, sound_id), SoundEffects())
        for effect in updates:
            self.state.sound_tweens.pop((sid, sound_id, effect), None)
        self._sound_effect(sid, sound_id, replace(effects, **updates))

    def _call_custom(self, node, task, *, expression=None):
        owner, stack = self.custom_definitions[node.inputs["definition"]]
        if owner != task.sprite and not stack.event.global_scope:
            raise ValueError("This custom block is local to another sprite")
        if task.call_depth >= 32:
            raise ValueError("Custom block call depth exceeds 32 levels")
        arguments = {(stack.event.id, spec.name[4:]): self.expression(node.inputs[spec.name], task)
                     for spec in argument_specs(stack.event)}
        for spec in argument_specs(stack.event):
            if spec.type == "boolean":
                boolean(arguments[stack.event.id, spec.name[4:]])
        if len(self.state.tasks) >= MAX_INVOCATIONS:
            raise ValueError("Concurrent invocation limit (2048) exceeded")
        self.state.serial += 1
        # Execute on the definition's sprite while retaining the caller's scheduling priority.
        child = Invocation(self.state.serial, owner, task.stack,
                           [Frame(tuple(n.id for n in stack.commands))], self.state.tick,
                           parameters=arguments, parent=task.id, return_expression=expression,
                           call_depth=task.call_depth + 1)
        self.state.tasks[child.id] = child
        task.waiting_custom = child.id
        task.due = MAX_PROJECT_TICK

    def _finish_task(self, task, result=0):
        self.state.tasks.pop(task.id, None)
        parent = self.state.tasks.get(task.parent)
        if parent is not None:
            if task.return_expression is not None:
                parent.expression_values[task.return_expression] = value(result)
            parent.waiting_custom = None
            parent.due = self.state.tick
            self._processed.discard(parent.id)

    @staticmethod
    def _prepare_read(task, context):
        if task.resume_context != context:
            task.expression_values.clear()
        task.read_context = context
        task.resume_context = None

    def _run(self, task):
        task.retry_frame = None
        try:
            self._run_inner(task)
        except CustomPending:
            if task.retry_frame is not None:
                task.retry_frame.index -= 1
            task.resume_context = task.read_context
        finally:
            task.retry_frame = None

    def _run_inner(self, task):
        tick = self.state.tick
        task.waiting_sounds = ()
        if task.event_trigger is not None:
            event = self.stacks[task.stack].event
            self._prepare_read(task, ("event", event.id))
            expected, signal = task.event_trigger
            mode = self.dropdown(event.mode, "event_mode", task, event.id) if isinstance(event.mode, Block) else event.mode
            if mode != expected:
                self._finish_task(task)
                return
            if mode == "receive":
                name = self.dropdown(event.broadcast, "broadcast", task, event.id) if isinstance(event.broadcast, Block) else event.broadcast
                if name != signal:
                    self._finish_task(task)
                    return
            task.event_trigger = None
            if mode == "tick" and isinstance(event.tick, Block):
                # Resolve scheduling once at activation; a custom reporter may suspend first.
                task.event_trigger = (expected, signal)
                due = whole(self.expression(event.tick, task), "Timeline tick", 0, MAX_PROJECT_TICK - 1)
                task.event_trigger = None
                if due > tick:
                    task.due = due
                    return
        if task.condition:
            node = self.nodes[task.condition]
            self._prepare_read(task, ("condition", node.id))
            self._charge(node, task)
            if not boolean(self.expression(node.inputs["condition"], task)):
                task.due = tick + 1
                return
            task.condition = None
        while task.frames:
            task.retry_frame = None
            frame = task.frames[-1]
            if frame.index == len(frame.body):
                if frame.loop:
                    node = self.nodes[frame.loop]
                    loop_kind = frame.loop_kind or node.kind
                    self._prepare_read(task, ("loop", node.id))
                    self._charge(node, task)
                    if not frame.yielded:
                        frame.yielded = True
                        task.due = tick + 1
                        return
                    again = (loop_kind == "forever" or loop_kind == "repeat" and frame.remaining > 1
                             or loop_kind == "repeat_until" and not boolean(self.expression(node.inputs["condition"], task)))
                    if again:
                        frame.index, frame.yielded = 0, False
                        frame.remaining -= 1
                        continue
                task.frames.pop()
                continue
            node = self.nodes[frame.body[frame.index]]
            frame.index += 1
            task.retry_frame = frame
            self._prepare_read(task, ("statement", node.id))
            self._charge(node, task)
            args, kind = DropdownInputs(self, node, task), node.kind
            if "_selector" in node_inputs(node):
                kind = args["_selector"]
            read = lambda k: self.expression(args[k], task)
            num = lambda k: number(read(k))
            state = self.state.sprites[task.sprite]
            if kind == "custom_call":
                self._call_custom(node, task)
                return
            elif kind == "return":
                if task.parent is None:
                    raise ValueError("Return is outside a custom block invocation")
                result = read("value")
                self._finish_task(task, result)
                return
            elif kind in MOTION_KINDS:
                axis, v = kind[-1], num("value")
                if kind.startswith("change"):
                    v += getattr(state, axis)
                self._write_position(task.sprite, **{axis: v})
            elif kind == "go_to":
                duration = self._tween_duration(args, task)
                x, y = num("x"), num("y")
                if args["mode"] == "change":
                    x, y = state.x + x, state.y + y
                if duration:
                    curve, easing = args.get("curve", "linear"), args.get("easing", "in out")
                self._write_position(task.sprite, x=x if duration == 0 else state.x, y=y if duration == 0 else state.y)
                if duration:
                    for axis, target in (("x", x), ("y", y)):
                        self._put_tween(self.state.tweens, (task.sprite, axis), tick, duration,
                                        getattr(state, axis), target, node.id, curve, easing)
                    self._wait(task, tick, duration)
                    return
            elif kind == "rotation":
                amount = num("value")
                if args["mode"] == "change":
                    amount = number(state.rotation + amount)
                duration = self._tween_duration(args, task)
                if duration:
                    curve, easing = args.get("curve", "linear"), args.get("easing", "in out")
                self.state.tweens.pop((task.sprite, "rotation"), None)
                if duration:
                    self._put_tween(self.state.tweens, (task.sprite, "rotation"), tick, duration,
                                    state.rotation, amount, node.id, curve, easing)
                    self._wait(task, tick, duration)
                    return
                self.state.sprites[task.sprite] = replace(state, rotation=amount % 360)
            elif kind == "layering":
                amount = num("value")
                if args["mode"] == "change":
                    amount = number(state.layer + amount)
                duration = self._tween_duration(args, task)
                self.state.tweens.pop((task.sprite, "layer"), None)
                if duration:
                    self._put_tween(self.state.tweens, (task.sprite, "layer"), tick, duration,
                                    state.layer, amount, node.id, args.get("curve", "linear"), args.get("easing", "in out"))
                    self._wait(task, tick, duration)
                    return
                self.state.sprites[task.sprite] = replace(state, layer=rounded(amount))
            elif kind == "switch_costume":
                target = args["costume_id"]
                costume_id = resolve_costume(target, state.costume_id, self.costume_order[task.sprite])
                self.state.sprites[task.sprite] = replace(state, costume_id=costume_id)
            elif kind == "graphics":
                if args["mode"] in ("show", "hide"):
                    self.state.sprites[task.sprite] = replace(state, visible=args["mode"] == "show")
                    continue
                if args["mode"] == "reset":
                    for effect in GRAPHICS_EFFECTS:
                        self._write_graphics(task.sprite, effect + "_effect", 0)
                    continue
                effect = args["effect"] + "_effect"
                amount = num("value")
                if args["mode"] == "change":
                    amount = number(getattr(state, effect) + amount)
                amount = self._graphics_amount(effect, amount)
                duration = self._tween_duration(args, task)
                if duration:
                    self._put_tween(self.state.tweens, (task.sprite, effect), tick, duration,
                                    getattr(state, effect), amount, node.id, args.get("curve", "linear"), args.get("easing", "in out"))
                    self._wait(task, tick, duration)
                    return
                self._write_graphics(task.sprite, effect, amount)
            elif kind == "wait":
                duration = whole(read("ticks"), "Wait ticks", 0, MAX_PROJECT_TICK)
                if duration:
                    self._wait(task, tick, duration)
                    return
            elif kind in ("var", "temp_var"):
                name = args["variable"]
                temporary = kind == "temp_var"
                variables = task.temp_variables if temporary else self.state.variables
                tweens = task.temp_variable_tweens if temporary else self.state.variable_tweens
                if not temporary and name not in variables:
                    continue
                amount = num("value")
                if args["mode"] == "change":
                    amount = number(variables.get(name, 0) + amount)
                duration = self._tween_duration(args, task)
                if duration:
                    curve, easing = args.get("curve", "linear"), args.get("easing", "in out")
                tweens.pop(name, None)
                if duration:
                    self._put_tween(tweens, name, tick, duration, variables.get(name, 0), amount,
                                    node.id, curve, easing)
                    self._wait(task, tick, duration)
                    return
                variables[name] = amount
            elif kind == "broadcast":
                signal = args["broadcast"]
                if signal in self.broadcast_names:
                    for _, sid, stack_id in sorted([*self.receivers.get(signal, ()), *self.dynamic_receivers]):
                        self._spawn(sid, stack_id, tick, signal)
            elif kind == "sound":
                target = args["sound_id"]
                sound_ids = self._sound_targets(task.sprite, target)
                if args["mode"] == "stop":
                    stopped = {s.id for s in self.state.sounds
                               if s.sprite_id == task.sprite and s.sound_id in sound_ids and s.end_tick > tick}
                    self.state.sounds = [replace(s, end_tick=tick) if s.id in stopped else s
                                         for s in self.state.sounds]
                    self._refresh_sound_waits(stopped)
                    continue
                if args["mode"] == "reset":
                    for sound_id in sound_ids:
                        self._write_sound_effects(task.sprite, sound_id, vars(SoundEffects()))
                    continue
                offset = max(0, num("start_time"))
                started = []
                for sound_id in sound_ids:
                    length = self.sounds[task.sprite][sound_id]
                    effects = self.state.sound_effects.get((task.sprite, sound_id), SoundEffects())
                    duration = self._sound_duration(length / 1000 - offset, effects)
                    if duration:
                        if len(self.state.sounds) >= MAX_SOUND_EVENTS:
                            raise ValueError("Project exceeds 4096 sound playback events")
                        if sum(s.end_tick > tick for s in self.state.sounds) >= 64:
                            raise ValueError("Project exceeds 64 simultaneous sounds")
                        sound = SoundEvent(len(self.state.sounds), task.sprite, sound_id,
                                           tick, min(self.end, tick + duration), offset,
                                           (SoundChange(tick, offset, effects),))
                        self.state.sounds.append(sound)
                        started.append(sound.id)
                if started and args["mode"] == "play until done":
                    task.waiting_sounds = tuple(started)
                    task.due = max(self.state.sounds[i].end_tick for i in started)
                    return
            elif kind in ("sound_effect", "sound_filter"):
                target = args["sound_id"]
                sound_ids = self._sound_targets(task.sprite, target)
                mode = args["mode"]
                duration = self._tween_duration(args, task, mode=mode)
                if kind == "sound_effect":
                    amounts = {args["effect"]: num("value")}
                else:
                    kind_name = args["filter"]
                    amounts = {kind_name: num("frequency"), kind_name + "_peak": num("peak")}
                if duration:
                    curve, easing = args.get("curve", "linear"), args.get("easing", "in out")
                for sound_id in sound_ids:
                    effects = self.state.sound_effects.get((task.sprite, sound_id), SoundEffects())
                    targets = {effect: self._clamp_sound_effect(effect, getattr(effects, effect) + amount
                               if mode == "change" else amount) for effect, amount in amounts.items()}
                    if duration:
                        for effect, target in targets.items():
                            self._put_tween(self.state.sound_tweens, (task.sprite, sound_id, effect), tick, duration,
                                            getattr(effects, effect), target, node.id, curve, easing)
                    else:
                        self._write_sound_effects(task.sprite, sound_id, targets)
                if duration and sound_ids:
                    self._wait(task, tick, duration)
                    return
            elif kind in ("if", "if_else"):
                body = "else"
                for condition, candidate in conditional_branches(node):
                    if condition != "condition":
                        self._charge(node, task)
                    if boolean(read(condition)):
                        body = candidate
                        break
                task.frames.append(Frame(tuple(n.id for n in node.bodies.get(body, []))))
            elif kind in ("repeat", "forever", "repeat_until"):
                count = whole(read("count"), "Repeat count", 0, MAX_PROJECT_TICK) if kind == "repeat" else 1
                if count and (kind != "repeat_until" or not boolean(read("condition"))):
                    task.frames.append(Frame(tuple(n.id for n in node.bodies["body"]), loop=node.id, remaining=count, loop_kind=kind))
            elif kind == "wait_until":
                if not boolean(read("condition")):
                    task.condition, task.due = node.id, tick + 1
                    return
            else:
                raise ValueError("Reporter cannot execute as a statement")
        self._finish_task(task)

    def _next_tick(self):
        due = [t.due for t in self.state.tasks.values() if t.waiting_custom is None]
        if self.state.starts < len(self.hats):
            due.append(self.hats[self.state.starts][0])
        if self.state.sound_tweens:
            due.append(min(tween[1] for tween in self.state.sound_tweens.values()))
            # Audio automation needs every tick while a targeted voice is active.
            # With no active voice, interpolate only at the next event or query.
            targets = {(sid, sound_id) for sid, sound_id, _ in self.state.sound_tweens}
            if any(sound.end_tick > self.state.tick and (sound.sprite_id, sound.sound_id) in targets
                   for sound in self.state.sounds):
                due.append(self.state.tick + 1)
        if self.state.variable_tweens:
            due.append(min(tween[1] for tween in self.state.variable_tweens.values()))
        return min(due, default=None)

    def _tweens(self, tick):
        for task in self.state.tasks.values():
            for name, (start, end, a, b, node_id, curve, easing) in list(task.temp_variable_tweens.items()):
                self.context = task.sprite, node_id
                task.temp_variables[name] = value(b if tick >= end else
                    a + (b - a) * eased_progress((tick - start) / (end - start), curve, easing))
                if tick >= end:
                    del task.temp_variable_tweens[name]
        for name, (start, end, a, b, node_id, curve, easing) in list(self.state.variable_tweens.items()):
            self.context = "project", node_id
            self.state.variables[name] = value(b if tick >= end else
                a + (b - a) * eased_progress((tick - start) / (end - start), curve, easing))
            if tick >= end:
                del self.state.variable_tweens[name]
        # Copy each sprite's state once per tick, however many of its properties tween.
        sprite_updates = {}
        for (sid, axis), (start, end, a, b, node_id, curve, easing) in list(self.state.tweens.items()):
            self.context = sid, node_id
            v = b if tick >= end else a + (b - a) * eased_progress((tick - start) / (end - start), curve, easing)
            if axis.endswith("_effect"):
                v = self._graphics_amount(axis, v)
            elif axis == "rotation":
                v %= 360
            elif axis == "layer":
                v = rounded(v)
            sprite_updates.setdefault(sid, {})[axis] = value(v)
            if tick >= end:
                del self.state.tweens[sid, axis]
        for sid, fields in sprite_updates.items():
            self.state.sprites[sid] = replace(self.state.sprites[sid], **fields)
        updates = {}
        for (sid, sound_id, effect), (start, end, a, b, node_id, curve, easing) in list(self.state.sound_tweens.items()):
            self.context = sid, node_id
            if tick <= start or a == b:
                amount = a
            elif tick >= end:
                amount = b
            else:
                # Zero disables a filter. Enter/leave lowpass bypass through
                # the open cutoff, rather than nearly silencing it at 0 Hz.
                first = SOUND_EFFECT_LIMITS[effect][1] if effect == "lowpass" and a == 0 else a
                last = SOUND_EFFECT_LIMITS[effect][1] if effect == "lowpass" and b == 0 else b
                amount = first + (last - first) * eased_progress((tick - start) / (end - start), curve, easing)
            updates.setdefault((sid, sound_id), {})[effect] = self._clamp_sound_effect(effect, amount)
            if tick >= end:
                del self.state.sound_tweens[sid, sound_id, effect]
        for (sid, sound_id), fields in updates.items():
            effects = self.state.sound_effects.get((sid, sound_id), SoundEffects())
            self._sound_effect(sid, sound_id, replace(effects, **fields))

    def _checkpoint(self):
        if self.state.tick < 0 or self.state.tick in self.checkpoints:
            return
        payload = pickle.dumps(self.state, protocol=5)
        if len(payload) > MAX_CHECKPOINT_BYTES:
            return
        while self.checkpoints and (len(self.checkpoints) >= MAX_CHECKPOINTS or self.checkpoint_bytes + len(payload) > MAX_CHECKPOINT_BYTES):
            _, removed = self.checkpoints.popitem(last=False)
            self.checkpoint_bytes -= len(removed)
        self.checkpoints[self.state.tick] = payload
        self.checkpoint_bytes += len(payload)

    def evaluate(self, tick, *, cancel=None):
        with self.progress() if self.progress and cancel is None else nullcontext(cancel) as cancel:
            return self._evaluate(tick, cancel=cancel)

    def _evaluate(self, tick, *, cancel=None):
        integer(tick, "Evaluation tick", 0, MAX_PROJECT_TICK)
        tick = min(tick, self.end - 1)
        if self.static is not None:
            return Evaluation({sid: replace(evaluate(tick), layer=self.initial_layers[sid])
                               for sid, evaluate in self.static.items()},
                              {name: 0 for name in self.variable_names})
        if tick < self.state.tick:
            prior = max((t for t in self.checkpoints if t <= tick), default=None)
            self.state = pickle.loads(self.checkpoints[prior]) if prior is not None else deepcopy(self.initial)
        try:
            while (due := self._next_tick()) is not None and due <= tick:
                if cancel is not None and cancel():
                    raise EvaluationCancelled("Evaluation canceled")
                self.state.tick = due
                self.budget = MAX_INSTRUCTIONS
                self.context = ("project", "scheduler")
                self._tweens(due)
                while self.state.starts < len(self.hats) and self.hats[self.state.starts][0] == due:
                    _, _, sid, stack = self.hats[self.state.starts]
                    self.context = sid, self.stacks[stack].event.id
                    self._spawn(sid, stack, due)
                    self.state.starts += 1
                processed = set()
                self._processed = processed
                while True:
                    ready = sorted((t for t in self.state.tasks.values() if t.due <= due and t.id not in processed
                                    and t.waiting_custom is None),
                                   key=lambda t: (*self.priority[t.stack], t.id))
                    if not ready:
                        break
                    task = ready[0]
                    processed.add(task.id)
                    self._run(task)
                self.steps += 1
                if self.steps % 128 == 0:
                    self._checkpoint()
            self.state.tick = tick
            self._tweens(tick)
        except EvaluationCancelled:
            self.state = deepcopy(self.initial)
            raise
        except (ValueError, ArithmeticError, KeyError, TypeError) as error:
            diagnostic = RuntimeDiagnostic(*self.context, self.state.tick, str(error))
            self.state = deepcopy(self.initial)
            raise diagnostic from error
        return Evaluation(dict(self.state.sprites), dict(self.state.variables))

    def report(self, sprite_id, expr, tick):
        """Evaluate a detached reporter at a tick, leaving the evaluation state unchanged.

        ``expr`` is the live node: disconnected code is not part of the saved
        evaluation, so it may be absent from or stale in this evaluator.
        """
        if self.static is not None:
            raise ValueError("Static evaluation keeps no interpreter state")
        self.evaluate(tick)
        saved = self.state
        self.state = deepcopy(saved)
        self.budget = MAX_INSTRUCTIONS
        self._processed = set()
        self.context = sprite_id, expr.id
        try:
            if len(self.state.tasks) >= MAX_INVOCATIONS:
                raise ValueError("Concurrent invocation limit (2048) exceeded")
            self.state.serial += 1
            root = Invocation(self.state.serial, sprite_id, None, [], self.state.tick)
            self.state.tasks[root.id] = root
            while True:
                try:
                    return self.expression(expr, root)
                except CustomPending:
                    pass
                # Run the innermost pending custom call until the reporter can resume.
                while root.waiting_custom is not None:
                    leaf = self.state.tasks[root.waiting_custom]
                    while leaf.waiting_custom is not None:
                        leaf = self.state.tasks[leaf.waiting_custom]
                    if leaf.due > self.state.tick:
                        raise ValueError("The custom block waits before returning, so it has no result yet")
                    self._run(leaf)
        except (ArithmeticError, KeyError, TypeError) as error:
            raise ValueError(str(error)) from error
        finally:
            self.state = saved

    def change_ticks(self, *, cancel=None):
        with self.progress() if self.progress and cancel is None else nullcontext(cancel) as cancel:
            yield from self._change_ticks(cancel=cancel)

    def _change_ticks(self, *, cancel=None):
        """Stream candidate visual boundaries, jumping over inactive time."""
        if self.static is not None:
            yield from sorted({0, *(t for p in self.programs.values() for t in p.event_ticks() if t < self.end)})
            return
        self.state = deepcopy(self.initial)
        tick = 0
        while tick < self.end:
            self.evaluate(tick, cancel=cancel)
            yield tick
            due = self._next_tick()
            if self.state.tweens:
                tick += 1
            elif due is None:
                break
            else:
                tick = due


def pixel_position(state):
    return rounded(state.x), rounded(state.y)
