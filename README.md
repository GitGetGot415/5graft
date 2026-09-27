# 5graft

5graft (GitGetGot's Grid Grafter) is a small, offline desktop pixel-art editor. A portable `.5graft` project contains sprites, independent editable costumes, code, and audio rows. Costumes preserve exact 8-bit RGBA pixels. Their browser order is organizational: adding, duplicating, renaming, selecting, or reordering costumes never schedules playback.

The stage starts blank. In **Code**, add an **Events** hat, **when timeline tick [0] occurs**, and attach a purple **Looks** block, **switch costume to [costume]**, to make a sprite appear. **hide** and **show** change visibility without resetting its costume or position. Blue **Motion** blocks set or change its X/Y position. **Events > wait [N] ticks** delays only the following commands in that stack. The shared clock is fixed at **120 ticks per second**.

Blocks in the Code palette and workspace are thin rectangles that fit their labels and input controls, with compact padding; event hats keep their raised tops. The workspace extends to the bottom of the Code panel without an informational footer. Number fields and costume dropdowns have square corners, shrink to fit their current values, and expand for longer numbers or names. Short blocks such as **hide** and **show** take up less space. Drag blocks back onto the palette to remove the dragged group, including attached blocks below it. The dragged blocks remain visible above the palette and disappear immediately when released there; deletion commits one undo step and Escape cancels. Click a costume field or its arrow to open the costume dropdown above surrounding blocks; choose a costume to apply it or press Escape to cancel. The dropdown remains visible with Windows 11 styling, fits inside the visible workspace even near its edges, and scrolls long costume lists. Switching appearance updates the open Code workspace, input fields, and dropdown menus immediately.

Right-click a workspace block to **Duplicate** it nearby or **Copy** it, including the attached blocks below it; an event hat copies its entire stack. Right-click in the workspace to **Paste** at that location, including after switching to another sprite. Pasting near a block connection inserts the copied commands there. Copies keep their values independently, and each duplicate or paste is one undo step. Copied blocks remain available for repeated pastes within the app window. When pasting costume switches into another sprite, matching costume names are used; otherwise, they target that sprite's currently selected costume.

For example, switch to Idle, wait 30 ticks, switch to Blink, wait 10, hide, wait 20, show, then wait 60. Idle appears at ticks 0-29, Blink at 30-39, nothing at 40-59, and Blink from tick 60 onward. The final state persists until another command changes it or playback ends. Waits control when commands run; code and audio edits do not change the project endpoint.

The timeline displays generated costume spans, hidden intervals, intervals with no costume selected, and code-action markers. Sprite spans cannot be dragged or resized. **Drag the accent-colored End bar** on the ruler or any row to set the project's playback and export length, from one tick upward. New projects start at **five seconds (600 ticks)**. Click **End** beside Time zoom to bring the bar into view. The bar snaps to ticks, scrolls at the viewport edges, and commits one undoable change on release; **Escape** cancels. With the bar focused, arrow keys adjust one tick and Shift-arrow adjusts one second. The endpoint is saved with the project. Shortening it cuts playback and exports without deleting code or audio; extending it holds the last sprite state and adds silence after audio finishes. Scrubbing and playback leave the drawing selection alone; clicking a span selects its costume for editing. Seeking to the end previews the final included tick. **Play**, ruler zoom, scrolling, row ordering, and hover previews use the same code evaluator as exports.

**Costumes** opens a browser, tool tray, and drawing canvas beside the Stage. Use **+ Add costume**, **+ Add PNG**, and card context menus to manage assets; right-click a card to rename, duplicate, delete, or **Export PNG** for that costume. A referenced costume cannot be deleted until its switch blocks are retargeted or removed, including detached blocks. At least one costume remains per sprite. Onion skins show adjacent costume neighbors in browser order, independently of playback.

The always-visible sprite browser directly beneath the Stage fits one row of cards without extra bottom padding and scrolls vertically for additional rows. It shows a thumbnail and name for every sprite, including hidden and disabled sprites. Search by name and click a card to edit that sprite in Code or Costumes without using the timeline. Right-click a sprite card to **Rename**, **Duplicate**, or **Delete** that sprite; these actions support undo/redo, and the final sprite cannot be deleted. Cards follow the visual row order and highlight the selected sprite; switching sprites keeps the playhead and each sprite's selected costume.

An always-visible playback bar above the Stage provides **Play/Pause** and a tick ruler on one horizontal row. The ruler fits the entire project duration into the available width, with no zoom slider or scrolling. Click or drag to seek from start to end; shading and a playhead show playback progress. It stays synchronized with the main timeline and works when that timeline is collapsed. Changing the main timeline's zoom does not affect this bar.

**Add row**, beside the search field in the sprite browser, creates sprites and audio rows, or imports APNG/MP4. Choose **Sprite** to create and select a new sprite directly from the browser. Audio clips remain draggable on the tick ruler: release commits one undo step and Escape cancels. Right-click audio for trim and volume. Compact sprite row headers show read-only names, enable/disable controls, and layer-order arrows; Shift-click an arrow to move to an edge. Audio row headers also retain rename and remove controls. Disabled sprites stay hidden regardless of show blocks. Select a sprite by clicking a span in its timeline row, including Hidden or No costume selected spans.

Each sprite has its own canvas size and saved starting position. **Start X / Start Y** edit the starting position; dragging a visible sprite on the Stage translates its start and every absolute motion target together. Relative changes remain unchanged. Stage crop uses only evaluated visible costumes and positions. Canvas resize pads or crops every costume without scaling. Canvas and stage sizes remain limited to 1-4096 pixels; defaults are 256 x 256 for sprites and 512 x 512 for the stage.

Drawing tools, text, selections, nearest-neighbor transforms, independent zoom/pan, accent-colored icons, checkerboards, and project undo/redo remain available. Selecting an area containing only fully transparent pixels leaves nothing selected. Canvas and Stage have separate checkerboard and zoom controls. Resize buttons sit beside their dimension labels. Undo/redo preserves both views. The bundled W95F font is used throughout the interface.

APNG imports decode one cycle into costumes plus editable switch/wait/hide code. Cumulative source times round to the nearest tick (ties to even); the final image sharing a tick wins, and zero-duration appearances are omitted. MP4 import asks for a sampling interval in ticks and reports that timing is approximated to that grid. Imported scripts start at the playhead. Their final hide adds one transparent tick after the clip. MP4 audio is a separate row; imports commit atomically.

The top-left **Export** dropdown sits between **Projects** and undo/redo, with the same menu style. Projects, Export, and Add row dropdowns use compact spacing before option labels. Its options are **Selected row APNG**, **Selected row MP4**, **Entire timeline APNG**, and **Entire timeline MP4**. Export an individual costume as PNG from its right-click menu in the costume browser. Selected-sprite movies evaluate costume and visibility over the project range in local coordinates; timeline exports also include stage motion and layering. APNG uses exact tick delays and preserves transparency. MP4 streams one output frame per tick at 120 frames per second, asks for enlargement and background, and mixes timeline audio with trim, volume, and offsets. There is no sprite FPS control or export FPS question.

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

On startup, choose or create a project in the local project browser. Select a sprite and costume to draw, then use Code to schedule it. See the [user guide](docs/USAGE.md) for timing, layering, audio, media exchange, drawing tools, and shortcuts.

## Changing the app

The canvas size limit, default sprite size, and default stage size are `MAX_SIZE`, `DEFAULT_SIZE`, and `DEFAULT_STAGE_SIZE` in `src/fivegraft/model.py`; project validation, dialogs, PNG import, and boundary tests use those values. Project state lives in `src/fivegraft/project.py`, and the versioned ZIP format is implemented in `src/fivegraft/project_io.py`. Tool order, labels, fallback letters, icons, and default tool shortcuts come from `src/fivegraft/tools.py`. Update the user-facing limits and controls described in the user guide when changing them.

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

Schema 12 `.5graft` archives contain a strict JSON manifest, one lossless PNG per costume, and embedded audio. They save sprite/costume IDs, costume names and order, each sprite's editor selection, code/layout/execution order, stage/layer state, audio properties, and the manually set project duration. Evaluated sprite state is derived. Older schemas are rejected; there is no migration layer.

Limits: 64 sprites and 64 audio rows; 4096 costumes per sprite; 512 MiB of project RGBA and 64 MiB of embedded audio; 128 stacks and 8193 commands per sprite; 2,000,000 code bytes per sprite and 8,000,000 per project within a 16,000,000-byte manifest. Scheduled boundaries are bounded to 2,147,483,647 ticks. APNG output allows 4096 encoded frames and 512 MiB, splitting long delays. MP4 output streams up to one hour (432000 ticks). See the user guide for import bounds.

Preferences and the remembered project folder are stored locally. 5graft has no project license yet; all rights reserved. Packaged MP4 support includes a separately licensed FFmpeg binary. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
