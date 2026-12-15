"""Ordered tool metadata shared by the canvas and interface."""

from typing import NamedTuple


class ToolInfo(NamedTuple):
    symbol: str
    label: str
    shortcut: bool = False


TOOL_INFO = {
    "brush": ToolInfo("B", "Brush", True),
    "eraser": ToolInfo("E", "Eraser", True),
    "line": ToolInfo("L", "Straight line"),
    "select": ToolInfo("S", "Select and move", True),
    "fill": ToolInfo("G", "Fill bucket", True),
    "eyedropper": ToolInfo("I", "Eyedropper", True),
    "text": ToolInfo("T", "Text", True),
    "rectangle": ToolInfo("R", "Filled rectangle"),
    "outlined_rectangle": ToolInfo("O", "Outlined rectangle"),
    "filled_ellipse": ToolInfo("C", "Filled ellipse"),
    "outlined_ellipse": ToolInfo("Q", "Outlined ellipse"),
}
TOOLS = tuple(TOOL_INFO)


def tool_icon(tool: str) -> str:
    """Each tool's icon is named after its ID in assets/."""
    return f"{tool}.png"
