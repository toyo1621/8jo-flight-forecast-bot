import math
import os
from datetime import date, timedelta, timezone

JST = timezone(timedelta(hours=9))

HACHIJO_AIRPORT_LATITUDE = 33.115
HACHIJO_AIRPORT_LONGITUDE = 139.782
HACHIJO_RUNWAY_TRUE_HEADING = 69.6

FORECAST_DAYS = 11
MAIN_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ENSEMBLE_FORECAST_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
JMA_MODEL_NAME = "jma_seamless"
FORECAST_CONFIG_VERSION = "2027-01-02-gust-crosswind"

FLIGHTS = (
    {"number": "ANA1891", "time": "08:30", "forecast_hour": 8},
    {"number": "ANA1893", "time": "13:10", "forecast_hour": 13},
    {"number": "ANA1895", "time": "16:40", "forecast_hour": 17},
)

WINTER_ARRIVALS = {"ANA1891": "08:20", "ANA1893": "13:25", "ANA1895": "16:50"}


def winter_schedule(day):
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return date(2026, 10, 25) <= day <= date(2027, 3, 27)


def flights_on(day):
    if not winter_schedule(day):
        return FLIGHTS
    return tuple({**flight, "time": WINTER_ARRIVALS[flight["number"]]} for flight in FLIGHTS)


MAX_PROBABILITY = 97.0
LOW_PROBABILITY_THRESHOLD = 60.0
TYPHOON_IMPACT_API_URL = "https://8jo-typhoon-ensemble.toyo1621.workers.dev/api/impact-scores/latest"
TYPHOON_IMPACT_SOURCE = "jma"
TYPHOON_IMPACT_MULTIPLIERS = {
    "medium": 0.9,
    "high": 0.8,
    "severe": 0.7,
}
TYPHOON_IMPACT_LABELS = {
    "medium": "小",
    "high": "中",
    "severe": "大",
}
TYPHOON_NUMERIC_ADJUSTMENT_ENABLED = os.getenv(
    "TYPHOON_NUMERIC_ADJUSTMENT_ENABLED", "true"
).lower() in {"1", "true", "yes", "on"}

VISIBILITY_RISK_KM = 5.0
VISIBILITY_PROBABILITY_MULTIPLIER = 0.95
MODERATE_VISIBILITY_RISK_KM = 3.0
MODERATE_VISIBILITY_PROBABILITY_MULTIPLIER = 0.8
SEVERE_VISIBILITY_RISK_KM = 2.0
SEVERE_VISIBILITY_PROBABILITY_MULTIPLIER = 0.7
EXTREME_VISIBILITY_RISK_KM = 1.0
EXTREME_VISIBILITY_PROBABILITY_MULTIPLIER = 0.6
PRECIPITATION_RISK_MM = 1.5
PRECIPITATION_PROBABILITY_MULTIPLIER = 0.90
SEVERE_PRECIPITATION_RISK_MM = 6.0
SEVERE_PRECIPITATION_PROBABILITY_MULTIPLIER = 0.7
LOW_CLOUD_RISK_PERCENT = 80.0
LOW_CLOUD_PROBABILITY_MULTIPLIER = 0.9
SEVERE_LOW_CLOUD_RISK_PERCENT = 95.0
SEVERE_LOW_CLOUD_PROBABILITY_MULTIPLIER = 0.75
GUST_RISK_MS = 10.0
GUST_PROBABILITY_MULTIPLIER = 0.975
MODERATE_GUST_RISK_MS = 15.0
MODERATE_GUST_PROBABILITY_MULTIPLIER = 0.925
SEVERE_GUST_RISK_MS = 20.0
SEVERE_GUST_PROBABILITY_MULTIPLIER = 0.8
# Inclusive lower bound (m/s), nominal multiplier and warning level.
# The warning stays discrete when gust_factor interpolates the multiplier.
GUST_TIERS = (
    (GUST_RISK_MS, GUST_PROBABILITY_MULTIPLIER, "小"),
    (MODERATE_GUST_RISK_MS, MODERATE_GUST_PROBABILITY_MULTIPLIER, "中"),
    (SEVERE_GUST_RISK_MS, SEVERE_GUST_PROBABILITY_MULTIPLIER, "大"),
    (25.0, 0.70, "特大"),
    (30.0, 0.60, "特大"),
)
GUST_RELIEF_GAP_LIMIT_MS = 7.5
GUST_RELIEF_CROSSWIND_LIMIT_MS = 10.0
WIND_RISK_MS = 4.0
WIND_PROBABILITY_MULTIPLIER = 0.975
MODERATE_WIND_RISK_MS = 6.5
MODERATE_WIND_PROBABILITY_MULTIPLIER = 0.95
STRONG_WIND_RISK_MS = 10.0
STRONG_WIND_PROBABILITY_MULTIPLIER = 0.9
DIRECTIONAL_WIND_CAUTION_MS = 4.0
DIRECTIONAL_WIND_MEDIUM_MS = 6.5
DIRECTIONAL_WIND_HIGH_MS = 9.0
# Before the secondary wind penalty is halved alongside severe gusts.
NORTHEAST_GUST_MULTIPLIERS = (0.96, 0.92, 0.86)
SOUTHERLY_WIND_MIN_DEGREES = 120.0
SOUTHERLY_WIND_MAX_DEGREES = 240.0
SOUTHERLY_UPGRADE_MAX_DEGREES = 190.0
SOUTHERLY_MULTIPLIERS = (0.975, 0.95, 0.85, 0.8)
OVERLAP_SOUTHERLY_MULTIPLIERS = (0.95, 0.90)
OVERLAP_MILD_VISIBILITY_MULTIPLIER = 0.90
SECONDARY_WIND_PENALTY_WEIGHT = 0.5

