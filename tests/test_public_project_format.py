"""A saved public archive protects compatibility beyond same-version round trips."""

from io import BytesIO
import json
from pathlib import Path
import wave
import zipfile

from fivegraft.project_io import load_project, save_project

FIXTURE = Path(__file__).parent / "fixtures" / "public-format-1.5graft"


def test_public_format_1_pixels_sound_code_and_playback(tmp_path):
    with zipfile.ZipFile(FIXTURE) as archive:
        assert json.loads(archive.read("manifest.json"))["schema_version"] == 1
    project = load_project(FIXTURE)
    sprite = project.active_track.sprite
    assert project.duration_ticks == 12
    assert len(sprite.costumes) == 2
    assert sprite.costumes[0].drawing.pixel(0, 0) == (12, 34, 56, 128)
    assert sprite.costumes[0].drawing.pixel(1, 0) == (255, 0, 127, 0)
    assert sprite.costumes[1].drawing.pixel(1, 1) == (1, 2, 3, 255)
    with wave.open(BytesIO(sprite.sounds[0].data), "rb") as sound:
        assert sound.getnchannels() == 1 and sound.getframerate() == 8000
        assert sound.readframes(800) == b"\0\0" * 800
    for tick in (0, 5, 6, 11, 0):
        state = project.state_at(sprite, tick)
        assert state.visible
        assert state.costume_id == sprite.costumes[0 if tick < 6 else 1].id
        assert (state.x, state.y) == ((0, 0) if tick < 6 else (1, -1))
    destination = tmp_path / "roundtrip.5graft"
    save_project(destination, project)
    restored = load_project(destination)
    assert restored.active_track.sprite.program == sprite.program
    assert restored.active_track.sprite.sounds[0].data == sprite.sounds[0].data
    for tick in (0, 5, 6, 11):
        assert restored.composite(tick).pixel_bytes() == project.composite(tick).pixel_bytes()
