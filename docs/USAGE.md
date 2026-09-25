# Using 5graft

5graft edits portable projects containing frame animations. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their filename stems as project names and their modification times. Renaming a project file in Explorer changes the name shown when you refresh the browser or open the file. Use **Create Project** to choose a name and stage size from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding other projects.

Select a project and click **Rename** to change its `.5graft` filename and displayed name. Rename will not replace another project. Click **Delete** to remove the selected project file; 5graft asks for confirmation first. Both actions are available for files marked unreadable.

A new project contains one animation with one transparent frame. **New Project**, **Open Project**, **Save Project**, and **Save As** operate on the native project. The title shows the filename without `.5graft` and a leading `*` while anything is unsaved. **Projects** returns to the browser. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores project metadata, every animation frame as a lossless 8-bit RGBA PNG, and optional embedded audio. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed. The app reads and writes schema 5 projects. The saves in `test_fivegraft` were converted from schema 4: each former still image is a frame of a new animation named **images**. Existing animations remain in their original order, and `.schema4.bak` backups are beside the converted files.

## Editor panels

Click a section header or focus it and press Space to expand or collapse its controls. The triangle points down when open and right when closed. The drawing tools, animation list, and frame timeline start open; alignment, onion skins, selection actions, stage settings, import/export, and audio start collapsed. Scroll the side panels or tool rail if expanded controls exceed the window height. Panel choices are remembered in local application settings and do not change project pixels.

## Animations and frames

The right panel lets you create, rename, duplicate, reorder, or delete animations. The final animation cannot be deleted. Each animation has a stage size from 1 to 4096 pixels in either dimension, FPS from 1 to 120, a loop count (0 means infinite), and an ordered list of frames. Each frame lasts exactly `1/FPS` seconds.

The horizontal timeline shows one numbered thumbnail per editable frame. Click a thumbnail to edit its pixels with the normal drawing tools. Hover over another thumbnail to preview it without changing the selection. **+ Blank** inserts a transparent frame after the selected one, **Duplicate** copies its pixels, **Delete** removes it, and the arrows change frame order. The final frame cannot be deleted. **Play** previews the animation; click it again to pause. Selecting a frame also pauses playback. Hold **H** over the canvas to inspect the previous frame.

**Import PNGs** in the top bar or **+ PNGs** in the timeline adds selected PNG files as frames in filename order. A PNG smaller than the stage receives transparent padding on the right and bottom; a larger one is cropped there. Frames keep exact 8-bit RGBA values, including transparency. Animated PNGs and 16-bit PNGs are rejected by this action; use **Import APNG** for an animated PNG. **Export Frame PNG** writes only the selected frame, asks for a location each time, and does not save the project or include display overlays.

**Resize Animation** in the top bar and **Resize animation stage** in the stage controls change every frame without scaling. Manual resizing keeps pixels anchored at the top left: growing adds transparency, and shrinking crops the right or bottom edge. The dialog previews the proposed result. **Crop to visible pixels (minimum size)** instead finds the combined visible bounds across all frames, moves all frames by the same offset, and trims transparent borders. A fully transparent animation becomes 1 ? 1. Resizing or cropping uses one undo step. Other animations are unchanged.

An animation is its frames in sequence. There are no separate sprites, keyframes, or motion curves. To create movement, draw or import each pose as its own frame.

The **Onion skins** section in the left rail shows neighboring frames. Choose past and future frame counts, separate opacities, and optional color tints. Past frames appear behind and future frames in front. These overlays and the checkerboard never enter project pixels or exports. The 3 ? 3 **Align image** section moves the current frame's visible bounds to a stage corner, edge center, or center while ignoring transparent padding. An alignment move uses one undo step.

## Animation import, export, and limits

**Import APNG** decodes full-canvas displayed frames, including blend and disposal, into editable frames. Delays longer than one `1/FPS` interval become repeated editable frames. **Export APNG** writes each frame with an exact `1/FPS` delay and the animation loop count. APNG cannot carry audio, so an audio clip stays in the project but is omitted from the export.

**Import MP4** probes the file, asks for sampling FPS, stage size, and whether to embed its first audio track. Each sampled video frame becomes one editable frame. Video is sampled by FFmpeg's `fps` filter at the chosen rate and resized with nearest neighbors. Imported MP4 pixels reflect lossy video compression. **Export MP4** asks for nearest-neighbor integer enlargement, an opaque background, and audio inclusion. It uses H.264 video and AAC audio from the bundled FFmpeg executable. Transparent pixels are flattened onto the chosen background. Odd dimensions are padded on the right or bottom to even dimensions. MP4 is lossy; `.5graft` is the editable master.

The audio lane accepts one decodable WAV, MP3, M4A, or AAC clip of at most 64 MiB. The project stores the bytes and offers mute, volume, start frame, and trim controls. Preview and export use the animation FPS as their time base. Playback audio depends on the platform's Qt multimedia backend; MP4 export uses the bundled FFmpeg backend.

Limits: 32 animations per project, 4096 frames and 512 MiB of RGBA frames per animation, with 1 GiB across all animations; APNG export at most 4096 frames and 512 MiB; MP4 input at most 256 MiB and 256 seconds; decoded MP4 at most 4096 frames or 256 MiB of RGBA; MP4 export at most 4096 frames. Import validates the full result before changing the current project. Undo history lasts for the current session.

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
