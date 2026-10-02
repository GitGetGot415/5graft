"""Release checks use fake replies: tests never contact GitHub."""

import json
import os
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow

from fivegraft import __version__
from fivegraft.settings import AppSettings, load_settings, save_settings
from fivegraft.updates import (CHECK_TIMEOUT_MS, LATEST_RELEASE_URL, MAX_RESPONSE_BYTES,
                              RELEASES_URL, Release, UpdateChecker, parse_release, version_number)
from fivegraft.update_ui import UpdateController


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def release_bytes(tag="v2", **changes):
    return json.dumps({"tag_name": tag, "draft": False, "prerelease": False, **changes}).encode()


class Reply(QObject):
    readyRead = Signal()
    finished = Signal()

    def __init__(self, payload=b"", status=200, error=QNetworkReply.NetworkError.NoError):
        super().__init__()
        self.payload = payload
        self.status = status
        self.network_error = error
        self.aborted = False
        self.buffer_limit = None

    def setReadBufferSize(self, size):
        self.buffer_limit = size

    def read(self, maximum):
        result, self.payload = self.payload[:maximum], self.payload[maximum:]
        return result

    def attribute(self, attribute):
        assert attribute == QNetworkRequest.Attribute.HttpStatusCodeAttribute
        return self.status

    def error(self):
        return self.network_error

    def abort(self):
        self.aborted = True
        self.network_error = QNetworkReply.NetworkError.OperationCanceledError
        self.finished.emit()


def checker_with_reply(reply):
    manager = Mock()
    manager.get.return_value = reply
    checker = UpdateChecker(manager=manager)
    completed, failed = [], []
    checker.completed.connect(completed.append)
    checker.failed.connect(failed.append)
    return checker, manager, completed, failed


def test_numeric_versions_and_trusted_download_page():
    assert version_number("v10") > version_number("2")
    assert version_number(__version__) >= 1
    assert parse_release(release_bytes("v12", html_url="https://untrusted.example")) == Release(12, f"{RELEASES_URL}/tag/v12")
    assert parse_release(release_bytes("2")).url.endswith("/tag/2")


@pytest.mark.parametrize("tag", ["0", "v0", "-2", "v2-beta", "1.0.0", " 2", "02", True, None, "v9999999999"])
def test_rejects_invalid_release_versions(tag):
    with pytest.raises(ValueError):
        parse_release(release_bytes(tag))


@pytest.mark.parametrize("payload", [b"{}", b"[]", b"not json", b"\xff",
                                     release_bytes(draft=True), release_bytes(prerelease=True),
                                     b"x" * (MAX_RESPONSE_BYTES + 1)],
                         ids=["missing-fields", "array", "invalid-json", "invalid-utf8", "draft", "prerelease", "oversized"])
def test_rejects_malformed_unpublished_and_oversized_releases(payload):
    with pytest.raises((ValueError, UnicodeError)):
        parse_release(payload)


def test_async_request_is_bounded_and_duplicate_checks_are_coalesced(app):
    reply = Reply(release_bytes())
    checker, manager, completed, failed = checker_with_reply(reply)
    checker.check()
    checker.check()
    assert manager.get.call_count == 1
    request = manager.get.call_args.args[0]
    assert request.url().toString() == LATEST_RELEASE_URL
    assert bytes(request.rawHeader("User-Agent")) == f"5graft/{__version__}".encode()
    assert request.transferTimeout() == CHECK_TIMEOUT_MS
    assert reply.buffer_limit == MAX_RESPONSE_BYTES + 1
    assert request.attribute(QNetworkRequest.Attribute.RedirectPolicyAttribute) == QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
    reply.readyRead.emit()
    reply.finished.emit()
    assert not checker.busy
    assert completed == [Release(2, f"{RELEASES_URL}/tag/v2")]
    assert not failed


@pytest.mark.parametrize("status, error, message", [
    (404, QNetworkReply.NetworkError.ContentNotFoundError, "No public"),
    (403, QNetworkReply.NetworkError.ContentAccessDenied, "limiting"),
    (429, QNetworkReply.NetworkError.UnknownContentError, "limiting"),
    (None, QNetworkReply.NetworkError.SslHandshakeFailedError, "Could not reach"),
    (302, QNetworkReply.NetworkError.NoError, "Could not reach"),
])
def test_failed_checks_report_useful_errors(app, status, error, message):
    reply = Reply(status=status, error=error)
    checker, _, completed, failed = checker_with_reply(reply)
    checker.check()
    reply.finished.emit()
    assert not checker.busy and not completed
    assert len(failed) == 1 and message in failed[0]


