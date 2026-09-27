# Using 5graft

5graft edits portable projects containing sprites with code-controlled costumes. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

APNG and MP4 imports become costumes with editable playback code, just like rows created in 5graft. Tracks and saved projects do not retain source-format metadata. MP4 audio imports into its sprite as a sound asset with editable playback code.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their filename stems as project names and their modification times. Renaming a project file in Explorer changes the name shown when you refresh the browser or open the file. Use **Create Project** to choose a name and stage size from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding other projects.

Select a project and click **Rename** to change its `.5graft` filename and displayed name. Rename will not replace another project. Click **Delete** to remove the selected project file; 5graft asks for confirmation first. Both actions are available for files marked unreadable.

A new project contains one visual row with one transparent costume and a five-second timeline. The top bar's **Projects** menu contains **Project Browser**, **New Project**, **Open Project**, **Save Project**, and **Save As**. The title shows the filename without `.5graft` and a leading `*` while content is unsaved. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores ordered sprites with their sound assets, each costume as a lossless 8-bit RGBA PNG, and embedded audio bytes. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed. The app writes strict schema 16 projects with sprite dimensions, starting positions, costume IDs/names/order, nested code, workspace layouts, execution order, random seed, editor selections, layer order, audio, and the manually chosen End. Earlier schemas, including schema 15, are rejected; there is no migration. Runtime state and checkpoints are never saved.


## Error logs

For unexpected failures, use **Projects > Open error logs**. On Windows the files are in `%LOCALAPPDATA%\5graft\logs`; on macOS they are in `~/Library/Application Support/5graft/logs`. `app.log` records Python exception tracebacks and Qt warnings/errors, with rotated backups. `crash.log` records native fault traces when Python's fault handler can capture them. Logs stay local and work in packaged builds without a console. When launching from VS Code, console errors also appear in the integrated terminal. Logging starts with the next launch of this version; it cannot recover earlier crash output.

## Editor panels

Click a section header or focus it and press Space to expand or collapse its controls. The triangle points down when open and right when closed. The drawing tools and sprite timeline start open; alignment, onion skins, selection actions, stage settings and Export start collapsed. Scroll the side panels or tool rail if expanded controls exceed the window height. Panel choices are remembered in local application settings and do not change project pixels.

## Timeline, sprites, and costumes

Every sprite owns independent RGBA costumes at its canvas size. Costumes are assets: their count, browser order, names, and editing selection have no timing meaning. **+ Add costume** appends an unused blank asset; **+ Add PNG** imports unused assets after the selected costume, in filename order. PNGs preserve exact 8-bit RGBA values and are cropped or transparently padded to the sprite size. Animated and 16-bit PNGs are rejected by this action.

Drag browser cards to reorder costumes, with one undo step on release. Right-click a card to **Rename costume**, **Duplicate costume**, or **Delete costume**. Switch blocks store stable IDs, so reordering and renaming preserve their targets. Deletion is blocked when any switch block references the costume, including detached blocks; the dialog identifies references to retarget or remove. The final costume cannot be deleted.

The timeline displays code-generated spans with costume thumbnails/names, **Hidden**, or **No costume selected**. Hover previews the span's start; tooltips give inclusive start, exclusive end, and duration in ticks. Click a span to select its sprite and costume for inspection. Sprite spans have no horizontal timing drag, duration grips, or asset context menu. Small markers indicate instantaneous code actions, including motion within a long hold.

The common clock is fixed at **120 ticks per second**, with zero-based integer ticks. Tick 120 is one second after tick 0. Use Play, ruler scrubbing, Time zoom, and synchronized scrolling to inspect it. Scrubbing and playback never change the selected drawing costume. At the end marker, the stage shows tick `duration - 1`; Play then restarts from zero. Hold **H** over the canvas to inspect the preceding timeline tick.

