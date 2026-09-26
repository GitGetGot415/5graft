# Using 5graft

5graft edits portable projects containing frame animations. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

APNG and MP4 imports become ordinary editable animations, just like rows created in 5graft. Tracks and saved projects do not retain source-format metadata. MP4 audio imports as a separate audio row.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their filename stems as project names and their modification times. Renaming a project file in Explorer changes the name shown when you refresh the browser or open the file. Use **Create Project** to choose a name and stage size from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding other projects.

Select a project and click **Rename** to change its `.5graft` filename and displayed name. Rename will not replace another project. Click **Delete** to remove the selected project file; 5graft asks for confirmation first. Both actions are available for files marked unreadable.

A new project contains one visual row with one transparent frame. The top bar's **Projects** menu contains **Project Browser**, **New Project**, **Open Project**, **Save Project**, and **Save As**. The title shows the filename without `.5graft` and a leading `*` while content is unsaved. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores ordered visual rows, audio rows, each frame as a lossless 8-bit RGBA PNG, and embedded audio bytes. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed. The app reads and writes schema 7 projects; older schema versions are rejected.

## Editor panels

Click a section header or focus it and press Space to expand or collapse its controls. The triangle points down when open and right when closed. The drawing tools and frame timeline start open; alignment, onion skins, selection actions, stage settings, import/export, and audio start collapsed. Scroll the side panels or tool rail if expanded controls exceed the window height. Panel choices are remembered in local application settings and do not change project pixels.

## Timeline, layers, and frames

A project has one fixed stage of 1–4096 pixels in each dimension and one 120-tick-per-second clock. It can hold up to 64 visual rows and 64 audio rows. Each visual row has its own 1–120 FPS frame sequence, start tick and visibility checkbox. Row headers omit source-type labels to leave more room for frames. The timeline shows the frontmost visual row first. Rows are stored bottom to top: an enabled row covers rows beneath it according to its RGBA alpha. After a row's last frame, it becomes transparent. The loop count is retained for selected-row APNG export; timeline rows play once. The shared ruler seeks all rows together, and time zoom and horizontal scrolling keep their cells aligned.

Click a visual row's numbered frame cell to select its row and frame for drawing. Hovering a cell previews its project time without changing pixels or selection. The canvas shows the live composite at the playhead; drawing changes only the selected row's frame. The **Add row** menu below all animation and audio rows offers Animation, Audio, APNG, and MP4. Each animation row has an **Add to animation** menu immediately after its last frame. **New frame** inserts a transparent frame after that row's last selected frame. The menu targets its own row without requiring you to select it first; adding to an inactive row keeps your current drawing selection. Right-click any frame cell to **Duplicate frame** or **Delete frame**; the action applies to the frame you clicked. Deleting the final frame in a row is unavailable. Frame cells form a joined strip, and joined left/right arrows above the selected frame change its order and follow the selection. Drag any frame cell horizontally to move the entire animation earlier or later, or drag an audio clip to change its start time. Movement snaps to the 120-tick-per-second clock and stops at tick zero when dragged left. The preview commits on release as one undo step; clicking without dragging still selects the frame or clip. Row headers show the enable checkbox, name, duration, and a joined vertical up / ? / down control. The ? removes the row. Up/down arrows move any audio or animation row one position in the timeline, including past rows of another type; hold Shift to move it to the top or bottom. Mixed row order is saved with the project and supports undo/redo. Moving audio past visual rows does not change their relative compositing order. Numeric offset fields and audio trim/volume controls are no longer displayed. All frame lanes and the ruler share the same left edge. The Add row button below the rows is compact. The final visual row cannot be removed. Disabled rows remain editable. **Play** previews all rows together and stops at the project end. Selecting a frame or seeking pauses playback. Hold **H** over the canvas to inspect the previous timeline tick.

