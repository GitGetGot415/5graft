# 5graft

5graft (GitGetGot's Grid Grafter) is a small, offline desktop pixel-art project editor. A portable `.5graft` project contains an ordered set of same-sized editable images. PNG import and export remain available for exchanging images. You can import multiple PNGs at once; images smaller than the project canvas are placed at its top-left with transparent padding. There are no accounts, network features, animation playback, or timeline.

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

On startup, choose or create a project in the local project browser. Settings lets you choose the primary interface accent (default `#AA7FFF`) and a separate secondary color (default `#D47FFF`) for checked controls, sliders, and the browser's selected-project marker. Both colors apply in the browser and editor. The selection rotation handle is a black and white circular arrow matching the selection handles. The 3x3 **Align image** control in the Images panel moves the active image's visible pixels to any canvas corner, edge center, or the canvas center. Center guides cross the canvas where four checkerboard squares meet; each square spans 8 canvas pixels as the view moves and scales. See the [user guide](docs/USAGE.md) for project files, image management, onion skinning, PNG exchange, drawing tools, selections, colors, zoom, and shortcuts.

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

`.5graft` files are ZIP containers with a versioned JSON manifest and one exact 8-bit RGBA PNG per project image. PNG import/export handles the active raster without compositing the checkerboard, grid, previews, or onion skins. Preferences and the remembered project-browser folder are stored locally in the operating system's application configuration folder. 5graft has no project license yet; all rights reserved. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
