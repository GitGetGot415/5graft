"""Qt-free block vocabulary, socket types, and defaults shared by model and UI."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Input:
    name: str
    type: str = "number"
    default: object = 0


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
    define(kind, "Motion", label, [N("value", default=10 if kind.startswith("change") else 0)])
define("go_to", "Motion", "go to", [N("x"), N("y")])
define("glide", "Motion", "glide", [N("ticks", default=120), N("x"), N("y")],
       help="Linear glide in ticks. Later coordinate writes cancel that axis. The stack resumes at completion.")
for axis in ("x", "y"):
    define(axis + "_position", "Motion", axis + " position", result="number")
define("switch_costume", "Looks", "switch costume to", [N("costume_id", "costume", "")])
for kind in ("show", "hide"):
    define(kind, "Looks", kind)
define("costume_name", "Looks", "costume name", result="text")
for axis in ("width", "height"):
    define("stage_" + axis, "Looks", "stage " + axis, result="number")
define("event", "Events", "when timeline tick", [N("tick")])
define("receive", "Events", "when I receive", [N("message_id", "message", "")])
for kind, label in (("broadcast", "broadcast"), ("broadcast_wait", "broadcast and wait")):
    define(kind, "Events", label, [N("message_id", "message", "")])
define("wait", "Control", "wait", [N("ticks", default=30)],
       help="Wait in ticks (120 per second). Zero continues immediately. The End bar sets project length.")
define("repeat", "Control", "repeat", [N("count", default=10)], ["body"])
define("forever", "Control", "forever", bodies=["body"])
define("if", "Control", "if", [N("condition", "boolean", False)], ["body"])
define("if_else", "Control", "if / else", [N("condition", "boolean", False)], ["body", "else"])
define("wait_until", "Control", "wait until", [N("condition", "boolean", False)])
define("repeat_until", "Control", "repeat until", [N("condition", "boolean", False)], ["body"])
for kind, label in (("add", "+"), ("subtract", "-"), ("multiply", "*"),
                    ("divide", "/"), ("mod", "mod"), ("random", "pick random")):
    define(kind, "Operators", label, [N("a"), N("b", default=1)], result="number")
for kind, label in (("less", "<"), ("equals", "="), ("greater", ">")):
    define(kind, "Operators", label, [N("a", "value", 0), N("b", "value", 0)], result="boolean")
for kind in ("and", "or"):
    define(kind, "Operators", kind, [N("a", "boolean", False), N("b", "boolean", False)], result="boolean")
define("not", "Operators", "not", [N("value", "boolean", False)], result="boolean")
define("round", "Operators", "round", [N("value")], result="number")
MATH_FUNCTIONS = ("abs", "floor", "ceiling", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "ln", "log", "exp", "10^")
define("math", "Operators", "math", [N("function", "function", "abs"), N("value")], result="number")
define("variable", "Variables", "variable", [N("variable_id", "variable", "")], result="value")
define("set_variable", "Variables", "set variable", [N("variable_id", "variable", ""), N("value", "value", 0)])
define("change_variable", "Variables", "change variable", [N("variable_id", "variable", ""), N("value", default=1)])
L = N("list_id", "list", "")
V = N("value", "value", "")
I = N("index", default=1)
define("list_add", "Lists", "add to list", [L, V])
define("list_delete", "Lists", "delete item", [L, I])
define("list_clear", "Lists", "delete all items", [L])
define("list_insert", "Lists", "insert item", [L, I, V])
define("list_replace", "Lists", "replace item", [L, I, V])
define("list_item", "Lists", "item of list", [L, I], result="value")
define("list_index", "Lists", "item number", [L, V], result="number")
define("list_length", "Lists", "length of list", [L], result="number")
define("list_contains", "Lists", "list contains", [L, V], result="boolean")

CATEGORIES = ("Motion", "Events", "Looks", "Control", "Operators", "Variables", "Lists")
REPORTERS = tuple(k for k, d in BLOCKS.items() if d.result)
STATEMENTS = tuple(k for k, d in BLOCKS.items() if not d.result and k not in ("event", "receive"))

# Shared UI families; the chosen operation remains the node's executable kind.
OPERATOR_FAMILIES = (("calculate", ("add", "subtract", "multiply", "divide")),
                     ("compare", ("less", "equals", "greater")))
OPERATOR_CHOICES = {kind: kinds for _, kinds in OPERATOR_FAMILIES for kind in kinds}
OPERATOR_LABELS = {kind: label for label, kinds in OPERATOR_FAMILIES for kind in kinds}
CONDITIONALS = ("if", "if_else")
PALETTE_KINDS = tuple(k for k in BLOCKS if k != "if_else" and
                      (k not in OPERATOR_CHOICES or k == OPERATOR_CHOICES[k][0]))


def palette_label(kind):
    if kind in OPERATOR_CHOICES:
        return OPERATOR_LABELS[kind] + " (" + " ".join(BLOCKS[k].label for k in OPERATOR_CHOICES[kind]) + ")"
    return BLOCKS[kind].label


def accepts(socket, result):
    return socket == "value" or socket == result or result == "value" and socket in ("number", "text", "boolean")
