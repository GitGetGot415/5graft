"""Local error logs for console and windowed builds, including native fault traces."""

import faulthandler
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading
from . import __version__

from PySide6.QtCore import QtMsgType, qInstallMessageHandler

from .install import data_directory

_installed = False
_fault_stream = None  # faulthandler requires an open descriptor for the process lifetime.


def log_directory():
    return data_directory() / "logs"


def open_folder(parent, folder: Path, subject: str) -> None:
    """Show a folder in the system file manager, creating it first if needed."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from .messages import show_error

    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            raise OSError(f"Open this folder in your file manager:\n{folder}")
    except OSError as error:
        show_error(parent, subject, "opened", error)


def open_error_logs(parent) -> None:
    open_folder(parent, log_directory(), "Error logs")


def install_diagnostics(directory=None):
    global _installed, _fault_stream
    if _installed:
        return
    directory = Path(directory) if directory is not None else log_directory()
    logger = logging.getLogger("fivegraft")
    logger.setLevel(logging.INFO)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(directory / "app.log", maxBytes=2 * 1024 * 1024,
                                      backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        fault_path = directory / "crash.log"
        if fault_path.exists() and fault_path.stat().st_size > 2 * 1024 * 1024:
            fault_path.replace(directory / "crash.previous.log")
        _fault_stream = fault_path.open("a", encoding="utf-8")
        faulthandler.enable(file=_fault_stream, all_threads=True)
    except (OSError, RuntimeError) as error:
        if sys.stderr is not None:
            print(f"5graft could not enable error logging: {error}", file=sys.stderr)
        return

    previous_exception = sys.excepthook
    def exception_hook(kind, error, traceback):
        logger.critical("Unhandled Python exception", exc_info=(kind, error, traceback))
        if sys.stderr is not None:
            previous_exception(kind, error, traceback)
    sys.excepthook = exception_hook

    previous_thread_exception = threading.excepthook
    def thread_hook(args):
        logger.critical("Unhandled thread exception", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        if sys.stderr is not None:
            previous_thread_exception(args)
    threading.excepthook = thread_hook

    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}
    def qt_hook(kind, context, message):
        logger.log(levels.get(kind, logging.WARNING), "Qt [%s]: %s", context.category or "default", message)
        if previous_qt is not None:
            previous_qt(kind, context, message)
        elif sys.stderr is not None:
            print(message, file=sys.stderr)
    previous_qt = qInstallMessageHandler(qt_hook)
    _installed = True
    logger.info("5graft %s started; Python %s; platform %s; logs: %s", __version__, sys.version.split()[0], sys.platform, directory)
