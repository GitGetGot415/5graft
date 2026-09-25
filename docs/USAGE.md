# Using 5graft

5graft edits portable projects containing still images and animations. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their filename stems as project names and their modification times. Renaming a project file in Explorer changes the name shown when you refresh the browser or open the file. Use **Create Project** to choose a name and a canvas from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding or blocking other projects.

In the editor, **New Project**, **Open Project**, **Save Project**, and **Save As** operate on the native project. The title shows the filename without `.5graft` and a leading `*` while anything in it is unsaved. **Save As** updates the displayed project name to the new filename; saving syncs that name into the project file. **Projects** returns to the browser. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores project metadata, every still image and animation frame as a lossless 8-bit RGBA PNG, and optional embedded audio. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed. The app reads and writes schema 4 projects.

## Compact editor panels

Click a section header or focus it and press Space to expand or collapse its controls. The triangle points down when open and right when closed. The image list, drawing tools, animation list, and frame timeline start open; alignment, onion skins, selection actions, stage settings, import/export, and audio start collapsed. Until an animation is selected, animation-only sections and the timeline are gray and automatically collapsed; **+** remains available to create one. Previously open sections reopen when an animation becomes available again. Scroll the side panels or tool rail if expanded controls exceed the window height. Panel choices are remembered in local application settings and do not change the project or its exported images.

## Images, canvas size, and PNG exchange

The Images panel controls the ordered images in the project. Each row shows the image's name and its canvas size in square brackets in a right-side column; clicking a row changes the active drawing target. The buttons add a transparent image, rename, duplicate, delete, or move the active image. The 3x3 **Align image** control is in the left tool rail on both tabs. It moves the active image or selected animation frame's nontransparent bounds to a canvas corner, edge center, or the canvas center while ignoring transparent padding. It is unavailable when no animation is selected. Centering a bound that falls halfway between pixels rounds up. An alignment move uses one undo step; empty drawings and drawings already at the selected position stay unchanged. The checkbox beside each image name controls whether that image can be used as a visible reference. The final image cannot be deleted.

Each image has its own canvas size, from 1 to 4096 pixels in either dimension. A new transparent image starts at the active image's size. **Resize Image** changes only the active image without scaling: pixels remain anchored at the top-left, growing adds transparency, and shrinking crops the right or bottom edges. The dialog previews the proposed canvas as its dimensions change. **Crop to visible pixels (minimum size)** moves the nontransparent artwork to the top-left and trims all transparent borders; the preview shows the resulting image. A fully transparent image becomes 1 × 1. The crop is one undoable action. Each image keeps its own undo and redo history.

**Import PNG** lets you select multiple PNGs to add as project images. Each keeps its original dimensions and pixels. If any selected file is invalid or the selection exceeds the project image limit, the batch is rejected without changing the project. Images larger than 4096 pixels in either dimension, animated PNGs, and 16-bit PNGs are also rejected. **Export PNG** writes only the active image and always asks for a location. Exporting does not save the project or include display overlays.

## Frame animations

Open the **Animations** tab to create, rename, duplicate, reorder, or delete an animation. Projects with an active animation open on this tab. Until one is selected, the stage shows a prompt and **Resize Animation** is disabled. Each animation has one canvas size from 1 to 4096 pixels in either dimension, an FPS from 1 to 120, a loop count (0 means infinite), and an ordered list of frames. Each frame lasts exactly `1/FPS` seconds. **Resize Animation** in the top bar and **Resize animation stage** in the stage controls apply the same right/bottom crop or transparent padding to every frame. They do not resize project images or other animations. The title shows the active animation and frame.

The horizontal timeline shows one numbered thumbnail per editable frame. Click a thumbnail to select that frame and draw on its pixels with the normal tools. Hover over another thumbnail to preview it without changing the selection. **+ Blank** inserts a transparent frame after the selected one, **Duplicate** copies its pixels, **Delete** removes it, and the arrows change frame order. The final frame cannot be deleted. **Play** previews the animation; click it again to pause. Selecting a frame also pauses playback. Hold **H** over the canvas to inspect the previous frame.

