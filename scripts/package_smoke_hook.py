"""Only smoke.spec installs this hook; exercise frozen imports, resources, UI and media."""

import io
import os
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import traceback
import wave

from PIL import Image
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QApplication

from fivegraft import settings
from fivegraft import __version__
from fivegraft.updates import Release, RELEASES_URL
from fivegraft.versioning import Version, parse_version
from fivegraft.animation import AudioClip, new_id
from fivegraft.apng_io import load_apng, save_apng
from fivegraft.app import available_fonts, apply_app_font
from fivegraft.code import CodeStack, EventHat, Program, make_block
from fivegraft.color_picker import ColorPicker
from fivegraft.custom_block_ui import CustomBlockDialog
from fivegraft.gif_io import load_gif, save_gif
from fivegraft.image_io import load_image
from fivegraft import dialogs as fivegraft_dialogs, main_window
from fivegraft.media_io import load_mp4, probe_mp4, verify_audio
from fivegraft.png_io import load_png, save_png
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.resources import resource_path
from fivegraft import setup_wizard
from fivegraft.setup_wizard import SetupWizard
from fivegraft.uninstall_wizard import UninstallWizard
from fivegraft.media_io import save_mp4

# Use temporary preferences and projects; never write the user's settings.
settings.load_settings = lambda: settings.AppSettings(check_updates_on_startup=False)
settings.save_settings = lambda *args, **kwargs: None
main_window.save_settings = fivegraft_dialogs.save_settings = setup_wizard.save_settings = settings.save_settings


