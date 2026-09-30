import pytest
from PIL import Image

from fivegraft.apng_io import load_apng, probe_apng, save_apng, save_timeline_apng
from fivegraft.media_io import MediaError
from fivegraft.project import Project
from script_helpers import script_costumes


def test_apng_round_trip_preserves_rgba_timing_and_stage(tmp_path):
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(2)
    sprite = project.active_track.sprite
    script_costumes(sprite, [2])
    sprite.active_costume.drawing.set_pixel(0, 0, (12, 34, 56, 128))
    path = tmp_path / "stage.png"
    assert save_timeline_apng(path, project) == (2, 2)
    with Image.open(path) as image:
        assert image.n_frames == 2
        assert image.info["duration"] == pytest.approx(1000 / 120)
        assert image.convert("RGBA").getpixel((0, 0)) == (12, 34, 56, 128)
    info = probe_apng(path)
    assert info["duration"] == pytest.approx(2 / 120)
    imported = load_apng(path, sample_ticks=1, start_tick=3)
    assert imported.costume_count == 2
    assert tuple(imported.costumes[0].drawing.pixels[:4]) == (12, 34, 56, 128)
    assert imported.program.stacks[0].event.tick == 3


def test_apng_export_cancel_keeps_existing_destination(tmp_path):
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(2)
    path = tmp_path / "stage.png"
    path.write_bytes(b"existing")
    with pytest.raises(MediaError, match="canceled"):
        save_timeline_apng(path, project, progress=lambda current, total: False)
    assert path.read_bytes() == b"existing"


def test_still_png_is_not_apng(tmp_path):
    path = tmp_path / "still.png"
    Image.new("RGBA", (1, 1)).save(path)
    with pytest.raises(MediaError, match="animated PNG"):
        probe_apng(path)


def test_single_tick_apng_can_be_imported(tmp_path):
    project = Project.create(width=1, height=1)
    project.set_duration_ticks(1)
    path = tmp_path / "one-frame.png"
    save_timeline_apng(path, project)
    assert load_apng(path).costume_count == 1


def test_apng_import_samples_variable_frame_durations(tmp_path):
    path = tmp_path / "variable.png"
    first = Image.new("RGBA", (1, 1), (255, 0, 0, 255))
    second = Image.new("RGBA", (1, 1), (0, 0, 255, 255))
    first.save(path, save_all=True, append_images=[second], duration=[100, 200], loop=0)
    sprite = load_apng(path, sample_ticks=12)
    assert sprite.costume_count == 3
    assert [tuple(costume.drawing.pixels[:4]) for costume in sprite.costumes] == [
        (255, 0, 0, 255), (0, 0, 255, 255), (0, 0, 255, 255)]
    with pytest.raises(MediaError, match="canceled"):
        load_apng(path, sample_ticks=12, progress=lambda current, total: False)
