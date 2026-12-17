

from qt_helpers import qt_app
from PySide6.QtWidgets import QDialog

from fivegraft.color_picker import ColorPicker, parse_hex


class TestColorPicker:
    @classmethod
    def setup_class(cls):
        cls.app = qt_app()

    def test_hex_preserves_or_sets_alpha(self):
        assert parse_hex("#ABCDEF", 31) == (171, 205, 239, 31)
        assert parse_hex("#ABCDEF80", 31) == (171, 205, 239, 128)
        assert parse_hex("#12345", 255) is None

    def test_picker_keeps_exact_color_if_unchanged(self):
        picker = ColorPicker((1, 2, 3, 4), [])
        picker._accept_color()
        assert picker.result() == QDialog.DialogCode.Accepted
        assert picker.current == (1, 2, 3, 4)

    def test_recent_color_can_be_deleted_without_changing_current_color(self):
        current = (1, 2, 3, 4)
        picker = ColorPicker(current, ["#AABBCCFF", "#11223380"])
        assert len(picker.recent_delete_buttons) == 2

        picker.recent_delete_buttons[0].click()

        assert picker.recent_colors == ["#11223380"]
        assert picker.current == current
        assert len(picker.recent_delete_buttons) == 1
