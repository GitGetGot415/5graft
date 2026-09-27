import math

import pytest

from fivegraft.easing import GLIDE_CURVES, EASING_DIRECTIONS, eased_progress


@pytest.mark.parametrize("curve", GLIDE_CURVES)
@pytest.mark.parametrize("direction", EASING_DIRECTIONS)
def test_endpoints_and_finite_samples(curve, direction):
    assert eased_progress(0, curve, direction) == 0
    assert eased_progress(1, curve, direction) == 1
    assert all(math.isfinite(eased_progress(i / 1000, curve, direction)) for i in range(1001))
    if direction == "in out":
        assert eased_progress(0.5, curve, direction) == pytest.approx(0.5)
        assert eased_progress(0.25, curve, direction) + eased_progress(0.75, curve, direction) == pytest.approx(1)


@pytest.mark.parametrize("curve, expected", [
    ("linear", 0.25), ("sine", 0.07612046748871326), ("quad", 0.0625),
    ("cubic", 0.015625), ("quart", 0.00390625), ("quint", 0.0009765625),
    ("expo", 0.005524271728019903), ("circ", 0.031754163448145745),
    ("back", -0.0641365625), ("elastic", -0.005524271728019903), ("bounce", 0.02734375),
])
def test_quarter_progress_reference_values(curve, expected):
    assert eased_progress(0.25, curve, "in") == pytest.approx(expected)
    assert eased_progress(0.75, curve, "out") == pytest.approx(1 - expected)


def test_overshoot_and_bounce_are_not_clipped_or_flattened():
    for curve in ("back", "elastic"):
        assert eased_progress(0.25, curve, "in") < 0
        assert eased_progress(0.75, curve, "out") > 1
    assert eased_progress(0.4, "bounce", "out") > eased_progress(0.5, "bounce", "out")


@pytest.mark.parametrize("curve, direction", [("unknown", "in"), ("sine", "unknown")])
def test_unknown_options_are_rejected(curve, direction):
    with pytest.raises(ValueError, match="Unknown glide"):
        eased_progress(0.5, curve, direction)