A new sprite renders nothing until code selects a costume. Rows composite bottom to top; the frontmost is listed first. Row enable/disable is separate from scripted hide/show: a disabled sprite cannot be made visible by code. Compact sprite row headers have enable, read-only name, duration, and up/down controls. Right-click a sprite card in the browser to **Rename**, **Duplicate**, or **Delete** it, with undo/redo support. Select a sprite by clicking a span in its timeline row, including Hidden or No costume selected spans. Arrows reorder layers, and Shift-click moves to the top or bottom. The final sprite cannot be deleted.

**Add row**, beside the sprite browser's search field beneath the Stage, offers Sprite, APNG, and MP4. Choose Sprite to create and select a new sprite. Sounds belong to sprites and never create separate timeline rows.

### Sounds

Select a sprite and open **Sounds**. **Add sound** embeds a checked WAV, MP3, M4A, or AAC file in that sprite. The browser lists its sounds; the editor shows a waveform, name, Play/Stop preview, seek slider, trim from the source start in milliseconds, and volume (0-200%). Importing a sound does not schedule playback. Rename, trim, volume, import, and delete support undo/redo. A referenced sound cannot be deleted until its Sound blocks are retargeted or removed.

In **Code > Sound**, **start sound** begins playback and continues immediately; **play sound until done** pauses that stack until playback finishes; **stop this sprite's sounds** stops its active sounds and resumes stacks waiting on them. Sounds may overlap. An empty sound selection does nothing. Duration rounds up to whole ticks after trimming. Scripted hide does not mute sounds; disabling the sprite row does. The project End clips all playback.

Scheduled sounds appear below costume spans within their owning sprite's timeline row, with overlapping sounds on separate lines. Click a sound span to open it in Sounds. Timing comes from code, so spans cannot be dragged. Sound defaults to Scratch's pink (`#CF63CF`) and has its own Settings color button.

## Code and project length

**Costumes** is the initial editor tab. **Code** belongs to the active sprite. Use **Code > Initializaion** to choose the starting X/Y, visibility, and costume for the selected sprite. These values apply before tick-zero code runs; blocks can change them afterward. The default is visible with no costume selected. Choose a starting costume here or use **switch costume to** in code to make it appear. Choosing a costume for editing does not change the starting costume. Hide/show preserve the costume and position. Reordering costumes never changes code targets.

The categories provide:

- **Motion:** set/change X/Y, atomic **go to X/Y**, tick-based **glide**, and X/Y position reporters. Coordinates describe the top-left corner; X increases rightward and Y downward.
- **Looks:** switch costume, show/hide, costume name (empty before selection), and stage width/height reporters.
- **Sound:** start sound, play sound until done, and stop this sprite's sounds.
- **Control:** **when timeline tick occurs**, tick-based wait, repeat, forever, expandable if, wait until, and repeat until.
- **Operators:** arithmetic, comparisons, and/or/not, seeded random, remainder, round, and math functions.

Drag blocks under hats or into the indented openings of control blocks. The insertion line previews placement. Click the small **+** at the bottom of an **if** block to add **else**; further clicks insert **else if** branches before the final **else**. Click **-** to remove the last **else if**, then the final **else**; its condition reporter and statements detach beside the block for reuse. Conditions are checked from top to bottom, and only the first matching branch runs; otherwise, the final else runs. Each branch has its own opening for statements. Drop rounded value reporters or pointed Boolean reporters into matching inputs; the highlighted socket previews replacement. Replaced reporters detach as editable blocks. Drag a reporter by its label to detach or move it. A reporter cannot contain itself, and incompatible sockets reject drops. Right-click a statement or input for **Insert reporter**; this menu also supports keyboard navigation. Palette blocks accept Enter to add. Inputs commit with Enter or focus loss; Escape cancels typing. Numeric/text inputs accept numbers, `true`/`false`, or text; quote numeric text to keep it as text.

