# Using 5graft

5graft edits portable projects containing still images and animations. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their project names and modification times. Use **Create Project** to choose a name and a canvas from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding or blocking other projects.

In the editor, **New Project**, **Open Project**, **Save Project**, and **Save As** operate on the native project. The title shows the project name and a leading `*` while anything in it is unsaved. **Projects** returns to the browser. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores project metadata, every image and animation layer as lossless 8-bit RGBA pixels, and optional embedded audio. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed. Existing schema 1 and 2 projects open with an empty animation list; saving writes schema 3.

## Compact editor panels

Click a section header or focus it and press Space to expand or collapse its controls. The triangle points down when open and right when closed. The image list, drawing tools, and animation list stay available; alignment, image references, selection actions, stage settings, sprite controls, keyframes, frame onion skins, import/export, audio, and the timeline start collapsed. The animation list starts open. Until an animation is selected, animation-only sections and the timeline are gray and cannot be opened; **+** remains available to create one. Scroll the side panels or tool rail if expanded controls exceed the window height. Panel choices are remembered in local application settings and do not change the project or its exported images.

## Images, canvas size, and PNG exchange

The Images panel controls the ordered images in the project. Each row shows the image's name and its canvas size in square brackets in a right-side column; clicking a row changes the active drawing target. The buttons add a transparent image, rename, duplicate, delete, or move the active image. The 3x3 **Align image** control moves the active image's nontransparent bounds to a canvas corner, edge center, or the canvas center while ignoring transparent padding. Centering a bound that falls halfway between pixels rounds up. An alignment move uses one undo step; empty images and images already at the selected position stay unchanged. The checkbox beside each name controls whether that image can be used as a visible reference. The final image cannot be deleted.

Each image has its own canvas size, from 1 to 4096 pixels in either dimension. A new transparent image starts at the active image's size. **Resize Image** changes only the active image without scaling: pixels remain anchored at the top-left, growing adds transparency, and shrinking crops the right or bottom edges. Each image keeps its own undo and redo history.

**Import PNG** lets you select multiple PNGs to add as project images. Each keeps its original dimensions and pixels. If any selected file is invalid or the selection exceeds the project image limit, the batch is rejected without changing the project. Images larger than 4096 pixels in either dimension, animated PNGs, and 16-bit PNGs are also rejected. **Export PNG** writes only the active image and always asks for a location. Exporting does not save the project or include display overlays.

## Animations and sprites

Open the **Animations** tab to create, rename, duplicate, reorder, or delete an animation. Projects with an active animation open on this tab. Until one is selected, the stage shows a prompt instead of the last selected image, and **Resize Animation** is disabled. Each animation has one stage size from 1 to 4096 pixels in either dimension, an FPS from 1 to 120, a loop count (0 means infinite), and its own ordered shots. **Resize Animation** in the top bar and **Resize animation stage** in the stage controls open the same preview of right/bottom crop or transparent padding and apply that size to every shot. They do not resize project images or other animations. The title shows the active animation and shot.

The horizontal timeline shows numbered composited shot thumbnails and start times. Hover over a thumbnail to inspect that shot on the stage without selecting it. A shot has a transparent RGBA drawing layer and a hold of 1 to 4096 ticks. The animation duration is the sum of holds divided by FPS. **+ Blank** inserts a transparent shot after the active one; it inherits the current sprite presence. **Duplicate** copies the current shot's drawing. Delete, move, and hold controls adjust the timeline; select multiple shots with Shift or Ctrl to delete or move them together. Insertion shifts later keyframes and finite sprite lifetimes forward; deletion removes keys on deleted ticks and shifts later keys back. Reordering keeps keys with their original shot and moves shot-local sprite lifetimes with that shot; sprite lifetimes spanning several shots remain at their absolute ticks. **Split hold** turns one held shot into one editable shot per tick without changing the duration. The shot drawing is selected when you click a thumbnail; all existing drawing tools work on that shot without changing other shots or still images. Hold **H** on the canvas to inspect the previous composited shot, or use **Compare** for a side-by-side view.

