"""Shared block geometry, colors, painting, and vocabulary labels."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPalette, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication

from .resources import accent_asset_pixmap, paint_asset_icon
from .appearance import color_from_hex
from .code import MOTION_KINDS
from .block_registry import BLOCKS, REPORTERS


MIME_BLOCK = "application/x-fivegraft-block"
BLOCK_HEIGHT = 26
CONTROL_FOOTER_HEIGHT = 16
HAT_RISE = 16
HAT_HEIGHT = BLOCK_HEIGHT + HAT_RISE
INPUT_HEIGHT = 22
BLOCK_PADDING = 10
CONTENT_GAP = 8
SOUND_ICON_WIDTH = 18
SOUND_ICON_HEIGHT = 16
SOUND_ICON_GAP = 5
ANIMATION_ICON_WIDTH = 15
ANIMATION_ICON_HEIGHT = 15
ANIMATION_ICON_GAP = 5
CLOUD_ICON_WIDTH = 18
CLOUD_ICON_HEIGHT = 12
CLOUD_ICON_GAP = 5
VARIABLE_ICON_WIDTH = 22
VARIABLE_ICON_HEIGHT = 14
VARIABLE_ICON_GAP = 5
CODE_ZOOM_LEVELS = (.25, .5, .75, 1, 1.25, 1.5, 2, 3, 4)
LABELS = {"set_x": "set x to", "set_y": "set y to",
          "change_x": "change x by", "change_y": "change y by",
          "event": "when", "wait": "wait",
          "switch_costume": "costume"}
LABELS.update({k: d.label for k, d in BLOCKS.items()})
TICK_HELP = ("Absolute, zero-based timeline tick: 120 ticks per second. "
             "The End bar sets project length. Waits delay only their own stack.")


def category(kind):
    if kind.startswith(("custom:", "arg:")):
        return "Custom"
    return BLOCKS[kind].category


def category_color(name, theme):
    return color_from_hex(theme.block_colors[name])


def block_font():
    font = QFont(QApplication.font())
    font.setBold(True)
    return font


def sound_block_pixmap(color):
    return accent_asset_pixmap('Sound.png', QColor(color), QSize(SOUND_ICON_WIDTH, SOUND_ICON_HEIGHT))


def paint_sound_icon(painter, rect, color):
    paint_asset_icon(painter, rect, 'Sound.png', color, 'S')


def animation_block_pixmap(color):
    return accent_asset_pixmap('Animation.png', QColor(color), QSize(ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT))


def paint_animation_icon(painter, rect, color):
    paint_asset_icon(painter, rect, 'Animation.png', color, 'A')


def cloud_block_pixmap(color):
    return accent_asset_pixmap('Cloud.png', QColor(color), QSize(CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT))


def paint_cloud_icon(painter, rect, color):
    paint_asset_icon(painter, rect, 'Cloud.png', color, 'G')


def variable_block_pixmap(color, temporary=False):
    return accent_asset_pixmap("Temp Variable.png" if temporary else "Variable.png", QColor(color), QSize(VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT))


def paint_variable_icon(painter, rect, color, temporary=False):
    paint_asset_icon(painter, rect, "Temp Variable.png" if temporary else "Variable.png", color, "T" if temporary else "V")


def input_palette(control):
    palette = QApplication.palette()
    color = category_color(control.block_category, control.editor.window.theme)
    background = QColor(*(round(channel * .82 + 255 * .18)
                          for channel in (color.red(), color.green(), color.blue())))
    foreground = control.editor.window.theme.block_text
    for role in (QPalette.ColorRole.Base, QPalette.ColorRole.Button):
        palette.setColor(role, background)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(role, foreground)
    palette.setColor(QPalette.ColorRole.Mid, color.darker(130))
    return palette


def block_menu_palette(control):
    palette = input_palette(control)
    selected = category_color(control.block_category, control.editor.window.theme)
    palette.setColor(QPalette.ColorRole.Highlight, selected)
    palette.setColor(QPalette.ColorRole.HighlightedText,
                     control.editor.window.theme.block_text)
    return palette


def text_width(text, font):
    metrics = QFontMetricsF(font)
    return math.ceil(max(max(metrics.horizontalAdvance(line), metrics.boundingRect(line).width())
                         for line in text.split("\n")))


def block_width(content_width, hat=False):
    # Only hats need extra width for their raised arch (ending at x=78).
    return max(88 if hat else 0, content_width + 2 * BLOCK_PADDING)


def socket_path(rect, boolean=False):
    path = QPainterPath()
    if boolean:
        tip = min(12, rect.height() / 2)
        path.moveTo(rect.left() + tip, rect.top())
        for point in (QPointF(rect.right() - tip, rect.top()),
                      QPointF(rect.right(), rect.center().y()),
                      QPointF(rect.right() - tip, rect.bottom()),
                      QPointF(rect.left() + tip, rect.bottom()),
                      QPointF(rect.left(), rect.center().y())):
            path.lineTo(point)
        path.closeSubpath()
    else:
        radius = rect.height() / 2
        path.addRoundedRect(rect, radius, radius)
    return path


def paint_input_background(control, boolean=False):
    palette = input_palette(control)
    painter = QPainter(control)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(palette.base())
    painter.setPen(QPen(palette.highlight().color() if control.hasFocus() else palette.mid().color(), 1))
    painter.drawPath(socket_path(QRectF(control.rect()).adjusted(0.5, 0.5, -0.5, -0.5), boolean))
    painter.end()


def block_path(width, hat=False, height=None):
    if height is None:
        height = HAT_HEIGHT if hat else BLOCK_HEIGHT
    path = QPainterPath()
    path.moveTo(0, HAT_RISE if hat else 0)
    if hat:
        path.cubicTo(12, -3, 62, -3, 78, HAT_RISE)
        path.lineTo(width, HAT_RISE)
    else:
        path.lineTo(width, 0)
    path.lineTo(width, height)
    path.lineTo(0, height)
    path.closeSubpath()
    return path


def tooltip(kind):
    if kind == "event":
        return "Start this stack at a selected timeline tick or when its selected broadcast is sent."
    if kind == "wait":
        return BLOCKS[kind].help
    if kind not in (*MOTION_KINDS, "switch_costume"):
        return BLOCKS[kind].help or ("Read an evaluated value at this point in execution." if kind in REPORTERS else
                                   "Nested bodies run in order. Each loop iteration yields at least one tick. The End bar sets project length.")
    if kind == "switch_costume":
        return "Select a named costume, or Next/Previous in browser order with wraparound. Switching does not show a hidden sprite."
    direction = "rightward" if kind.endswith("x") else "downward"
    action = ("Assign an absolute stage coordinate." if kind.startswith("set") else
              "Add this signed amount to the currently evaluated coordinate.")
    return f"{action} Coordinates use the sprite's top-left corner and increase {direction}."

