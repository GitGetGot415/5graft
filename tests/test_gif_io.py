import pytest
from PIL import Image

from fivegraft.gif_io import load_gif, probe_gif, save_gif, save_timeline_gif
from fivegraft.media_io import MediaError
from fivegraft.project import Project
from script_helpers import script_costumes


def test_gif_import_samples_delays_and_transparency_at_playhead(tmp_path):
    path = tmp_path / "animation.gif"
    first = Image.new("RGBA", (2, 1), (255, 0, 0, 255))
    second = Image.new("RGBA", (2, 1), (0, 0, 255, 255))
    first.putpixel((1, 0), (0, 0, 0, 0))
    second.putpixel((1, 0), (0, 0, 0, 0))
    first.save(path, save_all=True, append_images=[second], duration=[100, 200], loop=0, disposal=2)
    assert probe_gif(path)["duration"] == pytest.approx(.3)
    sprite = load_gif(path, sample_ticks=12, start_tick=7)
    assert sprite.costume_count == 3
    assert [c.drawing.pixel(0, 0) for c in sprite.costumes] == [
        (255, 0, 0, 255), (0, 0, 255, 255), (0, 0, 255, 255)]
    assert all(c.drawing.pixel(1, 0)[3] == 0 for c in sprite.costumes)
    assert sprite.program.stacks[0].event.tick == 7
    with pytest.raises(MediaError, match="canceled"):
        load_gif(path, sample_ticks=12, progress=lambda current, total: False)


def test_gif_timeline_export_uses_code_timing_palette_alpha_and_nearest_scale(tmp_path):
    project = Project.create(width=2, height=1)
    project.set_duration_ticks(12)
    sprite = project.active_track.sprite
    sprite.add_costume()
    sprite.costumes[0].drawing.set_pixel(0, 0, (255, 0, 0, 255))
    sprite.costumes[1].drawing.set_pixel(1, 0, (0, 0, 255, 255))
    script_costumes(sprite, [6, 6])
    path = tmp_path / "timeline.gif"
    assert save_timeline_gif(path, project, enlarge=2) == (4, 2)
    with Image.open(path) as image:
        assert image.n_frames == 2
        assert image.info["loop"] == 0
        assert image.info["duration"] == 60
        frame = image.convert("RGBA")
        assert frame.getpixel((0, 0)) == frame.getpixel((1, 1)) == (255, 0, 0, 255)
        assert frame.getpixel((2, 0))[3] == 0
        image.seek(1)
        assert image.info["duration"] == 40
        frame = image.convert("RGBA")
        assert frame.getpixel((0, 0))[3] == 0  # Previous costume was cleared.
        assert frame.getpixel((2, 0)) == (0, 0, 255, 255)
    imported = load_gif(path, sample_ticks=6)
    assert imported.costume_count == 2


@pytest.mark.parametrize("duration", [1, 2, 5, 119, 120, 121])
def test_gif_timing_rounds_to_twenty_ms_and_coalesces_identical_frames(tmp_path, duration):
    project = Project.create(width=1, height=1)
    project.set_duration_ticks(duration)
    path = tmp_path / "timing.gif"
    save_timeline_gif(path, project)
    with Image.open(path) as image:
        assert image.n_frames == 1
        expected_ms = max(1, (duration * 50 + 60) // 120) * 20
        assert image.info["duration"] == expected_ms


def test_gif_playback_reader_observes_the_encoded_frame_delays(tmp_path):
    from PySide6.QtGui import QImageReader
    project = Project.create(width=1, height=1)
    project.set_duration_ticks(12)
    sprite = project.active_track.sprite
    sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
    sprite.add_costume()
    sprite.active_costume.drawing.set_pixel(0, 0, (0, 0, 255, 255))
    script_costumes(sprite, [1, 1])
    path = tmp_path / "playback.gif"
    save_timeline_gif(path, project)
    reader = QImageReader(str(path))
    displayed = []
    while reader.canRead():
        assert not reader.read().isNull()
        displayed.append(reader.nextImageDelay())
    with Image.open(path) as image:
        encoded = []
        for index in range(image.n_frames):
            image.seek(index)
            encoded.append(image.info["duration"])
    assert len(encoded) >= 2
    assert displayed == encoded
    assert sum(displayed) == 100


def test_gif_export_cancel_and_invalid_options_leave_destination_unchanged(tmp_path):
    project = Project.create(width=2, height=2)
    project.set_duration_ticks(12)
    path = tmp_path / "existing.gif"
    path.write_bytes(b"existing")
    with pytest.raises(MediaError, match="canceled"):
        save_timeline_gif(path, project, progress=lambda current, total: False)
    assert path.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".gif-save-*"))
    for enlarge in (0, 9, 1.5, True):
        with pytest.raises(MediaError, match="enlargement"):
            save_timeline_gif(path, project, enlarge=enlarge)
    with pytest.raises(MediaError, match="one hour"):
        save_gif(path, project.active_track.sprite, duration_ticks=432001)
    assert path.read_bytes() == b"existing"


def test_gif_import_rejects_wrong_format_and_invalid_sampling(tmp_path):
    path = tmp_path / "still.png"
    Image.new("RGBA", (1, 1)).save(path)
    with pytest.raises(MediaError, match="GIF"):
        probe_gif(path)
    with pytest.raises(MediaError, match="interval"):
        load_gif(path, sample_ticks=0)
