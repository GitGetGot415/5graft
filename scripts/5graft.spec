# Build from the repository root: python -m PyInstaller scripts/5graft.spec
from pathlib import Path
import sys
import imageio_ffmpeg
from PIL import Image

project_root = Path(SPECPATH).resolve().parent
# Spec files run outside normal package imports, including through smoke.spec.
sys.path.insert(0, str(project_root / "scripts"))
from bundle_licenses import collect_licenses

ffmpeg_exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
license_bundle = collect_licenses(project_root, ffmpeg_exe)
app_version = (project_root / "version.txt").read_text().strip()
icon_source = project_root / "assets" / "icon.png"
icon_output = project_root / "build" / "5graft-icon"
icon_output.parent.mkdir(parents=True, exist_ok=True)
with Image.open(icon_source) as source:
    source = source.convert("RGBA")
    if sys.platform == "win32":
        sizes = (16, 24, 32, 48, 64, 128, 256)
        icon = icon_output.with_suffix(".ico")
        frames = [source.resize((size, size), Image.Resampling.NEAREST) for size in sizes]
        frames[-1].save(icon, format="ICO", sizes=[(size, size) for size in sizes],
                        append_images=frames[:-1])
    elif sys.platform == "darwin":
        sizes = (32, 64, 128, 256, 512, 1024)
        icon = icon_output.with_suffix(".icns")
        frames = [source.resize((size, size), Image.Resampling.NEAREST) for size in sizes]
        frames[-1].save(icon, format="ICNS", append_images=frames[:-1])
    else:
        icon = icon_source

a = Analysis(
    [str(project_root / "src" / "fivegraft" / "__main__.py")],
    pathex=[str(project_root / "src")],
    binaries=[(str(ffmpeg_exe), "imageio_ffmpeg/binaries")],
    datas=[
        (str(project_root / "LICENSE"), "."),
        (str(project_root / "version.txt"), "."),
        (str(project_root / "assets"), "assets"),
        (str(project_root / "fonts"), "fonts"),
        (str(project_root / "docs" / "THIRD_PARTY_NOTICES.md"), "docs"),
        (str(project_root / "docs" / "ROBOTO_NOTICE.txt"), "docs"),
        (str(license_bundle), "docs/licenses"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Image imports explicitly support PNG/JPEG/WebP/BMP/GIF (and Qt SVG).
    # Pillow's AVIF plugin otherwise pulls an unused multi-megabyte decoder.
    excludes=["PIL.AvifImagePlugin", "PIL._avif"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="5graft",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="5graft")
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="5graft.app",
        icon=str(icon),
        bundle_identifier="io.github.gitgetgot415.fivegraft",
        info_plist={"LSMinimumSystemVersion": "12.0",
                    "CFBundleShortVersionString": f"{app_version}.0.0",
                    "CFBundleVersion": app_version,
                    "NSMicrophoneUsageDescription": "Record sounds for your 5graft sprites."},
    )
