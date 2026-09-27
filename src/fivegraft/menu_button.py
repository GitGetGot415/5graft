"""Dropdown buttons whose labels retain the interface font on native styles."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPalette
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionButton, QStylePainter


class MenuButton(QPushButton):
    def setMenu(self, menu):
        super().setMenu(menu)
        self._style_menu()
        menu.aboutToShow.connect(self._style_menu)

    def _style_menu(self):
        palette = QApplication.palette()
        # These text menus do not need the native style's wide icon gutter.
        # Resolve theme colors on opening to avoid stale stylesheet palettes.
        self.menu().setStyleSheet(
            f"QMenu {{ background: {palette.base().color().name()}; "
            f"color: {palette.text().color().name()}; "
            f"border: 1px solid {palette.mid().color().name()}; }}"
            "QMenu::item { padding: 4px 8px; background: transparent; }"
            f"QMenu::item:selected {{ background: {palette.highlight().color().name()}; "
            f"color: {palette.highlightedText().color().name()}; }}"
            f"QMenu::item:disabled {{ color: {palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name()}; }}")

    def paintEvent(self, event):
        if self.menu() is None:
            super().paintEvent(event)
            return

        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        chrome = QStyleOptionButton(option)
        chrome.text = ""
        chrome.icon = QIcon()
        # Qt 6.8's Windows 11 style leaves its arrow font on the painter.
        # Paint the native button and arrow separately from the text and icon.
        painter.save()
        painter.drawControl(QStyle.ControlElement.CE_PushButton, chrome)
        painter.restore()

        option.rect = self.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)
        indicator = self.style().pixelMetric(QStyle.PixelMetric.PM_MenuButtonIndicator, option, self)
        if option.direction == Qt.LayoutDirection.RightToLeft:
            option.rect.adjust(indicator, 0, 0, 0)
        else:
            option.rect.adjust(0, 0, -indicator, 0)
        option.features &= ~QStyleOptionButton.ButtonFeature.HasMenu
        painter.setFont(self.font())
        painter.drawControl(QStyle.ControlElement.CE_PushButtonLabel, option)
