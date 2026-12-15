"""Qt-free block vocabulary, socket types, and defaults shared by model and UI."""

from dataclasses import dataclass

from .easing import TWEEN_CURVES, EASING_DIRECTIONS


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
define("go_to", "Animation", "position", [N("mode", "position_mode", "set"), N("x"), N("y"),
       N("ticks", default=120, optional=True),
       N("curve", "tween_curve", "linear", optional=True), N("easing", "tween_easing", "in out", optional=True)],
       help="Set X/Y to absolute coordinates, change X/Y by signed amounts, or tween to X/Y over ticks. "
            "Both coordinates are evaluated before either changes. Tween uses a curve and easing direction. "
            "Back and elastic can overshoot. "
            "Later coordinate writes cancel that axis. The stack resumes at completion.")
define("rotation", "Animation", "rotation", [N("mode", "position_mode", "set"), N("value"),
       N("ticks", default=120, optional=True), N("curve", "tween_curve", "linear", optional=True),
       N("easing", "tween_easing", "in out", optional=True)],
       help="Set rotation clockwise in degrees, change it by a signed amount, or tween to an angle over ticks. "
            "Displayed rotation wraps to 0–359 degrees. A negative change turns counterclockwise. "
            "Tween uses type and easing, and the stack resumes at completion. Later rotation writes cancel its tween.")
GRAPHICS_EFFECTS = ("color", "fisheye", "whirl", "pixelate", "mosaic", "brightness", "opacity")
GET_PROPERTIES = ("x position", "y position", "costume name", "layer", *GRAPHICS_EFFECTS)
define("tick", "Reporters", "tick", result="number",
       help="Read the current timeline tick (120 ticks per second), starting at 0.")
define("get", "Reporters", "get", [N("property", "sprite_property", "x position"), N("sprite_id", "sprite", "@self")], result="value",
       help="Read a sprite's current position, layer, costume name, or graphics effect amount.")
define("switch_costume", "Animation", "costume", [N("costume_id", "costume", "")])
define("graphics", "Animation", "graphics", [N("mode", "graphics_mode", "set"),
       N("effect", "graphics_effect", "color"), N("value"), N("ticks", default=120, optional=True),
       N("curve", "tween_curve", "linear", optional=True), N("easing", "tween_easing", "in out", optional=True)],
       help="Set, change, or tween a sprite effect. Color shifts hue on a 0–255 scale (256 is one full turn). "
            "Fisheye bulges with positive amounts and pinches with negative amounts. Whirl twists the center in degrees. "
            "Pixelate uses the absolute amount / 10 as the pixel block size; mosaic repeats the costume in tiles, "
            "adding one tile per axis for each 10 effect units. Zero restores the original appearance. "
            "Opacity increases transparency from 0 (unchanged) to 100 (invisible). "
            "Brightness runs from -100 (black) through 0 (unchanged) to 100 (white). Stored costume pixels stay unchanged. "
            "Tween reaches the target over ticks using type and easing, then resumes the stack. "
            "Later writes replace that effect's tween. Reset cancels every graphics tween and restores all "
            "seven effects to zero, ignoring the other inputs and leaving stored costume pixels unchanged. "
            "Show and hide change visibility immediately, ignoring the other inputs and preserving the costume, "
            "position, and effects, including active tweens.")
define("layering", "Animation", "layer", [N("mode", "position_mode", "set"), N("value", default=1),
       N("ticks", default=120, optional=True), N("curve", "tween_curve", "linear", optional=True),
       N("easing", "tween_easing", "in out", optional=True)],
       help="Set a sprite's layer number, change it by a signed amount, or tween to a layer over ticks. "
            "Layers start at 1 at the back; higher numbers draw in front. Negative layers are allowed. "
            "Values round to the nearest whole number, including each tick of a tween; halves round away from zero. "
            "Equal layers keep their initial row order. Layer changes appear as keyframes on the sprite's row. "
            "Tween uses type and easing and waits for completion. Later layer writes cancel its tween.")
