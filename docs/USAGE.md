# Using 5graft

5graft edits portable projects containing sprites with code-controlled costumes. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

APNG and MP4 imports become costumes with editable playback code, just like rows created in 5graft. Tracks and saved projects do not retain source-format metadata. MP4 audio imports as a separate audio row.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their filename stems as project names and their modification times. Renaming a project file in Explorer changes the name shown when you refresh the browser or open the file. Use **Create Project** to choose a name and stage size from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding other projects.

Select a project and click **Rename** to change its `.5graft` filename and displayed name. Rename will not replace another project. Click **Delete** to remove the selected project file; 5graft asks for confirmation first. Both actions are available for files marked unreadable.

A new project contains one visual row with one transparent costume and one blank tick. The top bar's **Projects** menu contains **Project Browser**, **New Project**, **Open Project**, **Save Project**, and **Save As**. The title shows the filename without `.5graft` and a leading `*` while content is unsaved. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores ordered visual rows, audio rows, each costume as a lossless 8-bit RGBA PNG, and embedded audio bytes. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed. The app writes strict schema 11 projects with sprite dimensions, starting positions, costume IDs/names/order, code and workspace layouts, editor selections, layer order, and audio. Duration is derived from code and audio. Earlier schemas are rejected.


## Editor panels

Click a section header or focus it and press Space to expand or collapse its controls. The triangle points down when open and right when closed. The drawing tools and sprite timeline start open; alignment, onion skins, selection actions, stage settings and Export start collapsed. Scroll the side panels or tool rail if expanded controls exceed the window height. Panel choices are remembered in local application settings and do not change project pixels.

## Timeline, sprites, and costumes

Every sprite owns independent RGBA costumes at its canvas size. Costumes are assets: their count, browser order, names, and editing selection have no timing meaning. **+ Add costume** appends an unused blank asset; **+ Add PNG** imports unused assets after the selected costume, in filename order. PNGs preserve exact 8-bit RGBA values and are cropped or transparently padded to the sprite size. Animated and 16-bit PNGs are rejected by this action.

Drag browser cards to reorder costumes, with one undo step on release. Right-click a card to **Rename costume**, **Duplicate costume**, or **Delete costume**. Switch blocks store stable IDs, so reordering and renaming preserve their targets. Deletion is blocked when any switch block references the costume, including detached blocks; the dialog identifies references to retarget or remove. The final costume cannot be deleted.

The timeline displays code-generated spans with costume thumbnails/names, **Hidden**, or **No costume selected**. Hover previews the span's start; tooltips give inclusive start, exclusive end, and duration in ticks. Click a span to select its sprite and costume for inspection. Sprite spans have no horizontal timing drag, duration grips, or asset context menu. Small markers indicate instantaneous code actions, including motion within a long hold.

The common clock is fixed at **120 ticks per second**, with zero-based integer ticks. Tick 120 is one second after tick 0. Use Play, ruler scrubbing, Time zoom, and synchronized scrolling to inspect it. Scrubbing and playback never change the selected drawing costume. At the end marker, the stage shows tick `duration - 1`; Play then restarts from zero. Hold **H** over the canvas to inspect the preceding timeline tick.

A new sprite renders nothing until code selects a costume. Rows composite bottom to top; the frontmost is listed first. Row enable/disable is separate from scripted hide/show: a disabled sprite cannot be made visible by code. Compact sprite row headers have enable, read-only name, duration, and up/down controls. Right-click a sprite card in the browser to **Rename**, **Duplicate**, or **Delete** it, with undo/redo support. Audio row headers retain editable names and remove controls. Select a sprite by clicking a span in its timeline row, including Hidden or No costume selected spans. Arrows reorder layers, and Shift-click moves to the top or bottom. Audio can cross sprite rows without changing sprites' relative layer order. The final sprite cannot be deleted.

**Add row**, beside the sprite browser's search field beneath the Stage, offers Sprite, Audio, APNG, and MP4. Choose Sprite to create and select a new sprite. Audio clips retain horizontal dragging, snapped to integer ticks with a minimum of zero. Preview changes only geometry; release commits once, and Escape cancels. Right-click a clip for trim in milliseconds and volume from 0 to 200 percent. Audio plays at normal speed with the shared clock.

## Code and automatic project length

**Costumes** is the initial editor tab. **Code** belongs to the named active sprite; selecting another sprite changes programs, while selecting audio retains the sprite workspace. The Stage and timeline remain visible.

