"""Wind penalties shared by live scoring and historical replays."""
import math

from flight_forecast import app_config as cfg


def gust_transition(direction, speed, gust, days_out, *, other_risk):
    """Return the left-hand gust factor and interpolation position, if applicable."""
    boundary = cfg.SEVERE_GUST_RISK_MS
    if (days_out is None or not 0 <= days_out <= 3
            or not boundary <= gust < boundary + 1 or cfg.is_northeast_direction(direction)):
        return None
    # The current moderate-gust relief depends on crosswind, gust gap and other risks.
    left = cfg.adjusted_gust_factor(
        cfg.MODERATE_GUST_PROBABILITY_MULTIPLIER, direction, speed,
        math.nextafter(boundary, 0.0), other_risk=other_risk,
    )
    return left, (gust - (boundary - 1)) / 2


def _secondary(factor):
    return round(1 - (1 - factor) * cfg.SECONDARY_WIND_PENALTY_WEIGHT, 6)


def combine_wind_factors(terms, transition=None):
    """Apply the stronger mean-wind penalty once, then combine it with gusts."""
    mean_keys = (k for k in ("southerly", "northeast_gust", "wind") if k in terms)
    key = min(mean_keys, key=terms.get, default=None)
    effective = {key: terms[key]} if key else {}
    if "gust" in terms:
        effective["gust"] = terms["gust"]
    if len(effective) == 2:
        # Preserve the mean term as primary on ties.
        if terms[key] > terms["gust"]:
            effective = {"gust": terms["gust"], key: _secondary(terms[key])}
        else:
            effective["gust"] = _secondary(terms["gust"])

    combined = math.prod(effective.values())
    if transition is not None and "gust" in terms:
        # Which penalty is primary may change across 20 m/s. Interpolate the
        # combined wind multiplier, leaving the displayed mean term untouched.
        left_gust, position = transition
        primary, secondary = sorted((terms[key] if key else 1.0, left_gust))
        left = primary * _secondary(secondary)
        combined = left + (combined - left) * position
        effective["gust"] = combined / (effective[key] if key else 1.0)
    return effective, combined
