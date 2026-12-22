"""App versions: MAJOR.MINOR.PATCH in version.txt, tagged vMAJOR.MINOR.PATCH on GitHub.

PATCH: an update whose saved projects and settings use the same formats as before.
MINOR: an update that migrates saved data, because the project format (SCHEMA_VERSION)
or the settings format (SETTING_VERSION) changed; it converts every earlier format.
MAJOR: reserved for something massive.

Qt-free so the release workflow can use it without installing the app.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

_PART = r"(0|[1-9][0-9]{0,8})"
_VERSION = re.compile(rf"v?{_PART}\.{_PART}\.{_PART}")


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def tag(self) -> str:
        return f"v{self}"


def parse_version(value: object) -> Version:
    """Parse "1.2.3" or "v1.2.3": three whole numbers without leading zeros or suffixes."""
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError("Versions are three whole numbers, such as 1.0.1")
    version = Version(*(int(part) for part in match.groups()))
    if version == Version(0, 0, 0):
        raise ValueError("The version must be at least 0.0.1")
    return version


def bump_kind(previous: Version, new: Version) -> str:
    """"major", "minor", or "patch": the largest part that went up from previous to new."""
    if new <= previous:
        raise ValueError(f"Version {new} must be newer than {previous}")
    if new.major != previous.major:
        return "major"
    return "minor" if new.minor != previous.minor else "patch"
