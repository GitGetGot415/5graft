#!/bin/sh
# Prepare a tested macOS release ZIP without publishing it.
set -eu

usage() {
  echo 'Usage: sh scripts/release_macos.sh [--skip-install] [--replace-archive]' >&2
  exit 2
}

skip_install=false
replace_archive=false
for option do
  case "$option" in
    --skip-install) skip_install=true ;;
    --replace-archive) replace_archive=true ;;
    *) usage ;;
  esac
done

if [ "$(uname -s)" != Darwin ]; then
  echo 'This script builds macOS releases. Run it on macOS.' >&2
  exit 1
fi

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_root"
python_exe=.venv/bin/python
release_version=$(cat version.txt)
case "$release_version" in
  ''|0*|*[!0-9]*) echo 'version.txt must contain a positive whole number.' >&2; exit 1 ;;
esac
if [ "${#release_version}" -gt 9 ]; then
  echo 'version.txt must contain at most nine digits.' >&2
  exit 1
fi

case "$(uname -m)" in
  arm64) architecture=arm64 ;;
  x86_64) architecture=x64 ;;
  *) echo 'Mac releases require Apple Silicon or Intel x64.' >&2; exit 1 ;;
esac
distribution_root=$project_root/dist
app_bundle=$distribution_root/5graft.app
archive_path=$distribution_root/5graft-v${release_version}-macos-${architecture}.zip
if [ -d "$archive_path" ]; then
  echo "Archive path is a directory: $archive_path" >&2
  exit 1
fi
if [ -e "$archive_path" ] && [ "$replace_archive" = false ]; then
  echo "Archive already exists: $archive_path. Move it, increment the version, or use --replace-archive." >&2
  exit 1
fi

if [ ! -x "$python_exe" ]; then
  if [ "$skip_install" = true ]; then
    echo '--skip-install requires an existing .venv with development dependencies installed.' >&2
    exit 1
  fi
  echo 'Creating the Python 3.13 virtual environment...'
  python3.13 -m venv .venv
fi
"$python_exe" - "$architecture" <<'PY'
import platform
import sys

expected = "arm64" if sys.argv[1] == "arm64" else "x86_64"
if sys.version_info[:2] != (3, 13) or platform.machine() != expected:
    sys.exit("macOS releases require Python 3.13 for the host architecture in .venv.")
PY

if [ "$skip_install" = false ]; then
  echo 'Installing development dependencies...'
  "$python_exe" -m pip install -e '.[dev]'
fi

echo 'Running the test suite...'
QT_QPA_PLATFORM=offscreen "$python_exe" -m pytest

echo 'Building and checking the frozen application...'
"$python_exe" -m PyInstaller --noconfirm --clean scripts/smoke.spec
QT_QPA_PLATFORM=offscreen "$distribution_root/5graft-smoke.app/Contents/MacOS/5graft-smoke" tests/fixtures/public-format-1.5graft

echo 'Building the production application...'
"$python_exe" -m PyInstaller --noconfirm --clean scripts/5graft.spec
"$python_exe" - "$app_bundle" "$release_version" <<'PY'
from pathlib import Path
import plistlib
import sys

bundle = Path(sys.argv[1])
version = sys.argv[2]
with (bundle / "Contents/Info.plist").open("rb") as source:
    info = plistlib.load(source)
if info["CFBundleVersion"] != version:
    sys.exit("The version changed during the build. Run the script again.")
if not (bundle / "Contents/MacOS/5graft").is_file():
    sys.exit("The production app executable is missing.")
versions = [path for path in (bundle / "Contents/Resources/version.txt",
                             bundle / "Contents/Frameworks/version.txt") if path.is_file()]
if not versions or any(path.read_text().strip() != version for path in versions):
    sys.exit("The bundled version is missing or changed during the build.")
inventories = [path for path in (bundle / "Contents/Resources/docs/licenses/INVENTORY.json",
                                bundle / "Contents/Frameworks/docs/licenses/INVENTORY.json") if path.is_file()]
if not inventories:
    sys.exit("The bundled dependency license inventory is missing.")
PY

echo 'Packaging the complete application bundle...'
mkdir -p "$distribution_root"
staged_archive=$(mktemp "$distribution_root/.5graft-release-XXXXXXXX")
trap 'rm -f "$staged_archive"' 0
trap 'exit 1' 1 2 3 15
ditto -c -k --sequesterRsrc --keepParent "$app_bundle" "$staged_archive"
unzip -tq "$staged_archive"
for required in \
  '5graft.app/Contents/Info.plist' \
  '5graft.app/Contents/MacOS/5graft'; do
  if ! unzip -Z -1 "$staged_archive" | grep -Fxq "$required"; then
    echo "Release archive is missing $required." >&2
    exit 1
  fi
done
if [ -e "$archive_path" ] && [ "$replace_archive" = false ]; then
  echo "Archive was created by another process: $archive_path" >&2
  exit 1
fi
mv -f "$staged_archive" "$archive_path"
trap - 0 1 2 3 15
echo "Ready to upload: $archive_path"
echo 'Extract and try the ZIP before publishing. Signing and dependency source/notices remain release tasks.'
