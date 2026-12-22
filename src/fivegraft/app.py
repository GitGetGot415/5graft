"""Application entry point and bundled asset location."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from .install import user_font_folder
from .messages import show_error
from .resources import resource_path
from . import __version__


FONT_EXTENSIONS = {".otf", ".ttf", ".ttc"}


@lru_cache(maxsize=None)
def _font_family(path: str, modified: int) -> str | None:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    font_id = QFontDatabase.addApplicationFontFromData(data)
    families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
    return families[0] if families else None


def font_files() -> dict[str, Path]:
    """Font files by name: bundled fonts, then fonts the user added, which survive updates.

    Settings store only the file name, so a bundled font wins over an added one with the same name.
    """
    files: dict[str, Path] = {}
    for folder in (resource_path("fonts"), user_font_folder()):
        try:
            paths = sorted(folder.iterdir()) if folder.is_dir() else []
        except OSError:
            continue
        for path in paths:
            if path.is_file() and path.suffix.lower() in FONT_EXTENSIONS:
                files.setdefault(path.name, path)
    return files


def available_fonts() -> list[tuple[str, str]]:
    """Return display names and filenames for valid bundled and added fonts."""
    choices = []
    for name, path in font_files().items():
        family = _font_family(str(path), path.stat().st_mtime_ns)
        if family:
            choices.append(("W95F" if name == "W95F.otf" else family, name))
    choices.sort(key=lambda choice: (choice[1] != "W95F.otf", choice[0].casefold(), choice[1].casefold()))
    return choices


def apply_app_font(app: QApplication, filename: str = "W95F.otf") -> None:
    choices = available_fonts()
    names = {name for _, name in choices}
    chosen = filename if filename in names else "W95F.otf"
    if chosen not in names:
        return
    path = font_files()[chosen]
    family = _font_family(str(path), path.stat().st_mtime_ns)
    if family:
        interface_font = QFont(family, 10)
        app.setFont(interface_font)
        # Menus can use a platform-specific font instead of the general app font.
        app.setFont(interface_font, "QMenu")


def _remove_installed_data(*_) -> None:
    # Velopack's before-uninstall hook: no UI, and a failure must not stop the uninstall.
    try:
        from .install import remove_installed_data
        remove_installed_data()
    except Exception:
        pass


def _create_uninstall_shortcut(*_) -> None:
    # Velopack's after-install and after-update hooks: no UI, and a failure must not stop them.
    try:
        from .install import create_uninstall_shortcut, install_root
        root = install_root()
        if root is not None:
            create_uninstall_shortcut(root)
    except Exception:
        pass


def main() -> int:
    frozen = getattr(sys, "frozen", False)
    if sys.platform != "win32" and (sys.platform != "darwin" or frozen):
        raise SystemExit("5graft runs on Windows and from source on macOS.")
    first_run = False
    if frozen:
        import velopack

        def started_after_install(*_):
            nonlocal first_run
            first_run = True

        # Must run first: Velopack's Setup.exe and Update.exe launch the app with
        # --veloapp-* arguments around an install, update, or uninstall, which this
        # handles and then exits within Velopack's hook time limits. Outside an
        # installed copy it returns at once. A downloaded update installs only when
        # the user chooses Yes or Later.
        (velopack.App().set_auto_apply_on_startup(False)
         .on_first_run(started_after_install)
         .on_after_install_fast_callback(_create_uninstall_shortcut)
         .on_after_update_fast_callback(_create_uninstall_shortcut)
         .on_before_uninstall_fast_callback(_remove_installed_data)
         .run())
    from .diagnostics import install_diagnostics
    install_diagnostics()
    from .install import UNINSTALL_WIZARD_ARGUMENT
    uninstall_wizard = sys.argv[1:2] == [UNINSTALL_WIZARD_ARGUMENT]
    requested_project = Path(sys.argv[1]) if len(sys.argv) > 1 and not uninstall_wizard else None
    app = QApplication(sys.argv)
    app.setApplicationName("5graft")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("5graft")
    from .settings import load_settings
    settings = load_settings()
    apply_app_font(app, settings.font)
    if uninstall_wizard:
        # The "Uninstall 5graft" shortcut in the install folder: the wizard runs instead of the editor.
        from .install import install_root
        from .uninstall_wizard import run_uninstall_wizard
        return run_uninstall_wizard(install_root(), settings)
    if first_run:
        from .install import DesktopIntegration
        from .setup_wizard import run_setup_wizard

        settings = run_setup_wizard(settings, DesktopIntegration.for_this_copy())
        apply_app_font(app, settings.font)
    from .main_window import MainWindow
    project = None
    project_path = None
    startup_error = None
    if requested_project is not None:
        from .project_io import ProjectError, load_project

        project_path = requested_project
        try:
            project = load_project(project_path)
        except ProjectError as error:
            project_path = None
            startup_error = str(error)
    window = MainWindow(project, project_path, settings=settings)
    window.show()
    if startup_error is not None:
        show_error(window, "Project", "opened", startup_error)
    window.updates.schedule_startup()
    return app.exec()
