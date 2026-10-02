"""Sprite-scoped custom definitions, references, and project-wide deletion."""

from copy import deepcopy

from .block_registry import BLOCKS, Input
from .code import (Block, CodeStack, CustomHat, block_input_specs, new_id, node_inputs,
                   set_input, validate_socket, walk_nodes)

CALL_KINDS = ("custom_call", "custom_reporter")
ARGUMENT_KINDS = ("custom_argument", "custom_boolean")


def reset_choice(node, spec, sprite):
    """Restore a literal dropdown and return any newly unused reporters."""
    default = sprite.active_costume_id if spec.type == "costume" else spec.default
    set_input(node, spec.name, deepcopy(default))
    unused = []
    if spec.name == "_selector":
        node.inputs.pop(spec.name)
        allowed = {item.name for item in block_input_specs(node)}
        for name in set(node.inputs) - allowed:
            child = node.inputs.pop(name)
            if isinstance(child, Block):
                unused.append(child)
    return unused


def definitions(project):
    return {stack.event.id: (track.sprite.id, stack)
            for track in project.visual_tracks for stack in track.sprite.program.stacks
            if isinstance(stack.event, CustomHat)}


def available_definitions(project, sprite_id):
    return {ref: stack for ref, (owner, stack) in definitions(project).items()
            if owner == sprite_id or stack.event.global_scope}


def returns_value(stack):
    return any(node.kind == "return" for node in walk_nodes(stack.commands))


def return_types(catalog):
    """Infer Boolean outputs, leaving mixed or unknown outputs as general values."""
    outputs = {ref: [node.inputs["value"] for node in walk_nodes(stack.commands)
                     if node.kind == "return"] for ref, (_, stack) in catalog.items()}
    results = {ref: "value" if values else None for ref, values in outputs.items()}

    def is_boolean(output):
        if isinstance(output, bool):
            return True
        if not isinstance(output, Block):
            return False
        if output.kind == "custom_reporter":
            return results.get(output.inputs["definition"]) == "boolean"
        return BLOCKS[output.kind].result == "boolean"

    # Propagate through calls without recursing into cyclic definitions.
    while True:
        changed = False
        for ref, values in outputs.items():
            if results[ref] == "value" and all(is_boolean(v) for v in values):
                results[ref] = "boolean"
                changed = True
        if not changed:
            return results


def signature(hat):
    return " ".join(part["text"] if part["kind"] == "label" else f"[{part['text']}]" for part in hat.parts)


def argument_specs(hat):
    return tuple(Input("arg_" + p["id"], "boolean" if p["kind"] == "boolean" else "value",
                       False if p["kind"] == "boolean" else 0)
                 for p in hat.parts if p["kind"] != "label")


def make_call(stack):
    return Block(new_id(), "custom_reporter" if returns_value(stack) else "custom_call",
                 {"definition": stack.event.id, **{spec.name: spec.default for spec in argument_specs(stack.event)}})


def normalize_calls(project):
    """Keep call signatures and shapes in step with editable definitions."""
    catalog = definitions(project)
    if not catalog:
        return
    for track in project.visual_tracks:
        program = track.sprite.program
        detached = []

        def detach(node, stack):
            fresh = CodeStack(new_id(), min(100_000, stack.x + 220),
                              min(100_000, stack.y + 60 * len(detached)), commands=[node])
            detached.append(fresh)

        def rewrite(node, stack):
            if node.kind in CALL_KINDS:
                target = catalog.get(node.inputs["definition"])
                if target is None:
                    return node
                specs = argument_specs(target[1].event)
                wanted = {spec.name for spec in specs}
                for key, child in node.inputs.items():
                    if key.startswith("arg_") and key not in wanted and isinstance(child, Block):
                        detach(child, stack)
                node.inputs = {"definition": target[1].event.id,
                               **{spec.name: node.inputs.get(spec.name, deepcopy(spec.default)) for spec in specs}}
                node.kind = "custom_reporter" if returns_value(target[1]) else "custom_call"
            else:
                specs = block_input_specs(node)
            for spec in specs:
                child = node_inputs(node).get(spec.name)
                if isinstance(child, Block):
                    rewrite(child, stack)
                    if child.kind == "custom_call":
                        for unused in reset_choice(node, spec, track.sprite):
                            detach(unused, stack)
                        detach(child, stack)
            for name, body in getattr(node, "bodies", {}).items():
                node.bodies[name] = rewrite_list(body, stack, attached=True)
            return node

        def rewrite_list(nodes, stack, *, attached):
            kept = []
            for node in nodes:
                rewrite(node, stack)
                if node.kind == "custom_reporter" and (attached or len(nodes) > 1):
                    detach(node, stack)
                else:
                    kept.append(node)
            return kept

        for stack in list(program.stacks):
            for spec in BLOCKS["event"].inputs:
                child = node_inputs(stack.event).get(spec.name)
                if isinstance(child, Block):
                    rewrite(child, stack)
                    if child.kind == "custom_call":
                        set_input(stack.event, spec.name, deepcopy(spec.default))
                        detach(child, stack)
            stack.commands = rewrite_list(stack.commands, stack, attached=stack.event is not None)
            if stack.event is None and not stack.commands:
                program.stacks.remove(stack)
                program.execution_order.remove(stack.id)
        program.stacks.extend(detached)
        program.execution_order.extend(stack.id for stack in detached)


