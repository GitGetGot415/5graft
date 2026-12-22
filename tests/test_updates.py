"""Release checks use fake replies: tests never contact GitHub."""

import json
from qt_helpers import qt_app
from unittest.mock import Mock, patch
import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QDialog, QMainWindow

from fivegraft import __version__
from fivegraft.settings import AppSettings, load_settings, save_settings
from fivegraft.updates import (CHECK_TIMEOUT_MS, LATEST_RELEASE_URL, MAX_RESPONSE_BYTES,
                              RELEASES_URL, Release, UpdateChecker, parse_release)
from fivegraft.update_ui import UpdateController, migration_note
from fivegraft.versioning import Version, parse_version

CURRENT = parse_version(__version__)
NEXT = Version(CURRENT.major, CURRENT.minor, CURRENT.patch + 1)


@pytest.fixture(scope="module")
def app():
    return qt_app()


def release_bytes(tag="v1.0.2", **changes):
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


def test_semantic_versions_and_trusted_download_page():
    assert parse_version("v1.10.0") > parse_version("1.9.12") > parse_version("1.9.2")
    assert parse_release(release_bytes("v1.2.3", html_url="https://untrusted.example")) == Release(
        Version(1, 2, 3), f"{RELEASES_URL}/tag/v1.2.3")
    assert parse_release(release_bytes("1.2.3")).url.endswith("/tag/1.2.3")


@pytest.mark.parametrize("tag", ["2", "v2", "1.0", "1.0.0.0", "01.0.0", "1.0.0-beta", " 1.0.0", "v0.0.0",
                                 "-1.0.0", True, None, "v9999999999.0.0"])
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
    assert completed == [Release(Version(1, 0, 2), f"{RELEASES_URL}/tag/v1.0.2")]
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
    second = Reply(release_bytes("v1.0.3"))
    manager.get.return_value = second
    checker.check()
    first.finished.emit()
    assert checker.busy and not completed and not failed
    second.finished.emit()
    assert [release.version for release in completed] == [Version(1, 0, 3)]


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
    ui._completed(Release(CURRENT, RELEASES_URL))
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
    ui._completed(Release(CURRENT, RELEASES_URL))
    assert "up to date" in ui._dialog.text()


def test_new_release_dialog_opens_trusted_page_and_persists_opt_out(controller):
    ui, _ = controller
    release = Release(NEXT, f"{RELEASES_URL}/tag/{NEXT.tag}")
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
    ui._completed(Release(NEXT, f"{RELEASES_URL}/tag/{NEXT.tag}"))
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
    from fivegraft.dialogs import SettingsDialog
    dialog = SettingsDialog(AppSettings(check_updates_on_startup=False))
    assert not dialog.check_updates_on_startup.isChecked()
    dialog._restore_defaults()
    assert dialog.check_updates_on_startup.isChecked()
    dialog.check_updates_on_startup.setChecked(False)
    with patch("fivegraft.dialogs.save_settings") as save:
        dialog._save()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert not save.call_args.args[0].check_updates_on_startup
    dialog.close()


# Installed copies: a fake Velopack manager stands in for Update.exe and the network.

import sys
from types import SimpleNamespace

import time

import velopack

from qt_helpers import close_window, flush, open_window
from fivegraft.updates import InstalledUpdater, UPDATE_SOURCE_ENV, installed_update_manager


def asset(version=str(NEXT)):
    return velopack.VelopackAsset("5graft", version, "Full", f"5graft-{version}-full.nupkg",
                                  "", "", 1, "", "")


def update_info(version=str(NEXT)):
    return velopack.UpdateInfo(asset(version), [], False)


class FakeVelopack:
    def __init__(self, update=None, pending=None, fail=None):
        self.update, self.pending, self.fail = update, pending, fail
        self.calls = []

    def get_update_pending_restart(self):
        return self.pending

    def check_for_updates(self):
        self.calls.append("check")
        if self.fail == "check":
            raise RuntimeError("network down")
        return self.update

    def download_updates(self, update, progress):
        self.calls.append("download")
        if self.fail == "download":
            raise RuntimeError("disk full")
        for percent in (0, 50, 100):
            progress(percent)
        self.pending = update.TargetFullRelease

    def wait_exit_then_apply_updates(self, update, silent, restart):
        self.calls.append(("install", update, silent, restart))


