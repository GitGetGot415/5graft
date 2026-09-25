# Using 5graft

5graft edits portable projects containing multiple still images. Project discovery and editing are entirely local. The checkerboard, pixel grid, previews, and onion skins are display-only.

## Projects and startup

The app starts in the project browser. It lists `.5graft` files in the remembered folder with their project names and modification times. Use **Create Project** to choose a name and a canvas from 1 to 4096 pixels in either dimension, **Choose Folder** to work elsewhere, **Refresh** to rescan, or double-click a readable project to open it. A damaged project is marked as unreadable without hiding or blocking other projects.

In the editor, **New Project**, **Open Project**, **Save Project**, and **Save As** operate on the native project. The title shows the project name and a leading `*` while anything in it is unsaved. **Projects** returns to the browser. Opening another project, returning to the browser, or closing prompts to save, discard, or cancel when necessary.

A `.5graft` file is self-contained: it stores project metadata and every image as lossless 8-bit RGBA pixels. It can be moved as one file. Saves are written to a temporary sibling and replace the prior file only after the complete archive is closed and flushed.

## Images, canvas size, and PNG exchange

The Images panel controls the ordered images in the project. Each row shows the image's name and its canvas size in square brackets in a right-side column; clicking a row changes the active drawing target. The buttons add a transparent image, rename, duplicate, delete, or move the active image. The 3x3 **Align image** control moves the active image's nontransparent bounds to a canvas corner, edge center, or the canvas center while ignoring transparent padding. Centering a bound that falls halfway between pixels rounds up. An alignment move uses one undo step; empty images and images already at the selected position stay unchanged. The checkbox beside each name controls whether that image can be used as a visible reference. The final image cannot be deleted.

Each image has its own canvas size, from 1 to 4096 pixels in either dimension. A new transparent image starts at the active image's size. **Resize Canvas** changes only the active image without scaling: pixels remain anchored at the top-left, growing adds transparency, and shrinking crops the right or bottom edges. Each image keeps its own undo and redo history.

**Import PNG** lets you select multiple PNGs to add as project images. Each keeps its original dimensions and pixels. If any selected file is invalid or the selection exceeds the project image limit, the batch is rejected without changing the project. Images larger than 4096 pixels in either dimension, animated PNGs, and 16-bit PNGs are also rejected. **Export PNG** writes only the active image and always asks for a location. Exporting does not save the project or include display overlays.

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