def validate_custom_blocks(project):
    catalog = definitions(project)
    for track in project.visual_tracks:
        sid = track.sprite.id
        for stack in track.sprite.program.stacks:
            for node in walk_nodes([child for child in node_inputs(stack.event).values() if isinstance(child, Block)]
                                   + stack.commands):
                if node.kind == "return" and stack.event is not None and not isinstance(stack.event, CustomHat):
                    raise ValueError("Return belongs in a custom block definition")
                if node.kind not in (*CALL_KINDS, *ARGUMENT_KINDS):
                    continue
                ref = node.inputs["definition"]
                if ref not in catalog:
                    raise ValueError("Custom block references a missing definition")
                owner, definition = catalog[ref]
                if owner != sid and not definition.event.global_scope:
                    raise ValueError("This custom block is local to another sprite")
                if node.kind in CALL_KINDS:
                    specs = argument_specs(definition.event)
                    if set(node.inputs) != {"definition", *(spec.name for spec in specs)}:
                        raise ValueError("Custom block arguments do not match its definition")
                    for spec in specs:
                        validate_socket(node.inputs[spec.name], spec.type)
                    if node.kind == "custom_reporter" and not returns_value(definition):
                        raise ValueError("A custom reporter needs a return block")
                else:
                    part = next((p for p in definition.event.parts if p["id"] == node.inputs["parameter"]), None)
                    if part is None or part["kind"] == "label":
                        raise ValueError("Custom input references a missing parameter")
                    if (node.kind == "custom_boolean") != (part["kind"] == "boolean"):
                        raise ValueError("Custom input has the wrong type")
                    if stack.event is not None and stack.event.id != ref:
                        raise ValueError("Custom inputs belong in their own definition")


def uses(project, ref):
    found = [(track.sprite.id, node.id) for track in project.visual_tracks
             for node in track.sprite.program.nodes()
             if node.kind in CALL_KINDS and node.inputs["definition"] == ref]
    return len(found), len({sid for sid, _ in found})


def delete_definition(project, ref, *, parameters=None):
    """Remove the definition and every call/parameter reference in one project edit."""
    catalog = definitions(project)

    def remove(nodes):
        kept = []
        for node in nodes:
            if (node.kind in (*CALL_KINDS, *ARGUMENT_KINDS) and node.inputs["definition"] == ref and
                    (parameters is None or node.kind in ARGUMENT_KINDS and node.inputs["parameter"] in parameters)):
                continue
            specs = (argument_specs(catalog[node.inputs["definition"]][1].event)
                     if node.kind in CALL_KINDS else block_input_specs(node))
            for spec in specs:
                child = node_inputs(node).get(spec.name)
                if isinstance(child, Block):
                    remaining = remove([child])
                    if remaining:
                        set_input(node, spec.name, remaining[0])
                    else:
                        for unused in reset_choice(node, spec, track.sprite):
                            detached.append(CodeStack(new_id(), commands=remove([unused])))
            for name, body in getattr(node, "bodies", {}).items():
                node.bodies[name] = remove(body)
            kept.append(node)
        return kept

    for track in project.visual_tracks:
        program = track.sprite.program
        detached = []
        for stack in list(program.stacks):
            if parameters is None and stack.event is not None and stack.event.id == ref:
                program.stacks.remove(stack)
                program.execution_order.remove(stack.id)
                continue
            stack.commands = remove(stack.commands)
            for spec in BLOCKS["event"].inputs:
                child = node_inputs(stack.event).get(spec.name)
                if isinstance(child, Block):
                    remaining = remove([child])
                    set_input(stack.event, spec.name, remaining[0] if remaining else deepcopy(spec.default))
            if stack.event is None and not stack.commands:
                program.stacks.remove(stack)
                program.execution_order.remove(stack.id)
        for stack in detached:
            if stack.commands:
                program.stacks.append(stack)
                program.execution_order.append(stack.id)
