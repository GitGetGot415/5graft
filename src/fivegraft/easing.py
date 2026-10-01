"""Finite tween progress using the standard easing families, independent of Qt.

Curve reference: https://easings.net/
"""

import math

TWEEN_CURVES = ("linear", "sine", "quad", "cubic", "quart", "quint", "expo", "circ", "back", "elastic", "bounce")
EASING_DIRECTIONS = ("in", "out", "in out")


def _bounce_out(t):
    for boundary, center, height in ((1, 0, 0), (2, 1.5, 0.75),
                                     (2.5, 2.25, 0.9375), (float("inf"), 2.625, 0.984375)):
        if t < boundary / 2.75:
            return 7.5625 * (t - center / 2.75) ** 2 + height


def _ease_in(t, curve, *, combined=False):
    if curve == "linear":
        return t
    if curve == "sine":
        return 1 - math.cos(t * math.pi / 2)
    if curve in ("quad", "cubic", "quart", "quint"):
        return t ** {"quad": 2, "cubic": 3, "quart": 4, "quint": 5}[curve]
    if curve == "expo":
        return 2 ** (10 * (t - 1))
    if curve == "circ":
        return 1 - math.sqrt(max(0, 1 - t * t))
    if curve == "back":
        overshoot = 1.70158 * (1.525 if combined else 1)
        return t * t * ((overshoot + 1) * t - overshoot)
    if curve == "elastic":
        period, phase = (4.5, 11.125) if combined else (3, 10.75)
        return -(2 ** (10 * (t - 1))) * math.sin((10 * t - phase) * 2 * math.pi / period)
    return 1 - _bounce_out(1 - t)


def eased_progress(progress, curve="linear", direction="in out"):
    """Return interpolation progress, retaining back/elastic overshoot.

    Endpoints are exact, including exponential and elastic curves.
    """
    if curve not in TWEEN_CURVES or direction not in EASING_DIRECTIONS:
        raise ValueError("Unknown tween curve or easing direction")
    if progress <= 0:
        return 0.0
    if progress >= 1:
        return 1.0
    if curve == "linear":
        return progress
    if direction == "in":
        return _ease_in(progress, curve)
    if direction == "out":
        return 1 - _ease_in(1 - progress, curve)
    if progress < 0.5:
        return _ease_in(2 * progress, curve, combined=True) / 2
    return 1 - _ease_in(2 * (1 - progress), curve, combined=True) / 2
