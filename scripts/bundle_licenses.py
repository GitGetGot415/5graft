"""Collect version-matched dependency notices for offline PyInstaller builds."""

from hashlib import sha256
from importlib.metadata import distribution
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import sysconfig
import tempfile


DEPENDENCIES = (
    "PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6",
    "Pillow", "imageio-ffmpeg", "velopack", "PyInstaller", "pyinstaller-hooks-contrib",
)
QT_DEPENDENCIES = DEPENDENCIES[:4]
REQUIRED_NOTICES = (
    "W95FA-OFL.txt", "W95FA-README.txt", "OpenSSL-3-LICENSE.txt", "Velopack-LICENSE.txt", "FFmpeg-COPYING.GPLv2.txt",
    "FFmpeg-COPYING.GPLv3.txt", "FFmpeg-COPYING.LGPLv2.1.txt", "FFmpeg-COPYING.LGPLv3.txt",
)


def validate_sources(project_root):
    """Reject missing, edited, or stale upstream notices before building."""
    source = project_root / "docs" / "licenses"
    manifest = json.loads((source / "SOURCES.json").read_text(encoding="utf-8"))
    required = {*REQUIRED_NOTICES, f"Qt-{manifest['qt_version']}-NOTICES.txt",
                f"Qt-for-Python-{manifest['qt_version']}-NOTICES.txt"}
    if not required <= manifest["bundled_files"].keys():
        raise RuntimeError("The dependency notice manifest is incomplete; refresh docs/licenses/SOURCES.json.")
    for name, expected in manifest["bundled_files"].items():
        path = source / name
        if path.parent != source or not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"Missing or changed dependency notice: {name}. Refresh docs/licenses/SOURCES.json.")
    font = project_root / "fonts" / "W95F.otf"
    if sha256(font.read_bytes()).hexdigest() != manifest["font_sha256"]:
        raise RuntimeError("W95FA changed; update its license and docs/licenses/SOURCES.json.")
    return manifest


def python_license(manifest):
    """Prefer the interpreter's notices, including installer-specific additions."""
    base = Path(sys.base_prefix)
    candidates = (
        base / "LICENSE.txt",
        Path(sysconfig.get_path("stdlib")) / "LICENSE.txt",
        base / "Resources" / "English.lproj" / "License.rtf",
    )
    for path in candidates:
        if path.is_file():
            return path
    version = ".".join(map(str, sys.version_info[:3]))
    if version != manifest["python_fallback_version"]:
        raise RuntimeError(f"Python {version} has no installed license file; add a version-matched fallback in docs/licenses.")
    if f"Python-{version}-LICENSE.txt" not in manifest["bundled_files"]:
        raise RuntimeError(f"The Python {version} fallback license is missing from docs/licenses/SOURCES.json.")
    return None