**+ Image** copies a project image into a new frame. **+ PNGs** in the timeline adds selected PNG files as new frames in filename order. Both actions copy the pixels, so subsequent edits to the original image do not change the animation. An image smaller than the animation canvas receives transparent padding on the right and bottom; a larger image is cropped there. Frames keep their exact 8-bit RGBA values, including transparency.

An animation is its frames in sequence. There are no separate sprites, keyframes, or motion curves. To create movement, draw or import each pose as its own frame.

The **Onion skins** section in the left tool rail works on both tabs. Its shared switch controls the active tab's overlays. On Images, choose whether to show the adjacent previous or next image when visible, its reference position, and opacity. On Animations, choose past and future frame counts, separate opacities, and optional color tints. Past frames appear behind and future frames in front. Each tab keeps its own enabled state when you switch. These overlays and the checkerboard never enter project pixels or exports.

## Animation import, export, and limits

**Export frame PNG** writes the selected frame with transparency. **Import APNG** decodes the displayed full-canvas frames, including blend and disposal, into editable frames. Delays longer than one `1/FPS` interval become repeated editable frames. The timing dialog reports the chosen FPS and maximum per-frame delay rounding error; zero and very short delays become at least one frame. **Export APNG** writes each frame with an exact `1/FPS` delay and the animation loop count. APNG cannot carry audio, so an audio clip stays in the project but is omitted from the export.

**Import MP4** probes the file, asks for sampling FPS, canvas size, and whether to embed its first audio track. Each sampled video frame becomes one editable frame. Video is sampled by FFmpeg's `fps` filter at the chosen rate and resized with nearest neighbors. Imported MP4 pixels reflect lossy video compression. **Export MP4** asks for nearest-neighbor integer enlargement, an opaque background, and audio inclusion. It uses H.264 video and AAC audio from the bundled FFmpeg executable. Transparent pixels are flattened onto the chosen background. Odd dimensions are padded on the right or bottom to even dimensions and reported before export. MP4 is lossy; `.5graft` is the editable master.

The audio lane accepts one decodable WAV, MP3, M4A, or AAC clip of at most 64 MiB. Import checks that the bundled FFmpeg backend can decode the clip before embedding it. The project stores the bytes and offers mute, volume, start frame, and trim controls. Preview and export use the animation FPS as their time base. Playback audio depends on the platform's Qt multimedia backend; MP4 export uses the bundled FFmpeg backend.

Limits: 32 animations per project, 4096 frames and 512 MiB of RGBA frames per animation, with 1 GiB across all project animations; APNG export at most 4096 frames and 512 MiB; MP4 input at most 256 MiB and 256 seconds; decoded MP4 at most 4096 frames or 256 MiB of RGBA; MP4 export at most 4096 frames. Import validates the full result before changing the current project. Save prompts include animation changes. The editor stores animation structure and frame-pixel undo actions for the current session.

## Onion skin

Enable **Show references** to draw neighboring images translucently around the active image. The previous image appears behind by default; the next image can be enabled in front, and the opacity slider changes their strength. Choose **Top left**, **Top right**, **Bottom left**, or **Bottom right** to align reference images by that corner of their full canvases; references retain their own pixel size and are clipped to the active canvas. An unchecked image is skipped as a reference. Onion settings affect the view only: toggling them never changes image pixels, project PNG payloads, or exported PNGs.

## Drawing tools

The left rail has the image preview, color and size controls, a two-column tool grid, and selection actions. Its drawing tools are Brush, Eraser, Fill, Eyedropper, Straight Line, Filled Rectangle, Outlined Rectangle, Filled Ellipse, and Outlined Ellipse.

