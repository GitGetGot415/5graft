"""Deterministic, Qt-free project interpreter with bounded execution checkpoints."""

from collections import deque, OrderedDict
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import math
import pickle

from .code import (Block, Program, SpriteState, MAX_PROJECT_TICK, integer, node_inputs,
                   sprite_evaluator, conditional_branches)
from .values import (number, boolean, whole, rounded, comparable, equal, value,
                     validate_storage)

MAX_INSTRUCTIONS = 100_000
MAX_INVOCATIONS = 2048
MAX_CHECKPOINT_BYTES = 8 * 1024 * 1024
MAX_CHECKPOINTS = 16


class RuntimeDiagnostic(ValueError):
    def __init__(self, sprite, block, tick, message):
        self.sprite_id, self.block_id, self.tick = sprite, block, tick
        super().__init__(f"Sprite {sprite}, block {block}, tick {tick}: {message}")


class EvaluationCancelled(ValueError):
    pass


@dataclass
class Frame:
    body: tuple
    index: int = 0
    loop: str | None = None
    remaining: int = 0
    yielded: bool = False


@dataclass
class Invocation:
    id: int
    sprite: str
    stack: str
    frames: list
    due: int
    parent: int | None = None
    children: set = field(default_factory=set)
    condition: str | None = None
    draws: dict = field(default_factory=dict)


@dataclass
class Execution:
    tick: int
    sprites: dict
    data: dict
    tasks: dict = field(default_factory=dict)
    starts: int = 0
    serial: int = 0
    glides: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Evaluation:
    sprites: dict
    data: dict


