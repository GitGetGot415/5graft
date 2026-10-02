import pytest
from PIL import Image

from fivegraft.apng_io import load_apng, probe_apng
from fivegraft.gif_io import load_gif
from fivegraft.media_io import MediaError


@pytest.mark.parametrize("format,loader", [("PNG", load_apng), ("GIF", load_gif)])
def test_repeated_samples_are_independent_and_bounded(tmp_path, monkeypatch, format, loader):
    path = tmp_path / ("sample.png" if format == "PNG" else "sample.gif")
    first = Image.new("RGBA", (1, 1), (255, 0, 0, 255))
    second = Image.new("RGBA", (1, 1), (0, 0, 255, 255))
    first.save(path, format=format, save_all=True, append_images=[second], duration=[100, 200], loop=0)
    progress = []
    sprite = loader(path, sample_ticks=12, progress=lambda count, total: progress.append((count, total)) or True)
    assert progress == [(1, 3), (2, 3), (3, 3)]
    sprite.costumes[1].drawing.set_pixel(0, 0, (1, 2, 3, 4))
    assert sprite.costumes[2].drawing.pixel(0, 0) == (0, 0, 255, 255)
    monkeypatch.setattr("fivegraft.media_io.MAX_DECODED_BYTES", 8)
    with pytest.raises(MediaError, match="decoded"):
        loader(path, sample_ticks=12)


def test_apng_default_image_is_excluded_from_timing_and_costumes(tmp_path):
    path = tmp_path / "default.png"
    default = Image.new("RGBA", (1, 1), (255, 0, 0, 255))
    first = Image.new("RGBA", (1, 1), (12, 34, 56, 78))
    second = Image.new("RGBA", (1, 1), (90, 80, 70, 60))
    default.save(path, save_all=True, append_images=[first, second], default_image=True,
                 duration=[100, 200], loop=0)
    assert probe_apng(path)["duration"] == pytest.approx(.3)
    sprite = load_apng(path, sample_ticks=12)
    assert [costume.drawing.pixel(0, 0) for costume in sprite.costumes] == [
        (12, 34, 56, 78), (90, 80, 70, 60), (90, 80, 70, 60)]