def collect_licenses(project_root, ffmpeg_exe):
    """Return a directory to bundle as docs/licenses; never download at build time."""
    project_root = Path(project_root).resolve()
    manifest = validate_sources(project_root)
    packages = [(name, distribution(name)) for name in DEPENDENCIES]
    for name, package in packages:
        if name in QT_DEPENDENCIES and package.version != manifest["qt_version"]:
            raise RuntimeError(f"{name} {package.version} needs matching Qt notices; refresh docs/licenses before building.")
        if name == "velopack" and package.version != manifest["velopack_version"]:
            raise RuntimeError(f"velopack {package.version} needs its matching license; refresh docs/licenses before building.")
    interpreter_license = python_license(manifest)
    if not ssl.OPENSSL_VERSION.startswith("OpenSSL 3."):
        raise RuntimeError("The Python SSL runtime changed; refresh its OpenSSL license before building.")

    build = project_root / "build"
    build.mkdir(exist_ok=True)
    # Each build's copy is only needed until PyInstaller bundles it; remove
    # earlier ones so build/ does not grow (builds in one folder never overlap).
    for previous in build.glob("5graft-licenses-*"):
        if previous.is_dir():
            shutil.rmtree(previous, ignore_errors=True)
    target = Path(tempfile.mkdtemp(prefix="5graft-licenses-", dir=build))
    shutil.copytree(project_root / "docs" / "licenses", target, dirs_exist_ok=True)
    components = []
    for name, package in packages:
        notices = []
        for item in package.files or ():
            relative = Path(item)
            if ".." in relative.parts or relative.is_absolute():
                continue
            if not relative.parts[0].endswith(".dist-info"):
                continue
            # Wheels with native code may list their bundled crates in an SBOM.
            if not (relative.name.lower().startswith(("license", "copying", "notice", "authors"))
                    or relative.parts[1:2] == ("sboms",)):
                continue
            # Preserve the original license name and subfolders from the wheel.
            destination = Path("packages") / name / Path(*relative.parts[1:])
            output = target / destination
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(item), output)
            notices.append(destination.as_posix())
        if name in QT_DEPENDENCIES:
            # Some Qt wheels (including macOS 6.8.3) omit license files from
            # dist-info. The checked-in upstream texts cover these packages;
            # validate_sources and the version check above verify that snapshot.
            notices.append(f"Qt-for-Python-{manifest['qt_version']}-NOTICES.txt")
        if name == "velopack":
            # The wheel has only an SBOM; this checked-in text matches its release tag.
            # It also covers the Update.exe that vpk adds beside the app in the download.
            notices.append("Velopack-LICENSE.txt")
        if not notices:
            raise RuntimeError(f"No license files found for {name} {package.version}; do not distribute this build.")
        components.append({"name": name, "version": package.version, "notices": sorted(notices)})

    components.append({"name": "Qt", "version": manifest["qt_version"],
                       "notices": [f"Qt-{manifest['qt_version']}-NOTICES.txt"]})
    components.append({"name": "W95FA", "sha256": manifest["font_sha256"],
                       "notices": ["W95FA-OFL.txt", "W95FA-README.txt"]})
    components.append({"name": "Roboto", "sha256": sha256((project_root / "fonts" / "Roboto-Regular.ttf").read_bytes()).hexdigest(),
                       "notices": ["Roboto-NOTICE.txt"]})

    if interpreter_license is not None:
        python_notice = "Python-" + interpreter_license.name
        shutil.copyfile(interpreter_license, target / python_notice)
    else:
        python_notice = "Python-" + manifest["python_fallback_version"] + "-LICENSE.txt"
    components.append({"name": "Python", "version": sys.version.split()[0], "notices": [python_notice]})
    components.append({"name": "OpenSSL (Python runtime)", "version": ssl.OPENSSL_VERSION, "notices": ["OpenSSL-3-LICENSE.txt"]})

    # Record the actual bundled binary, rather than assuming all wheels use the
    # same FFmpeg version or GPL/LGPL build configuration.
    executable = Path(ffmpeg_exe)
    for argument, filename in (("-version", "FFmpeg-VERSION.txt"), ("-L", "FFmpeg-LICENSE.txt")):
        result = subprocess.run([str(executable), argument], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=30, check=True)
        (target / filename).write_text(result.stdout + result.stderr, encoding="utf-8")
    components.append({"name": "FFmpeg executable", "version": (target / "FFmpeg-VERSION.txt").read_text(encoding="utf-8").splitlines()[0],
                       "sha256": sha256(executable.read_bytes()).hexdigest(),
                       "notices": ["FFmpeg-LICENSE.txt", "FFmpeg-VERSION.txt", *sorted(manifest_name for manifest_name in manifest["bundled_files"] if manifest_name.startswith("FFmpeg-COPYING."))]})
    inventory = {"app_version": (project_root / "version.txt").read_text().strip(),
                 "qt_version": manifest["qt_version"], "components": components,
                 "files": {path.relative_to(target).as_posix(): sha256(path.read_bytes()).hexdigest()
                           for path in sorted(target.rglob("*")) if path.is_file()}}
    (target / "INVENTORY.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    return target