Drag a statement to move it and its following siblings, including all nested bodies and inputs. Hold **Ctrl** when starting a drag to extract only that statement, retaining its nested bodies and inputs while reconnecting its former neighbors. Drop onto the palette to delete the dragged block or group. Delete removes the selected statement and its subtree, reconnecting its neighbors. Drag hats to move their entire stacks; Ctrl-drag extracts only the hat, leaving its statements detached. Detached stacks/reporters are saved but never run. Escape cancels dragging. Completed edits are one undo step. Middle-drag and scrollbars pan without changing code. Use the workspace mouse wheel or the minus/plus buttons to zoom (25-400%); **Fit** frames the blocks. The configured zoom shortcuts act on Code while that tab is open. The crescent button switches the code background between light and dark independently of the app theme and remembers the choice. Existing preferences continue following the app theme until you choose a background. These view controls do not edit the project. Workspace placement does not determine execution order.

**Random seed...** edits the saved project seed used by random operators.

The End bar alone sets playback/export length. The exported interval is `[0, End)`; at End the preview holds the last included tick. Code, audio, empty hats, and forever loops never extend it. New projects start at 600 ticks (five seconds). Changing code leaves End unchanged.

### Execution and values

Time is integer ticks at 120 ticks/second. A positive wait resumes at its due tick; zero wait continues immediately. Repeat counts are evaluated once and must be nonnegative integers. Each loop body is followed by a one-tick yield, including the final iteration; nested waits can make an iteration longer. Repeat-until tests before each iteration. Wait-until tests immediately, then once each tick while false. Conditions require Booleans. An empty forever loop yields each tick and stops being evaluated at End.

At a tick, active glides update first, then ready scripts run in saved sprite creation order and saved stack order. Layer reordering and workspace dragging do not change this priority. Instantaneous statements run until the stack suspends, finishes, or yields. Later writes win, and reads see earlier writes. Disabled visual rows still execute their own code.

Go-to evaluates both coordinates before assigning either. Glide inputs are **X**, **Y**, **ticks**, **type**, then **easing**. Types are linear, sine, quad, cubic, quart, quint, expo, circ, back, elastic, and bounce; easing is in, out, or in out. In eases the start, out eases the finish, and in out eases both. Linear keeps a constant speed regardless of easing direction. Back and elastic can overshoot the start or destination. Glide captures its inputs once and reaches the exact destination at its completion tick, when its stack resumes. Zero-duration glide is instantaneous. Later coordinate writes cancel interpolation for that axis, while the glide's original stack still waits until its scheduled completion. Preview, scrubbing, and exports share the curve calculation. Internally coordinates retain fractions; preview, crop, and export round to whole pixels with ties away from zero (`1.5 ? 2`, `-1.5 ? -2`).

Values are finite numbers, text, and Booleans. Numeric conversion accepts numeric text and converts false/true to 0/1. Comparisons use numbers when both operands convert; otherwise they compare exact case-sensitive text (`true`/`false` for Booleans). Boolean and/or short-circuit. Division by zero, invalid math domains, nonfinite results, and invalid dynamic counts produce a sprite/block/tick diagnostic in both preview and export. Invalid literal edits are rejected. Remainder uses floor division, so its sign follows the divisor (`-7 mod 3 = 2`, `7 mod -3 = -2`). Round uses ties away from zero. Math offers abs, floor, ceiling, sqrt, sin/cos/tan, asin/acos/atan, ln, log (base 10), exp, and 10 to a power. Trigonometric angles are degrees; undefined tangent and invalid inverse/log/sqrt domains are errors.

Random swaps reversed bounds. Integral bounds produce inclusive integer results; fractional bounds produce a value from the lower bound up to the upper bound (exclusive). Draws depend on the saved seed, script/block/invocation identities, and execution counters. Forward playback, direct seeks, repeated inspection, and backward seeks reproduce the same draws. Editing IDs/code can change them; moving blocks in the workspace cannot.

Individual text values are limited to 1 MiB. Nested statements and reporters count toward the 8193-node sprite limit, with 32 levels of nesting. Execution allows 100,000 instructions per tick and 2048 active invocations. Limit failures are deterministic diagnostics, never partial successful exports. Replay checkpoints retain only execution state, capped at 16 checkpoints and 8 MiB. Long evaluations show a cancel dialog; inactive waits skip directly to the next event. Timeline displays are limited to 4096 costume/visibility spans and up to 4096 change markers per sprite; coincident screen columns share a marker.

