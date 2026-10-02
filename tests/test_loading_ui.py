"""Loading feedback remains visible while file work yields to the Qt loop."""

import os
from threading import Event, get_ident
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QWidget

from fivegraft.loading_ui import LoadingDialog, LoadingOverlay, run_loading
from fivegraft.appearance import apply_palette, resolve_theme
from fivegraft.main_window import MainWindow
from fivegraft.project import Project
from fivegraft.project_io import ProjectSaveError, load_project
from fivegraft.settings import AppSettings


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("dialog_mode", [False, True])
def test_loading_feedback_updates_theme_and_keeps_text_readable(app, dialog_mode):
    from PySide6.QtGui import QPalette

    original_palette = QPalette(app.palette())
    apply_palette(resolve_theme(AppSettings(appearance="Dark")))
    parent = QWidget()
    parent.resize(600, 400)
    # Reproduce an embedded widget retaining its startup palette and an
    # inherited white label rule. Loading feedback must use the app theme.
    parent.setPalette(QPalette(app.palette()))
    parent.setStyleSheet("QLabel { color: white; }")
    parent.show()
    dialog = LoadingDialog(parent, "Loading project", maximum=10, cancellable=True) if dialog_mode else None
    overlay = dialog.overlay if dialog is not None else LoadingOverlay(
        parent, "Loading project", maximum=10, cancellable=True)
    if dialog is not None:
        dialog.show()
    else:
        overlay.start()
    overlay.progress.setValue(4)
    try:
        backgrounds = {}
        for theme in ("Dark", "Light", "Dark", "Light"):
            apply_palette(resolve_theme(AppSettings(appearance=theme)))
            app.processEvents()
            assert overlay.isVisible()
            assert overlay.progress.value() == 4
            assert overlay.label.text() == "Loading project"
            foreground = app.palette().windowText().color()
            image = overlay.label.grab().toImage()
            # Check rendered glyphs, not just the palette: inherited styles
            # can otherwise force white text onto a light loading panel.
            assert sum(image.pixelColor(x, y) == foreground
                       for y in range(image.height()) for x in range(image.width())) > 10
            panel_image = overlay.panel.grab().toImage()
            background = panel_image.pixelColor(12, 12)
            backgrounds[theme] = background
            assert abs(background.lightness() - app.palette().window().color().lightness()) < 25
            assert overlay.cancel_button.palette().buttonText().color() == app.palette().buttonText().color()
        assert backgrounds["Light"].lightness() - backgrounds["Dark"].lightness() > 150
        overlay.hide()
        apply_palette(resolve_theme(AppSettings(appearance="Dark")))
        overlay.start()
        app.processEvents()
        assert overlay.panel.grab().toImage().pixelColor(12, 12).lightness() < 60
    finally:
        if dialog is not None:
            dialog.close()
        parent.close()
        parent.deleteLater()
        app.setPalette(original_palette)
        app.processEvents()


def test_file_worker_keeps_translucent_feedback_and_ui_events_alive(app):
    parent = QWidget()
    parent.resize(600, 400)
    parent.show()
    app.processEvents()
    release = Event()
    observations = []
    main_thread = get_ident()

    def observe():
        dialog = parent.findChild(LoadingDialog)
        observations.append((dialog.isVisible(), dialog.overlay.label.text(),
                             dialog.windowModality(),
                             dialog.grab().toImage().pixelColor(0, 0).alpha()))
        parent.resize(700, 450)
        observations.append(dialog.size() == parent.size())
        release.set()

    def work():
        assert release.wait(5), "Qt did not process the observation timer"
        return get_ident()

    QTimer.singleShot(30, observe)
    try:
        assert run_loading(parent, "Saving project…", work) != main_thread
        visible, message, modality, alpha = observations[0]
        assert visible and message == "Saving project…"
        assert modality == Qt.WindowModality.WindowModal
        assert 0 < alpha < 255
        assert observations[1]
        assert not parent.findChild(LoadingDialog).isVisible()
    finally:
        release.set()
        parent.close()


def test_file_worker_closes_feedback_and_reraises_failure(app):
    parent = QWidget()
    parent.show()
    failure = ProjectSaveError("Disk full")

    def work():
        raise failure

    try:
        with pytest.raises(ProjectSaveError) as raised:
            run_loading(parent, "Saving project…", work)
        assert raised.value is failure
        assert not parent.findChild(LoadingDialog).isVisible()
        assert parent.isEnabled()
        assert QApplication.activeModalWidget() is None
    finally:
        parent.close()


def test_overlay_tracks_busy_region_and_cleans_up_after_error(app):
    parent = QWidget()
    parent.resize(400, 250)
    overlay = LoadingOverlay(parent)
    parent.show()
    app.processEvents()
    try:
        with pytest.raises(ValueError), overlay.working("Rendering code…"):
            assert overlay.isVisible()
            parent.resize(500, 300)
            assert overlay.geometry() == parent.rect()
            raise ValueError()
        assert not overlay.isVisible()
    finally:
        parent.close()


def test_progress_cancel_keeps_feedback_until_work_has_stopped(app):
    parent = QWidget()
    parent.show()
    dialog = LoadingDialog(parent, "Encoding MP4…", maximum=10, cancellable=True)
    dialog.show()
    try:
        dialog.setValue(3)
        assert dialog.overlay.progress.value() == 3
        dialog.reject()
        assert dialog.wasCanceled() and dialog.isVisible()
        assert not dialog.overlay.cancel_button.isEnabled()
        dialog.close()
        assert not dialog.isVisible()
    finally:
        parent.close()


def test_editor_save_uses_feedback_and_preserves_error_handling(app, tmp_path):
    project = Project.create(width=2, height=2, initially_saved=True)
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(project, tmp_path / "Save.5graft")
    window.show()
    project.active_document.set_pixel(0, 0, (1, 2, 3, 4))
    try:
        assert window.save_project()
        assert not project.dirty
        assert load_project(window.project_path).active_document.pixel(0, 0) == (1, 2, 3, 4)
        project.active_document.set_pixel(0, 0, (5, 6, 7, 8))
        with (patch("fivegraft.main_window.save_project", side_effect=ProjectSaveError("Disk full")),
              patch("fivegraft.main_window.QMessageBox.warning") as warning):
            assert not window.save_project()
        assert project.dirty
        warning.assert_called_once()
        assert QApplication.activeModalWidget() is None
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()