class ProjectEvaluator:
    """Capture saved code/data, never raster pixels. Queries return independent values.

    Ready invocations sort by saved sprite/stack priority then invocation serial.
    Broadcast receivers and released senders join the current queue at its tail.
    Checkpoints hold only interpreter state and are bounded in both count and bytes.
    """

    def __init__(self, project, *, reference=False):
        self.width, self.height = project.width, project.height
        self.progress = getattr(project, "evaluation_progress", None)
        self.end, self.seed = project.duration_ticks, project.random_seed
        self.order = list(project.execution_order)
        sprites = {t.sprite.id: t.sprite for t in project.visual_tracks}
        self.programs = {sid: deepcopy(sprites[sid].program) for sid in self.order}
        self.costumes = {sid: {c.id: c.name for c in sprites[sid].costumes} for sid in self.order}
        self.nodes = {n.id: n for p in self.programs.values() for n in p.nodes()}
        self.stacks = {s.id: s for p in self.programs.values() for s in p.stacks}
        self.priority = {(sid, st): (i, j) for i, sid in enumerate(self.order)
                         for j, st in enumerate(self.programs[sid].execution_order)}
        self.hats = []
        self.receivers = {}
        for sid in self.order:
            for st in self.programs[sid].execution_order:
                stack = self.stacks[st]
                if stack.event is None:
                    continue
                if stack.event.message_id:
                    self.receivers.setdefault(stack.event.message_id, []).append((sid, st))
                else:
                    self.hats.append((stack.event.tick, self.priority[sid, st], sid, st))
        self.hats.sort()
        data = {d.id: deepcopy(d.initial) for d in project.definitions if d.kind != "message"}
        data.update({d.id: deepcopy(d.initial) for p in self.programs.values() for d in p.definitions})
        validate_storage(data)
        self.initial = Execution(-1, {sid: SpriteState(sprites[sid].x, sprites[sid].y) for sid in self.order}, data)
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
        return cls(SimpleNamespace(width=sprite.width, height=sprite.height, duration_ticks=duration,
                                   random_seed=0, execution_order=[sprite.id], definitions=[],
                                   visual_tracks=[SimpleNamespace(sprite=sprite)]))

    def _spawn(self, sid, stack_id, tick, parent=None):
        if len(self.state.tasks) >= MAX_INVOCATIONS:
            raise ValueError("Concurrent invocation limit (2048) exceeded")
        self.state.serial += 1
        task = Invocation(self.state.serial, sid, stack_id,
                          [Frame(tuple(n.id for n in self.stacks[stack_id].commands))], tick, parent)
        self.state.tasks[task.id] = task
        return task

    def _charge(self, node, task):
        self.budget -= 1
        self.context = task.sprite, node.id
        if self.budget < 0:
            raise ValueError("Instruction limit (100000 per tick) exceeded")

    def expression(self, expr, task):
        if not isinstance(expr, Block):
            return value(expr)
        self._charge(expr, task)
        kind = expr.kind
        args = expr.inputs
        read = lambda k: self.expression(args[k], task)
        num = lambda k: number(read(k))
        state = self.state.sprites[task.sprite]
        if kind in ("x_position", "y_position"):
            result = getattr(state, kind[0])
        elif kind == "costume_name":
            result = self.costumes[task.sprite].get(state.costume_id, "")
        elif kind in ("stage_width", "stage_height"):
            result = getattr(self, kind[6:])
        elif kind == "variable":
            result = self.state.data[args["variable_id"]]
        elif kind.startswith("list_"):
            items = self.state.data[args["list_id"]]
            if kind == "list_length":
                result = len(items)
            elif kind == "list_item":
                index = whole(read("index"), "List index")
                result = items[index - 1] if 1 <= index <= len(items) else ""
            else:
                sought = read("value")
                index = next((i + 1 for i, v in enumerate(items) if equal(v, sought)), 0)
                result = index > 0 if kind == "list_contains" else index
        elif kind in ("less", "equals", "greater"):
            a, b = comparable(read("a"), read("b"))
            result = a < b if kind == "less" else a > b if kind == "greater" else a == b
        elif kind in ("and", "or"):
            a = boolean(read("a"))
            result = (a and boolean(read("b"))) if kind == "and" else (a or boolean(read("b")))
        elif kind == "not":
            result = not boolean(read("value"))
        elif kind == "round":
            result = rounded(read("value"))
        elif kind == "math":
            n, function = num("value"), args["function"]
            funcs = {"abs": abs, "floor": math.floor, "ceiling": math.ceil, "sqrt": math.sqrt,
                     "sin": lambda n: math.sin(math.radians(n)), "cos": lambda n: math.cos(math.radians(n)),
                     "tan": lambda n: math.tan(math.radians(n)),
                     "asin": lambda n: math.degrees(math.asin(n)), "acos": lambda n: math.degrees(math.acos(n)),
                     "atan": lambda n: math.degrees(math.atan(n)), "ln": math.log, "log": math.log10,
                     "exp": math.exp, "10^": lambda n: 10.0 ** n}
            if function == "tan" and abs(math.cos(math.radians(n))) < 1e-15:
                raise ValueError("Tangent is undefined at this angle")
            result = funcs[function](n)
        else:
            a, b = num("a"), num("b")
            if kind == "add":
                result = a + b
            elif kind == "subtract":
                result = a - b
            elif kind == "multiply":
                result = a * b
            elif kind == "divide":
                result = a / b
            elif kind == "mod":
                # Floor remainder: sign follows divisor, including negative operands.
                result = a % b
            elif kind == "random":
                lo, hi = min(a, b), max(a, b)
                counter = task.draws.get(expr.id, 0)
                task.draws[expr.id] = counter + 1
                key = f"{self.seed}:{task.sprite}:{task.stack}:{task.id}:{expr.id}:{counter}".encode()
                bits = int.from_bytes(hashlib.sha256(key).digest(), "big")
                result = (int(lo) + bits % (int(hi) - int(lo) + 1) if lo == math.floor(lo) and hi == math.floor(hi)
                          else lo + (hi - lo) * ((bits >> 203) / (1 << 53)))
                if lo != hi and (lo != math.floor(lo) or hi != math.floor(hi)):
                    result = min(result, math.nextafter(hi, lo))
            else:
                raise ValueError("Unknown reporter")
        return value(result)

    def _write_position(self, sid, **axes):
        for axis, v in axes.items():
            value(v)
            self.state.glides.pop((sid, axis), None)
        self.state.sprites[sid] = replace(self.state.sprites[sid], **axes)

    def _run(self, task, queue):
        tick = self.state.tick
        if task.condition:
            node = self.nodes[task.condition]
            self._charge(node, task)
            if not boolean(self.expression(node.inputs["condition"], task)):
                task.due = tick + 1
                return
            task.condition = None
        while task.frames:
            frame = task.frames[-1]
            if frame.index == len(frame.body):
                if frame.loop:
                    node = self.nodes[frame.loop]
                    self._charge(node, task)
                    if not frame.yielded:
                        frame.yielded = True
                        task.due = tick + 1
                        return
                    again = (node.kind == "forever" or node.kind == "repeat" and frame.remaining > 1
                             or node.kind == "repeat_until" and not boolean(self.expression(node.inputs["condition"], task)))
                    if again:
                        frame.index, frame.yielded = 0, False
                        frame.remaining -= 1
                        continue
                task.frames.pop()
                continue
            node = self.nodes[frame.body[frame.index]]
            frame.index += 1
            self._charge(node, task)
            args, kind = node_inputs(node), node.kind
            read = lambda k: self.expression(args[k], task)
            num = lambda k: number(read(k))
            state = self.state.sprites[task.sprite]
            if kind in ("set_x", "set_y", "change_x", "change_y"):
                axis, v = kind[-1], num("value")
                if kind.startswith("change"):
                    v += getattr(state, axis)
                self._write_position(task.sprite, **{axis: v})
            elif kind in ("go_to", "glide"):
                duration = whole(read("ticks"), "Glide ticks", 0, MAX_PROJECT_TICK) if kind == "glide" else 0
                x, y = num("x"), num("y")
                self._write_position(task.sprite, x=x if duration == 0 else state.x, y=y if duration == 0 else state.y)
                if duration:
                    for axis, target in (("x", x), ("y", y)):
                        self.state.glides[task.sprite, axis] = (tick, tick + duration, getattr(state, axis), target, node.id)
                    task.due = tick + duration
                    return
            elif kind == "switch_costume":
                self.state.sprites[task.sprite] = replace(state, costume_id=args["costume_id"])
            elif kind in ("show", "hide"):
                self.state.sprites[task.sprite] = replace(state, visible=kind == "show")
            elif kind == "wait":
                duration = whole(read("ticks"), "Wait ticks", 0, MAX_PROJECT_TICK)
                if duration:
                    task.due = tick + duration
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
                    task.frames.append(Frame(tuple(n.id for n in node.bodies["body"]), loop=node.id, remaining=count))
            elif kind == "wait_until":
                if not boolean(read("condition")):
                    task.condition, task.due = node.id, tick + 1
                    return
            elif kind in ("broadcast", "broadcast_wait"):
                for sid, stack in self.receivers.get(args["message_id"], []):
                    child = self._spawn(sid, stack, tick, task.id if kind == "broadcast_wait" else None)
                    queue.append(child)
                    if kind == "broadcast_wait":
                        task.children.add(child.id)
                if task.children:
                    return
            elif kind in ("set_variable", "change_variable"):
                key = args["variable_id"]
                v = read("value")
                if kind == "change_variable":
                    v = number(self.state.data[key]) + number(v)
                self.state.data[key] = value(v)
                validate_storage(self.state.data)
            elif kind.startswith("list_"):
                items = self.state.data[args["list_id"]]
                index = whole(read("index"), "List index") if "index" in args else None
                v = read("value") if "value" in args else None
                if kind == "list_add":
                    items.append(v)
                elif kind == "list_clear":
                    items.clear()
                elif kind == "list_insert" and 1 <= index <= len(items) + 1:
                    items.insert(index - 1, v)
                elif kind == "list_delete" and 1 <= index <= len(items):
                    del items[index - 1]
                elif kind == "list_replace" and 1 <= index <= len(items):
                    items[index - 1] = v
                validate_storage(self.state.data)
            else:
                raise ValueError("Reporter cannot execute as a statement")
        del self.state.tasks[task.id]
        if task.parent in self.state.tasks:
            parent = self.state.tasks[task.parent]
            parent.children.discard(task.id)
            if not parent.children:
                parent.due = tick
                queue.append(parent)

    def _next_tick(self):
        due = [t.due for t in self.state.tasks.values() if not t.children]
        if self.state.starts < len(self.hats):
            due.append(self.hats[self.state.starts][0])
        return min(due, default=None)

    def _glides(self, tick):
        for (sid, axis), (start, end, a, b, node_id) in list(self.state.glides.items()):
            self.context = sid, node_id
            v = b if tick >= end else a + (b - a) * ((tick - start) / (end - start))
            self.state.sprites[sid] = replace(self.state.sprites[sid], **{axis: value(v)})
            if tick >= end:
                del self.state.glides[sid, axis]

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
            return Evaluation({sid: evaluate(tick) for sid, evaluate in self.static.items()}, deepcopy(self.initial.data))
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
                self._glides(due)
                while self.state.starts < len(self.hats) and self.hats[self.state.starts][0] == due:
                    _, _, sid, stack = self.hats[self.state.starts]
                    self.context = sid, self.stacks[stack].event.id
                    self._spawn(sid, stack, due)
                    self.state.starts += 1
                queue = deque(sorted((t for t in self.state.tasks.values() if not t.children and t.due <= due),
                                     key=lambda t: (*self.priority[t.sprite, t.stack], t.id)))
                while queue:
                    self._run(queue.popleft(), queue)
                self.steps += 1
                if self.steps % 128 == 0:
                    self._checkpoint()
            self._glides(tick)
            self.state.tick = tick
        except EvaluationCancelled:
            self.state = deepcopy(self.initial)
            raise
        except (ValueError, ArithmeticError, KeyError, TypeError) as error:
            diagnostic = RuntimeDiagnostic(*self.context, self.state.tick, str(error))
            self.state = deepcopy(self.initial)
            raise diagnostic from error
        return Evaluation(dict(self.state.sprites), deepcopy(self.state.data))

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
            if self.state.glides:
                tick += 1
            elif due is None:
                break
            else:
                tick = due


def pixel_position(state):
    return rounded(state.x), rounded(state.y)