No rotation/direction, effects, backdrop, next-costume, sensing, clones, sprite scaling, layer-control, custom-procedure, stop-all, or say/think blocks are included. Existing drawing tools and manual layer arrangement remain available.

## Sprite size, position, and onion skins

**Code > Initializaion** contains Start X / Start Y, Start visibility, and Start costume. Initial values are saved with the sprite and support undo/redo. A starting costume cannot be deleted until this selection is changed or cleared. Starting coordinates place the top-left corner, with X rightward and Y downward; negative and offstage positions are allowed. These controls edit only the saved starting position. Motion blocks assign coordinates, add amounts, or glide between targets.

Grab a visible sprite's displayed canvas bounds on the Stage, including transparent pixels, to select and move it. Hidden, unselected-costume, and disabled sprites cannot intercept stage clicks. Dragging previews whole-pixel placement; release translates the saved start and every absolute motion target, including future and detached commands, by the same delta. Relative changes stay fixed. Escape cancels. A shared coordinate limit preserves literal paths. Whole-path dragging and stage cropping are unavailable for expression-driven motion; edit those inputs instead. Cropping is also unavailable when code reads stage dimensions, since resizing would change those values. Offstage and hidden sprites remain editable through their row and Code.

The resize button beside Canvas dimensions pads/crops every costume at the right and bottom without scaling, in one undo step. Sizes remain 1-4096 pixels; new sprites default to 256 x 256 at `(0, 0)`, and projects to a 512 x 512 stage. Resizing the Stage changes only the output area. **Crop to visible pixels** finds evaluated visible content over the whole project, including motion and visibility changes, then translates starts and absolute targets together. Hidden or never-selected costumes do not enlarge the crop. No visible content produces a 1 x 1 stage. Coordinate failures leave the project unchanged.

**Duplicate** in a sprite card's right-click menu creates an independent copy directly above that sprite, preserving costumes, names/order, selected editing costume, size, position, code, and enabled state. Every costume, code node, and local data ID/reference is remapped to the copy; shared data and message references are retained. Sounds are duplicated with new IDs, and Sound blocks target the copied assets.

**Onion skins** displays Before/After costume neighbors in browser order, independently of playback. Counts, opacities, and tints affect only the editor. Align image positions the selected costume's visible pixels within its own canvas. Canvas and Stage preserve independent zoom/pan through undo, redo, and navigation.

## Import, export, and resource limits

**Add row > APNG** imports one source cycle at the playhead, decoding blend/disposal into independent costumes at source dimensions. Cumulative source-time boundaries round to the nearest 120-Hz tick, with ties to even. If changes share a tick, the final source image for that tick wins; generated code omits zero-duration appearances. The import reports the largest boundary approximation in milliseconds. Timing becomes ordinary editable switches and waits, ending with hide. Imports preserve the manually selected End; move End to include more of an import if needed.

**Add row > MP4** asks for a sampling interval of 1-120 ticks. FFmpeg samples video on that grid; the status message reports this approximation. Decoded costumes retain source dimensions and receive editable switch/wait/hide code at the playhead. The first audio stream becomes a sound asset in the imported sprite, with a start-sound block at the playhead. Video and audio import together in one undo step; errors add nothing. MP4 pixels reflect lossy compression. Neither source FPS nor per-costume durations remain in the project.

Right-click a costume card and choose **Export PNG** to write that costume's local exact RGBA pixels, without display overlays or changing the selected costume. Use **+ Add PNG** in the costume browser to import PNGs. The **Export** dropdown between **Projects** and undo/redo offers **Selected row APNG/MP4**, which evaluates that sprite's costume and visibility over the manually selected project interval, excluding stage position, other sprites' pixels and sounds. The whole project still evaluates so shared values and messages from other rows affect the selected sprite. Selected-row MP4 includes that sprite's code-triggered sounds. It never exports browser order automatically.

