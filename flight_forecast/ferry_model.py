"""Frozen December 2026 model for the Tokyo to Hachijojima ferry.

The logistic regression predicts a missed arrival. The intercept correction
was estimated using predictions from prior months. Input times are in JST.
"""

import math
from collections.abc import Mapping
from itertools import permutations

# 371 arrivals from 2025-11-18 to 2026-11-29.
_INTERCEPT = -3.0779098974878676
_CALIBRATION = 0.8884348846199125
# Mean, scale, standardized coefficient, training minimum and maximum.
_FEATURES = {
    "miyake_m": (2.041078167115903, 0.8603596827184048, 0.7753004990718927, 0.78, 5.26),
    "mikura_m": (
        2.0660377358490565,
        0.909104703792367,
        0.10967180785181681,
        0.74,
        5.46,
    ),
    "hachijo_m": (
        2.044690026954178,
        0.9028858186342473,
        1.1530627804639726,
        0.84,
        7.44,
    ),
    "miyake_s": (
        7.639757412398922,
        1.4598684338378631,
        0.07620476171651101,
        5.15,
        13.9,
    ),
    "mikura_s": (7.5648247978436665, 1.4786152766761567, 0.865118612543487, 4.8, 13.65),
    "hachijo_s": (
        7.878167115902966,
        1.3794390766330915,
        -1.2459356474718575,
        5.35,
        13.4,
    ),
    "hachijo_msl_hpa": (
        1015.1218328840971,
        6.237378231803298,
        -1.1044404086180144,
        987.0,
        1029.6,
    ),
    "allmax": (2.3670619946091644, 1.0570368714662455, 2.008461424794627, 0.9, 8.86),
}

_GROUPS = {
    "波高": ("miyake_m", "mikura_m", "hachijo_m", "allmax"),
    "波周期": ("miyake_s", "mikura_s", "hachijo_s"),
    "海面気圧": ("hachijo_msl_hpa",),
}


def _sigmoid(x):
    """Avoid overflow for inputs well outside the training range."""
    if x >= 0:
        return 1 / (1 + math.exp(-x))
    value = math.exp(x)
    return value / (1 + value)


def _score_parts(start, terms):
    # Average the change in score across all six orders. The maximum
    # moves with the wave heights so the combinations remain consistent.
    weights = {
        group: sum(terms[name] for name in names) for group, names in _GROUPS.items()
    }
    parts = dict.fromkeys(weights, 0.0)
    for order in permutations(weights):
        current = start
        for group in order:
            following = current + weights[group]
            parts[group] += 100 * (_sigmoid(-following) - _sigmoid(-current)) / 6
            current = following
    return parts


def score_trip(row: Mapping[str, float]) -> dict:
    """Calculate raw cancellation risk, range flags and score contributions.

    allmax must use Miyake (5, 14), Mikura (6, 13) and Hachijo (9) only.
    Oshima and Niijima are used for alerts separately. The caller decides
    whether to show a score when outside the training range.
    """
    terms = {}
    outside = []
    for key, (mean, scale, weight, lower, upper) in _FEATURES.items():
        value = row.get(key)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError(f"Missing or invalid ferry model input: {key}")
        if not lower <= value <= upper:
            outside.append(key)
        terms[key] = (value - mean) / scale * weight

    start = _INTERCEPT + _CALIBRATION
    return {
        "risk": _sigmoid(start + sum(terms.values())),
        "extrapolate": bool(outside),
        "outside": outside,
        "bounds": {k: [p[3], p[4]] for k, p in _FEATURES.items()},
        "center": {k: p[0] for k, p in _FEATURES.items()},
        "avg": 100 * _sigmoid(-start),
        "parts": _score_parts(start, terms),
    }
