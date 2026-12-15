"""Shared Qt setup for UI tests: the application, editor windows, and event flushing."""

from unittest.mock import patch

from PySide6.QtWidgets import QApplication


def qt_app():
    return QApplication.instance() or QApplication([])


def flush(passes=1):
    """Deliver queued events; a second pass also delivers events the first one posted."""
    for _ in range(passes):
        QApplication.processEvents()


def make_window(project=None, settings=None, path=None):
    """An editor window with default (or given) settings instead of saved preferences."""
    from fivegraft.main_window import MainWindow
    from fivegraft.settings import AppSettings
    qt_app()
    return MainWindow(project, path, settings=settings or AppSettings())


def open_window(project=None, settings=None, *, font=False, tab=None):
    """Show an editor window on an optional editor tab, optionally with the app font, and let it lay out."""
    app = qt_app()
    if font:
        from fivegraft.app import apply_app_font
        apply_app_font(app)
    window = make_window(project, settings)
    window.show()
    if tab is not None:
        window.editor_tabs.setCurrentWidget(getattr(window, tab))
    app.processEvents()
    return window


def close_window(window):
    """Close without the unsaved-changes prompt."""
    with patch.object(window, "_confirm_unsaved", return_value=True):
        window.close()
    QApplication.processEvents()