define("sound", "Sound", "sound", [N("mode", "sound_mode", "start"), N("start_time"),
       N("sound_id", "sound", "")],
       help="Play a sound from a position in seconds after its trimmed beginning. "
            "Start continues immediately; play waits for the remaining audio. "
            "Negative positions start at zero; positions at or past the end do nothing. "
            "Stop ends active plays of the selected sound and resumes stacks waiting on them. "
            "Reset restores its volume to 100%, pitch to 0, and disables both filters. "
            "Stop and reset ignore start time and continue immediately. All sounds targets every sound in this sprite; "
            "play starts them together and waits for them all.")
define("sound_effect", "Sound", "effect", [N("mode", "sound_effect_mode", "set"),
       N("effect", "sound_effect", "volume"), N("sound_id", "sound", ""), N("value", default=100),
       N("ticks", default=120, optional=True), N("curve", "tween_curve", "linear", optional=True),
       N("easing", "tween_easing", "in out", optional=True)],
       help="Set or change the selected sound's volume (0–200%, multiplying its asset volume) or pitch "
            "(-36 to 36 semitones). Pitch changes speed too: +12 doubles it. Applies to active and future "
            "plays, including overlaps; play follows pitch changes. Values are clamped. "
            "All sounds applies the effect to every sound in this sprite. "
            "Tween reaches the target over ticks using type and easing, then resumes the stack. "
            "Later writes cancel the tween for that effect; reset cancels every sound tween.")
define("sound_filter", "Sound", "filter", [N("mode", "sound_effect_mode", "set"),
       N("filter", "sound_filter", "highpass"), N("sound_id", "sound", ""),
       N("frequency", default=400), N("peak", default=.707), N("ticks", default=120, optional=True),
       N("curve", "tween_curve", "linear", optional=True), N("easing", "tween_easing", "in out", optional=True)],
       help="Set, change, or tween a sound's highpass or lowpass cutoff in Hz (0–20000; 0 turns that filter off). "
            "Highpass removes low frequencies; lowpass removes high frequencies. Peak is resonance "
            "(Q, 0.1–30); 0.707 is smooth and larger values emphasize the cutoff. Applies to active and "
            "future plays. Both filters can be used together. Values are clamped. "
            "All sounds applies the filter to every sound in this sprite. "
            "Change adds the frequency and peak amounts. Tween reaches both targets over ticks using "
            "type and easing, then resumes the stack. Later filter writes cancel that filter's tween.")

define("event", "Control", "when", [N("mode", "event_mode", "tick"), N("tick"),
       N("broadcast", "broadcast", "", optional=True)])
define("wait", "Control", "wait", [N("ticks", default=30)],
       help="Wait in ticks (120 per second). Zero continues immediately. The End bar sets project length.")
WAIT_MODES = (("ticks", "wait"), ("until", "wait_until"))
C_BLOCK_CHOICES = (("if", "if"), ("loop", "repeat"), ("loop until", "repeat_until"), ("forever", "forever"))
C_BLOCK_KINDS = tuple(kind for _, kind in C_BLOCK_CHOICES) + ("if_else",)
C_BLOCK_HELP = ("Choose if, loop, loop until, or forever. If runs the first matching branch; "
                "use + and - to add or remove else branches. Loop repeats the body a counted number of times. "
                "Loop until checks its condition before each iteration and stops when it is true. "
                "Forever repeats without finishing. Every loop iteration yields at least one tick; "
                "the project End still limits playback and export. Changing modes keeps the main body; "
                "unused reporters and additional branch statements detach beside the block.")
define("repeat", "Control", "loop", [N("count", default=10)], ["body"], help=C_BLOCK_HELP)
define("forever", "Control", "forever", bodies=["body"], help=C_BLOCK_HELP)
define("if", "Control", "if", [N("condition", "boolean", False)], ["body"], help=C_BLOCK_HELP)
define("if_else", "Control", "if", [N("condition", "boolean", False)], ["body", "else"], help=C_BLOCK_HELP)
define("wait_until", "Control", "wait", [N("condition", "boolean", False)],
       help="Wait until the Boolean condition becomes true. Check it at this tick and again on each later tick. "
            "Other stacks can change values it reads while this stack waits. The End bar still limits playback.")