def test_deadline_and_size_limit_abort_once(app):
    for payload, trigger, expected in (
        (b"", lambda checker, reply: checker._deadline.timeout.emit(), "timed out"),
        (b"x" * (MAX_RESPONSE_BYTES + 1), lambda checker, reply: reply.readyRead.emit(), "too large"),
        (b"x" * (MAX_RESPONSE_BYTES + 1), lambda checker, reply: reply.finished.emit(), "too large"),
    ):
        reply = Reply(payload)
        checker, _, completed, failed = checker_with_reply(reply)
        checker.check()
        trigger(checker, reply)
        assert reply.aborted and not checker.busy and not completed
        assert len(failed) == 1 and expected in failed[0]
        assert not checker._deadline.isActive()


def test_cancel_does_not_notify_or_finish_a_later_check(app):
    first = Reply(release_bytes())
    checker, manager, completed, failed = checker_with_reply(first)
    checker.check()
    checker.cancel()
    assert first.aborted and not checker.busy
    second = Reply(release_bytes("v3"))
    manager.get.return_value = second
    checker.check()
    first.finished.emit()
    assert checker.busy and not completed and not failed
    second.finished.emit()
    assert [release.version for release in completed] == [3]


@pytest.fixture
def controller(app):
    window = QMainWindow()
    window.settings = AppSettings()
    window._save_settings_quietly = Mock()
    reply = Reply()
    checker, manager, _, _ = checker_with_reply(reply)
    result = UpdateController(window, checker=checker)
    yield result, manager
    result.dispose()
    window.close()


def test_startup_opt_out_and_manual_check(controller):
    ui, manager = controller
    ui.window.settings.check_updates_on_startup = False
    ui._startup_check()
    manager.get.assert_not_called()
    ui.check(manual=True)
    manager.get.assert_called_once()


def test_startup_failures_and_current_versions_are_silent(controller):
    ui, _ = controller
    ui._failed("offline")
    ui._completed(Release(1, RELEASES_URL))
    assert ui._dialog is None
    ui.check(manual=True)
    ui.checker.cancel()
    ui._failed("offline")
    assert ui._dialog.text() == "offline"


def test_manual_check_promotes_an_inflight_startup_check(controller):
    ui, manager = controller
    ui._startup_check()
    ui.check(manual=True)
    assert manager.get.call_count == 1
    ui.checker.cancel()
    ui._completed(Release(1, RELEASES_URL))
    assert "up to date" in ui._dialog.text()


def test_new_release_dialog_opens_trusted_page_and_persists_opt_out(controller):
    ui, _ = controller
    number = version_number(__version__) + 1
    release = Release(number, f"{RELEASES_URL}/tag/v{number}")
    ui._completed(release)
    box = ui._dialog
    assert not box.isModal()
    assert f"version {__version__}" in box.text()
    box.checkBox().setChecked(False)
    with patch("fivegraft.update_ui.QDesktopServices.openUrl", return_value=True) as open_url:
        next(button for button in box.buttons() if button.text() == "View update").click()
        assert open_url.call_args.args[0].toString() == release.url
    assert not ui.window.settings.check_updates_on_startup
    ui.window._save_settings_quietly.assert_called_once()


def test_settings_opt_out_cancels_background_check(controller):
    ui, _ = controller
    ui.schedule_startup()
    ui._startup_check()
    ui.window.settings.check_updates_on_startup = False
    ui.settings_changed()
    assert not ui.checker.busy and not ui._startup_timer.isActive()
    assert ui._dialog is None


def test_open_notification_tracks_preferences_changed_in_settings(controller):
    ui, _ = controller
    number = version_number(__version__) + 1
    ui._completed(Release(number, f"{RELEASES_URL}/tag/v{number}"))
    assert ui._dialog.checkBox().isChecked()
    ui.window.settings.check_updates_on_startup = False
    ui.settings_changed()
    assert not ui._dialog.checkBox().isChecked()
    ui._dialog.reject()
    assert not ui.window.settings.check_updates_on_startup
    ui.window._save_settings_quietly.assert_not_called()


def test_update_preference_validates_and_round_trips(tmp_path):
    for invalid in (None, 0, "false", []):
        assert AppSettings.from_json({"version": 1, "check_updates_on_startup": invalid}).check_updates_on_startup
    path = tmp_path / "settings.json"
    save_settings(AppSettings(check_updates_on_startup=False), path)
    assert not load_settings(path).check_updates_on_startup


def test_settings_dialog_saves_and_restores_update_preference(app):
    from fivegraft.main_window import SettingsDialog
    dialog = SettingsDialog(AppSettings(check_updates_on_startup=False))
    assert not dialog.check_updates_on_startup.isChecked()
    dialog._restore_defaults()
    assert dialog.check_updates_on_startup.isChecked()
    dialog.check_updates_on_startup.setChecked(False)
    with patch("fivegraft.main_window.save_settings") as save:
        dialog._save()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert not save.call_args.args[0].check_updates_on_startup
    dialog.close()
