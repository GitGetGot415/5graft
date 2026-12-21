"""One wording and icon for actions that could not be completed."""

from PySide6.QtWidgets import QMessageBox

IMPORT_SOUND = "Import sound"
IMPORT_COSTUMES = "Import costumes"


def show_error(parent, subject: str, action: str, error) -> None:
    """Explain a failed action, titled like "Costume could not be added"."""
    QMessageBox.warning(parent, f"{subject} could not be {action}", str(error))
