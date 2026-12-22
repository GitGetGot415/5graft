"""Published GitHub release checks and, for Velopack copies, automatic updates.

Copies from the Windows download (5graft-win.zip, packed by Velopack) download
updates in the background and install them after 5graft exits. Other copies (source runs, plain builds,
and the macOS ZIP) only check GitHub and link to the release page.
"""

from dataclasses import dataclass
import json
import logging
import os
import re
import sys
import threading
from urllib.parse import quote

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__

REPOSITORY = "GitGetGot415/5graft"
REPOSITORY_URL = f"https://github.com/{REPOSITORY}"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
# A local folder or URL holding a Velopack feed, used instead of GitHub to test updates.
UPDATE_SOURCE_ENV = "FIVEGRAFT_UPDATE_SOURCE"
log = logging.getLogger("fivegraft.updates")
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_RESPONSE_BYTES = 1024 * 1024
CHECK_TIMEOUT_MS = 10_000


def version_number(value: str) -> int:
    """Public releases use positive integer versions, optionally prefixed by v."""
    if not isinstance(value, str) or not re.fullmatch(r"v?[1-9][0-9]{0,8}", value):
        raise ValueError("The release version must be a positive whole number, such as v2")
    return int(value.removeprefix("v"))


@dataclass(frozen=True)
class Release:
    version: int
    url: str


def parse_release(payload: bytes) -> Release:
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("GitHub's release response was too large")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("GitHub did not return a published stable release")
    tag = data.get("tag_name")
    version = version_number(tag)
    # Construct the URL ourselves: remote release text cannot redirect users elsewhere.
    return Release(version, f"{RELEASES_URL}/tag/{quote(tag, safe='')}")


class UpdateChecker(QObject):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, parent=None, *, manager=None):
        super().__init__(parent)
        self._manager = manager
        self._reply = None
        self._payload = bytearray()
        self._failure = ""
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(self._timed_out)

    @property
    def busy(self):
        return self._reply is not None

    def check(self):
        if self.busy:
            return
        if self._manager is None:
            self._manager = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl(LATEST_RELEASE_URL))
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        request.setRawHeader(b"User-Agent", f"5graft/{__version__}".encode("ascii"))
        request.setRawHeader(b"X-GitHub-Api-Version", b"2026-03-10")
        request.setTransferTimeout(CHECK_TIMEOUT_MS)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        self._payload.clear()
        self._failure = ""
        self._reply = self._manager.get(request)
        self._reply.setReadBufferSize(MAX_RESPONSE_BYTES + 1)
        self._reply.readyRead.connect(self._read)
        self._reply.finished.connect(self._finished)
        self._deadline.start(CHECK_TIMEOUT_MS)

    def cancel(self):
        self._deadline.stop()
        reply, self._reply = self._reply, None
        if reply is not None:
            reply.readyRead.disconnect(self._read)
            reply.finished.disconnect(self._finished)
            reply.abort()
            reply.deleteLater()
        self._payload.clear()

    def _timed_out(self):
        if self.busy:
            self._failure = "The update check timed out. Try again when you have an internet connection."
            self._reply.abort()

    def _read(self):
        if not self.busy or self._failure:
            return
        self._payload.extend(bytes(self._reply.read(MAX_RESPONSE_BYTES + 1 - len(self._payload))))
        if len(self._payload) > MAX_RESPONSE_BYTES:
            self._failure = "GitHub's release response was too large."
            self._reply.abort()

    def _finished(self):
        if not self.busy:
            return
        self._read()
        # abort() may synchronously deliver finished while draining an oversized reply.
        if not self.busy:
            return
        reply, self._reply = self._reply, None
        self._deadline.stop()
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        failure = self._failure
        if not failure:
            if status == 404:
                failure = "No public 5graft release is available yet."
            elif status in (403, 429):
                failure = "GitHub is limiting update checks. Please try again later."
            elif reply.error() != QNetworkReply.NetworkError.NoError or status != 200:
                failure = "Could not reach GitHub to check for updates. Please try again later."
        payload = bytes(self._payload)
        self._payload.clear()
        reply.deleteLater()
        if failure:
            self.failed.emit(failure)
            return
        try:
            release = parse_release(payload)
        except (ValueError, UnicodeError, RecursionError) as error:
            self.failed.emit(f"Could not read GitHub's release information: {error}")
        else:
            self.completed.emit(release)


