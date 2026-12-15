"""Explicit finite animation values; no implicit Python truthiness/coercion."""

import math

MAX_TEXT = 1_048_576
MAX_NAME_LENGTH = 255


def size_text(size: int) -> str:
    """Describe a byte limit such as 64 MiB or 4 GiB."""
    return f"{size // 2**30} GiB" if size >= 2**30 and size % 2**30 == 0 else f"{size // 2**20} MiB"


def check_name(value, label, *, strip=True):
    """Return a name of 1–255 characters, stripped unless strip is False."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must contain 1–{MAX_NAME_LENGTH} characters")
    if strip:
        value = value.strip()
    if len(value) > MAX_NAME_LENGTH:
        raise ValueError(f"{label} must contain 1–{MAX_NAME_LENGTH} characters")
    return value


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
        raise ValueError(f"Text exceeds {size_text(MAX_TEXT)}")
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


def join_text(inputs):
    parts, size = [], 0
    for item in inputs:
        part = text(item)
        size += len(part.encode("utf-8"))
        if size > MAX_TEXT:
            raise ValueError(f"Text exceeds {size_text(MAX_TEXT)}")
        parts.append(part)
    return "".join(parts)


def replace_text(source, search, replacement, mode):
    if not search:
        return source
    count = source.count(search) if mode == "all" else int(search in source)
    size = len(source.encode("utf-8")) + count * (len(replacement.encode("utf-8")) - len(search.encode("utf-8")))
    if size > MAX_TEXT:
        raise ValueError(f"Text exceeds {size_text(MAX_TEXT)}")
    if mode == "last" and count:
        position = source.rfind(search)
        return source[:position] + replacement + source[position + len(search):]
    return source.replace(search, replacement, count)


def text_item(source, index, separator):
    if index < 1 or index > len(source) + 1:
        return ""
    if not separator:
        return source[index - 1:index]
    parts = source.split(separator, index)
    return parts[index - 1] if index <= len(parts) else ""


def text_test(v, kind):
    if kind == "text":
        return isinstance(v, str)
    if kind == "number":
        if type(v) is bool:
            return False
        try:
            number(v)
            return True
        except ValueError:
            return False
    return text(v).isupper() if kind == "uppercase" else text(v).islower()


def equal(a, b):
    a, b = comparable(a, b)
    return a == b
