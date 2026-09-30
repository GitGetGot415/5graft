# Build from the repository root: python -m PyInstaller scripts/5graft.spec
from pathlib import Path
import sys
import imageio_ffmpeg

project_root = Path(SPECPATH).resolve().parent
icon = project_root / "assets" / "5graft_icon_lightmode.png"

a = Analysis(
    [str(project_root / "scripts" / "entrypoint.py")],
    pathex=[str(project_root / "src")],
    binaries=[(str(Path(imageio_ffmpeg.get_ffmpeg_exe())), "imageio_ffmpeg/binaries")],
    datas=[
        (str(project_root / "assets"), "assets"),
        (str(project_root / "W95F.otf"), "."),
        (str(project_root / "Roboto-Regular.ttf"), "."),
        (str(project_root / "docs" / "THIRD_PARTY_NOTICES.md"), "docs"),
        (str(project_root / "docs" / "ROBOTO_NOTICE.txt"), "docs"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
        info_plist={"LSMinimumSystemVersion": "12.0"},
    )
