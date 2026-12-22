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
icon_source = project_root / "assets" / "icon.png"
icon_output = project_root / "build" / "5graft-icon"
icon_output.parent.mkdir(parents=True, exist_ok=True)
if sys.platform != "win32":
    raise SystemExit("5graft builds only on Windows.")
with Image.open(icon_source) as source:
    source = source.convert("RGBA")
    sizes = (16, 24, 32, 48, 64, 128, 256)
    icon = icon_output.with_suffix(".ico")
    frames = [source.resize((size, size), Image.Resampling.NEAREST) for size in sizes]
    frames[-1].save(icon, format="ICO", sizes=[(size, size) for size in sizes],
                    append_images=frames[:-1])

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
# pip records install origins here, including absolute paths for editable installs.
a.datas = [entry for entry in a.datas if not Path(entry[0]).match("*.dist-info/direct_url.json")]
# 5graft paints with QtWidgets and never creates OpenGL or QML contexts. These
# files arrive only through the touch virtual-keyboard and PDF image plugins
# and Qt's software OpenGL fallback (about 40 MB).
import pefile

unused_qt = {
    "qtvirtualkeyboardplugin.dll", "qpdf.dll", "opengl32sw.dll", "qt6pdf.dll",
    "qt6virtualkeyboard.dll", "qt6quick.dll", "qt6qml.dll", "qt6qmlmeta.dll",
    "qt6qmlmodels.dll", "qt6qmlworkerscript.dll", "qt6opengl.dll",
}
a.binaries = [entry for entry in a.binaries if Path(entry[0]).name.lower() not in unused_qt]
# Fail the build if a kept binary (for example after a PySide6 upgrade) still links one.
for _, source, _ in a.binaries:
    pe = pefile.PE(source, fast_load=True)
    try:
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
        imports = (*getattr(pe, "DIRECTORY_ENTRY_IMPORT", ()), *getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", ()))
        needed = {entry.dll.decode("ascii", "replace").lower() for entry in imports} & unused_qt
    finally:
        pe.close()
    if needed:
        raise SystemExit(f"{source} needs {sorted(needed)}; update the unused Qt list in 5graft.spec.")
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
