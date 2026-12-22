"""Shared pytest setup for 5graft tests."""

import os
import sys

import pytest

# Qt UI tests run headless; set before any test module creates a QApplication.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def app():
    from qt_helpers import qt_app
    return qt_app()


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch, tmp_path):
    """Never read or write the developer's real preferences, whatever a test patches."""
    monkeypatch.setattr("fivegraft.settings.settings_path", lambda: tmp_path / "settings.json")
    # Logs, added fonts, and Browse local files follow %AppData%; keep them in the test's folder too.
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))


@pytest.fixture(autouse=True)
def _destroy_leftover_qt_widgets():
    """Destroy every top-level widget after each test.

    Closing a window only hides it, so without this every editor window and
    dialog stays alive for the rest of the session. Thousands of hidden
    widgets make each later font, palette, and event-loop update slower.
    """
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    for widget in app.topLevelWidgets():
        widget.hide()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