INITIAL_MATCH_ANGLE_DEGREES = 30.0
INITIAL_MATCH_WIND_SPEED_MS = 3.0
FALLBACK_MATCH_ANGLE_DEGREES = 45.0
FALLBACK_MATCH_WIND_SPEED_MS = 5.0
MIN_MATCHING_HISTORY_ROWS = 5
HISTORY_GUST_WEIGHT_THRESHOLD_MS = 15.0
HISTORY_GUST_DISTANCE_WEIGHT = 1.5

CONFIDENCE_GRADES = (
    (10.0, "A", "10ポイント以内"),
    (20.0, "B", "20ポイント以内"),
    (30.0, "C", "30ポイント以内"),
    (40.0, "D", "40ポイント以内"),
)

PROBABILITY_SYMBOL_THRESHOLDS = (
    (95.0, "◎"),
    (75.0, "〇"),
    (35.0, "△"),
)


def directional_wind_level(wind_speed):
    if wind_speed < DIRECTIONAL_WIND_CAUTION_MS:
        return None
    if wind_speed < DIRECTIONAL_WIND_MEDIUM_MS:
        return 0
    if wind_speed < DIRECTIONAL_WIND_HIGH_MS:
        return 1
    return 2


def southerly_visibility_overlap(visibility, southerly_level):
    """Use the direction-adjusted small/medium tier, before combining wind and gust."""
    return (
        southerly_level in (0, 1)
        and visibility is not None
        and SEVERE_VISIBILITY_RISK_KM <= visibility < VISIBILITY_RISK_KM
    )


def is_northeast_direction(wind_direction):
    return 30 <= wind_direction <= 60


def is_northeast_gust(wind_direction, wind_gusts):
    return is_northeast_direction(wind_direction) and wind_gusts >= SEVERE_GUST_RISK_MS


def gust_factor(factor, gust):
    """Interpolate the 25 m/s step independently of the warning label."""
    if 23.0 <= gust < 27.0:
        return round(SEVERE_GUST_PROBABILITY_MULTIPLIER - 0.025 * (gust - 23.0), 6)
    return factor


def adjusted_gust_factor(factor, direction, speed, gust, *, other_risk):
    """Apply either relief once, before combining the wind penalties."""
    if not GUST_RISK_MS <= gust < SEVERE_GUST_RISK_MS:
        return factor

    # Gust direction is unavailable. Use the forecast wind bearing as a proxy.
    crosswind = gust * abs(math.sin(math.radians(direction - HACHIJO_RUNWAY_TRUE_HEADING)))
    if crosswind >= GUST_RELIEF_CROSSWIND_LIMIT_MS:
        return factor
    narrow_gap = (
        speed >= WIND_RISK_MS
        and 0 <= gust - speed < GUST_RELIEF_GAP_LIMIT_MS
        and not is_northeast_direction(direction)
        and not SOUTHERLY_WIND_MIN_DEGREES <= direction <= SOUTHERLY_WIND_MAX_DEGREES
    )
    isolated_moderate = gust >= MODERATE_GUST_RISK_MS and not other_risk
    if narrow_gap or isolated_moderate:
        return round(1 - (1 - factor) * 0.5, 6)
    return factor


def probability_symbol(value):
    if value is None:
        return None
    for threshold, symbol in PROBABILITY_SYMBOL_THRESHOLDS:
        if value >= threshold:
            return symbol
    return "×"
