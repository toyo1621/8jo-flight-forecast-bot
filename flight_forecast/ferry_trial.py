"""Shadow predictions for tomorrow's Miyake and Mikura calls. No HTML or outcome inputs."""

import json
import logging
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from flight_forecast.ferry_islands import (
    mikura_pm_risk,
    miyake_risk,
    predict,
    route_inputs,
    wave_inputs,
)

TRIAL_KEY = "_mikura_trial_v1"
MIYAKE_KEY = "_miyake_trial_v1"


@lru_cache(maxsize=1)
def _dual_model():
    path = Path(__file__).with_name("ferry_mikura_trial.json")
    return json.loads(path.read_text(encoding="utf-8"))


def compare_mikura(trip):
    """Use the more cautious estimate only if morning waves persist into noon."""
    if trip["lead"] != 0:
        raise ValueError("Trial is restricted to next-day arrivals")
    points = {p["hr"]: p for p in trip["route"]}
    am, pm = points.get(6, {}), points.get(13, {})
    morning, noon = wave_inputs(am), wave_inputs(pm)
    base = mikura_pm_risk(noon)
    eligible = (
        base is not None
        and "east" in morning
        and morning["height"] >= noon["height"]
        and abs((am["ec_d"] - pm["ec_d"] + 180) % 360 - 180) <= 90
    )
    dual = None
    if eligible:
        both = {**noon, **{f"am_{k}": v for k, v in morning.items()}}
        dual = predict(_dual_model(), both)
    return {
        "base": base,
        "trial": max(base, dual) if dual is not None else base,
        "eligible": eligible,
        "dual": dual,
    }


@lru_cache(maxsize=1)
def _miyake_models():
    path = Path(__file__).with_name("ferry_miyake_trial.json")
    return json.loads(path.read_text(encoding="utf-8"))


def compare_miyake(trip):
    """Use only forecasts available before departure, including the 14:00 forecast."""
    if trip["lead"] != 0:
        raise ValueError("Trial is restricted to next-day arrivals")
    points, inputs = route_inputs(trip)
    morning = inputs["w5"]
    afternoon = points.get(14, {}).get("ec_hs")
    peak = trip.get("miyake_night_peak")
    if peak is not None and morning is not None:
        inputs["night_drop"] = round(peak - morning, 6)
    if morning is not None and afternoon is not None:
        inputs["day_drop"] = round(max(0, morning - afternoon), 6)

    comparisons = {}
    for leg in ("am", "pm"):
        base = miyake_risk(leg, inputs)
        night = daytime = trial = None
        if base is not None:
            models = _miyake_models()[leg]
            night = predict(models["night"], inputs)
            daytime = predict(models["daytime"], inputs)
            trial = max(p for p in (base, night, daytime) if p is not None)
        comparisons[leg] = {
            "base": base,
            "night": night,
            "daytime": daytime,
            "trial": trial,
        }
    return comparisons


def trial_history(path, now, trip, key=TRIAL_KEY):
    """Keep one paired forecast per arrival in the existing Actions cache."""
    try:
        history = json.loads(path.read_text(encoding="utf-8"))[key]
        if not isinstance(history, dict):
            history = {}
    except (OSError, ValueError, KeyError, TypeError):
        history = {}
    first = (now.date() - timedelta(days=364)).isoformat()
    rows = {
        day: row
        for day, row in history.items()
        if first <= day < trip["arr"] and isinstance(row, dict)
    }
    try:
        estimates = compare_miyake(trip) if key == MIYAKE_KEY else compare_mikura(trip)
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        logging.getLogger(__name__).exception("%s の並行試算を保留します。", key)
        if key == MIYAKE_KEY:
            estimates = {"am": {}, "pm": {}}
        else:
            estimates = {"base": None, "trial": None, "eligible": False, "dual": None}
    pair = {"arr": trip["arr"], "captured": now.isoformat(), **estimates}
    rows[trip["arr"]] = pair
    # Reject invalid history before it can affect the public cache.
    json.dumps(rows, allow_nan=False)
    # Logs are a second source if an Actions cache is evicted.
    print(key.lstrip("_").upper(), json.dumps(pair, allow_nan=False))
    return rows
