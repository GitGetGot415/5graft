"""Check version.txt before a release; see src/fivegraft/versioning.py for the numbering rules.

Usage: python scripts/check_release_version.py [latest published tag]

The version must be valid and newer than the latest release. If the project format
(SCHEMA_VERSION) or the settings format (SETTING_VERSION) changed since that release, the
release migrates saved data and must raise the minor (or major) version. A minor release
without a format change is allowed with a warning. Errors and warnings are printed as
GitHub Actions annotations; the exit status is 1 when the release must not be published.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from fivegraft.versioning import bump_kind, parse_version  # noqa: E402  (needs src on the path)

FORMATS = {
    "project format": ("src/fivegraft/project_io.py", "SCHEMA_VERSION"),
    "settings format": ("src/fivegraft/settings.py", "SETTING_VERSION"),
}


def format_number(source: str, name: str) -> int:
    match = re.search(rf"^{name} = ([0-9]+)$", source, re.MULTILINE)
    if match is None:
        raise ValueError(f"{name} was not found")
    return int(match.group(1))


def check(new_text: str, previous_tag: str, current: dict[str, str],
          previous: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (errors, warnings); current and previous map each format's file path to its source."""
    try:
        new = parse_version(new_text)
    except ValueError as error:
        return [f"version.txt: {error}."], []
    if not previous_tag:
        return [], []
    old = parse_version(previous_tag)
    try:
        kind = bump_kind(old, new)
    except ValueError as error:
        return [f"{error}; the latest release is {previous_tag}."], []
    changed = [label for label, (path, name) in FORMATS.items()
               if format_number(current[path], name) != format_number(previous[path], name)]
    if changed and kind == "patch":
        needed = f"{old.major}.{old.minor + 1}.0"
        return [f"The {' and '.join(changed)} changed since {previous_tag}, so this release migrates "
                f"saved data: release {needed} instead of {new}."], []
    if kind == "minor" and not changed:
        return [], [f"{new} is a minor release, but neither the project nor the settings format "
                    f"changed since {previous_tag}."]
    return [], []


def main(argv: list[str]) -> int:
    previous_tag = argv[1].strip() if len(argv) > 1 else ""
    current = {path: (ROOT / path).read_text(encoding="utf-8") for path, _ in FORMATS.values()}
    previous = {}
    if previous_tag:
        for path, _ in FORMATS.values():
            # The workflow checks out full history, so the previous release's files are available.
            previous[path] = subprocess.run(["git", "show", f"{previous_tag}:{path}"], cwd=ROOT, check=True,
                                            capture_output=True, encoding="utf-8").stdout
    errors, warnings = check((ROOT / "version.txt").read_text(encoding="utf-8").strip(),
                             previous_tag, current, previous)
    for warning in warnings:
        print(f"::warning::{warning}")
    for error in errors:
        print(f"::error::{error}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
