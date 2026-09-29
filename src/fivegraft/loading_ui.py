"""Translucent feedback for file work and incremental UI construction."""

from contextlib import contextmanager

from PySide6.QtCore import QEvent, QPoint, QThread, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)


class LoadingOverlay(QWidget):
    """Cover a busy region while keeping the work underneath visible."""

    def __init__(self, parent, message="Working…", *, maximum=0, cancellable=False):
        super().__init__(parent)
        self.setAccessibleName("5graft loading")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._cancelled = False
        layout = QVBoxLayout(self)
        layout.addStretch()
        panel = QFrame()
        self.panel = panel
        panel.setObjectName("loadingPanel")
        panel.setMaximumWidth(420)
        contents = QVBoxLayout(panel)
        contents.setContentsMargins(20, 16, 20, 16)
        self.label = QLabel(message)
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        contents.addWidget(self.label)
        self.progress = QProgressBar()
        self.progress.setRange(0, maximum)
        self.progress.setTextVisible(maximum > 0)
        self.progress.setAccessibleName("Loading progress")
        contents.addWidget(self.progress)
        if cancellable:
            self.cancel_button = QPushButton("Cancel")
            self.cancel_button.clicked.connect(self.cancel)
            contents.addWidget(self.cancel_button)
        layout.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.hide()
        QApplication.instance().paletteChanged.connect(self.refresh_appearance)
        self.refresh_appearance()

    def refresh_appearance(self):
        # Embedded panels and parent stylesheets can retain an old palette.
        # Resolve both background and text from the current application theme.
        palette = QApplication.palette()
        self.setPalette(palette)
        background = palette.window().color()
        self.panel.setStyleSheet(
            f"QFrame#loadingPanel {{ background-color: rgba({background.red()}, {background.green()}, "
            f"{background.blue()}, 235); border-radius: 6px; }}"
        )
        self.panel.setPalette(palette)
        self.label.setStyleSheet(
            f"QLabel {{ color: {palette.windowText().color().name()}; background: transparent; }}")
        self.label.setPalette(palette)
        self.progress.setPalette(palette)
        if hasattr(self, "cancel_button"):
            self.cancel_button.setPalette(palette)
        self.update()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 65))

    def resizeEvent(self, event):
        self.panel.setFixedWidth(min(320, max(80, self.width() - 40)))
        super().resizeEvent(event)

    def start(self, message=None):
        self.refresh_appearance()
        if message is not None:
            self.label.setText(message)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        # Paint before synchronous Qt layout work has a chance to block.
        self.repaint()

    def cancel(self):
        self._cancelled = True
        self.cancel_button.setEnabled(False)
        self.label.setText("Cancelling…")

    @contextmanager
    def working(self, message):
        self.start(message)
        try:
            yield
        finally:
            self.hide()


class LoadingDialog(QDialog):
    """A window-modal overlay; closing it cannot abandon active file work."""

    def __init__(self, parent, message, *, maximum=0, cancellable=False):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("5graft")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.overlay = LoadingOverlay(self, message, maximum=maximum, cancellable=cancellable)
        parent.installEventFilter(self)
        self._fit_parent()
        self.overlay.start()

    def _fit_parent(self):
        parent = self.parentWidget()
        self.setGeometry(parent.mapToGlobal(QPoint(0, 0)).x(),
                         parent.mapToGlobal(QPoint(0, 0)).y(), parent.width(), parent.height())

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fit_parent()
        return super().eventFilter(watched, event)

    def reject(self):
        if hasattr(self.overlay, "cancel_button"):
            self.overlay.cancel()

    def closeEvent(self, event):
        self.reject()
        event.ignore()

    def close(self):
        """Progress callers close the screen only after work has stopped."""
        self.accept()
        self.deleteLater()
        return True

    def setMaximum(self, maximum):
        self.overlay.progress.setMaximum(maximum)
        self.overlay.progress.setTextVisible(maximum > 0)

    def setValue(self, value):
        self.overlay.progress.setValue(value)

    def wasCanceled(self):
        return self.overlay._cancelled


class _FileWorker(QThread):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.operation()
        except BaseException as error:
            self.error = error


@contextmanager
def loading_screen(parent, message):
    """Feedback around work that must construct or update Qt widgets."""
    dialog = LoadingDialog(parent, message)
    dialog.show()
    dialog.repaint()
    try:
        yield dialog
    finally:
        dialog.close()


def run_loading(parent, message, operation):
    """Run Qt-free work on a worker while preserving synchronous callers."""
    dialog = LoadingDialog(parent, message)
    worker = _FileWorker(operation)
    worker.finished.connect(dialog.accept)
    # Starting from the dialog event loop guarantees feedback before file work.
    QTimer.singleShot(0, worker.start)
    try:
        dialog.exec()
        worker.wait()
        if worker.error is not None:
            raise worker.error
        return worker.result
    finally:
        dialog.deleteLater()
        worker.deleteLater()
