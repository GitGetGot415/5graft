"""Bounded, asynchronous checks of published GitHub releases; never install code."""

from dataclasses import dataclass
import json
import re
from urllib.parse import quote

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__

REPOSITORY = "GitGetGot415/5graft"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_RESPONSE_BYTES = 1024 * 1024
CHECK_TIMEOUT_MS = 10_000


def version_number(value: str) -> int:
    """Public releases use positive integer versions, optionally prefixed by v."""
    if not isinstance(value, str) or not re.fullmatch(r"v?[1-9][0-9]{0,8}", value):
        raise ValueError("The release version must be a positive whole number, such as v2.")
    return int(value.removeprefix("v"))


@dataclass(frozen=True)
class Release:
    version: int
    url: str


def parse_release(payload: bytes) -> Release:
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("GitHub's release response was too large.")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("GitHub did not return a published stable release.")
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
