"""Local application preferences and shortcut validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QKeySequence

from .tools import TOOL_INFO
from .block_registry import CATEGORIES

SETTING_VERSION = 1
BLOCK_TRAY_MODES = ("Full", "Lite", "Compact")
RECENT_COLOR_LIMIT = 8
DEFAULT_ROTATION_SNAP_RANGE = 3.0
MAX_ROTATION_SNAP_RANGE = 22.5
DEFAULT_SECTION_EXPANDED = {
    "image_align": False,
    "onion_skins": False,
    "timeline": True,
}
DEFAULT_TOOL_SHORTCUTS = {tool: info.symbol for tool, info in TOOL_INFO.items() if info.shortcut}
ACTION_LABELS = {tool: TOOL_INFO[tool].label for tool in DEFAULT_TOOL_SHORTCUTS} | {
    "undo": "Undo",
    "redo": "Redo",
    "copy_selection": "Copy selection",
    "paste_selection": "Paste selection",
    "open": "Open Project",
    "save": "Save Project",
    "zoom_in": "Zoom in",
    "zoom_out": "Zoom out",
}


def default_shortcuts() -> dict[str, str]:
    modifier = "Meta" if sys.platform == "darwin" else "Ctrl"
    return {
        **DEFAULT_TOOL_SHORTCUTS,
        "undo": f"{modifier}+Z",
        "redo": "Meta+Shift+Z" if sys.platform == "darwin" else "Ctrl+Y",
        "copy_selection": f"{modifier}+C",
        "paste_selection": f"{modifier}+V",
        "open": f"{modifier}+O",
        "save": f"{modifier}+S",
        "zoom_in": f"{modifier}++",
        "zoom_out": f"{modifier}+-",
    }


def normalize_shortcut(value: str) -> str:
    return QKeySequence(value).toString(QKeySequence.SequenceFormat.PortableText)


def shortcut_conflict(shortcuts: dict[str, str]) -> tuple[str, str] | None:
    used: dict[str, str] = {}
    for action in ACTION_LABELS:
        normalized = normalize_shortcut(shortcuts.get(action, ""))
        if not normalized:
            continue
        if normalized in used:
            return used[normalized], action
        used[normalized] = action
    return None


def default_block_colors(colors=None) -> dict[str, dict[str, str]]:
    from .appearance import LIGHT_COLORS
    colors = LIGHT_COLORS if colors is None else colors
    return {name: {"source": value if value in ("primary", "secondary") else "custom",
                   "color": colors[value] if value in ("primary", "secondary") else value}
            for name, value in colors["block_colors"].items()}


def validated_block_colors(value: object) -> dict[str, dict[str, str]] | None:
    """Validate a complete category palette, preserving custom colors and opacity."""
    if not isinstance(value, dict) or set(value) != set(CATEGORIES):
        return None
    result = {}
    for name in CATEGORIES:
        entry = value[name]
        if (not isinstance(entry, dict) or set(entry) != {"source", "color"} or
                entry["source"] not in ("primary", "secondary", "custom") or
                not isinstance(entry["color"], str) or
                not re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", entry["color"])):
            return None
        result[name] = {"source": entry["source"], "color": entry["color"].upper()}
    return result


@dataclass
class AppSettings:
    version: int = SETTING_VERSION
    appearance: str = "System"
    block_tray: str = "Full"
    block_icons: bool = True
    font: str = "W95F.otf"
    accent: str = "#AA7FFF"
    secondary: str = "#D47FFF"
    custom_background: str = "#F3F3F6"
    custom_primary: str = "#AA7FFF"
    custom_secondary: str = "#D47FFF"
    custom_text: str = "#202026"
    custom_block_text: str = "#000000"
    custom_block_colors: dict[str, dict[str, str]] = field(default_factory=default_block_colors)
    grid_enabled: bool = True
    canvas_checker_dark: bool = False
    stage_checker_dark: bool = False
    rotation_snap_enabled: bool = True
    rotation_snap_range: float = DEFAULT_ROTATION_SNAP_RANGE
    rotation_handle_placement: str = "bottom"
    project_folder: str = field(default_factory=lambda: str(Path.home()))
    onion_enabled: bool = True
    section_expanded: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_SECTION_EXPANDED))
    recent_colors: list[str] = field(default_factory=list)
    shortcuts: dict[str, str] = field(default_factory=default_shortcuts)

    @classmethod
    def from_json(cls, data: object) -> "AppSettings":
        if not isinstance(data, dict) or data.get("version") != SETTING_VERSION:
            return cls()
        settings = cls()
        appearance = data.get("appearance")
        from .appearance import appearance_options
        if appearance in appearance_options():
            settings.appearance = appearance
        if data.get("block_tray") in BLOCK_TRAY_MODES:
            settings.block_tray = data["block_tray"]
        if type(data.get("block_icons")) is bool:
            settings.block_icons = data["block_icons"]
        font = data.get("font")
        if isinstance(font, str) and Path(font).name == font and Path(font).suffix.lower() in (".otf", ".ttf", ".ttc"):
            settings.font = font
        accent = data.get("accent")
        if isinstance(accent, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", accent):
            settings.accent = accent.upper()
        secondary = data.get("secondary")
        if isinstance(secondary, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", secondary):
            settings.secondary = secondary.upper()
        for key in ("custom_background", "custom_primary", "custom_secondary", "custom_text", "custom_block_text"):
            value = data.get(key)
            if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", value):
                setattr(settings, key, value.upper())
        block_colors = validated_block_colors(data.get("custom_block_colors"))
        if block_colors is not None:
            settings.custom_block_colors = block_colors
        settings.grid_enabled = data.get("grid_enabled") if isinstance(data.get("grid_enabled"), bool) else True
        for key in ("canvas_checker_dark", "stage_checker_dark"):
            if isinstance(data.get(key), bool):
                setattr(settings, key, data[key])
        enabled = data.get("rotation_snap_enabled")
        if isinstance(enabled, bool):
            settings.rotation_snap_enabled = enabled
        snap_range = data.get("rotation_snap_range")
        if (isinstance(snap_range, (int, float)) and not isinstance(snap_range, bool) and
                math.isfinite(snap_range) and 0 <= snap_range <= MAX_ROTATION_SNAP_RANGE):
            settings.rotation_snap_range = float(snap_range)
        placement = data.get("rotation_handle_placement")
        if placement in ("closest", "top", "bottom", "left", "right"):
            settings.rotation_handle_placement = placement
        project_folder = data.get("project_folder")
        if isinstance(project_folder, str) and project_folder:
            settings.project_folder = project_folder
        if isinstance(data.get("onion_enabled"), bool):
            settings.onion_enabled = data["onion_enabled"]
        section_expanded = data.get("section_expanded")
        if isinstance(section_expanded, dict):
            for key in DEFAULT_SECTION_EXPANDED:
                if isinstance(section_expanded.get(key), bool):
                    settings.section_expanded[key] = section_expanded[key]
        recents = data.get("recent_colors")
        if isinstance(recents, list):
            settings.recent_colors = [value.upper() for value in recents[:RECENT_COLOR_LIMIT]
                                      if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{8}", value)]
        raw = data.get("shortcuts")
        if isinstance(raw, dict):
            for action in ACTION_LABELS:
                value = raw.get(action)
                if isinstance(value, str):
                    settings.shortcuts[action] = normalize_shortcut(value)
        if shortcut_conflict(settings.shortcuts):
            settings.shortcuts = default_shortcuts()
        return settings


def settings_path() -> Path:
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
    return Path(folder) / "settings.json"


def load_settings(path: Path | None = None) -> AppSettings:
    location = path or settings_path()
    try:
        return AppSettings.from_json(json.loads(location.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return AppSettings()


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    if conflict := shortcut_conflict(settings.shortcuts):
        raise ValueError(f"Duplicate shortcut: {ACTION_LABELS[conflict[0]]} and {ACTION_LABELS[conflict[1]]}")
    location = path or settings_path()
    location.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".settings-", suffix=".json", dir=location.parent)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(asdict(settings), stream, indent=2)
            stream.write("\n")
        os.replace(temporary, location)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)