def installed_controller(manager, *, run=lambda task: task()):
    window = QMainWindow()
    window.settings = AppSettings()
    window._save_settings_quietly = Mock()
    return UpdateController(window, installed=InstalledUpdater(manager, run=run))


def click(box, text):
    next(button for button in box.buttons() if button.text() == text).click()


def test_minor_and_major_updates_warn_that_saved_data_is_converted(app):
    minor = Version(CURRENT.major, CURRENT.minor + 1, 0)
    assert migration_note(NEXT) == ""
    assert "newer format" in migration_note(minor)
    assert "newer format" in migration_note(Version(CURRENT.major + 1, 0, 0))
    assert migration_note("not a version") == ""
    ui = installed_controller(FakeVelopack(update_info(str(minor))))
    ui._startup_check()
    assert "newer format" in ui._dialog.informativeText()
    click(ui._dialog, "No")


def test_installed_copy_downloads_in_background_then_asks_when_to_update(app):
    manager = FakeVelopack(update_info())
    ui = installed_controller(manager)
    progress = []
    ui.installed.progress.connect(progress.append)
    ui._startup_check()
    assert manager.calls == ["check", "download"]
    assert progress == [0, 50, 100]
    box = ui._dialog
    assert not box.isModal()
    assert "update is available" in box.text()
    assert [button.text() for button in box.buttons()] == ["Yes", "Later", "No"]
    assert box.defaultButton().text() == "Later" and box.escapeButton().text() == "No"
    assert ui.window.statusBar().currentMessage() == ""
    click(box, "Later")
    # Later installs on close without restarting; the update is scheduled only once.
    ui.dispose()
    ui.dispose()
    assert manager.calls[2:] == [("install", manager.calls[2][1], True, False)]
    assert manager.calls[2][1].TargetFullRelease.Version == str(NEXT)


@pytest.mark.parametrize("answer", ["No", "close"])
def test_declining_keeps_the_download_and_asks_again_at_next_startup(app, answer):
    manager = FakeVelopack(update_info())
    ui = installed_controller(manager)
    ui._startup_check()
    if answer == "close":
        ui._dialog.reject()
    else:
        click(ui._dialog, answer)
    ui.dispose()
    assert not any(isinstance(call, tuple) for call in manager.calls)
    # Next launch: the kept download is offered without downloading again.
    again = installed_controller(manager)
    again._startup_check()
    assert manager.calls == ["check", "download"]
    assert "update is available" in again._dialog.text()
    click(again._dialog, "Later")
    again.dispose()
    assert manager.calls[-1][2:] == (True, False)


def test_startup_opt_out_hides_and_never_installs_a_kept_download(app):
    manager = FakeVelopack(pending=asset())
    ui = installed_controller(manager)
    ui.window.settings.check_updates_on_startup = False
    ui._startup_check()
    assert ui._dialog is None
    ui.dispose()
    assert manager.calls == []


def test_yes_waits_for_unsaved_changes_then_restarts(app):
    manager = FakeVelopack(update_info())
    with patch("fivegraft.update_ui.installed_update_manager", return_value=manager), \
         patch("fivegraft.updates._run_in_thread", lambda task: task()):
        window = open_window()
    try:
        window.updates.check(manual=True)
        with patch.object(type(window), "_confirm_unsaved", return_value=False):
            click(window.updates._dialog, "Yes")
        assert window.isVisible() and manager.calls == ["check", "download"]
        assert not window.updates._restart
        # The update stays ready and is offered again instead of downloading twice.
        window.updates.check(manual=True)
        assert manager.calls == ["check", "download"]
        with patch.object(type(window), "_confirm_unsaved", return_value=True):
            click(window.updates._dialog, "Yes")
        assert not window.isVisible()
        assert manager.calls[2][2:] == (True, True)
    finally:
        close_window(window)