define("repeat_until", "Control", "loop until", [N("condition", "boolean", False)], ["body"], help=C_BLOCK_HELP)
CALCULATE_KINDS = ("add", "subtract", "multiply", "divide", "power", "mod")
CALCULATE_OPERATORS = ("+", "-", "*", "/", "^", "mod")
CALCULATE_SYMBOLS = dict(zip(CALCULATE_KINDS, CALCULATE_OPERATORS))
for kind, label in CALCULATE_SYMBOLS.items():
    define(kind, "Reporters", label, [N("a"), N("b", default=1)], result="number",
           help="Calculate with normal math precedence. Use + and - to add or remove inputs; each gap has its own operator.")
CHAIN_KINDS = ("compare", "logic", "join", *CALCULATE_KINDS)
COMPARISON_OPERATORS = ("<", "=", ">", "≥", "≤", "!=")
LOGIC_OPERATORS = ("and", "or")
for kind, socket, default, operation in (("compare", "value", 0, "<"),
                                          ("logic", "boolean", False, "and")):
    define(kind, "Booleans", kind,
           [N("value_0", socket, default), N("operator_0", kind + "_operator", operation),
            N("value_1", socket, default)], result="boolean",
           help=("Compare adjacent values; every comparison must pass. Stops at the first failure."
                 if kind == "compare" else "Combine booleans with AND before OR, skipping inputs that cannot affect the result."))
define("not", "Booleans", "not", [N("value", "boolean", False)], result="boolean")
MATH_FUNCTIONS = ("abs", "floor", "ceiling", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "ln", "log", "random")
INPUT_CHOICES = {"function": MATH_FUNCTIONS, "tween_curve": TWEEN_CURVES, "tween_easing": EASING_DIRECTIONS,
                 "event_mode": ("tick", "receive"),
                 "variable_mode": ("set", "change", "tween"),
                 "position_mode": ("set", "change", "tween"),
                 "sound_effect_mode": ("set", "change", "tween"),
                 "coordinate_mode": ("set", "change"), "sprite_property": GET_PROPERTIES,
                 "graphics_mode": ("change", "set", "tween", "reset", "show", "hide"),
                 "graphics_effect": GRAPHICS_EFFECTS,
                 "sound_mode": ("start", "play until done", "stop", "reset"),
                 "sound_effect": ("volume", "pitch"), "sound_filter": ("highpass", "lowpass"),
                 "compare_operator": COMPARISON_OPERATORS, "logic_operator": LOGIC_OPERATORS,
                 "calculate_operator": CALCULATE_OPERATORS}
define("math", "Reporters", "math", [N("function", "function", "abs"), N("value")], result="number",
       help="Random chooses between 0 and the input: inclusive whole numbers for integer bounds, "
            "decimals for fractional bounds. Negative bounds work too. Set seed below the code "
            "workspace to reproduce the same sequence in playback, scrubbing, and export.")

define("length", "Reporters", "length of", [N("text", "value", "apple")], result="number",
       help="Count characters in text. Numbers and Booleans are converted to text.")
define("join", "Reporters", "join", [N("value_0", "value", "apple"), N("value_1", "value", "banana")],
       result="text", help="Join inputs as text without adding spaces. Use + and - to add or remove inputs.")
define("contains", "Booleans", "contains", [N("text", "value", "apple"), N("search", "value", "a")],
       result="boolean", help="Check whether text contains the search text. Matching is case-sensitive.")
define("letter", "Reporters", "letter", [N("index", default=1), N("text", "value", "suspicious")],
       result="text", help="Get one character at a position starting at 1. Missing positions return empty text.")

define("extract", "Reporters", "letters", [N("start", default=1), N("end", default=3),
       N("text", "value", "suspicious")], result="text",
       help="Extract characters from the first position through the last, including both. Positions start at 1. "
            "Positions outside the text are clipped; a reversed range returns empty text.")
define("replace", "Reporters", "replace", [N("mode", "replace_mode", "first"),
       N("search", "value", "Scratch"), N("replacement", "value", "5graft"),
       N("text", "value", "Scratch is brilliant!")], result="text",
       help="Replace the first match, last match, or all matches in text. Matching is case-sensitive. "
            "An empty search leaves text unchanged.")
