# Agent guide for 5graft

5graft means GitGetGot's Grid Grafter. This repository contains a PySide6 desktop pixel editor for code-controlled sprites and costumes stored in portable `.5graft` projects. It targets Windows and can also run from source on macOS.

Use the spelling "5graft" throughout this project. Correct misspellings immediately.

Check `git status` and preserve unrelated user changes. Never discard or overwrite work just to obtain a clean tree.

**You are not allowed to touch the git.**
- Never stage changes, commit to `main`, or create a branch.

**Do not push anything to git without explicitly asking the user beforehand.**

Put scratch scripts, logs, and test output in your own temporary directory, never in the repository, including the Git-ignored `build/` and `dist/`. Those hold only real build output.

## Where to work

- `src/fivegraft/model.py`: RGBA pixel storage and drawing operations, including the shape row spans shared by canvas previews and commits. Keep drawing behavior here when it does not need Qt. Undo and redo restore whole-project snapshots in `main_window.py`.
- `src/fivegraft/canvas.py`: canvas painting, pointer handling, and drag previews.
- `src/fivegraft/tools.py`: ordered tool IDs, labels, and letter fallbacks. Each tool's icon is `assets/<tool id>.png`.
- `src/fivegraft/animation.py`: independent RGBA costumes, costume browser order, sprites, and sprite-owned sound assets. Each visual timeline row owns one editable sprite.
- `src/fivegraft/media_io.py`: MP4 import and export, plus the export range and frames shared by MP4, APNG, and GIF. Each `save_<format>(path, project, sprite=None)` exports the whole stage or one sprite.
- `src/fivegraft/animation_sampling.py`: shared bounded APNG/GIF sampling; their decoders and encoders stay in `apng_io.py` and `gif_io.py`.
- `src/fivegraft/project.py` and `src/fivegraft/project_io.py`: multitrack project state, compositing, and the PNG/audio project archive.
- `version.txt`: public app version (`MAJOR.MINOR.PATCH`) at the project root; `versioning.py` parses and compares it, and `scripts/check_release_version.py` validates it before a release. `updates.py` and `update_ui.py` check published GitHub releases; installed Windows copies fetch updates in the background and ask Yes (restart now), Later (on close), or No; other copies show download links.
- `src/fivegraft/code.py`, `src/fivegraft/block_registry.py`, and `src/fivegraft/values.py`: nested program nodes, block definitions (including input labels shared by the workspace and tray previews), finite values, name checks, and size text.
- `src/fivegraft/runtime.py`: shared deterministic project evaluation, tweens, timeline scheduling, and bounded checkpoints.
- `src/fivegraft/easing.py`: Qt-free tween curves shared by preview and export through the evaluator.
- `src/fivegraft/code_ui.py`: block workspace, scene cache, and tray; `nested_code_ui.py` subclasses that workspace for editing, nested insertion, and diagnostics. Shared geometry/painting, inputs, simple items, and nested rows live in `block_style.py`, `block_inputs.py`, `block_items.py`, and `block_rows.py`.
- `src/fivegraft/custom_blocks.py` and `src/fivegraft/custom_block_ui.py`: custom definitions, sprite scope, call signatures, definition editor, and project-wide deletion.
- `src/fivegraft/main_window.py`: project/editor state, the playback clock, tool rail, and shortcuts. `timeline_ui.py` owns timeline widgets/display state through `TimelineController` and requests editor actions through signals. `media_ui.py` owns native media import/export workflows through `MediaController`. `playback_audio.py` owns sound voices during playback through `AudioPlayback`. `dialogs.py` holds the settings, custom appearance, and canvas size dialogs. `browsers.py` holds the costume and sprite card lists.
- `src/fivegraft/sound_ui.py`: sprite sound browser, waveform decoding, preview, trim, and volume.
- `src/fivegraft/settings.py`: settings schema and shortcut names.
- `src/fivegraft/install.py`: Qt-free data folder for settings, logs, added fonts, and the default `projects` folder (`%AppData%\5graft` on Windows, outside Velopack's install folder, so updates keep them), the desktop shortcut and `.5graft` file association of installed Windows copies, the **Uninstall 5graft** shortcut in the install folder, the uninstall choices file, and the before-uninstall cleanup that removes those and 5graft's own data files (never other user files), moves projects out of the install folder, and keeps, moves, or recycles the `projects` folder's projects as chosen. `uninstall_wizard.py` is the wizard that shortcut opens (`--uninstall-wizard`); it saves the choices and starts Velopack's uninstaller. Installed apps uninstalls directly with the default choices. `setup_wizard.py` is the first-run setup after the installer; Settings offers the same integration choices later.
- `src/fivegraft/appearance.py`: pure preference-to-theme resolution; palette application and visible-widget refresh are separate operations.
- `src/fivegraft/resources.py`: development/PyInstaller paths and shared cached icon recoloring/scaling/painting. `assets/` contains app and tool icons; `fonts/` contains interface fonts.
- `src/fivegraft/app.py`: application startup and font registration.
- `src/fivegraft/files.py`: atomic file replacement for every saved file. `messages.py`: `show_error`, the one wording for failed actions ("Costume could not be added").
- `scripts/5graft.spec`: resources bundled by PyInstaller. Include new runtime assets here when their location is outside `assets/`.
- `.github/workflows/release.yml`: publishes a release when `version.txt` changes on `main`, through a draft that is published only after every build succeeds. It labels the assets and opens the notes with `.github/release-notes.md`; keep the download named `5graft-win-Setup.exe`, which the release notes and labels rely on.
- `scripts/release_windows.ps1`: packs the Windows build with Velopack's `vpk` (pinned in `dotnet-tools.json`) into the per-user `5graft-win-Setup.exe` installer (the only Windows download; no portable ZIP) and update packages. Keep the package ID `5graft`; `app.py` runs Velopack's startup hook first in frozen builds, which also starts the first-run setup and the uninstall cleanup.
- `.vscode/launch.json`: launches the source app from VS Code with the project virtual environment; keep its entry point aligned with `src/fivegraft/__main__.py`.
- `tests/`: model and offscreen Qt tests in plain pytest style. `conftest.py` runs Qt headless and gives every test its own settings file; `qt_helpers.py` creates editor windows and flushes events; `script_helpers.py` builds code stacks and sprite scripts. Reuse these instead of adding per-file copies.

## Working rules

- Keep tool IDs consistent across `TOOL_INFO`, icon file names, canvas handling, and shortcut settings where applicable. Tool icons should use nearest-neighbor scaling, have accessible names, and leave a letter fallback when an asset is missing or invalid.
- Treat exact red (`#FF0000`) pixels in icon assets as accent markers. Recolor them to the current project accent wherever icons appear, including canvas controls. Preserve alpha and other colors, keep source assets unchanged, and refresh displayed icons when the accent changes.
- A drag action should commit once on release; previews must not change document pixels. Keep rectangle endpoints inclusive and handle reverse drags, one-pixel shapes, and edges of the canvas.
- Preserve exact 8-bit RGBA values in PNG import/export. The checkerboard, pixel grid, and shape preview are display-only.
- Keep sprite costumes independent. PNG imports create unused assets; browser order never determines playback. Code controls costumes, visibility, and motion at 120 ticks per second. Project duration is manually set with the timeline End bar, independent of code and audio. Playback and exports share the endpoint and evaluator. Keep onion skins display-only, using adjacent costumes in browser order.
- Keep editing offline. GitHub release checks, and for Windows copies background update downloads, are allowed automatically at startup with an opt-out and through Check for updates; install only when the user chooses Yes or Later, after 5graft closes through its unsaved-changes prompt, and never upload projects. Use native dialogs and keep the existing 1–4096 pixel canvas limit unless the user asks to change it.
- 5graft is built, released, and installed only on Windows; macOS is supported only for running from source, and other platforms are unsupported. Keep Windows-only code (Velopack, `winreg`, `ctypes` shell calls, the installer, desktop integration, and uninstall) behind Windows checks so the macOS source run still starts, and keep the platform check in `app.py` in step with this.
- Saved projects and settings must keep opening after updates. To change the project format (`SCHEMA_VERSION`) or what an existing setting means (`SETTING_VERSION`), increment that number, add a conversion from the previous number to `PROJECT_MIGRATIONS` or `SETTINGS_MIGRATIONS`, and keep a fixture of the previous project format; such a release is a minor version bump. Patch releases leave both formats unchanged. Format numbers stay separate from app versions; see docs/RELEASING.md.
- Keep the README concise: update it when a change affects the overview, getting started, setup, or build instructions. Do not append a feature-by-feature changelog or enumerate every UI tweak, edge case, and implementation detail. Revise existing text instead of adding overlapping descriptions; put useful usage details in `docs/USAGE.md` only when needed.
- When adding new text or other ui, make sure it still displays properly if the user switches any ui settings while it's visible.
- Keep third-party notices accurate when bundling resources.

## Verify changes

- Run tests only when necessary to verify a change. Start with the affected tests and use the full suite when a change can affect multiple systems. Set an explicit timeout on every test command. If a run reaches its timeout, inspect or stop it before retrying.
- Run the full suite with `pytest -n 8` through the timed command in `README.md`. Use fewer workers on smaller machines and `-n 0` to investigate failures in one process. For a focused check, pass the relevant test paths to pytest.
- Automate behavior and regression checks, including callbacks, input, navigation, accessibility, rules, persistence, caches, error handling, and project or media output. Exercise behavior through UI controls where applicable. Use tracked fixtures or generate test data in temporary directories. Tests must not depend on Git-ignored repository files or directories.
- Verify interface appearance manually, including colors, fonts, icons, layout, dimensions, overlap, and rendered widget pixels. Do not assert exact control positions or presentation geometry. Remove appearance assertions from mixed tests and retain their functional assertions. Tests may locate controls using their current geometry to simulate user input.
- Check exact UI wording only for documented requirements, protocol values, or identifiers. Mark tests that need a live external service with `pytest.mark.integration`.
- Run pytest using the project virtual environment. Qt UI tests set `QT_QPA_PLATFORM=offscreen`. Use the same setting for headless manual checks. See `README.md` for run commands and a timeout example.
