# 5graft

5graft (GitGetGot's Grid Grafter) is an offline desktop pixel-art editor for sprites and code-controlled animation. Portable `.5graft` projects store editable costumes, block code, and sprite-owned sounds together, preserving exact 8-bit RGBA pixels.

## Set up and run

Requires Python 3.13 and Windows 10 (1809 or later) x64, or macOS 12 or later on Intel or Apple Silicon. Internet access is needed to install dependencies; the app runs offline.

From this folder in Windows PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m fivegraft
```

On macOS:

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m fivegraft
```

In VS Code, select **Run 5graft from source** and press **F5** after setup. This uses the local `.venv` and requires the Python Debugger extension.

## Getting started

1. Create or open a project in the local project browser.
2. Select a sprite beneath the Stage, then draw or import PNGs in **Costumes**. Use **Add row** for more sprites or APNG/MP4 imports; add audio in the sprite's **Sounds** tab and trigger it with **Sound** blocks.
3. In **Code > Control**, add **when timeline tick [0] occurs** and attach **switch costume to [costume]** to make the sprite appear. Use Motion, Looks, Sound, Control, and Operators blocks to animate sprites.
4. Preview with **Play/Pause** or scrub the ruler. Drag the timeline's **End** bar to set playback and export length; new projects start at five seconds.
5. Save the project, export a costume as PNG from its context menu, or use **Export** for a selected sprite or the entire timeline as APNG/MP4.

Animation runs at **120 ticks per second**. Costume order does not control playback, and code or audio edits do not change project duration. APNG preserves transparency; MP4 exports can include timeline audio.

See the [user guide](docs/USAGE.md) for drawing tools, block editing, layering, audio, and shortcuts.

## Development

Run tests with `.\.venv\Scripts\python.exe -m pytest` on Windows or `.venv/bin/python -m pytest` on macOS. For headless Qt checks, set `QT_QPA_PLATFORM=offscreen`.

Core files are in `src/fivegraft/`: `model.py` handles pixels and drawing, `project.py` and `project_io.py` handle project state and storage, `code.py` defines programs and `runtime.py` evaluates animation, and `tools.py` defines drawing tools. See [AGENTS.md](AGENTS.md) for the repository guide.

## Package

After installing `.[dev]`, build on Windows with:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean scripts\5graft.spec
```

Or run `powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1`. Launch `dist\5graft\5graft.exe`.

On macOS, install Xcode Command Line Tools and run:

```sh
.venv/bin/python -m PyInstaller --noconfirm --clean scripts/5graft.spec
```

Or run `sh scripts/build_macos.sh`. Launch `dist/5graft.app`. Build separately on Intel and Apple Silicon, preferably on macOS 12 to check compatibility. Local bundles can use ad-hoc signing; public macOS distribution requires Developer ID signing and notarization. Public Windows releases should be code-signed.

## Files and license

`.5graft` files are self-contained ZIP archives of a JSON manifest, lossless costume PNGs, and embedded audio. The current format is schema 16; older schemas, including schema 15, are not supported. Preferences and the remembered project folder are stored locally.

5graft has no project license yet; all rights reserved. Packaged MP4 support includes a separately licensed FFmpeg binary. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
