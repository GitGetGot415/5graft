"""Native media import/export orchestration, separate from timeline rendering."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QInputDialog, QSpinBox,
)

from .values import size_text
from .messages import IMPORT_COSTUMES, IMPORT_SOUND, show_error
from .animation import AudioClip, MAX_SPRITE_RGBA_BYTES, MAX_COSTUMES, new_id
from .runtime import RuntimeDiagnostic, EvaluationCancelled
from .media_io import MAX_EXPORT_SCALE, MediaError, export_range, load_mp4, probe_mp4, save_mp4, verify_audio
from .apng_io import load_apng, probe_apng, save_apng
from .gif_io import load_gif, probe_gif, save_gif
from .loading_ui import run_loading
from .image_io import IMAGE_FILTER, load_image
from .project import SpriteTrack, MAX_PROJECT_AUDIO_BYTES, TICKS_PER_SECOND
from .model import PixelDocument


def _fit_costume(document: PixelDocument, width: int, height: int) -> PixelDocument:
    """Crop or pad a freshly decoded image at the right and bottom edges."""
    document.resize_canvas(width, height)
    return document


class ExportDialog(QDialog):
    """Scale, plus a time trim when exporting one sprite."""

    def __init__(self, subject, format, parent=None, *, trim=False):
        super().__init__(parent)
        self.setWindowTitle(f"Export {subject} as {format}")
        layout = QFormLayout(self)
        self.enlarge_spin = QSpinBox()
        self.enlarge_spin.setRange(1, MAX_EXPORT_SCALE)
        layout.addRow(f"Nearest-neighbor scale (1–{MAX_EXPORT_SCALE})", self.enlarge_spin)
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


@dataclass
class AnimationFormat:
    suffix: str
    file_filter: str
    probe: Callable
    load: Callable
    save: Callable
    video: bool = False


ANIMATION_FORMATS = {
    "MP4": AnimationFormat(".mp4", "MP4 video (*.mp4)", probe_mp4, load_mp4, save_mp4, video=True),
    "APNG": AnimationFormat(".png", "Animated PNG (*.png *.apng)", probe_apng, load_apng, save_apng),
    "GIF": AnimationFormat(".gif", "GIF animation (*.gif)", probe_gif, load_gif, save_gif),
}


class MediaController:
    def __init__(self, window):
        self.window = window

    def import_audio(self):
        self.window.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self.window, IMPORT_SOUND, self.window.last_folder,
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
            self.window._edit_project(lambda project: project.add_sound(project.active_track.sprite, clip))
        except (OSError, ValueError) as error:
            show_error(self.window, "Sound", "imported", error)
            return
        self.window.last_folder = str(source.parent)
        self.window.sounds_panel.select_sound(clip.id)


    def _append_import(self, sprite, name, clip=None):
        sprite.set_position(0, 0)
        name = name[:255]
        track = SpriteTrack(new_id(), name, sprite)
        if clip is not None:
            from .code import make_block
            clip.name = name.replace(" video", " audio")[:255]
            sprite.sounds.append(clip)
            sprite.program.stacks[0].commands.insert(0, make_block("sound", sound_id=clip.id))
        self.window._edit_project(lambda project: project.add_visual_track(track))


    def import_animation(self, format):
        """Append a sprite sampled from an MP4, APNG, or GIF file."""
        codec = ANIMATION_FORMATS[format]
        self.window.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self.window, f"Import {format}", self.window.last_folder, codec.file_filter)
        if not path:
            return
        try:
            info = run_loading(self.window, f"Reading {format}…", lambda: codec.probe(path))
        except ValueError as error:
            show_error(self.window, format, "imported", error)
            return
        sample_ticks, accepted = QInputDialog.getInt(
            self.window, f"{format} sampling", f"Sample every N ticks ({TICKS_PER_SECOND} ticks/second)",
            max(1, min(TICKS_PER_SECOND, round(TICKS_PER_SECOND / info["fps"]))), 1, TICKS_PER_SECOND)
        if not accepted:
            return
        estimated = round(info["duration"] * TICKS_PER_SECOND / sample_ticks)
        progress, update = self.window._progress_callback(f"Decoding {format}", min(MAX_COSTUMES, estimated))
        try:
            decoded = codec.load(path, sample_ticks=sample_ticks, start_tick=self.window._play_tick, progress=update)
            sprite, clip = decoded if codec.video else (decoded, None)
            kind = "video" if codec.video else "animation"
            self._append_import(sprite, f"{Path(path).stem} {kind}", clip)
        except ValueError as error:
            show_error(self.window, format, "imported", error)
            return
        finally:
            progress.close()
        self.window.last_folder = str(Path(path).parent)
        note = "; final hide adds one blank tick" if codec.video else ""
        self.window.statusBar().showMessage(
            f"{format} sampled every {sample_ticks} ticks; source changes are approximated to that grid{note}", 8000)


    def import_costumes(self, *, track_id=None):
        track = self.window.project.active_track if track_id is None else self.window._visual_track(track_id)
        sprite = track.sprite
        paths, _ = QFileDialog.getOpenFileNames(self.window, IMPORT_COSTUMES, self.window.last_folder, IMAGE_FILTER)
        if not paths:
            return

        def add_documents(project):
            target = project.track(track.id).sprite
            insert = target.costume_index(target.active_costume_id) + 1
            for index, document in enumerate(documents, insert):
                target.add_costume(document, index=index)

        try:
            count = sprite.costume_count + len(paths)
            if count > MAX_COSTUMES or count * sprite.width * sprite.height * 4 > MAX_SPRITE_RGBA_BYTES:
                raise ValueError(f"Selected images exceed the sprite costume or {size_text(MAX_SPRITE_RGBA_BYTES)} limit")
            self.window._check_new_costumes(len(paths), sprite)
            documents = run_loading(self.window, "Importing costumes…", lambda: [
                _fit_costume(load_image(path), sprite.width, sprite.height)
                for path in sorted(paths, key=str.lower)])
            self.window._edit_project(add_documents)
        except ValueError as error:
            show_error(self.window, "Costumes", "imported", error)
            return
        self.window.last_folder = str(Path(paths[0]).parent)


    def export(self, format, track_id=None):
        """Export one sprite (by track ID) or, without one, the entire timeline."""
        codec = ANIMATION_FORMATS[format]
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
        if codec.video:
            color = QColorDialog.getColor(QColor("#FFFFFF"), self.window, "Opaque video background")
            if not color.isValid():
                return
            settings["background"] = (color.red(), color.green(), color.blue())
        destination = self.window._choose_export_path(f"Export {subject} {format}", codec.suffix,
                                                      name=project.name if sprite is None else sprite.name)
        if destination is None:
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        progress, update = self.window._progress_callback(f"Exporting {subject} {format}", project.duration_ticks)
        try:
            codec.save(destination, project, sprite, progress=update, **settings)
            self.window.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            show_error(self.window, format, "exported", error)
        finally:
            progress.close()
