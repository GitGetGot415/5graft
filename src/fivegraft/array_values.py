"""JSON-text array reporters using 5graft's finite scalar values."""

import json

from .values import MAX_TEXT, text, value, whole, size_text


def _invalid_constant(token):
    raise ValueError("JSON numbers must be finite")


def _parse(source):
    try:
        parsed = json.loads(source, parse_constant=_invalid_constant)
        pending = [parsed]
        while pending:
            item = pending.pop()
            if isinstance(item, list):
                pending.extend(item)
            elif isinstance(item, dict):
                pending.extend(item.keys())
                pending.extend(item.values())
            elif item is not None:
                value(item)
        return parsed
    except (ValueError, RecursionError, OverflowError, UnicodeError) as error:
        raise ValueError("Expected valid JSON with finite numbers and valid text") from error


def _array(source):
    result = _parse(text(source))
    if not isinstance(result, list):
        raise ValueError("Expected a JSON array, such as [1,2,3]")
    return result


def _item(item):
    # Array/object text can be inserted as a nested value. Other text stays text.
    if isinstance(item, str):
        source = item.strip()
        if source.startswith(("[", "{")) and source.endswith(("]", "}")):
            try:
                return _parse(source)
            except ValueError:
                pass
    return item


def _json(item):
    parts, size = [], 0
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    try:
        for part in encoder.iterencode(item):
            size += len(part.encode("utf-8"))
            if size > MAX_TEXT:
                raise ValueError(f"Text exceeds {size_text(MAX_TEXT)}")
            parts.append(part)
    except (RecursionError, OverflowError, UnicodeError) as error:
        raise ValueError("Array cannot be represented as JSON text") from error
    return "".join(parts)


def _same(a, b):
    # Match the extension's strict scalar equality, including Boolean/number separation.
    if isinstance(a, (list, dict)) or isinstance(b, (list, dict)):
        return False
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    return type(a) is type(b) and a == b


def _splice_index(position, length):
    offset = position - 1
    return max(0, length + offset) if offset < 0 else min(offset, length)


def array_reporter(kind, inputs):
    """Return a scalar or JSON text; mutations always operate on a fresh parsed array."""
    if kind == "array_from_text":
        return _json(list(text(inputs["text"])))
    if kind == "array_create":
        source, delimiter = text(inputs["text"]), text(inputs["delimiter"])
        return _json(source.split(delimiter) if delimiter else list(source))

    array = _array(inputs["array"])
    if kind == "array_length":
        return len(array)
    if kind == "array_item":
        index = whole(inputs["index"], "Item position")
        offset = index - 1 if index > 0 else len(array) + index
        if index == 0 or not 0 <= offset < len(array):
            return ""
        item = array[offset]
        return _json(item) if isinstance(item, (list, dict)) else "" if item is None else value(item)
    if kind == "array_items":
        start = whole(inputs["start"], "First position")
        end = whole(inputs["end"], "Last position")
        return _json(array[start - 1:end])
    if kind in ("array_insert", "array_replace", "array_delete"):
        index = whole(inputs["index"], "Item position")
        if kind == "array_insert":
            array.insert(_splice_index(index, len(array)), _item(inputs["item"]))
        elif kind == "array_delete":
            offset = _splice_index(index, len(array))
            if offset < len(array):
                del array[offset]
        elif index > 0:
            # Extending a sparse array fills its missing entries with JSON null.
            missing = max(0, index - len(array))
            if missing * 5 > MAX_TEXT:
                raise ValueError(f"Text exceeds {size_text(MAX_TEXT)}")
            array.extend([None] * missing)
            array[index - 1] = _item(inputs["item"])
    elif kind in ("array_delete_all", "array_index"):
        item = _item(inputs["item"])
        if kind == "array_index":
            return next((index for index, candidate in enumerate(array, 1) if _same(candidate, item)), 0)
        array = [candidate for candidate in array if not _same(candidate, item)]
    elif kind == "array_reverse":
        array.reverse()
    elif kind == "array_flat":
        depth = max(0, whole(inputs["depth"], "Flatten depth"))
        flattened, pending = [], [(iter(array), depth)]
        while pending:
            iterator, remaining = pending[-1]
            try:
                item = next(iterator)
            except StopIteration:
                pending.pop()
                continue
            if isinstance(item, list) and remaining:
                pending.append((iter(item), remaining - 1))
            else:
                flattened.append(item)
        array = flattened
    elif kind == "array_concat":
        array.extend(_array(inputs["other"]))
    else:
        raise ValueError("Unknown array reporter")
    return _json(array)
