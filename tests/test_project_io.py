import pytest
from script_helpers import script_sound
from io import BytesIO
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import warnings
import zipfile

from PIL import Image

from script_helpers import script_costumes
from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.model import MAX_SIZE
from fivegraft.project import SpriteTrack, Project
from fivegraft.project_io import (FORMAT_ID, SCHEMA_VERSION, ProjectFormatError,
                                  ProjectSaveError, load_project, save_project)


def png_bytes(size=(2, 2), mode="RGBA"):
    output = BytesIO()
    Image.new(mode, size, (1, 2, 3, 4) if mode == "RGBA" else (1, 2, 3)).save(output, "PNG")
    return output.getvalue()


def manifest(**updates):
    value = {
        "format": FORMAT_ID, "schema_version": SCHEMA_VERSION, "name": "Fixture",
        "created_at": "2026-01-01T00:00:00Z", "modified_at": "2026-01-01T00:00:00Z",
        "stage": {"width": 2, "height": 2}, "active_visual_track_id": "track_one",
        "timeline_order": ["track_one"], "playhead_tick": 0, "duration_ticks": 600,
        "execution_order": ["sprite_one"], "random_seed": 0,
        "variables": [], "broadcasts": [],
        "visual_tracks": [{"id": "track_one", "name": "One",
                           "enabled": True, "sprite_id": "sprite_one", "active_costume_id": "costume_one",
                           "width": 2, "height": 2,
                           "program": {"stacks": [], "execution_order": []},
                           "costumes": [{"id": "costume_one", "path": "tracks/track_one/costumes/costume_one.png",
                                       "name": "Costume 1"}], "sounds": []}],
    }
    value.update(updates)
    return value


