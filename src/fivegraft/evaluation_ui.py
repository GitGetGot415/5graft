"""Cancel long deterministic replays without putting Qt in the interpreter."""

from contextlib import contextmanager
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QProgressDialog


class EvaluationProgress:
    def __init__(self, parent):
        self.parent, self.depth = parent, 0
        self.dialog = None
        self.calls = 0

    @contextmanager
    def __call__(self):
        if self.depth == 0:
            self.started = self.last_update = monotonic()
            self.calls = 0
        self.depth += 1
        try:
            yield self.cancelled
        finally:
            self.depth -= 1
            if self.depth == 0 and self.dialog is not None:
                self.dialog.close()
                self.dialog.deleteLater()
                self.dialog = None

    def cancelled(self):
        self.calls += 1
        if self.calls % 128:
            return self.dialog is not None and self.dialog.wasCanceled()
        now = monotonic()
        if now - self.started < 0.3 or now - self.last_update < 0.05:
            return False
        self.last_update = now
        if self.dialog is None:
            self.dialog = QProgressDialog("Evaluating animation…", "Cancel", 0, 0, self.parent)
            self.dialog.setWindowTitle("5graft")
            self.dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
            self.dialog.setMinimumDuration(0)
            self.dialog.show()
        QApplication.processEvents()
        return self.dialog.wasCanceled()
