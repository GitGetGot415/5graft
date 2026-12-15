"""Explicit Code fixtures for tests that need timed costumes and sounds."""

from fivegraft.code import CodeStack, EventHat, Program, Block, evaluate_sprite, new_id, make_block
from fivegraft.graphics import render_graphics
from fivegraft.model import PixelDocument


def script(*commands, tick=0, mode=None, broadcast="", x=30, y=30):
    """One stack under a when hat: at a tick, or on receiving broadcast."""
    mode = mode or ("receive" if broadcast else "tick")
    return CodeStack(new_id(), x, y, EventHat(new_id(), tick, mode, broadcast), list(commands))


def program(*stacks):
    return Program(list(stacks), [stack.id for stack in stacks])


def install(sprite, *stacks):
    """Replace a sprite's code with these stacks, run in the given order."""
    sprite.program = program(*stacks)


def add_stack(sprite, *commands, tick=0):
    """Append one more stack to a sprite's existing code."""
    stack = script(*commands, tick=tick)
    sprite.program.stacks.append(stack)
    sprite.program.execution_order.append(stack.id)
    return stack


def script_costumes(sprite, lengths=None, *, start=0, hide=False):
    lengths = lengths if lengths is not None else [10] * sprite.costume_count
    x, y = sprite.x, sprite.y
    commands = []
    for costume, length in zip(sprite.costumes, lengths):
        commands += [Block(new_id(), "switch_costume", {"costume_id": costume.id}), Block(new_id(), "wait", {"ticks": length})]
    if hide:
        commands.append(Block(new_id(), "graphics", {"mode": "hide", "effect": "color", "value": 0}))
    stack = CodeStack(new_id(), event=EventHat(new_id(), start), commands=commands)
    appearance = CodeStack(new_id(), event=EventHat(new_id(), start), commands=[Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0})])
    if x or y:
        appearance.commands[:0] = [Block(new_id(), "set_x", {"value": x}), Block(new_id(), "set_y", {"value": y})]
    sprite.program = Program([stack, appearance], [appearance.id, stack.id])
    return sprite.program


def script_sound(project, clip, *, start=0, sprite=None):
    sprite = sprite or project.active_track.sprite
    project.add_sound(sprite, clip)
    stack = CodeStack(new_id(), event=EventHat(new_id(), start),
                      commands=[make_block("sound", sound_id=clip.id)])
    sprite.program.stacks.append(stack)
    sprite.program.execution_order.append(stack.id)
    return clip


def render_local(sprite, tick):
    """Render one sprite by itself, at its local origin."""
    state = evaluate_sprite(sprite, tick)
    if not state.visible or state.costume_id is None:
        return PixelDocument(sprite.width, sprite.height)
    costume = next(c for c in sprite.costumes if c.id == state.costume_id)
    return render_graphics(costume.drawing, state)


def evaluate_position(sprite, tick):
    state = evaluate_sprite(sprite, tick)
    return state.x, state.y


def block_icon_pixmap(name, color):
    """The recolored asset a block icon paints, at its block size."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor
    from fivegraft.block_style import BLOCK_ICONS
    from fivegraft.resources import accent_asset_pixmap
    icon = BLOCK_ICONS[name]
    return accent_asset_pixmap(icon.asset, QColor(color), QSize(icon.width, icon.height))
