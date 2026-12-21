"""Release builds must fail rather than silently omit dependency notices."""

from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
collector = runpy.run_path(str(ROOT / "scripts" / "bundle_licenses.py"))
collect_licenses = collector["collect_licenses"]
validate_sources = collector["validate_sources"]
VELOPACK_VERSION = json.loads((ROOT / "docs" / "licenses" / "SOURCES.json").read_text())["velopack_version"]


def pinned(name):
    return VELOPACK_VERSION if name == "velopack" else "6.8.3"


@pytest.fixture
def source_root(tmp_path):
    shutil.copytree(ROOT / "docs" / "licenses", tmp_path / "docs" / "licenses")
    (tmp_path / "fonts").mkdir()
    shutil.copyfile(ROOT / "fonts" / "W95F.otf", tmp_path / "fonts" / "W95F.otf")
    shutil.copyfile(ROOT / "fonts" / "Roboto-Regular.ttf", tmp_path / "fonts" / "Roboto-Regular.ttf")
    (tmp_path / "version.txt").write_text("1\n")
    return tmp_path


@pytest.mark.parametrize("change", ["missing", "edited", "font"])
def test_missing_or_stale_notices_stop_packaging(source_root, change):
    notice = source_root / "docs" / "licenses" / "W95FA-OFL.txt"
    if change == "missing":
        notice.unlink()
    elif change == "edited":
        notice.write_text("Incomplete replacement")
    else:
        (source_root / "fonts" / "W95F.otf").write_bytes(b"Different font")
    with pytest.raises(RuntimeError, match="notice|W95FA"):
        validate_sources(source_root)


def test_dependency_upgrade_requires_matching_notices(source_root, monkeypatch):
    monkeypatch.setitem(collect_licenses.__globals__, "distribution", lambda name: SimpleNamespace(version="6.9.0"))
    with pytest.raises(RuntimeError, match="matching Qt notices"):
        collect_licenses(source_root, source_root / "ffmpeg")


@pytest.mark.parametrize("missing_qt_wheel_notices", [False, True])
def test_inventory_includes_actual_wheel_licenses_and_ffmpeg_build(source_root, monkeypatch, missing_qt_wheel_notices):
    def package(name):
        if missing_qt_wheel_notices and name in collector["QT_DEPENDENCIES"]:
            return SimpleNamespace(version="6.8.3", files=[])
        # Velopack's wheel carries only an SBOM, never a license file.
        notice_path = Path(name + ".dist-info") / ("sboms/velopack.cyclonedx.json" if name == "velopack" else "licenses/LICENSE.txt")
        source = source_root / "wheels" / notice_path
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(name + " original notice")
        return SimpleNamespace(version=pinned(name), files=[notice_path],
                               locate_file=lambda item: source_root / "wheels" / item)

    monkeypatch.setitem(collect_licenses.__globals__, "distribution", package)
    monkeypatch.setitem(collect_licenses.__globals__, "python_license", lambda manifest: None)
    monkeypatch.setattr(collect_licenses.__globals__["ssl"], "OPENSSL_VERSION", "OpenSSL 3.0.16")
    calls = []

    def ffmpeg_command(args, **kwargs):
        calls.append(args[-1])
        return SimpleNamespace(stdout="Actual build --enable-gpl\n", stderr="Original license notice\n")

    monkeypatch.setattr(collect_licenses.__globals__["subprocess"], "run", ffmpeg_command)
    ffmpeg = source_root / "ffmpeg"
    ffmpeg.write_bytes(b"Bundled FFmpeg binary")
    stale = source_root / "build" / "5graft-licenses-earlier"
    stale.mkdir(parents=True)
    (stale / "INVENTORY.json").write_text("{}")
    unrelated = source_root / "build" / "5graft"
    unrelated.mkdir()
    target = collect_licenses(source_root, ffmpeg)
    # Earlier builds' license folders are removed; other build output is not.
    assert not stale.exists() and unrelated.is_dir()
    assert sorted(path.name for path in (source_root / "build").glob("5graft-licenses-*")) == [target.name]
    inventory = json.loads((target / "INVENTORY.json").read_text())
    assert calls == ["-version", "-L"]
    assert "Actual build --enable-gpl" in (target / "FFmpeg-VERSION.txt").read_text()
    assert "Original license notice" in (target / "FFmpeg-LICENSE.txt").read_text()
    assert (target / "packages" / "Pillow" / "licenses" / "LICENSE.txt").read_text() == "Pillow original notice"
    velopack = next(item for item in inventory["components"] if item["name"] == "velopack")
    assert velopack["notices"] == ["Velopack-LICENSE.txt", "packages/velopack/sboms/velopack.cyclonedx.json"]
    assert (target / "packages" / "velopack" / "sboms" / "velopack.cyclonedx.json").read_text() == "velopack original notice"
    assert next(item for item in inventory["components"] if item["name"] == "FFmpeg executable")["sha256"] == sha256(ffmpeg.read_bytes()).hexdigest()
    for name in collector["QT_DEPENDENCIES"]:
        notices = next(item for item in inventory["components"] if item["name"] == name)["notices"]
        assert "Qt-for-Python-6.8.3-NOTICES.txt" in notices
        assert len(notices) == (1 if missing_qt_wheel_notices else 2)
    for name, expected in inventory["files"].items():
        assert sha256((target / name).read_bytes()).hexdigest() == expected
    assert str(source_root) not in json.dumps(inventory)


def test_velopack_upgrade_requires_matching_license(source_root, monkeypatch):
    monkeypatch.setitem(collect_licenses.__globals__, "distribution",
                        lambda name: SimpleNamespace(version="9.9.9" if name == "velopack" else "6.8.3", files=[]))
    with pytest.raises(RuntimeError, match="velopack 9.9.9 needs its matching license"):
        collect_licenses(source_root, source_root / "ffmpeg")


def test_missing_wheel_license_stops_packaging(source_root, monkeypatch):
    monkeypatch.setitem(collect_licenses.__globals__, "distribution", lambda name: SimpleNamespace(version=pinned(name), files=[]))
    with pytest.raises(RuntimeError, match="No license files found for Pillow"):
        collect_licenses(source_root, source_root / "ffmpeg")


@pytest.mark.parametrize("change", ["missing", "edited"])
def test_qt_fallback_requires_verified_license_texts(source_root, monkeypatch, change):
    notice = source_root / "docs" / "licenses" / "Qt-for-Python-6.8.3-NOTICES.txt"
    if change == "missing":
        notice.unlink()
    else:
        notice.write_text("Incomplete replacement")
    monkeypatch.setitem(collect_licenses.__globals__, "distribution", lambda name: SimpleNamespace(version="6.8.3", files=[]))
    with pytest.raises(RuntimeError, match="Missing or changed dependency notice: Qt-for-Python"):
        collect_licenses(source_root, source_root / "ffmpeg")
