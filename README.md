# 5graft

5graft (GitGetGot's Grid Grafter) is a small, offline desktop pixel-art editor. A portable `.5graft` project has a fixed stage and a timeline with editable visual rows and independent audio rows. Visual rows composite from bottom to top, and every frame keeps its exact 8-bit RGBA pixels. A new project starts with one blank visual row. APNG and MP4 imports become ordinary editable animations; tracks do not retain source-format metadata. MP4 audio becomes a separate audio row. You can draw, import PNG frames, append APNG or MP4 rows, play several rows together, use onion skins, and export the selected visual row. Drag the edge above the multitrack timeline up or down to adjust its height; the ruler stays compact and the track list receives the extra space. The **Add row** menu below all timeline rows creates animation or audio rows and imports APNG or MP4. Add blank frames or PNGs using **+ Add frame** and **+ Add PNG** below the editor previews. Drag preview cards above or below one another to reorder frames, with one undo step per drop. The moved frame stays selected, and retains its pixels and duration. Right-click a timeline frame cell to duplicate or delete it. Timeline frame cells form joined, segmented controls. Each row has a joined vertical up / ? / down control; arrows move the row one position and Shift-click sends it to the top or bottom of the timeline. Audio and animation rows can move past each other; mixed row order is saved with the project and supports undo/redo. Visual rows retain their relative compositing order when audio moves past them. Drag any animation frame or audio clip horizontally to change the entire row?s start time, with one undo step on release; a click still selects it. Row headers no longer show numeric offsets, audio trim, or volume controls. Narrow row headers omit source-type labels and bring the aligned ruler and frame lanes further left, and the Add row button is compact. Compact Play and Time zoom controls sit to the left of the ruler on one line, leaving more vertical space for timeline rows. The tick-rate label sits beneath Play and Time zoom in the space beside the ruler scrollbar. The ruler stays aligned with the frame lanes. Horizontal dividers separate animation and audio rows across the headers and timeline lanes, adapting to light and dark appearance. The top bar's **Projects** menu holds the project browser, new, open, save, and Save As commands.

Click or drag the timeline ruler to move the playhead (shown in your configured secondary color). Dragging continues across frame boundaries until you release the mouse, while the canvas and selected frame update along the way. The ruler shows short tick marks, medium marks every fifth division, and tall marks every tenth division, with numbers in ticks (120 ticks per second). Time zoom reveals individual ticks or groups them into readable intervals; number spacing adapts to avoid crowding.

Collapsing **Multitrack timeline** releases its space to the stage and canvas, leaving only its header visible. Reopening it restores the height you set before collapsing it.

Set the selected animation's **FPS** (1–120) in **Selected row and stage**, alongside its position controls. FPS changes support undo/redo. Timeline frame cells fill the space formerly used by reorder arrows, with a taller 48px click area and matching duration grips inside the compact animation rows. Frame reordering uses drag and drop in the editor previews.

Drag the white square grip on the right edge of a selected timeline frame to hold that image for multiple frame intervals at its row FPS. Later frames move with the boundary; dragging left shortens the hold to a minimum of one interval. The preview commits as one undo step on release, and Escape cancels. Holds remain one editable frame and are preserved in playback, project saves, and APNG/MP4 exports.

Canvas selections have side and corner resize handles. Drag a corner to scale width and height together, or a side to change just one dimension. Resizing uses nearest-neighbor scaling and commits once on release. Copy, Paste, Delete, Flip H, and Flip V are permanently visible in the tool rail, without a collapsible Selection menu. Copy, Paste, and Delete stay centered together with a fixed 3-pixel gap, matching Flip H and Flip V, as the tray width changes.

The initial drawing color uses your configured interface accent. Creating a new project resets the drawing color to the current accent.

Below the color selector, the stroke-width number aligns with its left edge and has a synchronized slider on its right. Compact up/down buttons stack vertically beside the number to keep it readable. Both controls adjust brush, eraser, line, and outlined-shape widths from 1 to 32 pixels and are disabled for tools without stroke width.

The compact **Eyedropper** button sits immediately to the right of the color selector at the same height. Its former tool-grid slot holds **Text (T)**, using the accent-colored `Text.png` icon: select it and click the canvas to enter pixelated text using the bundled W95F font, the current drawing color, and an adjustable size of 1–256 pixels. The dialog previews text and supports multiple lines. After adding, drag or resize the floating text, press Enter to commit, or Escape to cancel. Committed text becomes editable pixels and supports undo/redo.

The workspace runs left to right: **Stage** and a combined canvas editor. The editor contains a thin, fixed-width frame browser (140px), tool tray (210px), and the canvas, in that order; resizing the editor gives the extra space to the canvas. The scrollable frame browser shows every frame in the selected animation as a numbered thumbnail card with its dimensions. Use **+ Add frame** below the previews to append and select a blank frame in the selected animation, with undo/redo. This button stays visible while the previews scroll. Right-click a card for the same Duplicate frame and Delete frame actions as the timeline. Click a card to edit that frame; the highlighted card follows timeline selection and playback. Thumbnails update when pixels or frame order change. The canvas size label begins with **Canvas**, matching the **Stage** label. Drag the vertical divider to adjust the space shared by the stage and editor. The tray contains the drawing tools, selection controls, **Align image**, **Selected row and stage**, **Onion skins**, and **Export**, and scrolls vertically when needed. The stage preview fits the whole stage, keeps pixels crisp, and shows transparency with a checkerboard. The multitrack timeline spans the full width beneath the workspace.

The image-editing canvas and Stage each have independent zoom controls in their bottom-right corner. Use the mouse wheel or minus/plus buttons to zoom, middle-drag or Space-drag to pan, and **Fit** to recenter and show the whole image or stage. Stage navigation stays in place during playback and does not change animation coordinates; left-drag on artwork still moves animations.

The **+ Add PNG** button below **+ Add frame** opens a PNG picker to import one or more images as frames after the selected frame, with undo/redo. Both buttons stay visible while the frame previews scroll.

The **Code** and **Costumes** tabs sit above the editor. **Costumes** is selected by default. **Code** provides a native block workspace for the named, active visual animation, with blue **Motion** and gold **Events** categories. The stage and timeline remain visible. Selecting another visual row switches programs; selecting audio keeps the active animation's code. Playback and costume selection preserve the workspace, selection, and scroll position.

Drag **when timeline tick [0] occurs** into the workspace, then snap **set x to**, **set y to**, **change x by**, or **change y by** below it. Set blocks assign an absolute stage coordinate; change blocks add a signed amount to the currently evaluated coordinate. Coordinates use the animation's top-left corner, with X increasing rightward and Y downward. Events use the ruler's zero-based project clock: **120 ticks = 1 second**, independent of FPS, frame holds, or row start. Events run once per reconstruction, in chronological order; same-tick stacks run in their saved creation order, then top-to-bottom. Moving a stack visually does not reorder execution. Movement is instant and persists until another command changes that axis. Events can run inside a held frame and before their row appears. Events at or beyond the project end are marked **Outside playback range**, remain saved, and do not extend playback. Moving a row, changing FPS or holds, and editing frame order leave event ticks fixed.

Drag a hat to move its complete stack; drag a motion block to detach and carry it and all following blocks. An insertion line shows where a drop will connect. Disconnected motion stacks are saved but do not execute. Edit values directly, then press Enter or leave the field to commit; Escape cancels typing or dragging. Delete removes one selected motion block and reconnects its neighbors; deleting a hat removes its entire stack. Right-click provides these actions and **Delete entire stack** for detached stacks. Each completed edit or drag is one undo step. Middle-drag or use scrollbars to navigate without changing the project. Stack layout, operands, connections, and execution order persist in saves. Duplicating an animation independently copies its code; duplicating a frame does not.

**Start X / Start Y** edit only the saved starting position, even when code displays the animation elsewhere. Stage dragging translates the whole motion path: the start and all absolute set targets move by the same delta, including future events and detached stacks; change amounts stay unchanged. For example, Start X = 10 and `set x to 40` displays at 40. Dragging it to 55 saves Start X = 25 and `set x to 55`, together in one undo step. Coordinate limits clamp the whole translation consistently. **Crop to visible pixels** includes scripted movement within held frames and translates starts and absolute targets together; manual stage resizing leaves code and positions unchanged.

Playback, seeking, hover previews, and entire-timeline exports evaluate the same motion. Timeline APNG includes every motion boundary with exact tick delays; timeline MP4 samples at the requested FPS while retaining all prior events' effects. Selected-frame PNG and selected-row APNG/MP4 export local pixels and dimensions, without stage motion.

Undo and redo preserve the current zoom and pan in both views, including when restoring canvas or stage dimensions.

Undo and Redo share a slim, joined control in the top bar, with a separate clickable half for each action.

Switching frames within an animation preserves the editing canvas zoom and pan, including timeline seeking, playback, and frame additions or deletions.

The selected animation's dimensions and a resize icon are centered above its editing canvas, matching the stage header. Each resize button sits immediately to the right of its size label and uses `assets/Resize.png`, recolored to the project accent. The canvas resize dialog previews cropping and transparent padding on the selected frame as you change width and height. Pixels remain unchanged until you confirm; resizing then applies to every frame in the selected animation.

The **Onion skins** menu is in the middle tray, between **Selected row and stage** and **Export**.

The crescent button to the left of each view's zoom buttons switches between a light and dark transparency checkerboard. When selected, its icon turns black for contrast against the highlighted background. The canvas and stage choices are independent of each other and the app theme, are remembered between sessions, and never affect pixels or exports.

Grab anywhere within an animation's canvas bounds on the **Stage**, including transparent pixels, to select and move it. Dragging snaps to whole pixels and previews the Start X / Start Y controls; release commits one undo step, and Escape cancels. Overlapping bounds select the topmost enabled animation present at the playhead, even if its pixels are transparent. You can drag an animation partly or fully offstage; the numeric starting-position and Code controls remain available to bring it back.

Use **Duplicate animation** in **Selected row and stage** to copy the selected animation into a new row directly above it. The copy keeps all frames, frame durations, FPS, loop count, size, position, visibility, and start time. It is selected automatically, has independent editable pixels, and supports undo/redo. Audio rows are not duplicated.

When playback stops at the project end, the stage keeps showing the final timeline image. Seeking to the end shows the same image; pressing Play again restarts from the beginning. Rows that finish earlier still disappear at their own end times.

Each animation has its own canvas size and stage position. Use the resize button beside the canvas dimensions to edit **Width** and **Height** together in one dialog and one undo step. Expand **Selected row and stage** to edit **Start X** and **Start Y** for the selected animation, with undo/redo. Size changes pad or crop all of its frames at the right and bottom without scaling; Start X and Start Y place its initial top-left corner on the stage and may be negative or entirely offstage. The drawing canvas edits the animation at its own size, including offstage pixels; the **Stage** preview shows enabled rows clipped to the project output area. New projects default to a 512 x 512 stage, and new animation rows use a 256 x 256 canvas at `(0, 0)`; imported APNG/MP4 rows retain their source dimensions at `(0, 0)`. Selected-frame and selected-row exports use the animation size; timeline exports use the stage size.

The interface uses the bundled W95F font, including the Projects and Add row dropdown buttons and menu items. Dropdown button labels retain this font with the Windows 11 appearance as well.

**Export** contains selected-frame PNG, selected-row APNG/MP4, and **Export entire timeline APNG/MP4**. Timeline exports composite enabled animation rows from tick zero to the project end, preserving offsets and gaps. APNG keeps transparency and exact tick timing, plays once, and omits audio. MP4 includes enabled audio rows with their offsets, trim, and volume, and asks for export FPS, enlargement, and an opaque background. Choose 120 FPS to retain every timeline tick; lower rates sample the timeline. Add animations, audio, APNG, and MP4 through **Add row**.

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

On startup, choose or create a project in the local project browser. You can rename or delete a selected project there. The project name follows its `.5graft` filename. In the editor, select a visual row and frame to draw. Add blank frames or rows, import PNGs into the selected row, and append APNG, MP4, or audio rows. **Export Frame PNG** writes the selected frame. The resize button beside the stage dimensions changes only the output area. **Crop to visible pixels** trims stage borders using all frames and shifts row positions together, preserving each animation's dimensions and pixels. See the [user guide](docs/USAGE.md) for timing, layering, audio mixing, imports, exports, drawing tools, and shortcuts.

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

`.5graft` files are ZIP containers with a schema 10 JSON manifest, one lossless 8-bit RGBA PNG per frame at its animation's size, and embedded bytes for each audio row. The manifest stores stage dimensions, each animation's width, height, starting X/Y, code program and workspace layout, visual layer order, mixed timeline row order, row settings, per-frame durations, and the selected visual frame. Earlier schema versions are unsupported. Code is limited to 128 stacks and 512 motion commands per animation, within the manifest size limit. Preferences and the remembered project-browser folder are stored locally in the operating system's application configuration folder. 5graft has no project license yet; all rights reserved. Packaged MP4 support includes a separately licensed FFmpeg binary. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).

The narrow tray uses compact alignment labels (TL/TR/BL/BR for corners), with full descriptions in tooltips. Selected row and stage has a single-line heading and Duplicate animation button. FPS, X, and Y each keep their label and field on one line, with the same text and field height as the Onion skins controls. APNG loops uses its own compact row.
