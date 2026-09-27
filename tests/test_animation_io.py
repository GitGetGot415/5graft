import struct
import tempfile
from pathlib import Path
import unittest
import zlib
from fractions import Fraction
from unittest.mock import MagicMock

from PIL import Image
import pytest

from fivegraft.animation import Costume, Sprite, new_id
from fivegraft.animation_io import SpriteIoError, _chunk, import_timing, load_apng, save_apng
from fivegraft.code import NEXT_COSTUME, MAX_PROJECT_TICK
from fivegraft.model import PixelDocument
from fivegraft.runtime import ProjectEvaluator


def partial_apng(path: Path) -> None:
    def compressed(width: int, height: int, rgba: bytes) -> bytes:
        rows = b"".join(b"\0" + rgba[y * width * 4:(y + 1) * width * 4]
                        for y in range(height))
        return zlib.compress(rows)

    with path.open("wb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n")
        _chunk(stream, b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0))
        _chunk(stream, b"acTL", struct.pack(">II", 3, 2))
        _chunk(stream, b"fcTL", struct.pack(">IIIIIHHBB", 0, 2, 2, 0, 0, 1, 10, 0, 0))
        _chunk(stream, b"IDAT", compressed(2, 2, bytes((255, 0, 0, 255)) * 4))
        _chunk(stream, b"fcTL", struct.pack(">IIIIIHHBB", 1, 1, 1, 1, 1, 1, 5, 2, 0))
        _chunk(stream, b"fdAT", struct.pack(">I", 2) + compressed(1, 1, bytes((0, 0, 255, 255))))
        _chunk(stream, b"fcTL", struct.pack(">IIIIIHHBB", 3, 1, 1, 0, 0, 1, 20, 0, 0))
        _chunk(stream, b"fdAT", struct.pack(">I", 4) + compressed(1, 1, bytes((0, 255, 0, 255))))
        _chunk(stream, b"IEND", b"")


class SpriteIoTests(unittest.TestCase):
    def test_partial_frames_blend_disposal_and_timing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "partial.png"
            partial_apng(path)
            sprite, error = load_apng(path)
            self.assertEqual(sprite.costume_count, 3)
            self.assertEqual(len({frame.id for frame in sprite.costumes}), 3)
            evaluator = ProjectEvaluator.for_sprite(sprite, 43)
            states = [evaluator.evaluate(t).sprites[sprite.id] for t in range(43)]
            self.assertEqual([s.costume_id for s in states[:42]],
                             [sprite.costumes[0].id] * 12 + [sprite.costumes[1].id] * 24 +
                             [sprite.costumes[2].id] * 6)
            self.assertFalse(states[42].visible)
            self.assertEqual(error, 0)
            self.assertEqual(sprite.costumes[1].drawing.pixel(1, 1), (0, 0, 255, 255))
            self.assertEqual(sprite.costumes[2].drawing.pixel(1, 1), (255, 0, 0, 255))
            self.assertEqual(sprite.costumes[2].drawing.pixel(0, 0), (0, 255, 0, 255))

    def test_default_image_is_skipped_and_export_keeps_every_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "default.png"
            output = Path(folder) / "export.png"
            default = Image.new("RGBA", (2, 2), (1, 2, 3, 255))
            first = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
            second = Image.new("RGBA", (2, 2), (0, 0, 255, 255))
            default.save(source, format="PNG", save_all=True, default_image=True,
                         append_images=[first, second], duration=[100, 100])
            sprite, _ = load_apng(source)
            self.assertEqual(sprite.costume_count, 2)
            self.assertEqual(sprite.costumes[0].drawing.pixel(0, 0), (255, 0, 0, 255))
            commands = sprite.program.stacks[0].commands
            self.assertEqual(commands[1].kind, "repeat")
            self.assertEqual(commands[1].inputs["count"], 2)
            self.assertEqual(commands[1].bodies["body"][0].costume_id, NEXT_COSTUME)
            self.assertEqual(commands[1].bodies["body"][1].ticks, 11)
            save_apng(output, sprite, duration_ticks=25)
            with Image.open(output) as result:
                self.assertEqual(result.n_frames, sprite.costume_count + 1)  # Final hidden tick.
                self.assertEqual(result.info["loop"], 1)
            reread, _ = load_apng(output)
            self.assertEqual(reread.costume_count, sprite.costume_count + 1)


@pytest.mark.parametrize("durations,counts", [
    ([4] * 20, [20]),
    ([2, 2, 5, 5, 5, 1, 3, 3], [2, 3, 2]),
    ([0, 2, 2, 0, 0, 3, 3, 0], [2, 2]),
    ([0, 1, 0, 2, 0], []),
    ([0, 0, 0], []),
    ([1], []),
])
def test_import_loops_preserve_variable_delays_and_skipped_frames(durations, counts):
    sprite = Sprite(new_id(), "Timing", 1, 1, costumes=[
        Costume(new_id(), PixelDocument(1, 1), f"Frame {i}") for i in range(len(durations))])
    boundaries = [Fraction(0)]
    expected = []
    for costume, duration in zip(sprite.costumes, durations):
        boundaries.append(boundaries[-1] + Fraction(duration, 120))
        expected.extend([costume.id] * duration)
    assert import_timing(sprite, boundaries, start_tick=7) == 0
    commands = sprite.program.stacks[0].commands
    loops = [command for command in commands if command.kind == "repeat"]
    assert [loop.inputs["count"] for loop in loops] == counts
    assert all(loop.bodies["body"][0].costume_id == NEXT_COSTUME for loop in loops)
    end = 7 + len(expected)
    evaluator = ProjectEvaluator.for_sprite(sprite, end + 2)
    for tick in (*range(end + 2), *reversed(range(end + 2))):
        state = evaluator.evaluate(tick).sprites[sprite.id]
        if tick < 7:
            assert state.costume_id is None
        elif tick < end:
            assert state.visible
            assert state.costume_id == expected[tick - 7]
        else:
            assert not state.visible


def test_import_rejects_hide_beyond_clock_limit():
    sprite = Sprite(new_id(), "Timing", 1, 1)
    with pytest.raises(ValueError, match="Final hide tick"):
        import_timing(sprite, [Fraction(0), Fraction(1, 120)], start_tick=MAX_PROJECT_TICK - 1)


@pytest.mark.parametrize("count,size,frame_error,memory_error", [
    (4097, 1, True, False), (129, 1024, False, True), (4097, 1024, True, True),
])
def test_apng_reports_only_exceeded_limits(tmp_path, monkeypatch, count, size, frame_error, memory_error):
    source = tmp_path / "large.png"
    source.touch()
    image = MagicMock(format="PNG", size=(size, size), n_frames=count, info={})
    image.get_format_mimetype.return_value = "image/apng"
    image.__enter__.return_value = image
    monkeypatch.setattr(Image, "open", lambda path: image)
    with pytest.raises(SpriteIoError) as error:
        load_apng(source)
    message = str(error.value)
    assert ("Frame count:" in message) == frame_error
    assert ("Decoded pixels:" in message) == memory_error
    if frame_error:
        assert "Frame count: 4,097; limit: 4,096 frames." in message
    if memory_error:
        assert f"Decoded pixels: {count * size * size * 4:,} bytes" in message
        assert "at 1024 x 1024; limit: 512 MiB." in message
    image.seek.assert_not_called()


if __name__ == "__main__":
    unittest.main()