- **Events** (gold): **when timeline tick [T] occurs**, **wait [N] ticks**.
- **Looks** (purple): **switch costume to [costume]**, **hide**, **show**.
- **Motion** (blue): **set x to**, **set y to**, **change x by**, **change y by**.

Drag an event hat into the workspace, then snap commands beneath it. Switch selectors show thumbnails and names from the owning sprite. Edit ticks and signed motion values, then press Enter or leave the field to commit; Escape cancels typing. Keyboard users can focus palette blocks and press Enter to add them. The wait field accepts zero for immediate continuation. Negative, fractional, boolean, or overflowing timing operands are rejected.

A hat begins its stack at an absolute project tick. Instantaneous commands run top to bottom. A wait advances only its own stack's schedule; other stacks, sprites, and audio continue. Resumed actions and new events at the same tick use saved stack execution order, then command order. Moving stacks in the workspace does not change priority. The later command wins when two commands set the same property at the same tick.

Each evaluation begins at the sprite's saved starting position, visible but without a selected costume. Switching costume does not show a hidden sprite. Hide/show retain the selected costume and position. Show before costume selection renders nothing. Finished stacks keep their final state: there is no automatic costume cycling, looping, hiding, or reset. Motion continues while hidden. Seeking forward, backward, directly, or through playback reconstructs the same state without accumulating changes.

Example with costumes Idle and Blink:

```text
when timeline tick [0] occurs
switch costume to [Idle]
wait [30] ticks
switch costume to [Blink]
wait [10] ticks
hide
wait [20] ticks
show
wait [60] ticks
```

This produces Idle at ticks 0-29, Blink at 30-39, hidden at 40-59, and Blink at 60-119. Its duration is 120 ticks. Reordering the costume browser does not change it.

Duration is the maximum of 1, each attached instantaneous action's tick plus one, each wait's completion tick, and each nonempty audio clip's end. Trailing waits count exactly: switch at 0 then wait 30 lasts 30 ticks; adding a switch after the wait lasts 31. A further final wait of 10 makes 40. Empty hats and detached stacks do not extend playback. Disabled rows still contribute duration so toggling output does not change export length. Zero-length trimmed audio contributes no range. Persistent final visibility alone adds no time. Shortening code or audio clamps the playhead within the same undo step.

Drag a hat to move its stack. Drag any command to detach or insert it and its following commands; an insertion line previews attachment. Drop a dragged block back onto the palette to delete it and the following commands moving with it; dropping a hat deletes its entire stack. The palette displays **Release to delete** while it is a deletion target. Detached stacks are saved and editable but do not run. Delete removes a command and reconnects its neighbors, or removes an entire hat stack; the context menu also offers Delete entire stack. Escape cancels dragging. Every completed creation, move, connection, deletion, or operand edit is one undo step. Middle-drag and scrollbars pan without dirtying the project.

## Sprite size, position, and onion skins

**Selected row and stage** contains Start X / Start Y. Starting coordinates place the top-left corner, with X rightward and Y downward; negative and offstage positions are allowed. These controls edit only the saved starting position. Motion blocks set absolute coordinates or add signed amounts, instantly without interpolation.

Grab a visible sprite's displayed canvas bounds on the Stage, including transparent pixels, to select and move it. Hidden, unselected-costume, and disabled sprites cannot intercept stage clicks. Dragging previews whole-pixel placement; release translates the saved start and every absolute motion target, including future and detached commands, by the same delta. Relative changes stay fixed. Escape cancels. A shared coordinate limit preserves the path. Offstage and hidden sprites remain editable through their row and Code.

The resize button beside Canvas dimensions pads/crops every costume at the right and bottom without scaling, in one undo step. Sizes remain 1-4096 pixels; new sprites default to 256 x 256 at `(0, 0)`, and projects to a 512 x 512 stage. Resizing the Stage changes only the output area. **Crop to visible pixels** finds evaluated visible content over the whole project, including motion and visibility changes, then translates starts and absolute targets together. Hidden or never-selected costumes do not enlarge the crop. No visible content produces a 1 x 1 stage. Coordinate failures leave the project unchanged.

**Duplicate** in a sprite card's right-click menu creates an independent copy directly above that sprite, preserving costumes, names/order, selected editing costume, size, position, code, and enabled state. Every costume reference and code ID is remapped to the copy. Audio is not duplicated.

