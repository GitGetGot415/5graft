"""Explicit graft fixtures for tests that need visible sprites."""

from fivegraft.code import CodeStack, CostumeCommand, EventHat, Program, WaitCommand, VisibilityCommand, MotionCommand, new_id, make_block


def script_costumes(sprite, lengths=None, *, start=0, hide=False):
    lengths = lengths if lengths is not None else [10] * sprite.costume_count
    x, y = sprite.x, sprite.y
    commands = []
    for costume, length in zip(sprite.costumes, lengths):
        commands += [CostumeCommand(new_id(), costume.id), WaitCommand(new_id(), length)]
    if hide:
        commands.append(VisibilityCommand(new_id(), "hide"))
    stack = CodeStack(new_id(), event=EventHat(new_id(), start), commands=commands)
    appearance = CodeStack(new_id(), event=EventHat(new_id(), start), commands=[VisibilityCommand(new_id(), "show")])
    if x or y:
        appearance.commands[:0] = [MotionCommand(new_id(), "set_x", x), MotionCommand(new_id(), "set_y", y)]
    sprite.program = Program([stack, appearance], [appearance.id, stack.id])
    return sprite.program


def script_sound(project, clip, *, start=0, sprite=None):
    sprite = sprite or project.active_track.sprite
    project.add_sound(sprite, clip)
    stack = CodeStack(new_id(), event=EventHat(new_id(), start),
                      commands=[make_block("start_sound", sound_id=clip.id)])
    sprite.program.stacks.append(stack)
    sprite.program.execution_order.append(stack.id)
    return clip