**Export > Entire timeline APNG/MP4** uses the same evaluated stage as playback, including blank spans, waits, hide/show, motion, layer order, and clipping. APNG preserves RGBA and exact delays as ticks/120, sampling dynamic visual changes and merging equal neighboring frames, then splitting long delays into valid format chunks. APNG exports play once and omit audio. End controls their duration. MP4 streams one encoded frame per tick at 120 frames/second. It asks for integer nearest-neighbor enlargement (1-8) and an opaque background; H.264 is lossy and odd dimensions are padded to even dimensions. Timeline MP4 mixes the same code-triggered sounds as playback, including trim, volume, overlaps, stops, and the project End. Exports leave editor selections unchanged.

Limits: 64 sprites, 64 sounds per sprite, 64 simultaneous sounds and 4096 scheduled sound events per project, 4096 costumes per sprite, 512 MiB of decoded RGBA per sprite and project, 64 MiB of embedded audio, and 4 GiB of uncompressed archive members. Code permits 128 stacks and 8193 commands per sprite, supporting 4096 imported switches/waits plus hide. Serialized code permits 2,000,000 bytes per sprite and 8,000,000 per project, within a 16,000,000-byte manifest. Events and instantaneous actions range from 0 to 2,147,483,646; waits and cumulative completion boundaries can reach 2,147,483,647.

APNG import allows 128 MiB files and at most 60 seconds per source delay. APNG export allows 4096 encoded frames and 512 MiB. MP4 input permits 256 MiB and 256 seconds; decode permits 4096 images or 256 MiB of RGBA. MP4 export streams up to one hour (432000 ticks). Oversize operations fail without replacing existing output or partially importing rows. Undo history lasts for the current session.

## Drawing tools

The workspace has the Stage on the left and a combined canvas editor on the right. Drag their divider to adjust their widths. The editor contains a fixed-width costume browser (140px), tool tray (210px), and drawing canvas from left to right; the canvas receives the extra space when the editor grows. The costume browser shows every costume in the selected sprite in a scrollable column of numbered thumbnail cards with dimensions. Click a card to select and edit that costume. Playback and scrubbing leave its editing selection unchanged; explicit timeline span clicks can select a costume, and thumbnails refresh after edits, costume changes, and undo/redo. The tray scrolls vertically and contains color and size controls, a two-column tool grid, selection actions, Align image, Onion skins, and Export. The compact Eyedropper button sits to the right of the color selector at the same height. The selected sprite dimensions are prefixed with Canvas and centered above the drawing canvas, matching the stage dimensions above the Stage pane. Its drawing tools are Brush, Eraser, Fill, Eyedropper, Text, Straight Line, Filled Rectangle, Outlined Rectangle, Filled Ellipse, and Outlined Ellipse.

Choose **Text (T)** and click the canvas to enter text. Text always uses the bundled W95F font without smoothing and uses the current drawing color. Adjust its size from 1 to 256 pixels and check the live preview; multiple lines are supported. Text must fit within the sprite. After adding, drag or resize the floating selection, press Enter to commit, or Escape to cancel. Committed text becomes ordinary pixels, supports undo/redo, and no longer retains an editable text string.

Hover over the canvas with Brush, Eraser, Line, Rectangle, or Ellipse to see the starting pixel footprint before drawing. Brush and Line show their current square stroke size; Rectangle and Ellipse show their starting pixel. These tools use a translucent color preview, while Eraser outlines the pixels it will clear. Drag Brush or Eraser for a continuous stroke. Drag Line, Rectangle, or Ellipse for a full-shape preview before release. The numeric size control beneath the color button sets the Brush and Eraser tip size, Line thickness, and outlined shape border thickness from 1 to 32 pixels. It shows X for tools that do not use stroke size, then restores your size when you return to a sized tool. Outlined borders stay inside the shape.

