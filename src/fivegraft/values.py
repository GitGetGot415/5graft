"""Explicit finite animation values; no implicit Python truthiness/coercion."""

import math
from dataclasses import dataclass, field

MAX_TEXT = 1_048_576
MAX_LIST = 10_000
MAX_DEFINITIONS = 256


def value(v):
    if type(v) not in (int, float, str, bool):
        raise ValueError("Expected a finite number, text, or Boolean")
    if type(v) in (int, float):
        try:
            finite = math.isfinite(v)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError("Numbers must be finite")
    if isinstance(v, str) and len(v.encode("utf-8")) > MAX_TEXT:
        raise ValueError("Text exceeds 1 MiB")
    return v


def number(v):
    value(v)
    if type(v) is bool:
        return int(v)
    if isinstance(v, str):
        try:
            v = float(v.strip())
        except ValueError:
            raise ValueError("Text is not a number") from None
    return value(v)


def boolean(v):
    if type(v) is not bool:
        raise ValueError("Condition must be Boolean")
    return v


def whole(v, label="Count", minimum=None, maximum=None):
    n = number(v)
    if n != math.floor(n) or minimum is not None and n < minimum or maximum is not None and n > maximum:
        raise ValueError(f"{label} must be a finite integer" + (f" from {minimum} to {maximum}" if minimum is not None else ""))
    return int(n)


def rounded(v):
    n = number(v)
    return math.floor(n + 0.5) if n >= 0 else math.ceil(n - 0.5)


def comparable(a, b):
    # Numeric text compares numerically; otherwise compare exact, case-sensitive text.
    try:
        return number(a), number(b)
    except ValueError:
        return text(a), text(b)


def text(v):
    return "true" if v is True else "false" if v is False else str(v)


def equal(a, b):
    a, b = comparable(a, b)
    return a == b


@dataclass
class DataDefinition:
    id: str
    name: str
    kind: str = "variable"
    initial: object = 0

    def payload(self):
        return dict(id=self.id, name=self.name, kind=self.kind, initial=self.initial)


def validate_definitions(definitions, *, messages=False):
    from .code import ID_PATTERN
    if type(definitions) is not list or len(definitions) > MAX_DEFINITIONS:
        raise ValueError("Too many data definitions (maximum 256 per scope)")
    ids = set()
    for d in definitions:
        if not isinstance(d, DataDefinition) or not isinstance(d.id, str) or not ID_PATTERN.fullmatch(d.id) or d.id in ids:
            raise ValueError("Invalid or duplicate data definition ID")
        ids.add(d.id)
        if not isinstance(d.name, str) or not d.name.strip() or len(d.name) > 255:
            raise ValueError("Definition name must contain 1–255 characters")
        if d.kind == "list":
            if type(d.initial) is not list or len(d.initial) > MAX_LIST:
                raise ValueError("List exceeds 10000 items")
            for item in d.initial:
                value(item)
        elif d.kind == "variable":
            value(d.initial)
        elif d.kind != "message" or not messages or d.initial != "":
            raise ValueError("Invalid definition kind")
    validate_storage({d.id: d.initial for d in definitions})


def validate_storage(data):
    size = 0
    for v in data.values():
        items = v if isinstance(v, list) else [v]
        if len(items) > MAX_LIST:
            raise ValueError("List exceeds 10000 items")
        for item in items:
            value(item)
            size += len(item.encode("utf-8")) if isinstance(item, str) else 8
    if size > MAX_TEXT * 2:
        raise ValueError("Runtime data exceeds 2 MiB")


def definitions_from_payload(data, *, messages=False):
    if type(data) is not list or len(data) > MAX_DEFINITIONS:
        raise ValueError("Invalid data definitions")
    result = []
    for d in data:
        if type(d) is not dict or set(d) != {"id", "name", "kind", "initial"}:
            raise ValueError("Invalid definition fields")
        result.append(DataDefinition(**d))
    validate_definitions(result, messages=messages)
    return result
