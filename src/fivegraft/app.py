"""Application entry point and bundled asset location."""

from __future__ import annotations

import sys

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from .resources import resource_path


def apply_app_font(app: QApplication) -> None:
    font = resource_path("W95F.otf")
    if font.is_file():
        font_id = QFontDatabase.addApplicationFont(str(font))
        if font_id >= 0:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                interface_font = QFont(families[0], 10)
                app.setFont(interface_font)
                # Menus can use a platform-specific font instead of the general app font.
                app.setFont(interface_font, "QMenu")


def main() -> int:
    from .diagnostics import install_diagnostics
    install_diagnostics()
    app = QApplication(sys.argv)
    app.setApplicationName("5graft")
    app.setOrganizationName("5graft")
    apply_app_font(app)
    from .project_browser import ProjectBrowser
    window = ProjectBrowser()
    window.show()
    return app.exec()
