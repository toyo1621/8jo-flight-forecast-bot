"""Frozen December 2026 models for the Tokyo to Hachijojima ferry.

The logistic regression predicts a missed arrival. The intercept correction
was estimated using predictions from prior months. Input times are in JST.
"""

import math
from collections.abc import Mapping
from itertools import permutations

from flight_forecast.score_limits import bounded_score


def gust_adjustment(gust):
    """Hourly ECMWF gust at the call, in m/s. Older snapshots have no gust."""
    if gust is None:
        return "欠測", 1.0
    if gust >= 21:
        return "中", 0.95
    if gust >= 18:
        return "小", 0.98
    return "なし", 1.0


def ferry_score(risk, days, gust):
    _, factor = gust_adjustment(gust)
    return bounded_score(100 * (1 - risk) * factor, days)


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

# Refit on the same arrivals using the outward maximum. Only the seven
# shared inputs keep their training means, scales and observed ranges.
_OUTWARD_INTERCEPT = -2.9159745049793213
_OUTWARD_CALIBRATION = 0.858549641186219
_OUTWARD_WEIGHTS = {
    "miyake_m": 0.6285524799697179,
    "mikura_m": 0.11631156110581274,
    "hachijo_m": 1.2046993355641056,
    "miyake_s": -0.02645204759270177,
    "mikura_s": 0.7714902626235814,
    "hachijo_s": -1.2070628576190978,
    "hachijo_msl_hpa": -1.1068187997016832,
}
_OUTWARD_FEATURES = {
    key: (*_FEATURES[key][:2], weight, *_FEATURES[key][3:])
    for key, weight in _OUTWARD_WEIGHTS.items()
}
_OUTWARD_FEATURES["outmax"] = (
    2.2473854447439354,
    0.9757957066598795,
    1.7430000236508325,
    0.88,
    7.44,
)


def outward_max(row):
    """The three outward calls, also available in the training CSV."""
    return max(row["miyake_m"], row["mikura_m"], row["hachijo_m"])


def _sigmoid(x):
    """Avoid overflow for inputs well outside the training range."""
    if x >= 0:
        return 1 / (1 + math.exp(-x))
    value = math.exp(x)
    return value / (1 + value)


def _score_parts(start, weights, ceiling=100.0):
    """Average the point changes across all six orders of the three groups."""
    parts = dict.fromkeys(weights, 0.0)
    initial = min(ceiling, 100 * _sigmoid(-start))
    for order in permutations(weights):
        current, score = start, initial
        for group in order:
            current += weights[group]
            following = min(ceiling, 100 * _sigmoid(-current))
            parts[group] += (following - score) / 6
            score = following
    return parts


def _wave_scores(start, weights):
    """Hold pressure at the training mean in the selected model."""
    height, period = weights["波高"], weights["波周期"]
    return {
        "height": 100 * _sigmoid(-(start + height)),
        "period": 100 * _sigmoid(-(start + period)),
        "both": 100 * _sigmoid(-(start + height + period)),
    }


def _score(row, features, start, peak):
    terms = {}
    outside = []
    for key, (mean, scale, weight, lower, upper) in features.items():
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

    weights = {
        "波高": sum(terms[k] for k in ("miyake_m", "mikura_m", "hachijo_m", peak)),
        "波周期": sum(terms[k] for k in ("miyake_s", "mikura_s", "hachijo_s")),
        "海面気圧": terms["hachijo_msl_hpa"],
    }
    return {
        "risk": _sigmoid(start + sum(terms.values())),
        "extrapolate": bool(outside),
        "outside": outside,
        "bounds": {k: [p[3], p[4]] for k, p in features.items()},
        "center": {k: p[0] for k, p in features.items()},
        "avg": 100 * _sigmoid(-start),
        "parts": _score_parts(start, weights),
        "wave_scores": _wave_scores(start, weights),
    }


def score_trip(row: Mapping[str, float], *, days_to_arrival: int = 1) -> dict:
    """Keep the higher raw risk 4–6 days before arrival, before capping.

    allmax remains the maximum over the five original passages. Preserve the
    original range flags so the caller can cap high pressure or withhold a score.
    """
    both = _score(row, _FEATURES, _INTERCEPT + _CALIBRATION, "allmax")
    if days_to_arrival not in (4, 5, 6) or both["extrapolate"]:
        return both

    peak = outward_max(row)
    outward = _score(
        {**row, "outmax": peak},
        _OUTWARD_FEATURES,
        _OUTWARD_INTERCEPT + _OUTWARD_CALIBRATION,
        "outmax",
    )
    if outward["extrapolate"]:
        return both
    use_outward = outward["risk"] > both["risk"]
    selected = outward if use_outward else both
    return {**selected, "dual": True, "outward": use_outward, "outmax": peak}
