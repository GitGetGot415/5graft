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

SETTING_VERSION = 1
RECENT_COLOR_LIMIT = 8
DEFAULT_ROTATION_SNAP_RANGE = 3.0
MAX_ROTATION_SNAP_RANGE = 22.5
DEFAULT_SECTION_EXPANDED = {
    "selection_actions": False,
    "image_align": False,
    "image_references": False,
    "animations": True,
    "animation_stage": False,
    "sprite_sources": False,
    "sprite_instances": False,
    "keyframes": False,
    "frame_onion": False,
    "animation_exchange": False,
    "audio": False,
    "timeline": False,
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


@dataclass
class AppSettings:
    version: int = SETTING_VERSION
    appearance: str = "System"
    accent: str = "#AA7FFF"
    secondary: str = "#D47FFF"
    grid_enabled: bool = True
    rotation_snap_enabled: bool = True
    rotation_snap_range: float = DEFAULT_ROTATION_SNAP_RANGE
    rotation_handle_placement: str = "bottom"
    project_folder: str = field(default_factory=lambda: str(Path.home()))
    onion_enabled: bool = True
    onion_previous: bool = True
    onion_next: bool = False
    onion_opacity: int = 35
    onion_alignment: str = "top left"
    section_expanded: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_SECTION_EXPANDED))
    recent_colors: list[str] = field(default_factory=list)
    shortcuts: dict[str, str] = field(default_factory=default_shortcuts)

    @classmethod
    def from_json(cls, data: object) -> "AppSettings":
        if not isinstance(data, dict) or data.get("version") != SETTING_VERSION:
            return cls()
        settings = cls()
        appearance = data.get("appearance")
        if appearance in ("Light", "Dark", "System"):
            settings.appearance = appearance
        accent = data.get("accent")
        if isinstance(accent, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", accent):
            settings.accent = accent.upper()
        secondary = data.get("secondary")
        if isinstance(secondary, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", secondary):
            settings.secondary = secondary.upper()
        settings.grid_enabled = data.get("grid_enabled") if isinstance(data.get("grid_enabled"), bool) else True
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
        for key in ("onion_enabled", "onion_previous", "onion_next"):
            value = data.get(key)
            if isinstance(value, bool):
                setattr(settings, key, value)
        onion_opacity = data.get("onion_opacity")
        if isinstance(onion_opacity, int) and not isinstance(onion_opacity, bool) and 1 <= onion_opacity <= 100:
            settings.onion_opacity = onion_opacity
        alignment = data.get("onion_alignment")
        if alignment in ("top left", "top right", "bottom left", "bottom right"):
            settings.onion_alignment = alignment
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
