# 5graft

5graft (GitGetGot's Grid Grafter) is a small, offline desktop pixel-art editor. A portable `.5graft` project contains independently sized still images and editable frame animations. The Images workspace keeps the PNG workflow. In Animations, each timeline thumbnail is one editable RGBA frame. You can copy a project image into a frame, import PNG frames, draw on any frame, play the sequence, use onion skins, and exchange APNG/MP4 files. Optional controls live in collapsible sections so the editor opens with a compact layout; animation controls and resizing are disabled until an animation is selected. With no animation selected, the stage shows an empty-state message instead of the last image. Open headers use black text on the accent background for legibility. There are no accounts or network features.

## Requirements

- Windows 10 (1809 or later) x64, or macOS 12 or later on Intel or Apple Silicon.
- Python 3.13. Packaging on macOS also needs Xcode Command Line Tools.
- Internet access is needed once to install Python dependencies; the app runs offline.

## Set up and run

On Windows PowerShell, from this folder:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m fivegraft
```

On macOS Terminal:

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m fivegraft
```

To run automated tests, use `.venv\Scripts\python.exe -m pytest` on Windows or `.venv/bin/python -m pytest` on macOS.

### Run from VS Code

After creating `.venv` and installing the dependencies above, open this repository folder in VS Code. Select **Run 5graft from source** in the Run and Debug view, then press **F5**. Use **Run > Run Without Debugging** for a normal run. The app opens directly from the current source in a separate window, with its terminal inside VS Code; no packaging step is needed. The launch configuration uses the local `.venv` and requires VS Code's Python Debugger extension.

## Use

On startup, choose or create a project in the local project browser. The project name follows its `.5graft` filename, so renaming the file in Explorer changes the name shown in the browser and editor. Switch between **Images** and **Animations** in the editor's right panel. A project with an active animation opens on the Animations tab. Select a frame thumbnail to edit its pixels with the normal drawing tools. Add blank frames, duplicate frames, copy a project image, or import one or more PNGs. See the [user guide](docs/USAGE.md) for timing, onion skins, APNG/MP4 exchange, drawing tools, and shortcuts.

## Changing the app

The canvas size limit and starting size are `MAX_SIZE` and `DEFAULT_SIZE` in `src/fivegraft/model.py`; project validation, dialogs, PNG import, and boundary tests use those values. Project state lives in `src/fivegraft/project.py`, and the versioned ZIP format is implemented in `src/fivegraft/project_io.py`. Tool order, labels, fallback letters, icons, and default tool shortcuts come from `src/fivegraft/tools.py`. Update the user-facing limits and controls described in the user guide when changing them.

## Package

After installing `.[dev]`, build a portable Windows folder with:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean scripts\5graft.spec
```

or run `powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1`. Launch `dist\5graft\5graft.exe`.

On each macOS architecture, build a local app bundle with:

```sh
.venv/bin/python -m PyInstaller --noconfirm --clean scripts/5graft.spec
```

or run `sh scripts/build_macos.sh`. The app is `dist/5graft.app`. Build separately on Intel and Apple Silicon, preferably on macOS 12 to check compatibility. Local bundles can use ad-hoc signing; public macOS distribution requires Developer ID signing and notarization. Public Windows releases should be code-signed.

## Files and license

`.5graft` files are ZIP containers with a versioned JSON manifest, lossless 8-bit RGBA PNGs for project images and animation frames, plus optional embedded audio. Schema 1 and 2 projects still open; schema 3 animations are flattened to visible frames when opened. Saves use schema 4. The image PNG exchange keeps the active still image separate from animation frame exports. Preferences and the remembered project-browser folder are stored locally in the operating system's application configuration folder. 5graft has no project license yet; all rights reserved. Packaged MP4 support includes a separately licensed FFmpeg binary. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