define("index", "Reporters", "index of", [N("search", "value", "brilliant"),
       N("text", "value", "5graft is brilliant!")], result="number",
       help="Find the first matching text position, starting at 1. Return 0 when no match exists. Matching is case-sensitive.")
define("get_item", "Reporters", "get item", [N("index", default=2), N("text", "value", "apple|banana"),
       N("separator", "value", "|")], result="text",
       help="Split text by a separator and get an item, starting at 1. Missing items return empty text. "
            "An empty separator selects individual characters.")
define("convert", "Reporters", "convert", [N("text", "value", "apple"), N("mode", "text_conversion", "uppercase")],
       result="text", help="Convert text to uppercase, lowercase, or reversed character order.")
define("is", "Booleans", "is", [N("value", "value", "apple"), N("type", "text_test", "text")], result="boolean",
       help="Test for text, a finite number (including numeric text), uppercase, or lowercase. "
            "Case tests ignore uncased characters and require at least one letter with case.")
INPUT_CHOICES.update({"replace_mode": ("first", "last", "all"),
                      "text_conversion": ("uppercase", "lowercase", "reversed"),
                      "text_test": ("text", "number", "uppercase", "lowercase")})
INPUT_CHOICES.update({"c_block_mode": tuple(kind for _, kind in C_BLOCK_CHOICES),
                      "wait_mode": tuple(kind for _, kind in WAIT_MODES)})
DROPDOWN_TYPES = (*INPUT_CHOICES, "costume", "sound", "sprite", "variable", "broadcast")

# Input names and literal words in workspace order; @label is the draggable block label.
TEXT_BLOCK_LAYOUTS = {
    "length": ("@label", "text"),
    "join": ("@label",),  # Followed by its expandable inputs.
    "contains": ("text", "@label", "search", "?"),
    "letter": ("@label", "index", "of", "text"),
    "extract": ("@label", "start", "to", "end", "of", "text"),
    "replace": ("@label", "mode", "search", "with", "replacement", "in", "text"),
    "index": ("@label", "search", "in", "text"),
    "get_item": ("@label", "index", "of", "text", "split by", "separator"),
    "convert": ("@label", "text", "to", "mode"),
    "is": ("@label", "value", "type", "?"),
}
define("get_var", "Variables", "get var", [N("variable", "variable", "")], result="number",
       help="Read a project variable. Variables start at zero each playback.")
define("var", "Variables", "var", [N("mode", "variable_mode", "set"), N("variable", "variable", ""),
       N("value"), N("ticks", default=120, optional=True), N("curve", "tween_curve", "linear", optional=True),
       N("easing", "tween_easing", "in out", optional=True)],
       help="Set, change, or tween a project variable. Tween waits for the chosen number of ticks.")

define("get_temp_var", "Temporary", "get temp var", [N("variable", "temp_variable", "temp")], result="number",
       help="Read a temporary variable by typing its name. Unset names read as zero. "
            "Values exist only in this execution of this stack, including across waits and loops.")
define("temp_var", "Temporary", "temp var", [N("mode", "variable_mode", "set"),
       N("variable", "temp_variable", "temp"), N("value"), N("ticks", default=120, optional=True),
       N("curve", "tween_curve", "linear", optional=True), N("easing", "tween_easing", "in out", optional=True)],
       help="Set, change, or tween a temporary variable by typing its name. Values start at zero and are local "
            "to this execution of this stack. Other stacks, sprites, and custom calls have separate values. "
            "Tween waits for the chosen number of ticks.")

define("array_length", "Arrays", "length of array", [N("array", "value", "[1,2,3,4]")], result="number",
       help="Count the items in a JSON array.")
define("array_item", "Arrays", "item", [N("index", default=1), N("array", "value", "[1,2,3,4]")], result="value",
       help="Read an item starting at 1; -1 reads the last item. Missing items return empty text. "
            "Nested arrays and objects return JSON text; null returns empty text.")
define("array_items", "Arrays", "items", [N("start", default=2), N("end", default=3),
       N("array", "value", "[1,2,3,4]")], result="text",
       help="Return a JSON array containing the inclusive range of items. Positions start at 1. "
            "Bounds are clipped; negative slice bounds count from the end.")
