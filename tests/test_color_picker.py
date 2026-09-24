import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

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


if __name__ == "__main__":
    unittest.main()