def display_version(version: str) -> str:
    """Velopack packs 5graft's whole-number version N as N.0.0."""
    return version.removesuffix(".0.0")


def installed_update_manager():
    """Velopack's manager for a copy from the Velopack download, or None for any other copy."""
    if not getattr(sys, "frozen", False):
        return None
    try:
        import velopack

        source = os.environ.get(UPDATE_SOURCE_ENV) or velopack.GithubSource(REPOSITORY_URL)
        return velopack.UpdateManager(source)
    except Exception as error:  # Velopack reports an uninstalled copy as a generic error.
        log.info("Automatic updates are unavailable for this copy: %s", error)
        return None


def _run_in_thread(work):
    # Velopack releases the GIL while it waits on the network, so the editor stays responsive.
    threading.Thread(target=work, name="5graft-update", daemon=True).start()


class InstalledUpdater(QObject):
    """Checks for and downloads updates on a worker thread; installs them after exit."""

    checked = Signal(object)  # UpdateInfo, or None when this copy is up to date
    progress = Signal(int)  # download percentage
    downloaded = Signal(object)  # the UpdateInfo now ready to install
    failed = Signal(str)
    # Worker threads report through these; Qt queues delivery to the main thread.
    _result = Signal(int, str, object)
    _percent = Signal(int, int)

    FAILURES = {
        "checked": "Could not reach GitHub to check for updates. Please try again later.",
        "downloaded": "The update could not be downloaded. Please try again later.",
    }

    def __init__(self, manager, parent=None, *, run=None):
        super().__init__(parent)
        self._manager = manager
        self._run = run or _run_in_thread
        self._generation = 0
        self._busy = False
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(self._timed_out)
        self._result.connect(self._deliver)
        self._percent.connect(self._report)

    @property
    def busy(self):
        return self._busy

    def pending(self):
        """A downloaded update waiting to be installed, if any."""
        try:
            return self._manager.get_update_pending_restart()
        except Exception:
            log.exception("Could not read the downloaded update")
            return None

    def check(self):
        # GitHub sources have no network timeout of their own; late results are discarded.
        self._start("checked", lambda generation: self._manager.check_for_updates(), deadline=True)

    def download(self, update):
        def work(generation):
            self._manager.download_updates(update, lambda percent: self._percent.emit(generation, int(percent)))
            return update

        self._start("downloaded", work)

    def cancel(self):
        """Ignore the running task's result; Velopack cannot stop it early."""
        self._generation += 1
        self._busy = False
        self._deadline.stop()

    def install_after_exit(self, update, *, restart):
        """Start Update.exe, which waits for 5graft to exit before replacing its files."""
        try:
            self._manager.wait_exit_then_apply_updates(update, True, restart)
        except Exception:
            log.exception("Could not schedule the update to install")

    def _start(self, kind, work, *, deadline=False):
        if self._busy:
            return
        self._busy = True
        self._generation += 1
        generation = self._generation
        if deadline:
            self._deadline.start(CHECK_TIMEOUT_MS)

        def task():
            try:
                result = work(generation)
            except Exception as error:
                log.warning("Update task %s failed: %s", kind, error)
                self._result.emit(generation, "failed", kind)
            else:
                self._result.emit(generation, kind, result)

        self._run(task)

    def _deliver(self, generation, kind, value):
        if generation != self._generation or not self._busy:
            return
        self._busy = False
        self._deadline.stop()
        if kind == "failed":
            self.failed.emit(self.FAILURES[value])
        else:
            getattr(self, kind).emit(value)

    def _report(self, generation, percent):
        if generation == self._generation and self._busy:
            self.progress.emit(percent)

    def _timed_out(self):
        if self._busy:
            self.cancel()
            self.failed.emit("The update check timed out. Try again when you have an internet connection.")