define("array_insert", "Arrays", "insert", [N("item", "value", "fav"), N("index", default=2),
       N("array", "value", '["love","follow"]')], result="text",
       help="Return an array with the item inserted at the position, starting at 1. "
            "Positions past the end append; nonpositive positions count back from the end. "
            "JSON array/object items are inserted as nested values.")
define("array_replace", "Arrays", "replace item", [N("index", default=2),
       N("array", "value", '["love","heart","follow"]'), N("item", "value", "fav")], result="text",
       help="Return an array with the item replaced at a position starting at 1. "
            "Positions past the end extend with null; nonpositive positions leave it unchanged.")
define("array_delete", "Arrays", "delete item", [N("index", default=2),
       N("array", "value", '["scratch","a","TurboWarp"]')], result="text",
       help="Return an array with one item removed at a position starting at 1. "
            "Positions past the end do nothing; nonpositive positions count back from the end.")
define("array_delete_all", "Arrays", "delete all", [N("item", "value", "a"),
       N("array", "value", '["scratch","a","TurboWarp","a","a"]')], result="text",
       help="Return an array without matching items. Matches are case-sensitive and distinguish text, "
            "numbers, and Booleans. Nested arrays and objects do not match by value.")
define("array_index", "Arrays", "item # of", [N("item", "value", "scratch"),
       N("array", "value", '["scratch","TurboWarp"]')], result="number",
       help="Find the first matching item, starting at 1, or return 0. Matches are case-sensitive and "
            "distinguish text, numbers, and Booleans. Nested arrays and objects do not match by value.")
define("array_from_text", "Arrays", "array from text", [N("text", "value", "abcd")], result="text",
       help="Create a JSON array with one item per character.")
define("array_reverse", "Arrays", "reverse array", [N("array", "value", '["a","b","c","d","e","f"]')],
       result="text", help="Return an array with its items in reverse order.")
define("array_flat", "Arrays", "flat array", [N("array", "value", "[[1],2,[3,4],[5,[6]]]"),
       N("depth", default=2)], result="text", help="Flatten nested arrays by an integer depth. Zero or negative depth leaves them unchanged.")
define("array_concat", "Arrays", "array concat", [N("array", "value", '["a","b"]'),
       N("other", "value", '["c","d"]')], result="text", help="Combine two JSON arrays in order.")
define("array_create", "Arrays", "create array by", [N("text", "value", "a,b,c"), N("delimiter", "value", ",")],
       result="text", help="Split text at each delimiter into a JSON array. An empty delimiter selects individual characters.")

ARRAY_BLOCK_LAYOUTS = {
    "array_length": ("@label", "array"),
    "array_item": ("@label", "index", "of array", "array"),
    "array_items": ("@label", "start", "to", "end", "of array", "array"),
    "array_insert": ("@label", "item", "at", "index", "of array", "array"),
    "array_replace": ("@label", "index", "of", "array", "with", "item"),
    "array_delete": ("@label", "index", "of array", "array"),
    "array_delete_all": ("@label", "item", "in array", "array"),
    "array_index": ("@label", "item", "in array", "array"),
    "array_from_text": ("@label", "text"),
    "array_reverse": ("@label", "array"),
    "array_flat": ("@label", "array", "by depth", "depth"),
    "array_concat": ("@label", "array", "other"),
    "array_create": ("@label", "text", "with delimiter", "delimiter"),
}
ARRAY_PALETTE_LABELS = dict(zip(ARRAY_BLOCK_LAYOUTS, (
    "length of array", "item of array", "items of array", "insert in array", "replace in array",
    "delete item of array", "delete all in array", "item # in array", "array from text", "reverse array",
    "flat array", "array concat", "create array")))
BLOCK_LAYOUTS = {**TEXT_BLOCK_LAYOUTS, **ARRAY_BLOCK_LAYOUTS}