class TestProjectIo:
    def test_rejects_invalid_or_missing_random_seed_before_decoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "seed.5graft"
            for seed in (True, 1.5, None, "120", -(2 ** 31) - 1, 2 ** 31):
                self._write_archive(path, manifest(random_seed=seed), {})
                with pytest.raises(ProjectFormatError, match="random_seed"):
                    load_project(path)
            data = manifest()
            del data["random_seed"]
            self._write_archive(path, data, {})
            with pytest.raises(ProjectFormatError, match="random_seed"):
                load_project(path)

    def test_rejects_invalid_or_missing_project_duration_before_decoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "duration.5graft"
            for value in (0, -1, True, 1.5, None, 2 ** 31, "120"):
                data = manifest(duration_ticks=value)
                self._write_archive(path, data, {})
                with pytest.raises(ProjectFormatError, match="duration_ticks"):
                    load_project(path)
            data = manifest()
            del data["duration_ticks"]
            self._write_archive(path, data, {})
            with pytest.raises(ProjectFormatError, match="duration_ticks"):
                load_project(path)

    def _write_archive(self, path, data, members):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps(data))
            for name, payload in members.items():
                archive.writestr(name, payload)

    def test_current_schema_round_trip_multiple_rows_and_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roundtrip.5graft"
            project = Project.create("Exact pixels", 2, 2)
            project.active_document.set_pixel(0, 0, (0, 1, 254, 255))
            for kind in ("first", "second"):
                sprite = Sprite(new_id(), kind, 3, 4)
                sprite.set_position(-1, 3)
                sprite.active_costume.drawing.set_pixel(1, 1, (255, 0, 127, 3))
                project.add_visual_track(SpriteTrack(new_id(), kind, sprite,
                                                        enabled=kind == "first"))
            for index in range(2):
                clip = AudioClip(new_id(), "audio/wav", b"RIFFdata" + bytes([index]), 1000, 30, 80)
                script_sound(project, clip, start=8)
            project.playhead_tick = 19
            save_project(path, project)
            assert not project.dirty
            with zipfile.ZipFile(path) as archive:
                saved = json.loads(archive.read("manifest.json"))
                assert saved["schema_version"] == SCHEMA_VERSION
                assert saved["random_seed"] == project.random_seed
                assert len(saved["visual_tracks"]) == 3
                for row in saved["visual_tracks"]:
                    assert "source_kind" not in row
                    with Image.open(BytesIO(archive.read(row["costumes"][0]["path"]))) as image:
                        assert image.size == (row["width"], row["height"])
                assert len(saved["visual_tracks"][2]["sounds"]) == 2
            loaded = load_project(path)
            assert loaded.timeline_order == project.timeline_order
            assert [t.name for t in loaded.visual_tracks] == ["Exact pixels", "first", "second"]
            assert [t.enabled for t in loaded.visual_tracks] == [True, True, False]
            assert loaded.visual_tracks[1].sprite.active_costume.drawing.pixel(1, 1) == (255, 0, 127, 3)
            assert loaded.visual_tracks[2].sprite.sounds[1].volume == 80
            assert loaded.playhead_tick == 19
            assert loaded.active_visual_track_id == project.active_visual_track_id
            assert not loaded.dirty
            for expected, actual in zip(project.visual_tracks, loaded.visual_tracks):
                a, b = expected.sprite, actual.sprite
                assert (b.width, b.height, b.x, b.y) == (a.width, a.height, a.x, a.y)
                assert bytes(b.active_costume.drawing.pixels) == bytes(a.active_costume.drawing.pixels)
            assert bytes(project.composite(19).pixels) == bytes(loaded.composite(19).pixels)

    def test_code_timing_persists_and_old_schemas_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "held.5graft"
            project = Project.create(width=2, height=2)
            costume = project.active_track.sprite.active_costume
            script_costumes(project.active_track.sprite, [50])
            project.set_duration_ticks(75)
            save_project(path, project)
            loaded = load_project(path)
            assert loaded.active_track.sprite.program == project.active_track.sprite.program
            assert loaded.duration_ticks == 75
            assert not loaded.dirty

            costume_path = "tracks/track_one/costumes/costume_one.png"
            for version in (0, -1):
                self._write_archive(path, manifest(schema_version=version), {costume_path: png_bytes()})
                with pytest.raises(ProjectFormatError, match="unsupported project format"):
                    load_project(path)
            for value in (0, -1, 4097, True, 1.5, None):
                data = manifest()
                data["visual_tracks"][0]["costumes"][0]["duration_costumes"] = value
                self._write_archive(path, data, {costume_path: png_bytes()})
                with pytest.raises(ProjectFormatError, match="fields"):
                    load_project(path)

    def test_failed_atomic_replace_keeps_old_file_and_project_dirty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "safe.5graft"
            project = Project.create("Safe", 2, 2)
            save_project(path, project)
            before = path.read_bytes()
            project.active_document.set_pixel(0, 0, (9, 9, 9, 9))
            with patch("fivegraft.files.os.replace", side_effect=OSError("disk full")):
                with pytest.raises(ProjectSaveError):
                    save_project(path, project)
            assert path.read_bytes() == before
            assert project.dirty

    def test_rejects_invalid_timeline_order(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad-order.5graft"
            costume_path = "tracks/track_one/costumes/costume_one.png"
            for order in (None, "track_one", [], ["missing"],
                          ["track_one", "track_one"], [{}]):
                self._write_archive(path, manifest(timeline_order=order),
                                    {costume_path: png_bytes()})
                with pytest.raises(ProjectFormatError, match="Timeline order"):
                    load_project(path)

    def test_rejects_old_schema_paths_members_and_bad_pngs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.5graft"
            costume_path = "tracks/track_one/costumes/costume_one.png"
            self._write_archive(path, manifest(schema_version=0), {costume_path: png_bytes()})
            with pytest.raises(ProjectFormatError, match="unsupported project format"):
                load_project(path)
            self._write_archive(path, manifest(schema_version=99), {costume_path: png_bytes()})
            with pytest.raises(ProjectFormatError, match="newer project format"):
                load_project(path)
            self._write_archive(path, manifest(), {costume_path: png_bytes(), "../escape": b"x"})
            with pytest.raises(ProjectFormatError, match="unsafe"):
                load_project(path)
            self._write_archive(path, manifest(), {})
            with pytest.raises(ProjectFormatError, match="Missing"):
                load_project(path)
            self._write_archive(path, manifest(), {costume_path: png_bytes((1, 2))})
            with pytest.raises(ProjectFormatError, match="dimensions"):
                load_project(path)
            self._write_archive(path, manifest(), {costume_path: png_bytes(mode="RGB")})
            with pytest.raises(ProjectFormatError, match="8-bit RGBA"):
                load_project(path)
            duplicate = manifest()
            duplicate["visual_tracks"].append(dict(duplicate["visual_tracks"][0]))
            self._write_archive(path, duplicate, {costume_path: png_bytes()})
            with pytest.raises(ProjectFormatError, match="Duplicate project ID"):
                load_project(path)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("manifest.json", json.dumps(manifest()))
                    archive.writestr(costume_path, png_bytes())
                    archive.writestr(costume_path, png_bytes())
            with pytest.raises(ProjectFormatError, match="duplicate member"):
                load_project(path)

    def test_rejects_duplicate_json_keys_unexpected_member_and_rgba_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.5graft"
            costume_path = "tracks/track_one/costumes/costume_one.png"
            manifest_text = json.dumps(manifest()).replace('"name": "Fixture"',
                                                          '"name": "Fixture", "name": "Duplicate"', 1)
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", manifest_text)
                archive.writestr(costume_path, png_bytes())
            with pytest.raises(ProjectFormatError, match="Duplicate manifest field"):
                load_project(path)
            self._write_archive(path, manifest(), {costume_path: png_bytes(), "extra.bin": b"x"})
            with pytest.raises(ProjectFormatError, match="unexpected files"):
                load_project(path)
            large = manifest()
            large["visual_tracks"][0].update(width=4096, height=4096)
            large["visual_tracks"][0]["costumes"] = [
                {"id": f"costume_{i}", "path": f"tracks/track_one/costumes/costume_{i}.png"}
                for i in range(9)]
            self._write_archive(path, large, {})
            with pytest.raises(ProjectFormatError, match="512 MiB"):
                load_project(path)

    def test_sprite_geometry_is_required_and_validated_before_decoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "geometry.5graft"
            costume_path = "tracks/track_one/costumes/costume_one.png"
            for field in ("width", "height"):
                values = [None, True, 1.5, "1"]
                if field in ("width", "height"):
                    values += [0, -1, MAX_SIZE + 1]
                for value in values:
                    data = manifest()
                    if value is None:
                        del data["visual_tracks"][0][field]
                    else:
                        data["visual_tracks"][0][field] = value
                    self._write_archive(path, data, {costume_path: png_bytes()})
                    with pytest.raises(ProjectFormatError, match=field):
                        load_project(path)
            data = manifest(stage={"width": 4096, "height": 4096})
            self._write_archive(path, data, {costume_path: png_bytes()})
            with patch("fivegraft.project_io.MAX_PROJECT_RGBA_BYTES", 16):
                loaded = load_project(path)
            assert loaded.rgba_bytes == 16
