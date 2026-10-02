"""5graft PNG pixel editor."""

from pathlib import Path
import sys
from importlib.metadata import version

# Source checkouts and frozen bundles carry the root version file. Installed
# wheels use package metadata, generated from the same file during the build.
_version_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "version.txt"
__version__ = (_version_path.read_text(encoding="utf-8").strip()
               if _version_path.is_file() else version("fivegraft"))