def test_cancelled_yes_still_installs_on_the_next_close(app):
    manager = FakeVelopack(update_info())
    with patch("fivegraft.update_ui.installed_update_manager", return_value=manager), \
         patch("fivegraft.updates._run_in_thread", lambda task: task()):
        window = open_window()
    window.updates.check(manual=True)
    with patch.object(type(window), "_confirm_unsaved", return_value=False):
        click(window.updates._dialog, "Yes")
    assert window.isVisible() and len(manager.calls) == 2
    close_window(window)
    assert manager.calls[2][2:] == (True, False)


def test_installed_copy_reports_current_version_only_when_asked(app):
    manager = FakeVelopack()
    ui = installed_controller(manager)
    ui._startup_check()
    assert ui._dialog is None
    ui.check(manual=True)
    assert "up to date" in ui._dialog.text()
    ui.dispose()
    assert manager.calls == ["check", "check"]


@pytest.mark.parametrize("fail, message", [("check", "Could not reach GitHub"), ("download", "could not be downloaded")])
def test_installed_update_failures_are_reported_only_when_asked(app, fail, message):
    manager = FakeVelopack(update_info(), fail=fail)
    ui = installed_controller(manager)
    ui._startup_check()
    assert ui._dialog is None and not ui.installed.busy
    assert ui.window.statusBar().currentMessage() == ""
    ui.check(manual=True)
    assert message in ui._dialog.text()
    ui.dispose()
    assert not any(isinstance(call, tuple) for call in manager.calls)


def test_update_downloaded_in_an_earlier_session_is_offered_at_startup(app):
    manager = FakeVelopack(pending=asset())
    ui = installed_controller(manager)
    ui._startup_check()
    assert manager.calls == []
    assert "update is available" in ui._dialog.text()
    assert f"version {NEXT}" in ui._dialog.informativeText()
    click(ui._dialog, "Later")
    ui.dispose()
    assert manager.calls == [("install", manager.pending, True, False)]


def test_opt_out_discards_a_running_automatic_download(app):
    manager = FakeVelopack(update_info())
    tasks = []
    ui = installed_controller(manager, run=tasks.append)
    ui._startup_check()
    tasks.pop()()
    assert "Downloading" in ui.window.statusBar().currentMessage()
    ui.window.settings.check_updates_on_startup = False
    ui.settings_changed()
    assert not ui.installed.busy and ui.window.statusBar().currentMessage() == ""
    tasks.pop()()
    assert ui._dialog is None and ui._ready is None


def test_check_deadline_reports_and_ignores_a_late_answer(app):
    manager = FakeVelopack(update_info())
    tasks = []
    ui = installed_controller(manager, run=tasks.append)
    ui.check(manual=True)
    ui.installed._deadline.timeout.emit()
    assert "timed out" in ui._dialog.text()
    tasks.pop()()
    assert manager.calls == ["check"] and ui._ready is None


def test_worker_thread_results_reach_the_interface(app):
    manager = FakeVelopack(update_info())
    ui = installed_controller(manager, run=None)
    ui.check()
    deadline = time.monotonic() + 5
    while ui._dialog is None and time.monotonic() < deadline:
        flush()
        time.sleep(0.01)
    assert "update is available" in ui._dialog.text()
    ui.dispose()


def test_only_installed_frozen_copies_use_velopack(monkeypatch):
    sources = []

    class Manager:
        def __init__(self, source):
            sources.append(source)
            if source == "missing":
                raise RuntimeError("Could not auto-locate app manifest")

    fake = SimpleNamespace(GithubSource=lambda url: ("github", url), UpdateManager=Manager)
    monkeypatch.setitem(sys.modules, "velopack", fake)
    assert installed_update_manager() is None and sources == []
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv(UPDATE_SOURCE_ENV, raising=False)
    assert isinstance(installed_update_manager(), Manager)
    assert sources[-1] == ("github", "https://github.com/GitGetGot415/5graft")
    monkeypatch.setenv(UPDATE_SOURCE_ENV, "missing")
    assert installed_update_manager() is None
