import importlib.util
from pathlib import Path

import pytest

from fivegraft import __version__
from fivegraft.versioning import Version, bump_kind, parse_version

ROOT = Path(__file__).resolve().parents[1]


def load_release_check():
    spec = importlib.util.spec_from_file_location("check_release_version", ROOT / "scripts" / "check_release_version.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_versions_parse_compare_and_classify_bumps():
    assert parse_version(__version__) >= Version(1, 0, 0)
    assert parse_version("v1.2.3") == parse_version("1.2.3") == Version(1, 2, 3)
    assert str(Version(1, 2, 3)) == "1.2.3" and Version(1, 2, 3).tag == "v1.2.3"
    assert parse_version("1.10.0") > parse_version("1.9.9")
    assert bump_kind(Version(1, 0, 1), Version(1, 0, 2)) == "patch"
    assert bump_kind(Version(1, 0, 9), Version(1, 1, 0)) == "minor"
    assert bump_kind(Version(1, 4, 2), Version(2, 0, 0)) == "major"
    for older in (Version(1, 0, 1), Version(1, 0, 2)):
        with pytest.raises(ValueError):
            bump_kind(Version(1, 0, 2), older)


@pytest.mark.parametrize("text", ["1", "1.0", "1.0.0.0", "01.0.0", "1.00.0", "1.0.0-beta", " 1.0.0", "0.0.0", "", None])
def test_invalid_versions_are_rejected(text):
    with pytest.raises(ValueError):
        parse_version(text)


def sources(project_format=1, settings_format=1):
    return {"src/fivegraft/project_io.py": f"FORMAT_ID = 'x'\nSCHEMA_VERSION = {project_format}\n",
            "src/fivegraft/settings.py": f"SETTING_VERSION = {settings_format}\n"}


def test_release_check_requires_a_minor_bump_when_a_format_changes():
    check = load_release_check().check
    assert check("1.0.0", "", sources(), {}) == ([], [])
    assert check("1.0.1", "v1.0.0", sources(), sources()) == ([], [])
    errors, _ = check("1.0.1", "v1.0.0", sources(project_format=2), sources())
    assert "project format" in errors[0] and "release 1.1.0" in errors[0]
    errors, _ = check("1.0.1", "v1.0.0", sources(settings_format=2), sources())
    assert "settings format" in errors[0]
    assert check("1.1.0", "v1.0.3", sources(2, 2), sources()) == ([], [])
    assert check("2.0.0", "v1.0.3", sources(2), sources()) == ([], [])
    errors, warnings = check("1.1.0", "v1.0.3", sources(), sources())
    assert not errors and "neither" in warnings[0]


@pytest.mark.parametrize("version, latest", [("1.0.0", "v1.0.0"), ("1.0.0", "v1.0.1"), ("1.0", "v1.0.0")])
def test_release_check_rejects_invalid_or_older_versions(version, latest):
    errors, _ = load_release_check().check(version, latest, sources(), sources())
    assert errors


def test_release_check_reads_format_numbers_from_the_sources():
    module = load_release_check()
    assert module.format_number((ROOT / "src/fivegraft/project_io.py").read_text(encoding="utf-8"), "SCHEMA_VERSION") >= 1
    assert module.format_number((ROOT / "src/fivegraft/settings.py").read_text(encoding="utf-8"), "SETTING_VERSION") >= 1
    assert load_release_check().main(["check"]) == 0  # The checked-in version.txt is valid.


def test_settings_from_an_earlier_format_are_converted(monkeypatch):
    from fivegraft import settings

    def rename_tray(data):
        data["block_tray"] = data.pop("tray")
        return data

    monkeypatch.setattr(settings, "SETTING_VERSION", 2)
    monkeypatch.setattr(settings, "SETTINGS_MIGRATIONS", {1: rename_tray})
    assert settings.AppSettings.from_json({"version": 1, "tray": "Lite", "grid_enabled": False}).block_tray == "Lite"
    assert not settings.AppSettings.from_json({"version": 1, "tray": "Lite", "grid_enabled": False}).grid_enabled
    assert settings.AppSettings.from_json({"version": 2, "block_tray": "Compact"}).block_tray == "Compact"
    # A newer format, or one with no conversion, falls back to the defaults.
    assert settings.AppSettings.from_json({"version": 3, "block_tray": "Lite"}).block_tray == "Full"
    monkeypatch.setattr(settings, "SETTINGS_MIGRATIONS", {})
    assert settings.AppSettings.from_json({"version": 1, "tray": "Lite"}).block_tray == "Full"


def test_projects_from_an_earlier_format_are_converted(monkeypatch, tmp_path):
    from fivegraft import project_io
    from fivegraft.project import Project

    path = tmp_path / "Old.5graft"
    project_io.save_project(path, Project.create("Old", 4, 4))
    converted = []

    def convert(manifest):
        converted.append(manifest["schema_version"])
        return dict(manifest)

    monkeypatch.setattr(project_io, "SCHEMA_VERSION", 2)
    with pytest.raises(project_io.ProjectFormatError, match="unsupported project format"):
        project_io.load_project(path)
    monkeypatch.setattr(project_io, "PROJECT_MIGRATIONS", {1: convert})
    assert project_io.load_project(path).name == "Old"
    assert converted == [1]
