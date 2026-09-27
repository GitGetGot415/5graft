"""Explicit finite animation values; no implicit Python truthiness/coercion."""

import math

MAX_TEXT = 1_048_576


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