**Import PNGs** in the top bar adds selected PNG files to the active visual row in filename order. **Add to animation → PNGs** beside an animation adds the files to that specific row, after its last selected frame, even when another row is active. A PNG smaller than the stage receives transparent padding on the right and bottom; a larger one is cropped there. Frames keep exact 8-bit RGBA values, including transparency. Animated PNGs and 16-bit PNGs are rejected by this action; use **Add row → APNG** for an animated PNG. **Export Frame PNG** writes only the selected frame, asks for a location each time, and does not save the project or include display overlays.

**Resize Stage** in the top bar and **Resize project stage** in the stage controls change every visual row without scaling. Manual resizing keeps pixels anchored at the top left: growing adds transparency, and shrinking crops the right or bottom edge. The dialog previews the proposed result. **Crop to visible pixels (minimum size)** finds the combined visible bounds across every visual row, moves all frames by the same offset, and trims transparent borders. A fully transparent project becomes 1 x 1. Audio rows are unaffected. Resizing or cropping uses one undo step.

An animation row is its frames in sequence. There are no separate sprites, keyframes, or motion curves. To create movement, draw or import each pose as its own frame.

The **Onion skins** section in the left rail shows neighboring frames from the active visual row. Choose past and future frame counts, separate opacities, and optional color tints. Past frames appear behind and future frames in front. These overlays and the checkerboard never enter project pixels or exports. The 3 x 3 **Align image** section moves the selected frame's visible bounds to a stage corner, edge center, or center while ignoring transparent padding. An alignment move uses one undo step.

## Animation import, export, and limits

**Add row → APNG** decodes displayed frames, including blend and disposal, into a new editable visual row at the playhead. Its frames are fitted to the project stage with nearest-neighbor scaling and top-left placement. Delays longer than one `1/FPS` interval become repeated editable frames. **Export selected row APNG** writes only the active visual row's frames with an exact `1/FPS` delay and its imported or edited loop count. Audio rows remain in the project and are omitted from APNG export.

**Add row → MP4** asks for sampling FPS, decodes video into a new editable visual row at the playhead, and automatically adds the first audio stream as an independent audio row when present. Frames fit the fixed project stage with nearest-neighbor scaling and top-left placement. The import adds all decoded rows as one undo operation; a failed video or audio decode adds nothing. Imported MP4 pixels reflect lossy video compression. The editor stores RGBA frames and audio bytes, not the original compressed video. **Export selected row MP4** exports only the active visual row, without timeline audio or other visual rows. It asks for nearest-neighbor integer enlargement and an opaque background. It uses H.264 video from the bundled FFmpeg executable. Transparent pixels are flattened onto the chosen background, and odd dimensions are padded to even dimensions. MP4 is lossy; `.5graft` is the editable master.

**Add row → Audio** appends a decodable WAV, MP3, M4A, or AAC file at the playhead. Each audio row has one clip and its own enable checkbox, volume, start tick, and trim in milliseconds. Enabled rows play concurrently through separate Qt audio players. Their clip blocks share the visual ruler. Audio starts at its row's start tick and stops after its stored duration minus trim. Project playback uses the common 120-tick clock; timer jitter does not change elapsed time. Playback audio depends on the platform's Qt multimedia backend.

Limits: 64 visual rows, 64 audio rows, 4096 frames and 512 MiB of RGBA per animation, 512 MiB of decoded RGBA across the project, 64 MiB of embedded audio across the project, and 4 GiB of uncompressed archive members. APNG export permits at most 4096 frames and 512 MiB. MP4 input permits at most 256 MiB and 256 seconds; decoded MP4 permits at most 4096 frames or 256 MiB of RGBA; MP4 export permits at most 4096 frames. Import validates the complete result before changing the current project. Undo history lasts for the current session.

## Drawing tools

The left rail has the frame preview, color and size controls, a two-column tool grid, and selection actions. Its drawing tools are Brush, Eraser, Fill, Eyedropper, Straight Line, Filled Rectangle, Outlined Rectangle, Filled Ellipse, and Outlined Ellipse.