**Add image as sprite** asks for a project image and whether to keep it linked or make an independent copy. A linked sprite reflects edits to its image. **Import PNG sprite** makes an independent source and places it on the current shot. Each placed sprite has its own instance ID, position, pivot, visibility, layer order, opacity, integer scale, flips, and quarter-turn rotation. Turn on **Move selected sprite on stage** to drag the selected instance with a preview; it commits once on release. Changing X/Y or another keyframeable control on a later tick creates a keyframe there. The keyframe controls let you set, remove, copy, or paste a key and choose hold, linear, quadratic ease, or bounce curves; the curve plot uses the same formulas as rendering. Draw order and visibility change in steps. Numeric transformed positions round to the nearest pixel with ties toward positive infinity. Sprite pixels use nearest-neighbor scaling and are clipped at stage edges. **Bake sprite** places a selected sprite's pose into a one-tick shot drawing and hides that instance on the shot; use **Split hold** first for a longer held shot. Undo restores the unbaked state.

Choose an independent source in **Sprite sources** and click **Edit source** to draw directly on it. Click **Edit shot** to return to the active shot. A linked source is edited in the Images workspace. If you delete a project image used by sprites, choose to keep it or convert its linked sources to independent copies. If you remove a sprite source that still has instances, choose to keep it or replace references with an independent copy. The explicit layer stack places shot drawing below sprites; bake a sprite when you need to paint over its pose on a shot.

The scrubber and play controls seek, step, play, pause, and stop. Playing or scrubbing shows the composited stage at each tick; editing pauses playback. Animation frame onion skins use composited neighboring shots, with separate past/future counts, opacities, and optional color tints. Past frames appear behind and future frames in front. These overlays and the checkerboard never enter project pixels or exports. Image reference onion skin settings remain separate in the Images tab.

## Animation import, export, and limits

**Export shot PNG** writes the fully composited stage at the active shot's start tick with transparency. **Import APNG** decodes every displayed full-canvas frame, including blend and disposal, into its own independent sprite source and shot. The timing dialog reports the chosen FPS and maximum per-frame delay rounding error; zero and very short delays become at least one tick. **Export APNG** writes one composited frame per tick with exact `1/FPS` delays and the animation loop count. APNG cannot carry audio, so an audio clip stays in the project but is omitted from the export.

**Import MP4** probes the file, asks for sampling FPS, stage size, and whether to embed its first audio track. Each sampled video frame becomes one independently editable sprite source and one shot. Video is sampled by FFmpeg's `fps` filter at the chosen rate and resized with nearest neighbors. Imported MP4 pixels reflect lossy video compression. **Export MP4** asks for nearest-neighbor integer enlargement, an opaque background, and audio inclusion. It uses H.264 video and AAC audio from the bundled FFmpeg executable. Transparent pixels are flattened onto the chosen background. Odd dimensions are padded on the right or bottom to even dimensions and reported before export. MP4 is lossy; `.5graft` is the editable master.

The audio lane accepts one decodable WAV, MP3, M4A, or AAC clip of at most 64 MiB. Import checks that the bundled FFmpeg backend can decode the clip before embedding it. The project stores the bytes and offers mute, volume, start tick, and trim controls. Preview and export use the animation FPS as their time base. Playback audio depends on the platform's Qt multimedia backend; MP4 export uses the bundled FFmpeg backend.

Limits: 32 animations per project, 256 shots, 256 sprite sources, and 256 instances per animation; 32,768 ticks total and 512 MiB of shot and independent-source RGBA artwork per animation, with 1 GiB across all project animations; APNG export at most 4096 ticks and 512 MiB; MP4 input at most 256 MiB and 256 seconds; decoded MP4 at most 256 shots or 256 MiB of RGBA; MP4 export at most 4096 ticks. Import validates the full result before changing the current project. Save prompts include animation changes. The editor stores animation structural and shot-pixel undo actions for the current session.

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