Drag either Ellipse tool to make an oval. Hold Shift while dragging to keep its width and height equal.

Filled and outlined rectangles and ellipses are placed on the canvas when you release the mouse. Each shape uses one undo step. Select and Move can then be used to reposition or transform its pixels.

## Selections

With **Select and Move**, drag out a rectangular selection. If it contains visible pixels, it shrinks to their bounding box on release; an area containing only fully transparent pixels leaves nothing selected. Drag inside the selection to move its pixels. Drag a side handle to stretch or shrink it horizontally or vertically, or a corner handle to resize both dimensions diagonally. Corner resizing keeps the opposite corner anchored and lets width and height change independently, down to one pixel. All resize handles use nearest-neighbor scaling; previews leave pixels unchanged until release, which commits one undo step. The selection has a white border with black dashes and square resize handles.

Drag the black and white circular arrow to rotate the selected pixels. The outline and arrow turn while you drag, and the rotated selection trims transparent outer pixels. Settings controls where the arrow starts on a new selection: below by default, above, left, right, or on the side closest to where you release the pointer. After rotation, it snaps to the side nearest the rotation release point and stays there for further edits. Rotation uses nearest-neighbor pixels and commits on release. A rotation that cannot fit on the canvas leaves the costume unchanged.

By default, rotation snaps within 3Â° of each 45Â° increment. Settings can disable snapping or set its range from 0Â° to 22.5Â°. Hold Shift while rotating to stay on 45Â° increments regardless of the setting.

**Copy** and **Paste** duplicate selected pixels within the editor. Paste creates a floating selection one pixel down and right when space allows. The costume beneath stays unchanged while you position it. Drag the floating paste to place it, press Enter to place it without moving, click outside it to place it, or press Escape to cancel. Transparent parts of moved or pasted selections leave pixels underneath untouched; partially transparent pixels are composited over them. Each placed edit uses one undo step.

**Delete** clears the selected pixels or discards a floating paste. **Flip H** and **Flip V** mirror selected pixels in place. Delete or Backspace also clears a selection from the keyboard. Press Escape to clear a regular selection.

## Color, zoom, and settings

Use the crescent button to the left of the zoom buttons in either view to toggle its light/dark transparency checkerboard. Each view remembers its own choice independently of the overall application theme. These backgrounds are display-only and do not alter document pixels or exports.

The color button opens controls for hue, saturation, brightness, opacity, hex values, and recent colors. Use the Ã— beneath a recent swatch to remove it. A six-digit hex color keeps the current opacity; an eight-digit color sets it.

The image-editing canvas and Stage each have independent zoom out, fit, and zoom in buttons in their bottom-right corner, with the current percentage underneath. The wheel and buttons zoom around the center of the view. Middle-drag or Space-drag pans either view and can bring any edge to its center. Fit recenters the view and shows the whole image or stage. Stage zoom and pan persist during playback and seeking; left-drag on stage artwork still moves the sprite at the current zoom. Each checkerboard square spans 8 canvas pixels. The pattern moves and scales with the canvas, with four squares meeting at the center guides. The pixel grid appears from 800% zoom and can be disabled in Settings.

S, B, E, G, I, and T select the Select, Brush, Eraser, Fill, Eyedropper, and Text tools while the canvas has focus. Ctrl+C/Ctrl+V (Command+C/Command+V on macOS) copy and paste a selection. By default Ctrl+O/Ctrl+S (Command+O/Command+S on macOS) open and save native projects. File, edit, and zoom shortcuts are shown in Settings and can be changed there.

Settings also controls light, dark, or system appearance, the interface accent (default `#AA7FFF`), and a separate secondary color (default `#D47FFF`). The secondary color colors checked controls and slider accents, including the onion-skin opacity sliders and selected-project marker in the startup browser. The browser and editor share the same colors. The bundled red interface artwork is recolored to the chosen accent when displayed, including the browser window icon; changing either interface color does not change costume pixels or the source assets. Undo history lasts for the current session. The interface uses the supplied W95F font when available.
