"""Ordered tool metadata shared by the canvas and interface."""

from typing import NamedTuple


class ToolInfo(NamedTuple):
    symbol: str
    label: str
    icon: str
    shortcut: bool = False


TOOL_INFO = {
    "brush": ToolInfo("B", "Brush", "Brush.png", True),
    "eraser": ToolInfo("E", "Eraser", "Eraser.png", True),
    "line": ToolInfo("L", "Straight line", "Line.png"),
    "select": ToolInfo("S", "Select and move", "Select.png", True),
    "fill": ToolInfo("G", "Fill bucket", "Fill Bucket.png", True),
    "eyedropper": ToolInfo("I", "Eyedropper", "Eyedrop.png", True),
    "text": ToolInfo("T", "Text (W95F)", "Text.png", True),
    "rectangle": ToolInfo("R", "Filled rectangle", "Filled Rectangle.png"),
    "outlined_rectangle": ToolInfo("O", "Outlined rectangle", "Outlined Rectangle.png"),
    "filled_ellipse": ToolInfo("C", "Filled ellipse", "Filled Ellipse.png"),
    "outlined_ellipse": ToolInfo("Q", "Outlined ellipse", "Outlined Ellipse.png"),
}
TOOLS = tuple(TOOL_INFO)
