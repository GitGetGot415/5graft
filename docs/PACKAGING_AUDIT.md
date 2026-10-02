# 5graft packaging audit

Source cleanup and package size are measured separately. `scripts/audit_bundle.py` reports total bytes, component totals, and the largest files without changing the distribution.

## Windows measurement

The existing September 30, 2026 distribution contained 234,852,942 bytes (223.97 MiB). A fresh October 2 build after the cleanup contained 227,277,284 bytes (216.75 MiB), a reduction of 7.22 MiB. These are unpacked directory sizes; installer/download compression was not measured.

The largest retained components are Qt/PySide6 (approximately 108 MiB) and FFmpeg (approximately 84 MiB). The current build excludes `PIL.AvifImagePlugin` and `PIL._avif`: the former distribution included a 7.47 MiB AVIF decoder, but `image_io.py` only accepts PNG, JPEG/JFIF, WebP, BMP, GIF, and SVG. SVG uses Qt. APNG uses Pillow's PNG support. The exclusions apply before dependency collection in `scripts/5graft.spec`.

Qt platform, image, SVG, multimedia and rendering libraries remain bundled. Their size alone does not establish that they are unnecessary on either supported operating system. Fonts, icon assets, FFmpeg, 5graft's GPL 3.0 license, and existing third-party notices remain included.

## Repeatable frozen smoke check

`scripts/smoke.spec` executes the production spec with the same entry point, resources, and exclusions, adding a console and a test-only runtime hook. The production build never includes the hook. The hook uses temporary preferences/projects and exits with a failure status if a check fails.

On Windows:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean scripts\smoke.spec
$env:QT_QPA_PLATFORM = 'offscreen'
.\dist\5graft-smoke\5graft-smoke.exe
.\.venv\Scripts\python.exe scripts\audit_bundle.py dist\5graft
```

On macOS:

```sh
.venv/bin/python -m PyInstaller --noconfirm --clean scripts/smoke.spec
QT_QPA_PLATFORM=offscreen dist/5graft-smoke.app/Contents/MacOS/5graft-smoke
.venv/bin/python scripts/audit_bundle.py dist/5graft.app
```

Optional `.5graft` arguments open the first project through normal startup and validate all supplied projects. The check covers frozen startup and app version metadata, bundled fonts/icons/notices, visible dialogs including update notifications with appearance/font changes, the code workspace and timeline, project/PNG round trips, all supported still-image imports, SVG rasterization, APNG/GIF import/export, MP4 import/export with audio through bundled FFmpeg, and audio loading through Qt Multimedia. Automatic network checks are disabled in the smoke harness.

The Windows frozen smoke check passed on October 2, 2026. A macOS environment was unavailable; the Intel and Apple Silicon smoke checks remain to be run there. Signing, installers, and physical microphone capture are separate release checks.
