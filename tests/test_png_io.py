from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from fivegraft.model import MAX_SIZE, PixelDocument
from fivegraft.png_io import PngError, load_png, save_png


class PngTests(unittest.TestCase):
    def test_rgba_round_trip_preserves_invisible_rgb(self):
        pixels = bytes((255, 0, 0, 0, 14, 24, 34, 90, 0, 120, 250, 255, 1, 2, 3, 0))
        document = PixelDocument(2, 2, pixels)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.png"
            save_png(path, document)
            reopened = load_png(path)
            self.assertEqual((reopened.width, reopened.height), (2, 2))
            self.assertEqual(bytes(reopened.pixels), pixels)
            with Image.open(path) as image:
                self.assertEqual(image.size, (2, 2))

    def test_oversize_and_16_bit_pngs_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            oversize = Path(folder) / "oversize.png"
            Image.new("RGBA", (MAX_SIZE + 1, 1)).save(oversize)
            with self.assertRaisesRegex(PngError, str(MAX_SIZE)):
                load_png(oversize)
            high_depth = Path(folder) / "depth.png"
            Image.new("I;16", (1, 1), 65535).save(high_depth)
            with self.assertRaisesRegex(PngError, "16-bit"):
                load_png(high_depth)

    def test_invalid_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            invalid = Path(folder) / "fake.png"
            invalid.write_bytes(b"not a png")
            with self.assertRaises(PngError):
                load_png(invalid)

    def test_failed_replace_keeps_existing_png(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "art.png"
            first = PixelDocument(1, 1, bytes((1, 2, 3, 4)))
            save_png(destination, first)
            original = destination.read_bytes()
            second = PixelDocument(1, 1, bytes((5, 6, 7, 8)))
            with patch("fivegraft.png_io.os.replace", side_effect=OSError("simulated write failure")):
                with self.assertRaises(PngError):
                    save_png(destination, second)
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(list(Path(folder).iterdir()), [destination])


if __name__ == "__main__":
    unittest.main()
