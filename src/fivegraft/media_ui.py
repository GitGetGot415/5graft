"""Native media import/export orchestration, separate from timeline rendering."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QInputDialog, QSpinBox,
)

from .values import size_text
from .messages import show_error
from .animation import AudioClip, MAX_SPRITE_RGBA_BYTES, MAX_COSTUMES, new_id
from .runtime import RuntimeDiagnostic, EvaluationCancelled
from .media_io import MediaError, export_range, load_mp4, probe_mp4, verify_audio
from .loading_ui import run_loading
from .image_io import IMAGE_FILTER, ImageError, load_image
from .project import SpriteTrack, MAX_PROJECT_AUDIO_BYTES
from .model import PixelDocument


def _fit_costume(document: PixelDocument, width: int, height: int) -> PixelDocument:
    """Copy an imported image into a costume, aligned at the top left."""
    pixels = bytearray(width * height * 4)
    row_width = min(width, document.width) * 4
    for y in range(min(height, document.height)):
        source = y * document.width * 4
        target = y * width * 4
        pixels[target:target + row_width] = document.pixels[source:source + row_width]
    return PixelDocument(width, height, pixels)


class ExportDialog(QDialog):
    """Scale, plus a time trim when exporting one sprite."""

    def __init__(self, subject, format, parent=None, *, trim=False):
        super().__init__(parent)
        self.setWindowTitle(f"Export {subject} as {format}")
        layout = QFormLayout(self)
        self.enlarge_spin = QSpinBox()
        self.enlarge_spin.setRange(1, 8)
        layout.addRow("Nearest-neighbor scale (1–8)", self.enlarge_spin)
        self.trim_visible_check = None
        if trim:
            self.trim_visible_check = QCheckBox("Trim to first and last visible ticks")
            self.trim_visible_check.setToolTip(
                "Keep all time between the sprite's first and last appearance, including hidden gaps")
            layout.addRow(self.trim_visible_check)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)


# Format: (file suffix, module holding save_<format>).
EXPORT_FORMATS = {"MP4": (".mp4", "media_io"), "APNG": (".png", "apng_io"), "GIF": (".gif", "gif_io")}
# Format: (open dialog filter, name for the imported sprite, extra status text).
IMPORT_FORMATS = {
    "MP4": ("MP4 video (*.mp4)", "video", "; final hide adds one blank tick"),
    "APNG": ("Animated PNG (*.png *.apng)", "animation", ""),
    "GIF": ("GIF animation (*.gif)", "animation", ""),
}


def _import_functions(format):
    """Return (probe, load); load returns the sprite and its audio clip, if any."""
    if format == "MP4":
        return probe_mp4, load_mp4
    module = import_module(f".{EXPORT_FORMATS[format][1]}", __package__)
    name = format.lower()
    load = getattr(module, f"load_{name}")
    return getattr(module, f"probe_{name}"), lambda *args, **kwargs: (load(*args, **kwargs), None)


class MediaController:
    def __init__(self, window):
        self.window = window

    def import_audio(self):
        self.window.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self.window, "Import audio", self.window.last_folder,
                                              "Audio (*.wav *.mp3 *.m4a *.aac)")
        if not path:
            return
        source = Path(path)
        media_type = {".wav": "audio/wav", ".mp3": "audio/mpeg",
                      ".m4a": "audio/mp4", ".aac": "audio/aac"}.get(source.suffix.lower())
        try:
            if media_type is None:
                raise ValueError("Choose a supported audio file")
            remaining = MAX_PROJECT_AUDIO_BYTES - self.window.project.audio_bytes
            if source.stat().st_size > remaining:
                raise ValueError(f"Project embedded audio would exceed {size_text(MAX_PROJECT_AUDIO_BYTES)}")
            def read_audio():
                duration = verify_audio(source)
                return AudioClip(new_id(), media_type, source.read_bytes(), duration, name=source.stem[:255])
            clip = run_loading(self.window, "Importing sound…", read_audio)
            self.window.project.add_sound(self.window.project.active_track.sprite, clip)
        except (OSError, ValueError) as error:
            show_error(self.window, "Sound", "imported", error)
            return
        self.window.last_folder = str(source.parent)
        self.window._sprite_edited()
        self.window.sounds_panel.select_sound(clip.id)


    def _append_import(self, sprite, name, clip=None):
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        sprite.set_position(0, 0)
        name = name[:255]
        track = SpriteTrack(new_id(), name, sprite)
        if clip is not None:
            from .code import make_block
            clip.name = name.replace(" video", " audio")[:255]
            sprite.sounds.append(clip)
            sprite.program.stacks[0].commands.insert(0, make_block("sound", sound_id=clip.id))
        snapshot = self.window.project.snapshot()
        try:
            self.window.project.add_visual_track(track)
        except ValueError:
            self.window.project.restore(snapshot)
            self.window._adopt_workspace_document()
            raise
        self.window.document = self.window.project.active_document
        self.window.canvas.set_document(self.window.document)
        self.window._sprite_edited()


    def import_animation(self, format):
        """Append a sprite sampled from an MP4, APNG, or GIF file."""
        file_filter, kind, note = IMPORT_FORMATS[format]
        probe, load = _import_functions(format)
        self.window.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self.window, f"Import {format}", self.window.last_folder, file_filter)
        if not path:
            return
        try:
            info = run_loading(self.window, f"Reading {format}…", lambda: probe(path))
        except (MediaError, ValueError, RuntimeDiagnostic, EvaluationCancelled) as error:
            show_error(self.window, format, "imported", error)
            return
        sample_ticks, accepted = QInputDialog.getInt(self.window, f"{format} sampling", "Sample every N ticks (120 ticks/second)",
                                                      max(1, min(120, round(120 / info["fps"]))), 1, 120)
        if not accepted:
            return
        progress, update = self.window._progress_callback(f"Decoding {format}", min(4096, round(info["duration"] * 120 / sample_ticks)))
        try:
            sprite, clip = load(path, sample_ticks=sample_ticks, start_tick=self.window._play_tick, progress=update)
            self._append_import(sprite, f"{Path(path).stem} {kind}", clip)
        except (MediaError, ValueError) as error:
            show_error(self.window, format, "imported", error)
            return
        finally:
            progress.close()
        self.window.last_folder = str(Path(path).parent)
        self.window.statusBar().showMessage(
            f"{format} sampled every {sample_ticks} ticks; source changes are approximated to that grid{note}", 8000)


    def import_costumes(self, *, track_id=None):
        track = self.window.project.active_track if track_id is None else self.window._visual_track(track_id)
        sprite = track.sprite
        paths, _ = QFileDialog.getOpenFileNames(self.window, "Import costumes", self.window.last_folder, IMAGE_FILTER)
        if not paths:
            return
        try:
            count = sprite.costume_count + len(paths)
            if count > MAX_COSTUMES or count * sprite.width * sprite.height * 4 > MAX_SPRITE_RGBA_BYTES:
                raise ValueError(f"Selected images exceed the sprite costume or {size_text(MAX_SPRITE_RGBA_BYTES)} limit")
            self.window._check_new_costumes(len(paths), sprite)
            documents = run_loading(self.window, "Importing costumes…", lambda: [
                _fit_costume(load_image(path), sprite.width, sprite.height)
                for path in sorted(paths, key=str.lower)])
        except (ImageError, ValueError) as error:
            show_error(self.window, "Costumes", "imported", error)
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        insert = sprite.costume_index(sprite.active_costume_id) + 1
        for document in documents:
            sprite.add_costume(document, index=insert)
            insert += 1
        self.window.last_folder = str(Path(paths[0]).parent)
        self.window._sprite_edited()
        if track.id == self.window.project.active_visual_track_id:
            self.window._select_costume(track.id, sprite.active_costume_id)


    def export(self, format, track_id=None):
        """Export one sprite (by track ID) or, without one, the entire timeline."""
        project = self.window.project
        sprite = None if track_id is None else self.window._visual_track(track_id).sprite
        subject = "entire timeline" if sprite is None else "sprite"
        try:
            export_range(project, format=format)
        except MediaError as error:
            show_error(self.window, format, "exported", error)
            return
        options = ExportDialog(project.name if sprite is None else sprite.name, format, self.window,
                               trim=sprite is not None)
        if options.exec() != QDialog.DialogCode.Accepted:
            return
        settings = {"enlarge": options.enlarge_spin.value()}
        if sprite is not None:
            settings["trim_visible"] = options.trim_visible_check.isChecked()
        if format == "MP4":
            color = QColorDialog.getColor(QColor("#FFFFFF"), self.window, "Opaque video background")
            if not color.isValid():
                return
            settings["background"] = (color.red(), color.green(), color.blue())
        suffix, module = EXPORT_FORMATS[format]
        destination = self.window._choose_export_path(f"Export {subject} {format}", suffix,
                                                      name=project.name if sprite is None else sprite.name)
        if destination is None:
            return
        save = getattr(import_module(f".{module}", __package__), f"save_{format.lower()}")
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        progress, update = self.window._progress_callback(f"Exporting {subject} {format}", project.duration_ticks)
        try:
            save(destination, project, sprite, progress=update, **settings)
            self.window.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            show_error(self.window, format, "exported", error)
        finally:
            progress.close()
