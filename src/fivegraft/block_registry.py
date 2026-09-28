"""Qt-free block vocabulary, socket types, and defaults shared by model and UI."""

from dataclasses import dataclass

from .easing import GLIDE_CURVES, EASING_DIRECTIONS


@dataclass(frozen=True)
class Input:
    name: str
    type: str = "number"
    default: object = 0
    optional: bool = False


@dataclass(frozen=True)
class Definition:
    category: str
    label: str
    inputs: tuple[Input, ...] = ()
    bodies: tuple[str, ...] = ()
    result: str | None = None
    help: str = ""


BLOCKS = {}


def define(kind, category, label, inputs=(), bodies=(), result=None, help=""):
    BLOCKS[kind] = Definition(category, label, tuple(inputs), tuple(bodies), result, help)


N = Input
for kind, label in (("set_x", "set x to"), ("set_y", "set y to"),
                    ("change_x", "change x by"), ("change_y", "change y by")):
    define(kind, "Animation", label, [N("value", default=10 if kind.startswith("change") else 0)])
define("go_to", "Animation", "position", [N("mode", "coordinate_mode", "set"), N("x"), N("y")],
       help="Set X/Y to absolute coordinates or change X/Y by signed amounts. "
            "Both inputs are evaluated before either coordinate changes.")
define("glide", "Animation", "glide", [N("x"), N("y"), N("ticks", default=120),
       N("curve", "glide_curve", "linear", optional=True), N("easing", "glide_easing", "in out", optional=True)],
       help="Glide to X/Y over ticks using a curve and easing direction. Back and elastic can overshoot. "
            "Later coordinate writes cancel that axis. The stack resumes at completion.")
for axis in ("x", "y"):
    define(axis + "_position", "Reporters", axis + " position", result="number")
define("switch_costume", "Animation", "set garb", [N("costume_id", "costume", "")])
for kind in ("show", "hide"):
    define(kind, "Animation", kind)
define("costume_name", "Reporters", "garb name", result="text")
define("start_sound", "Sound", "start sound", [N("sound_id", "sound", "")])
define("play_sound_until_done", "Sound", "play sound until done", [N("sound_id", "sound", "")])
define("stop_sounds", "Sound", "stop this sprite's sounds")

define("event", "Control", "when timeline tick", [N("tick")])
define("wait", "Control", "wait", [N("ticks", default=30)],
       help="Wait in ticks (120 per second). Zero continues immediately. The End bar sets project length.")
define("repeat", "Control", "repeat", [N("count", default=10)], ["body"])
define("forever", "Control", "forever", bodies=["body"])
define("if", "Control", "if", [N("condition", "boolean", False)], ["body"])
define("if_else", "Control", "if / else", [N("condition", "boolean", False)], ["body", "else"])
define("wait_until", "Control", "wait until", [N("condition", "boolean", False)])
define("repeat_until", "Control", "repeat until", [N("condition", "boolean", False)], ["body"])
for kind, label in (("add", "+"), ("subtract", "-"), ("multiply", "*"),
                    ("divide", "/"), ("power", "^"), ("mod", "mod"), ("random", "pick random")):
    define(kind, "Reporters", label, [N("a"), N("b", default=1)], result="number")
for kind, label in (("less", "<"), ("equals", "="), ("greater", ">"),
                    ("greater_equal", "≥"), ("less_equal", "≤"), ("not_equals", "!=")):
    define(kind, "Booleans", label, [N("a", "value", 0), N("b", "value", 0)], result="boolean")
for kind in ("and", "or"):
    define(kind, "Booleans", kind, [N("a", "boolean", False), N("b", "boolean", False)], result="boolean")
define("not", "Booleans", "not", [N("value", "boolean", False)], result="boolean")
MATH_FUNCTIONS = ("abs", "floor", "ceiling", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "ln", "log")
MATH_KINDS = ("math", "mod", "random")
MATH_CHOICES = (*MATH_FUNCTIONS, "mod", "random")
INPUT_CHOICES = {"function": MATH_FUNCTIONS, "glide_curve": GLIDE_CURVES, "glide_easing": EASING_DIRECTIONS,
                 "coordinate_mode": ("set", "change")}
define("math", "Reporters", "math", [N("function", "function", "abs"), N("value")], result="number")
CATEGORIES = ("Animation", "Sound", "Control", "Booleans", "Reporters")
REPORTERS = tuple(k for k, d in BLOCKS.items() if d.result)
STATEMENTS = tuple(k for k, d in BLOCKS.items() if not d.result and k != "event")

# Shared UI families; the chosen operation remains the node's executable kind.
OPERATOR_FAMILIES = (("calculate", ("add", "subtract", "multiply", "divide", "power")),
                     ("compare", ("less", "equals", "greater", "greater_equal", "less_equal", "not_equals")),
                     ("logic", ("and", "or")))
OPERATOR_CHOICES = {kind: kinds for _, kinds in OPERATOR_FAMILIES for kind in kinds}
OPERATOR_LABELS = {kind: label for label, kinds in OPERATOR_FAMILIES for kind in kinds}
CONDITIONALS = ("if", "if_else")
PALETTE_KINDS = tuple(k for k in BLOCKS if k not in (
                      "if_else", "set_x", "set_y", "change_x", "change_y", "mod", "random",
                      "repeat_until", "forever", "wait_until") and
                      (k not in OPERATOR_CHOICES or k == OPERATOR_CHOICES[k][0]))


def palette_label(kind):
    if kind in MATH_KINDS:
        return "math"
    if kind in OPERATOR_CHOICES:
        if OPERATOR_LABELS[kind] in ("compare", "logic"):
            return OPERATOR_LABELS[kind]
        return OPERATOR_LABELS[kind] + " (" + " ".join(BLOCKS[k].label for k in OPERATOR_CHOICES[kind]) + ")"
    return BLOCKS[kind].label


def accepts(socket, result):
    return socket == "value" or socket == result or result == "value" and socket in ("number", "text", "boolean")