# Mode-based blocks: words shown before an input, in the workspace and in Full tray previews.
# A pair holds the set/tween wording and the change wording.
TWEEN_INPUTS = ("ticks", "curve", "easing")
_TWEEN_LABELS = {"ticks": "ticks", "curve": "type", "easing": "easing"}
_TO_BY = ("to", "by")
_SOUND_EFFECT_LABELS = {"sound_id": "of sound", "value": _TO_BY, "frequency": ("to frequency", "by frequency"),
                        "peak": "Hz peak (Q)", **_TWEEN_LABELS}
INPUT_LABELS = {
    "go_to": {"x": "x", "y": "y", **_TWEEN_LABELS},
    "rotation": {"value": _TO_BY, **_TWEEN_LABELS},
    "layering": {"value": _TO_BY, **_TWEEN_LABELS},
    "graphics": {"value": ("effect to", "effect by"), **_TWEEN_LABELS},
    "sound": {"start_time": "from"},
    "sound_effect": _SOUND_EFFECT_LABELS,
    "sound_filter": _SOUND_EFFECT_LABELS,
    "var": {"value": _TO_BY, **_TWEEN_LABELS},
    "temp_var": {"value": _TO_BY, **_TWEEN_LABELS},
    "get": {"sprite_id": "of"},
}
TWEEN_KINDS = tuple(kind for kind, labels in INPUT_LABELS.items() if "ticks" in labels)


def input_label(kind, name, mode):
    """The word shown before an input of a mode-based block, if any."""
    label = INPUT_LABELS.get(kind, {}).get(name)
    return label[mode == "change"] if isinstance(label, tuple) else label


def input_suffix(kind, name, inputs):
    """The unit shown after an input, if any."""
    if kind == "sound_effect" and name == "value":
        return "%" if inputs.get("effect") == "volume" else "semitones"
    return None
define("broadcast", "Control", "broadcast", [N("broadcast", "broadcast", "")],
       help="Start every matching receive stack, including stacks on this sprite.")
define("custom_define", "Custom", "define")
define("custom_call", "Custom", "custom block")
define("custom_reporter", "Custom", "custom block", result="value")
define("custom_argument", "Custom", "input", result="value")
define("custom_boolean", "Custom", "input", result="boolean")
CUSTOM_NODE_KINDS = ("custom_call", "custom_reporter", "custom_argument", "custom_boolean")
define("return", "Custom", "return", [N("value", "value", 0)],
       help="Return a value from this custom block and stop its invocation.")
CATEGORIES = ("Animation", "Sound", "Control", "Booleans", "Reporters", "Arrays", "Variables", "Temporary", "Custom")
REPORTERS = tuple(k for k, d in BLOCKS.items() if d.result)
STATEMENTS = tuple(k for k, d in BLOCKS.items() if not d.result and k not in ("event", "custom_define"))

# Shared UI families; the chosen operation remains the node's executable kind.
OPERATOR_FAMILIES = (("calculate", CALCULATE_KINDS),)
OPERATOR_CHOICES = {kind: kinds for _, kinds in OPERATOR_FAMILIES for kind in kinds}
OPERATOR_LABELS = {kind: label for label, kinds in OPERATOR_FAMILIES for kind in kinds}
CONDITIONALS = ("if", "if_else")
PALETTE_KINDS = tuple(k for k in BLOCKS if k not in (
                      "if_else", "set_x", "set_y", "change_x", "change_y",
                      "repeat", "repeat_until", "forever", "wait_until", "custom_define", "custom_call",
                      "custom_reporter", "custom_argument", "custom_boolean") and
                      (k not in OPERATOR_CHOICES or k == OPERATOR_CHOICES[k][0]))


def palette_label(kind):
    if kind in TEXT_BLOCK_LAYOUTS:
        return {"get_item": "get item", "extract": "letters"}.get(kind, kind)
    if kind in ARRAY_PALETTE_LABELS:
        return ARRAY_PALETTE_LABELS[kind]
    if kind in C_BLOCK_KINDS:
        return "c-block"
    if kind == "rotation":
        return "rotate"
    if kind == "layering":
        return "layering"
    return OPERATOR_LABELS.get(kind, BLOCKS[kind].label)


def accepts(socket, result):
    return socket in DROPDOWN_TYPES or socket == "value" or socket == result or result == "value" and socket in ("number", "text", "boolean")