Hover over the canvas with Brush, Eraser, Line, Rectangle, or Ellipse to see the starting pixel footprint before drawing. Brush and Line show their current square stroke size; Rectangle and Ellipse show their starting pixel. These tools use a translucent color preview, while Eraser outlines the pixels it will clear. Drag Brush or Eraser for a continuous stroke. Drag Line, Rectangle, or Ellipse for a full-shape preview before release. The numeric size control beneath the color button sets the Brush and Eraser tip size, Line thickness, and outlined shape border thickness from 1 to 32 pixels. It shows X for tools that do not use stroke size, then restores your size when you return to a sized tool. Outlined borders stay inside the shape.

Drag either Ellipse tool to make an oval. Hold Shift while dragging to keep its width and height equal.

Filled and outlined rectangles and ellipses are placed on the canvas when you release the mouse. Each shape uses one undo step. Select and Move can then be used to reposition or transform its pixels.

## Selections

With **Select and Move**, drag out a rectangular selection. If it contains visible pixels, it shrinks to their bounding box on release; an area with no visible pixels stays as drawn. Drag inside the selection to move its pixels. Drag a side handle to stretch or shrink it horizontally or vertically with nearest-neighbor scaling. The selection has a white border with black dashes and square resize handles.

Drag the black and white circular arrow to rotate the selected pixels. The outline and arrow turn while you drag, and the rotated selection trims transparent outer pixels. Settings controls where the arrow starts on a new selection: below by default, above, left, right, or on the side closest to where you release the pointer. After rotation, it snaps to the side nearest the rotation release point and stays there for further edits. Rotation uses nearest-neighbor pixels and commits on release. A rotation that cannot fit on the canvas leaves the frame unchanged.

By default, rotation snaps within 3° of each 45° increment. Settings can disable snapping or set its range from 0° to 22.5°. Hold Shift while rotating to stay on 45° increments regardless of the setting.

**Copy** and **Paste** duplicate selected pixels within the editor. Paste creates a floating selection one pixel down and right when space allows. The frame beneath stays unchanged while you position it. Drag the floating paste to place it, press Enter to place it without moving, click outside it to place it, or press Escape to cancel. Transparent parts of moved or pasted selections leave pixels underneath untouched; partially transparent pixels are composited over them. Each placed edit uses one undo step.

**Delete** clears the selected pixels or discards a floating paste. **Flip H** and **Flip V** mirror selected pixels in place. Delete or Backspace also clears a selection from the keyboard. Press Escape to clear a regular selection.

## Color, zoom, and settings

The color button opens controls for hue, saturation, brightness, opacity, hex values, and recent colors. Use the × beneath a recent swatch to remove it. A six-digit hex color keeps the current opacity; an eight-digit color sets it.

The joined zoom control has zoom out, fit, and zoom in buttons, with the current percentage underneath. The wheel and top buttons zoom around the center of the editing area regardless of pointer position. Middle-drag or Space-drag pans and can bring any canvas edge to the center of the editing area. Each checkerboard square spans 8 canvas pixels. The pattern moves and scales with the canvas, with four squares meeting at the center guides. The pixel grid appears from 800% zoom and can be disabled in Settings.

S, B, E, G, and I select the Select, Brush, Eraser, Fill, and Eyedropper tools while the canvas has focus. Ctrl+C/Ctrl+V (Command+C/Command+V on macOS) copy and paste a selection. By default Ctrl+O/Ctrl+S (Command+O/Command+S on macOS) open and save native projects. File, edit, and zoom shortcuts are shown in Settings and can be changed there.

Settings also controls light, dark, or system appearance, the interface accent (default `#AA7FFF`), and a separate secondary color (default `#D47FFF`). The secondary color colors checked controls and slider accents, including the onion-skin opacity sliders and selected-project marker in the startup browser. The browser and editor share the same colors. The bundled red interface artwork is recolored to the chosen accent when displayed, including the browser window icon; changing either interface color does not change frame pixels or the source assets. Undo history lasts for the current session. The interface uses the supplied W95F font when available.