**Onion skins** displays Before/After costume neighbors in browser order, independently of playback. Counts, opacities, and tints affect only the editor. Align image positions the selected costume's visible pixels within its own canvas. Canvas and Stage preserve independent zoom/pan through undo, redo, and navigation.

## Import, export, and resource limits

**Add row > APNG** imports one source cycle at the playhead, decoding blend/disposal into independent costumes at source dimensions. Cumulative source-time boundaries round to the nearest 120-Hz tick, with ties to even. If changes share a tick, the final source image for that tick wins; generated code omits zero-duration appearances. The import reports the largest boundary approximation in milliseconds. Timing becomes ordinary editable switches and waits, ending with hide. That last hide adds one transparent tick to project duration.

**Add row > MP4** asks for a sampling interval of 1-120 ticks. FFmpeg samples video on that grid; the status message reports this approximation. Decoded costumes retain source dimensions and receive editable switch/wait/hide code at the playhead. The first audio stream becomes a separate audio row. Video and audio import together in one undo step; errors add nothing. MP4 pixels reflect lossy compression. Neither source FPS nor per-costume durations remain in the project.

**Add row > Audio** embeds a checked WAV, MP3, M4A, or AAC file. Each clip has a start tick, source duration, trim, and volume. Enabled clips mix concurrently and use the fixed tick-to-time mapping; playback depends on the platform's Qt multimedia backend.

Right-click a costume card and choose **Export PNG** to write that costume's local exact RGBA pixels, without display overlays or changing the selected costume. Use **+ Add PNG** in the costume browser to import PNGs. The **Export** dropdown between **Projects** and undo/redo offers **Selected row APNG/MP4**, which evaluates that sprite's costume and visibility over the entire derived project range, excluding stage position, other sprites, and audio. It never exports browser order automatically.

**Export > Entire timeline APNG/MP4** uses the same evaluated stage as playback, including blank spans, waits, hide/show, motion, layer order, and clipping. APNG preserves RGBA and exact delays as ticks/120, splitting long delays into valid format chunks. APNG exports play once and omit audio, although audio still extends their duration. MP4 streams one encoded frame per tick at 120 frames/second. It asks for integer nearest-neighbor enlargement (1-8) and an opaque background; H.264 is lossy and odd dimensions are padded to even dimensions. Timeline MP4 mixes enabled audio with start offsets, trim, and volume. Exports leave editor selections unchanged.

Limits: 64 sprites, 64 audio rows, 4096 costumes per sprite, 512 MiB of decoded RGBA per sprite and project, 64 MiB of embedded audio, and 4 GiB of uncompressed archive members. Code permits 128 stacks and 8193 commands per sprite, supporting 4096 imported switches/waits plus hide. Serialized code permits 2,000,000 bytes per sprite and 8,000,000 per project, within a 16,000,000-byte manifest. Events and instantaneous actions range from 0 to 2,147,483,646; waits and cumulative completion boundaries can reach 2,147,483,647. Audio start is limited to 24 hours.

APNG import allows 128 MiB files and at most 60 seconds per source delay. APNG export allows 4096 encoded frames and 512 MiB. MP4 input permits 256 MiB and 256 seconds; decode permits 4096 images or 256 MiB of RGBA. MP4 export streams up to one hour (432000 ticks). Oversize operations fail without replacing existing output or partially importing rows. Undo history lasts for the current session.

## Drawing tools

The workspace has the Stage on the left and a combined canvas editor on the right. Drag their divider to adjust their widths. The editor contains a fixed-width costume browser (140px), tool tray (210px), and drawing canvas from left to right; the canvas receives the extra space when the editor grows. The costume browser shows every costume in the selected sprite in a scrollable column of numbered thumbnail cards with dimensions. Click a card to select and edit that costume. Playback and scrubbing leave its editing selection unchanged; explicit timeline span clicks can select a costume, and thumbnails refresh after edits, costume changes, and undo/redo. The tray scrolls vertically and contains color and size controls, a two-column tool grid, selection actions, Align image, Selected row and stage, Onion skins, and Export. The compact Eyedropper button sits to the right of the color selector at the same height. The selected sprite dimensions are prefixed with Canvas and centered above the drawing canvas, matching the stage dimensions above the Stage pane. Its drawing tools are Brush, Eraser, Fill, Eyedropper, Text, Straight Line, Filled Rectangle, Outlined Rectangle, Filled Ellipse, and Outlined Ellipse.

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
