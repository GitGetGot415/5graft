# 5graft

5graft (GitGetGot's Grid Grafter) is a small desktop pixel art editor. It opens and saves **PNG only**. It has no project format, account, network feature, layers, or animation timeline.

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

See the [user guide](docs/USAGE.md) for the numeric stroke-size control and its X state, drawing-tool hover previews, selections, rotation handle placement, colors, zoom, and shortcuts.

## Changing the app

The canvas size limit and starting size are `MAX_SIZE` and `DEFAULT_SIZE` in `src/fivegraft/model.py`; dialogs, PNG import, and boundary tests use those values. Tool order, labels, fallback letters, icons, and default tool shortcuts come from `src/fivegraft/tools.py`. The top action buttons and zoom buttons are laid out in order in `MainWindow._build_ui` in `src/fivegraft/main_window.py`, so their positions can be changed there. Update the user-facing limits and controls described in the user guide when changing them.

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

Images are imported and saved as 8-bit RGBA PNG files at their exact canvas size. The checkerboard and grid are display-only. Preferences are stored locally in the operating system's application configuration folder. 5graft has no project license yet; all rights reserved. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
