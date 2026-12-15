import pytest
import json
import tempfile
from pathlib import Path
import zipfile

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_io import SCHEMA_VERSION, ProjectFormatError, load_project, save_project


class TestSprite:
    def test_each_costume_owns_exact_pixels_and_reordering_keeps_playback(self):
        project = Project.create(width=2, height=2)
        sprite = project.active_track.sprite
        first = sprite.active_costume
        first.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        second = sprite.add_costume(duplicate=True)
        second.drawing.set_pixel(0, 0, (5, 6, 7, 8))
        assert first.drawing.pixel(0, 0) == (1, 2, 3, 4)
        assert sprite.costumes[1].drawing.pixel(0, 0) == (5, 6, 7, 8)
        assert project.duration_ticks == 600
        assert project.active_track.costume_at_tick(0) is first
        sprite.move_costume(second.id, -1)
        assert project.active_track.costume_at_tick(0) is second
        assert sprite.costumes[0].drawing.pixel(0, 0) == (5, 6, 7, 8)
        sprite.delete_costume(first.id)
        assert sprite.costume_count == 1
        with pytest.raises(ValueError, match="final costume"):
            sprite.delete_costume(second.id)

    def test_imported_costume_pixels_are_independent(self):
        project = Project.create(width=2, height=2)
        project.active_document.set_pixel(0, 0, (255, 0, 0, 255))
        sprite = project.active_track.sprite
        sprite.resize_canvas(3, 3)
        source = PixelDocument(3, 3, bytes((1, 2, 3, 4)) * 9)
        costume = sprite.add_costume(source)
        source.set_pixel(0, 0, (9, 9, 9, 9))
        costume.drawing.set_pixel(1, 1, (8, 7, 6, 5))
        assert costume.drawing.pixel(0, 0) == (1, 2, 3, 4)
        assert sprite.costumes[0].drawing.pixel(0, 0) == (255, 0, 0, 255)
        assert project.active_document.pixel(1, 1) == (8, 7, 6, 5)
        sprite.resize_canvas(2, 2)
        assert [(item.drawing.width, item.drawing.height) for item in sprite.costumes] == [(2, 2), (2, 2)]

    def test_current_schema_round_trip_stores_one_png_per_costume(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sprite.5graft"
            project = Project.create(width=2, height=2)
            sprite = project.active_track.sprite
            sprite.active_costume.drawing.set_pixel(1, 1, (12, 34, 56, 78))
            sprite.active_costume.drawing.set_pixel(0, 0, (7, 8, 9, 0))
            sprite.add_costume(duplicate=True)
            project.add_sound(sprite, AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000, volume=80))
            save_project(path, project)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                members = {name: archive.read(name) for name in archive.namelist()}
                assert manifest["schema_version"] == SCHEMA_VERSION
            assert len(manifest["visual_tracks"][0]["costumes"]) == 2
            assert len([name for name in members if name.startswith("tracks/")]) == 2
            loaded = load_project(path)
            assert not loaded.dirty
            assert loaded.active_track.sprite.costumes[1].drawing.pixel(1, 1) == (12, 34, 56, 78)
            assert loaded.active_track.sprite.costumes[0].drawing.pixel(0, 0) == (7, 8, 9, 0)
            assert loaded.active_track.sprite.sounds[0].volume == 80
            del members[f"tracks/{project.active_track.id}/costumes/{sprite.costumes[0].id}.png"]
            with zipfile.ZipFile(path, "w") as archive:
                for name, payload in members.items():
                    archive.writestr(name, payload)
            with pytest.raises(ProjectFormatError):
                load_project(path)

    def test_position_is_integral_and_independent_of_canvas_size(self):
        sprite = Sprite(new_id(), "Offset", 2, 3)
        assert sprite.set_position(6000, -20)
        assert not sprite.set_position(6000, -20)
        sprite.active_costume.drawing.set_pixel(1, 2, (3, 4, 5, 0))
        sprite.add_costume(duplicate=True)
        sprite.resize_canvas(4, 4)
        assert (sprite.x, sprite.y) == (6000, -20)
        for costume in sprite.costumes:
            assert costume.drawing.pixel(1, 2) == (3, 4, 5, 0)
            assert costume.drawing.pixel(3, 3) == (0, 0, 0, 0)
        for value in (True, 1.5, None, "2"):
            with pytest.raises(ValueError):
                sprite.set_position(value, 0)
            assert (sprite.x, sprite.y) == (6000, -20)
            with pytest.raises(ValueError):
                Sprite(new_id(), "Bad", 1, 1).set_position(0, value)