class SmokeWindow(main_window.MainWindow):
    def show(self):
        super().show()
        QTimer.singleShot(0, self.check_package)

    def check_package(self):
        try:
            assert getattr(sys, "frozen", False)
            assert not list(resource_path(".").glob("*.dist-info/direct_url.json")), "Bundle contains pip install origins"
            assert {"W95F.otf", "Roboto-Regular.ttf"} <= {name for _, name in available_fonts()}
            assert not self.windowIcon().isNull()
            assert resource_path("docs/THIRD_PARTY_NOTICES.md").is_file()
            assert "GNU GENERAL PUBLIC LICENSE" in resource_path("LICENSE").read_text(encoding="utf-8")
            assert resource_path("docs/licenses/Roboto-NOTICE.txt").is_file()
            license_folder = resource_path("docs/licenses")
            inventory = json.loads((license_folder / "INVENTORY.json").read_text(encoding="utf-8"))
            assert inventory["app_version"] == __version__
            for name, expected in inventory["files"].items():
                assert sha256((license_folder / name).read_bytes()).hexdigest() == expected, name
            assert {"Python", "Pillow", "PySide6", "shiboken6", "PyInstaller", "imageio-ffmpeg", "FFmpeg executable"} <= {item["name"] for item in inventory["components"]}
            assert QApplication.instance().applicationVersion() == __version__
            assert resource_path("version.txt").read_text(encoding="utf-8").strip() == __version__
            current = parse_version(__version__)
            for path in sys.argv[1:]:
                load_project(Path(path)).validate()
            print("PASS frozen startup, fonts, icons, notices and sample projects", flush=True)

            dialogs = [fivegraft_dialogs.SettingsDialog(self.settings, self),
                       ColorPicker((12, 34, 56, 128), [], self),
                       CustomBlockDialog(self.settings, parent=self),
                       SetupWizard(self.settings),
                       # Read-only until Uninstall is clicked, which the smoke check never does.
                       UninstallWizard(Path(tempfile.gettempdir()), self.settings, running=lambda exe: 0)]
            self.updates._completed(Release(Version(current.major, current.minor, current.patch + 1), RELEASES_URL))
            dialogs.append(self.updates._dialog)
            for dialog in dialogs:
                dialog.show()
            for appearance in ("Light", "Dark", "Custom"):
                self.settings.appearance = appearance
                self.settings.custom_primary = "#12345680"
                self._apply_appearance()
                apply_app_font(QApplication.instance(), "Roboto-Regular.ttf")
                QApplication.processEvents()
                assert all(not dialog.grab().isNull() for dialog in dialogs)
            for dialog in dialogs:
                dialog.close()
            print("PASS visible dialogs and live appearance/font changes", flush=True)

            self._smoke_folder = tempfile.TemporaryDirectory(prefix="5graft-package-smoke-")
            folder = Path(self._smoke_folder.name)
            from fivegraft.install import create_shortcut, shortcut_target
            create_shortcut(folder / "5graft.lnk", Path(sys.executable), "Smoke check")
            target = shortcut_target(folder / "5graft.lnk")
            assert os.path.normcase(str(target)) == os.path.normcase(sys.executable), target
            print("PASS Windows shortcut creation", flush=True)
            project = Project.create(width=2, height=2, sprite_width=2, sprite_height=2)
            project.set_duration_ticks(12)
            sprite = project.active_track.sprite
            first = sprite.active_costume
            first.drawing.set_pixel(0, 0, (12, 34, 56, 128))
            second = sprite.add_costume()
            second.drawing.set_pixel(1, 1, (0, 0, 255, 255))
            visual = CodeStack(new_id(), event=EventHat(new_id()), commands=[
                make_block("switch_costume", costume_id=first.id), make_block("graphics", mode="show"),
                make_block("wait", ticks=6), make_block("switch_costume", costume_id=second.id)])
            stream = io.BytesIO()
            with wave.open(stream, "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(8000)
                audio.writeframes(b"\x10\x00" * 800)
            clip = AudioClip(new_id(), "audio/wav", stream.getvalue(), 100)
            sprite.sounds.append(clip)
            sound = CodeStack(new_id(), event=EventHat(new_id()), commands=[make_block("sound", sound_id=clip.id)])
            sprite.program = Program([visual, sound], [visual.id, sound.id])
            self._replace_project(project, None)
            self.editor_tabs.setCurrentWidget(self.code_panel)
            self.code_panel.sync(rebuild_now=True)
            self.timeline.seek(11)
            assert self._play_tick == 11 and project.duration_ticks == 12
            save_project(folder / "project.5graft", project)
            loaded = load_project(folder / "project.5graft")
            assert loaded.composite(11).pixels == project.composite(11).pixels
            save_png(folder / "exact.png", first.drawing)
            assert load_png(folder / "exact.png").pixels == first.drawing.pixels
            for format in ("JPEG", "WEBP", "BMP", "GIF"):
                path = folder / ("still." + format.lower())
                Image.new("RGB", (2, 2), (12, 34, 56)).save(path, format=format)
                assert load_image(path).width == 2
            svg = folder / "still.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"><rect width="2" height="2" fill="red"/></svg>')
            assert load_image(svg).pixel(0, 0) == (255, 0, 0, 255)
            print("PASS code workspace, timeline, project storage, exact PNG and still-image/SVG imports", flush=True)

            save_apng(folder / "animation.png", project)
            apng = load_apng(folder / "animation.png", sample_ticks=6)
            assert apng.costumes[0].drawing.pixel(0, 0) == (12, 34, 56, 128)
            save_gif(folder / "animation.gif", project)
            assert load_gif(folder / "animation.gif", sample_ticks=6).costume_count == 2
            save_mp4(folder / "animation.mp4", project)
            assert probe_mp4(folder / "animation.mp4")["has_audio"]
            imported, audio = load_mp4(folder / "animation.mp4", sample_ticks=6)
            assert imported.costume_count == 2 and audio is not None
            wav = folder / "sound.wav"
            wav.write_bytes(clip.data)
            assert verify_audio(wav) == 100
            print("PASS APNG/GIF and FFmpeg MP4 with embedded audio", flush=True)

            self._smoke_player = QMediaPlayer(self)
            self._smoke_output = QAudioOutput(self)
            self._smoke_output.setVolume(0)
            self._smoke_player.setAudioOutput(self._smoke_output)
            self._smoke_player.setSource(QUrl.fromLocalFile(str(wav)))
            self._smoke_attempts = 0
            QTimer.singleShot(100, self.check_audio)
        except BaseException:
            self.finish_smoke(1)

    def check_audio(self):
        try:
            assert self._smoke_player.error() == QMediaPlayer.Error.NoError
            if self._smoke_player.mediaStatus() == QMediaPlayer.MediaStatus.LoadedMedia:
                print("PASS Qt multimedia audio decoding", flush=True)
                self.finish_smoke(0)
                return
            self._smoke_attempts += 1
            assert self._smoke_attempts < 100, "Timed out loading audio"
            QTimer.singleShot(100, self.check_audio)
        except BaseException:
            self.finish_smoke(1)

    def finish_smoke(self, status):
        if status:
            traceback.print_exc()
        QApplication.instance().setQuitOnLastWindowClosed(False)
        if hasattr(self, "_smoke_player"):
            self._smoke_player.setSource(QUrl())
            self._smoke_player.deleteLater()
            self._smoke_output.deleteLater()
        self.project.mark_saved()
        self.close()
        # Let Qt release Windows decoder handles before removing temporary audio.
        QTimer.singleShot(250, lambda: self.cleanup_smoke(status))

    def cleanup_smoke(self, status):
        try:
            if hasattr(self, "_smoke_folder"):
                self._smoke_folder.cleanup()
            if not status:
                print("5graft packaged smoke passed", flush=True)
        except OSError:
            traceback.print_exc()
            status = 1
        QApplication.instance().exit(status)


main_window.MainWindow = SmokeWindow
