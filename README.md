# WARNING - THIS PROJECT IS STILL BEING PROTOTYPED, AUTOMATIC UPDATES / VERSION NUMBERS MAY POSSIBLY BREAK IN FUTURE COMMITS

# 5graft

5graft (GitGetGot's Grid Grafter) is an offline Windows pixel-art editor for sprites and code-controlled animation. Portable `.5graft` projects store editable costumes, code blocks, reusable custom blocks, and sprite-owned sounds together, preserving exact 8-bit RGBA pixels.

While intended for Windows, 5graft can be run from source on macOS.

## Download and run

Open the [latest release](https://github.com/GitGetGot415/5graft/releases/latest), then download and run `5graft-win-Setup.exe`. It installs 5graft for your account without administrator access and adds it to the Start menu, then a short setup offers a desktop shortcut and other options; 5graft updates itself. To remove 5graft, open **Uninstall 5graft** in its program folder (**Projects > Browse program files**) to choose what is kept, or uninstall it from **Settings > Apps > Installed apps**. The installer includes Python and the app's dependencies.

## Run from source

Requires Python 3.13 on Windows 10 (1809 or later) x64 or macOS. Internet access is needed to install dependencies. Editing works offline; startup checks for published GitHub updates can be disabled in Settings.

From this folder in Windows PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m fivegraft
```

From this folder in macOS Terminal:

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m fivegraft
```

In VS Code, select **Run 5graft from source** and press **F5** after setup. This uses the local `.venv` and requires the Python Debugger extension.

## Getting started

1. 5graft opens a blank project. Use **Projects > Open Project** to edit an existing `.5graft` file.
2. Select a sprite beneath the Stage, then draw or import images in **Costumes** (SVGs become pixels). Use **Add sprite** for more sprites or MP4, APNG, and GIF imports; add audio in the sprite's **Sound** tab and trigger it with **Sound** blocks.
3. In **Code > Control**, add **when [tick] [0]** and attach **costume [costume]** and **graphics [show]** to make the sprite appear. Use the block categories to animate sprites; create reusable commands and reporters in **Custom**.
4. Preview with **Play/Pause** or scrub the ruler. Drag the timeline's **End** bar to set playback and export length; new projects start at five seconds.
5. Save the project, export a costume as PNG from its context menu, or export a selected sprite or the entire timeline as MP4, APNG, or GIF.

Animation runs at **120 ticks per second**. Costume order does not control playback, and code or audio edits do not change project duration. MP4 exports can include timeline audio; APNG exports preserve RGBA pixels, and neither APNG nor GIF exports contain audio.

See the [user guide](docs/USAGE.md) for drawing tools, block editing, layering, audio, and shortcuts.

## Development

Run the relevant tests with a timeout. Use eight pytest workers for the full suite on a machine with enough cores. The command below allows up to two minutes.

```powershell
.\.venv\Scripts\python.exe -c "import subprocess, sys; sys.exit(subprocess.run([sys.executable, '-m', 'pytest', *sys.argv[1:]], timeout=120).returncode)" -n 8
```

Rerun the `.[dev]` install from setup to add `pytest-xdist` to an existing environment. Use `-n 4` for fewer workers or `-n 0` to investigate a failure sequentially. For a focused check, replace `-n 8` with the relevant test path, such as `tests/test_audio_effects.py`. Qt tests run headless. Check interface appearance manually.

Core files are in `src/fivegraft/`: `model.py` handles pixels and drawing, `project.py` and `project_io.py` handle project state and storage, `code.py` defines programs and `runtime.py` evaluates animation, and `tools.py` defines drawing tools. See [AGENTS.md](AGENTS.md) for the repository guide.

## Package

After installing `.[dev]`, build with:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean scripts\5graft.spec
```

Launch `dist\5graft\5graft.exe`.

For a Windows release, install the [.NET SDK](https://dotnet.microsoft.com/download) (for Velopack's `vpk` tool) and run `powershell -ExecutionPolicy Bypass -File scripts\release_windows.ps1`, or double-click `scripts\release_windows.cmd` to keep the window open afterward. It installs dependencies, builds the app, and packs the `5graft-win-Setup.exe` installer and update packages into `dist\releases` without running tests or frozen smoke checks. Each run saves a log under `build\release-runs`; see [releasing updates](docs/RELEASING.md) for options and troubleshooting.

Public releases should be code-signed.

To check a frozen build or measure its size, see the [frozen smoke check](docs/RELEASING.md#frozen-smoke-check).

The public app version is stored in the root `version.txt` as `MAJOR.MINOR.PATCH` (starting at `1.0.0`): patch releases leave saved data alone, minor releases convert projects or settings to a new format, and major releases are for something massive. Pushing a changed `version.txt` to `main` builds, tests, and publishes a GitHub Release tagged `v1.0.0`, `v1.0.1`, etc. through GitHub Actions. Installed Windows copies download a newer stable release in the background and ask whether to install it now, when 5graft closes, or not at all; other copies show a notification with a download link. **Projects > Check for updates** checks manually. See [releasing updates](docs/RELEASING.md).

## Files and license

`.5graft` files are self-contained ZIP archives of a JSON manifest, lossless costume PNGs, and embedded audio. The initial public project format is `1`, independent of the app version. Private development schemas are not supported. Preferences are stored locally; new projects are saved in `%AppData%\5graft\projects` by default.

5graft's source and supplied icon assets are licensed under the [GNU General Public License version 3.0](LICENSE) (GPL-3.0-only). Copyright (c) 2026 GitGetGot415. Packaged builds automatically include dependency license texts and a version inventory. Bundled dependencies, including FFmpeg and fonts, retain their respective licenses; see [third-party notices](docs/THIRD_PARTY_NOTICES.md).
