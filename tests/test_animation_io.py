import struct
import tempfile
from pathlib import Path
import unittest
import zlib

from PIL import Image

from fivegraft.animation_io import _chunk, load_apng, save_apng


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
            self.assertEqual(sprite.program.schedule().end_tick, 43)
            self.assertEqual(sprite.program.event_ticks(), {0, 12, 36, 42})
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
            sprite.add_costume(duplicate=True)
            save_apng(output, sprite)
            with Image.open(output) as result:
                self.assertEqual(result.n_frames, sprite.costume_count)
                self.assertEqual(result.info["loop"], 1)
            reread, _ = load_apng(output)
            self.assertEqual(reread.costume_count, sprite.costume_count)


if __name__ == "__main__":
    unittest.main()