Hover over the canvas with Brush, Eraser, Line, Rectangle, or Ellipse to see the starting pixel footprint before drawing. Brush and Line show their current square stroke size; Rectangle and Ellipse show their starting pixel. These tools use a translucent color preview, while Eraser outlines the pixels it will clear. Drag Brush or Eraser for a continuous stroke. Drag Line, Rectangle, or Ellipse for a full-shape preview before release. The numeric size control beneath the color button sets the Brush and Eraser tip size, Line thickness, and outlined shape border thickness from 1 to 32 pixels. It shows X for tools that do not use stroke size, then restores your size when you return to a sized tool. Outlined borders stay inside the shape.

Drag either Ellipse tool to make an oval. Hold Shift while dragging to keep its width and height equal.

Filled and outlined rectangles and ellipses are placed on the canvas when you release the mouse. Each shape uses one undo step. Select and Move can then be used to reposition or transform its pixels.

## Selections

With **Select and Move**, drag out a rectangular selection. If it contains visible pixels, it shrinks to their bounding box on release; an area with no visible pixels stays as drawn. Drag inside the selection to move its pixels. Drag a side handle to stretch or shrink it horizontally or vertically with nearest-neighbor scaling. The selection has a white border with black dashes and square resize handles.

Drag the black and white circular arrow to rotate the selected pixels. The outline and arrow turn while you drag, and the rotated selection trims transparent outer pixels. Settings controls where the arrow starts on a new selection: below by default, above, left, right, or on the side closest to where you release the pointer. After rotation, it snaps to the side nearest the rotation release point and stays there for further edits. Rotation uses nearest-neighbor pixels and commits on release. A rotation that cannot fit on the canvas leaves the image unchanged.

By default, rotation snaps within 3° of each 45° increment. Settings can disable snapping or set its range from 0° to 22.5°. Hold Shift while rotating to stay on 45° increments regardless of the setting.

**Copy** and **Paste** duplicate selected pixels within the editor. Paste creates a floating selection one pixel down and right when space allows. The image beneath stays unchanged while you position it. Drag the floating paste to place it, press Enter to place it without moving, click outside it to place it, or press Escape to cancel. Transparent parts of moved or pasted selections leave pixels underneath untouched; partially transparent pixels are composited over them. Each placed edit uses one undo step.

**Delete** clears the selected pixels or discards a floating paste. **Flip H** and **Flip V** mirror selected pixels in place. Delete or Backspace also clears a selection from the keyboard. Press Escape to clear a regular selection.

## Color, zoom, and settings

The color button opens controls for hue, saturation, brightness, opacity, hex values, and recent colors. Use the × beneath a recent swatch to remove it. A six-digit hex color keeps the current opacity; an eight-digit color sets it.

The joined zoom control has zoom out, fit, and zoom in buttons, with the current percentage underneath. The wheel and top buttons zoom around the center of the editing area regardless of pointer position. Middle-drag or Space-drag pans and can bring any canvas edge to the center of the editing area. Each checkerboard square spans 8 canvas pixels. The pattern moves and scales with the canvas, with four squares meeting at the center guides. The pixel grid appears from 800% zoom and can be disabled in Settings.

S, B, E, G, and I select the Select, Brush, Eraser, Fill, and Eyedropper tools while the canvas has focus. Ctrl+C/Ctrl+V (Command+C/Command+V on macOS) copy and paste a selection. By default Ctrl+O/Ctrl+S (Command+O/Command+S on macOS) open and save native projects. File, edit, and zoom shortcuts are shown in Settings and can be changed there.

Settings also controls light, dark, or system appearance, the interface accent (default `#AA7FFF`), and a separate secondary color (default `#D47FFF`). The secondary color colors checked controls and slider accents, including the image visibility checkmarks, onion-skin opacity slider, and selected-project marker in the startup browser. The browser and editor share the same colors. The bundled red interface artwork is recolored to the chosen accent when displayed, including the browser window icon; changing either interface color does not change image pixels or the source assets. Undo history lasts for the current session. The interface uses the supplied W95F font when available.
