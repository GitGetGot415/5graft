"""Native media import/export orchestration, separate from timeline rendering."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QInputDialog, QMessageBox, QSpinBox,
)

from .animation import AudioClip, MAX_SPRITE_RGBA_BYTES, MAX_COSTUMES, new_id
from .runtime import RuntimeDiagnostic, EvaluationCancelled
from .media_io import MediaError, load_mp4, probe_mp4, verify_audio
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


class SpriteMp4ExportDialog(QDialog):
    def __init__(self, sprite_name, parent=None, *, format="MP4"):
        super().__init__(parent)
        self.setWindowTitle(f"Export {sprite_name} as {format}")
        layout = QFormLayout(self)
        self.enlarge_spin = QSpinBox()
        self.enlarge_spin.setRange(1, 8)
        layout.addRow("Nearest-neighbor scale (1–8)", self.enlarge_spin)
        self.trim_visible_check = QCheckBox("Trim to first and last visible ticks")
        self.trim_visible_check.setToolTip("Keep all time between the sprite's first and last appearance, including hidden gaps.")
        layout.addRow(self.trim_visible_check)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)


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
                raise ValueError("Project embedded audio would exceed 64 MiB")
            def read_audio():
                duration = verify_audio(source)
                return AudioClip(new_id(), media_type, source.read_bytes(), duration, name=source.stem[:255])
            clip = run_loading(self.window, "Importing sound…", read_audio)
            self.window.project.add_sound(self.window.project.active_track.sprite, clip)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self.window, "Audio could not be imported", str(error))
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


    def import_mp4(self):
        self.window.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self.window, "Import MP4", self.window.last_folder, "MP4 video (*.mp4)")
        if not path:
            return
        try:
            info = run_loading(self.window, "Reading MP4…", lambda: probe_mp4(path))
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self.window, "MP4 could not be imported", str(error))
            return
        sample_ticks, accepted = QInputDialog.getInt(self.window, "MP4 sampling", "Sample every N ticks (120 ticks/second)",
                                                      max(1, min(120, round(120 / info["fps"]))), 1, 120)
        if not accepted:
            return
        progress, update = self.window._progress_callback("Decoding MP4", min(4096, round(info["duration"] * 120 / sample_ticks)))
        try:
            sprite, clip = load_mp4(path, sample_ticks=sample_ticks, start_tick=self.window._play_tick, progress=update)
            self._append_import(sprite, f"{Path(path).stem} video", clip)
        except (MediaError, ValueError) as error:
            QMessageBox.warning(self.window, "MP4 could not be imported", str(error))
            return
        finally:
            progress.close()
        self.window.last_folder = str(Path(path).parent)
        self.window.statusBar().showMessage(f"MP4 sampled every {sample_ticks} ticks; source changes are approximated to that grid; final hide adds one blank tick", 8000)


    def import_apng(self):
        from .apng_io import load_apng, probe_apng
        self._import_animation("APNG", "Animated PNG (*.png *.apng)", probe_apng, load_apng)


    def import_gif(self):
        from .gif_io import load_gif, probe_gif
        self._import_animation("GIF", "GIF animation (*.gif)", probe_gif, load_gif)


    def _import_animation(self, format, file_filter, probe, load):
        self.window.stop_playback()
        path, _ = QFileDialog.getOpenFileName(self.window, f"Import {format}", self.window.last_folder, file_filter)
        if not path:
            return
        try:
            info = run_loading(self.window, f"Reading {format}…", lambda: probe(path))
        except (MediaError, ValueError) as error:
            QMessageBox.warning(self.window, f"{format} could not be imported", str(error))
            return
        sample_ticks, accepted = QInputDialog.getInt(self.window, f"{format} sampling", "Sample every N ticks (120 ticks/second)",
                                                      max(1, min(120, round(120 / info["fps"]))), 1, 120)
        if not accepted:
            return
        progress, update = self.window._progress_callback(f"Decoding {format}", min(4096, round(info["duration"] * 120 / sample_ticks)))
        try:
            sprite = load(path, sample_ticks=sample_ticks, start_tick=self.window._play_tick, progress=update)
            self._append_import(sprite, f"{Path(path).stem} animation", None)
        except (MediaError, ValueError) as error:
            QMessageBox.warning(self.window, f"{format} could not be imported", str(error))
            return
        finally:
            progress.close()
        self.window.last_folder = str(Path(path).parent)
        self.window.statusBar().showMessage(f"{format} sampled every {sample_ticks} ticks; source changes are approximated to that grid", 8000)


    def import_costumes(self, *, track_id=None):
        track = self.window.project.active_track if track_id is None else self.window._visual_track(track_id)
        sprite = track.sprite
        paths, _ = QFileDialog.getOpenFileNames(self.window, "Import costumes", self.window.last_folder, IMAGE_FILTER)
        if not paths:
            return
        try:
            count = sprite.costume_count + len(paths)
            if count > MAX_COSTUMES or count * sprite.width * sprite.height * 4 > MAX_SPRITE_RGBA_BYTES:
                raise ValueError("Selected images exceed the sprite costume or 512 MiB limit")
            self.window._check_new_costumes(len(paths), sprite)
            documents = run_loading(self.window, "Importing costumes…", lambda: [
                _fit_costume(load_image(path), sprite.width, sprite.height)
                for path in sorted(paths, key=str.lower)])
        except (ImageError, ValueError) as error:
            QMessageBox.warning(self.window, "Cannot import costumes", str(error))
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


    def export_sprite_mp4(self, track_id):
        from .media_io import save_mp4
        sprite = self.window._visual_track(track_id).sprite
        options = SpriteMp4ExportDialog(sprite.name, self.window)
        if options.exec() != QDialog.DialogCode.Accepted:
            return
        enlarge = options.enlarge_spin.value()
        trim_visible = options.trim_visible_check.isChecked()
        color = QColorDialog.getColor(QColor("#FFFFFF"), self.window, "Opaque video background")
        if not color.isValid():
            return
        destination = self.window._choose_sprite_export("Export sprite MP4", ".mp4", name=sprite.name)
        if destination is None:
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        progress, update = self.window._progress_callback("Exporting sprite MP4", self.window.project.duration_ticks)
        try:
            save_mp4(destination, sprite, project=self.window.project, duration_ticks=self.window.project.duration_ticks, background=(color.red(), color.green(), color.blue()),
                     enlarge=enlarge, trim_visible=trim_visible, progress=update)
            self.window.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self.window, "MP4 could not be exported", str(error))
        finally:
            progress.close()


    def export_sprite_apng(self, track_id):
        from .apng_io import save_apng
        self._export_sprite_animation(track_id, "APNG", ".png", save_apng)


    def export_sprite_gif(self, track_id):
        from .gif_io import save_gif
        self._export_sprite_animation(track_id, "GIF", ".gif", save_gif)


    def _export_sprite_animation(self, track_id, format, suffix, save):
        sprite = self.window._visual_track(track_id).sprite
        options = SpriteMp4ExportDialog(sprite.name, self.window, format=format)
        if options.exec() != QDialog.DialogCode.Accepted:
            return
        destination = self.window._choose_sprite_export(f"Export sprite {format}", suffix, name=sprite.name)
        if destination is None:
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        progress, update = self.window._progress_callback(f"Exporting sprite {format}", self.window.project.duration_ticks)
        try:
            save(destination, sprite, project=self.window.project,
                      duration_ticks=self.window.project.duration_ticks, enlarge=options.enlarge_spin.value(),
                      trim_visible=options.trim_visible_check.isChecked(), progress=update)
            self.window.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self.window, f"{format} could not be exported", str(error))
        finally:
            progress.close()


    def export_timeline_mp4(self):
        from .timeline_export import save_timeline_mp4, timeline_mp4_frame_count
        try:
            count = timeline_mp4_frame_count(self.window.project)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self.window, "MP4 could not be exported", str(error))
            return
        enlarge, accepted = QInputDialog.getInt(self.window, "Timeline MP4 enlargement",
                                                "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        color = QColorDialog.getColor(QColor("#FFFFFF"), self.window, "Opaque video background")
        if not color.isValid():
            return
        destination = self.window._choose_sprite_export("Export entire timeline MP4", ".mp4",
                                                     name=self.window.project.name)
        if destination is None:
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        progress, update = self.window._progress_callback("Encoding entire timeline MP4", count)
        try:
            save_timeline_mp4(destination, self.window.project,
                              background=(color.red(), color.green(), color.blue()),
                              enlarge=enlarge, progress=update)
            self.window.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self.window, "MP4 could not be exported", str(error))
        finally:
            progress.close()


    def export_timeline_apng(self):
        from .apng_io import save_timeline_apng
        self._export_timeline_animation("APNG", ".png", save_timeline_apng)


    def export_timeline_gif(self):
        from .gif_io import save_timeline_gif
        self._export_timeline_animation("GIF", ".gif", save_timeline_gif)


    def _export_timeline_animation(self, format, suffix, save):
        count = self.window.project.duration_ticks
        if not 1 <= count <= 432000:
            QMessageBox.warning(self.window, f"{format} could not be exported", f"{format} export is limited to one hour (432000 ticks)")
            return
        enlarge, accepted = QInputDialog.getInt(self.window, f"Timeline {format} enlargement",
                                                "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        destination = self.window._choose_sprite_export(f"Export entire timeline {format}", suffix,
                                                 name=self.window.project.name)
        if destination is None:
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        progress, update = self.window._progress_callback(f"Exporting entire timeline {format}", count)
        try:
            save(destination, self.window.project, enlarge=enlarge, progress=update)
            self.window.last_folder = str(destination.parent)
        except (MediaError, RuntimeDiagnostic, EvaluationCancelled) as error:
            QMessageBox.warning(self.window, f"{format} could not be exported", str(error))
        finally:
            progress.close()


