import uuid

import pytest

from fivegraft import install
from fivegraft.install import DesktopIntegration, data_directory, install_root, remove_installed_data


def test_data_directory_is_a_5graft_folder_outside_the_install_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert data_directory() == tmp_path / "Roaming" / "5graft"


def test_settings_and_logs_live_in_the_data_directory(monkeypatch, tmp_path):
    from fivegraft import diagnostics
    monkeypatch.setattr("fivegraft.diagnostics.data_directory", lambda: tmp_path)
    assert diagnostics.log_directory() == tmp_path / "logs"
    # Undo also lifts conftest's settings_path replacement, so the real function is checked;
    # data_directory stays patched, so nothing reaches the real preferences.
    monkeypatch.undo()
    import fivegraft.settings as settings
    monkeypatch.setattr("fivegraft.settings.data_directory", lambda: tmp_path)
    assert settings.settings_path() == tmp_path / "settings.json"


def test_install_root_recognizes_only_velopack_layouts(tmp_path):
    executable = tmp_path / "5graft" / "current" / "5graft.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    assert install_root(executable) is None
    (tmp_path / "5graft" / "Update.exe").touch()
    assert install_root(executable) == tmp_path / "5graft"
    assert install_root(tmp_path / "5graft" / "5graft.exe") is None
    # Source runs and plain builds are never treated as installed.
    assert install_root() is None


@pytest.fixture
def classes_key():
    """A throwaway HKCU key standing in for Software\\Classes."""
    parent = rf"Software\5graft-tests\{uuid.uuid4().hex}"
    yield rf"{parent}\Classes"
    install._delete_tree(parent)
    install._delete_if_empty(r"Software\5graft-tests")


def test_desktop_shortcut_and_file_association_round_trip(tmp_path, classes_key):
    executable = tmp_path / "install" / "current" / "5graft.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    integration = DesktopIntegration(executable, desktop, classes_key=classes_key)
    assert not integration.has_shortcut() and not integration.has_file_association()

    integration.set_shortcut(True)
    integration.set_file_association(True)
    assert integration.has_shortcut() and integration.has_file_association()
    assert install.shortcut_target(desktop / "5graft.lnk") == executable
    assert install._read_default(rf"{classes_key}\5graft.Project\shell\open\command") == f'"{executable}" "%1"'
    integration.set_shortcut(True)  # Already there: nothing changes.
    assert [path.name for path in desktop.iterdir()] == ["5graft.lnk"]

    integration.set_shortcut(False)
    integration.set_file_association(False)
    assert not integration.has_shortcut() and not integration.has_file_association()
    assert list(desktop.iterdir()) == []
    assert install._read_default(rf"{classes_key}\.5graft") is None
    assert install._read_default(rf"{classes_key}\5graft.Project") is None


def test_other_shortcuts_and_associations_are_left_alone(tmp_path, classes_key):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    other = tmp_path / "other.exe"
    other.touch()
    install.create_shortcut(desktop / "5graft.lnk", other, "Someone else's shortcut")
    install._write_default(rf"{classes_key}\.5graft", "Other.Project")
    integration = DesktopIntegration(tmp_path / "5graft.exe", desktop, classes_key=classes_key)
    assert not integration.has_shortcut() and not integration.has_file_association()
    integration.remove_all()
    assert install.shortcut_target(desktop / "5graft.lnk") == other
    assert install._read_default(rf"{classes_key}\.5graft") == "Other.Project"


def make_data_folder(data, *user_files):
    (data / "logs").mkdir(parents=True)
    (data / "fonts").mkdir()
    (data / "settings.json").write_text("{}", encoding="utf-8")
    (data / ".settings-interrupted.json").write_text("{", encoding="utf-8")
    (data / "logs" / "app.log").write_text("started", encoding="utf-8")
    (data / "fonts" / "Added.ttf").write_bytes(b"font")
    for name in user_files:
        (data / name).write_text("mine", encoding="utf-8")


def test_uninstall_cleanup_removes_integration_settings_logs_and_fonts(tmp_path, classes_key):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    integration = DesktopIntegration(tmp_path / "5graft.exe", desktop, classes_key=classes_key)
    integration.set_shortcut(True)
    integration.set_file_association(True)
    data = tmp_path / "Roaming" / "5graft"
    make_data_folder(data)

    remove_installed_data(integration, data, root=None)
    assert not data.exists()
    assert list(desktop.iterdir()) == []
    assert not integration.has_file_association()
    remove_installed_data(integration, data, root=None)  # Running again finds nothing left and does not fail.


def test_uninstall_cleanup_keeps_files_the_user_saved_in_the_data_folder(tmp_path):
    data = tmp_path / "Roaming" / "5graft"
    make_data_folder(data, "Saved here.5graft", "notes.txt")
    install.remove_user_data(data)
    assert sorted(path.name for path in data.iterdir()) == ["Saved here.5graft", "notes.txt"]


def test_projects_in_the_install_folder_are_moved_to_documents(tmp_path):
    root = tmp_path / "install"
    (root / "current" / "nested").mkdir(parents=True)
    (root / "current" / "Lost.5graft").write_bytes(b"first")
    (root / "current" / "nested" / "Lost.5graft").write_bytes(b"second")
    (root / "Other.5GRAFT").write_bytes(b"third")
    (root / "current" / "5graft.exe").write_bytes(b"app")
    documents = tmp_path / "Documents"
    (documents / install.RECOVERED_PROJECTS).mkdir(parents=True)
    (documents / install.RECOVERED_PROJECTS / "Lost.5graft").write_bytes(b"from an earlier uninstall")

    # No integration: a source run has none, so the real registry is never touched here.
    remove_installed_data(None, tmp_path / "data", root, documents)
    recovered = documents / install.RECOVERED_PROJECTS
    assert sorted(path.name for path in recovered.iterdir()) == [
        "Lost (2).5graft", "Lost (3).5graft", "Lost.5graft", "Other.5GRAFT"]
    assert {path.read_bytes() for path in recovered.iterdir()} == {
        b"first", b"second", b"third", b"from an earlier uninstall"}
    assert (root / "current" / "5graft.exe").exists()  # Velopack deletes the app itself.
    assert not list(root.rglob("*.5graft"))


def test_uninstaller_runs_the_installed_apps_command_outside_the_install_folder(tmp_path):
    import subprocess
    from unittest.mock import patch

    root = tmp_path / "5graft"
    with patch("subprocess.Popen") as popen:
        install.start_uninstaller(root)
    assert popen.call_args.args[0] == [str(root / "Update.exe"), "--uninstall"]
    assert popen.call_args.kwargs["cwd"] == str(tmp_path)
    assert popen.call_args.kwargs["creationflags"] & subprocess.DETACHED_PROCESS
