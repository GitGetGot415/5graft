import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QDialog

from fivegraft.color_picker import ColorPicker, parse_hex


class ColorPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_hex_preserves_or_sets_alpha(self):
        self.assertEqual(parse_hex("#ABCDEF", 31), (171, 205, 239, 31))
        self.assertEqual(parse_hex("#ABCDEF80", 31), (171, 205, 239, 128))
        self.assertIsNone(parse_hex("#12345", 255))

    def test_picker_keeps_exact_color_if_unchanged(self):
        picker = ColorPicker((1, 2, 3, 4), [])
        picker._accept_color()
        self.assertEqual(picker.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(picker.current, (1, 2, 3, 4))

    def test_recent_color_can_be_deleted_without_changing_current_color(self):
        current = (1, 2, 3, 4)
        picker = ColorPicker(current, ["#AABBCCFF", "#11223380"])
        self.assertEqual(len(picker.recent_delete_buttons), 2)

        picker.recent_delete_buttons[0].click()

        self.assertEqual(picker.recent_colors, ["#11223380"])
        self.assertEqual(picker.current, current)
        self.assertEqual(len(picker.recent_delete_buttons), 1)

    def test_preview_text_contrasts_with_opaque_and_transparent_colors(self):
        picker = ColorPicker((0, 0, 0, 255), [])
        picker.show()
        self.app.processEvents()
        for color, expected in (((0, 0, 0, 255), "white"),
                                ((255, 255, 255, 255), "black")):
            picker._set_color(color)
            self.app.processEvents()
            self.assertEqual(picker.preview.palette().color(QPalette.ColorRole.WindowText), QColor(expected))

        for backdrop, expected in (("#202020", "white"), ("#F4F4F4", "black")):
            palette = picker.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor(backdrop))
            picker.setPalette(palette)
            picker._set_color((255, 255, 255, 0))
            self.app.processEvents()
            self.assertEqual(picker.preview.palette().color(QPalette.ColorRole.WindowText), QColor(expected))
        picker.close()


if __name__ == "__main__":
    unittest.main()
