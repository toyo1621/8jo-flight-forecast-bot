"""Operational and shadow predictions for tomorrow's Miyake and Mikura calls. No HTML or outcome inputs."""

import json
import logging
from datetime import timedelta
from functools import lru_cache
from math import cos, hypot, radians, sin
from pathlib import Path

from flight_forecast.ferry_islands import (
    mikura_am_risk,
    mikura_pm_risk,
    miyake_risk,
    predict,
    route_inputs,
    wave_inputs,
)

TRIAL_KEY = "_mikura_trial_v1"
MIKURA_V2_KEY = "_mikura_trial_v2"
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


@lru_cache(maxsize=1)
def _mikura_models():
    path = Path(__file__).with_name("ferry_mikura_v2.json")
    return json.loads(path.read_text(encoding="utf-8"))


def _morning_mean(trip):
    # Average the two wave components, never the angles across 0/360 degrees.
    samples = trip.get("mikura_window", [])
    if [p["hr"] for p in samples] != list(range(3, 10)):
        return {}
    waves = [wave_inputs(p) for p in samples]
    if any(not w["period"] or "east" not in w for w in waves):
        return {}
    return {k: sum(w[k] for w in waves) / len(waves) for k in waves[0]}


def _combined(prior, direct, secondary):
    if prior is None:
        return None
    mean = (prior + secondary) / 2 if secondary is not None else None
    return max(p for p in (prior, direct, mean) if p is not None)


def compare_mikura_v2(trip, earlier=None):
    """Compare the public baseline, previous candidate and new trial on one run."""
    pm = compare_mikura(trip)
    models = _mikura_models()
    points = {p["hr"]: p for p in trip["route"]}
    morning = wave_inputs(points.get(6, {}))
    noon = wave_inputs(points.get(13, {}))
    base = mikura_am_risk(morning)
    prior = base
    window = revision = change = joint = None
    if base is not None:
        if pm["base"] is not None and round(noon["height"] - morning["height"], 6) >= 1:
            prior = max(base, (base + pm["base"]) / 2)
        window = predict(models["window"], _morning_mean(trip))
        # Earlier means yesterday's saved two-day forecast for this same arrival.
        if isinstance(earlier, dict) and earlier.get("arr") == trip["arr"]:
            old = earlier.get("height")
            if type(old) in (int, float) and 0 <= old <= 40:
                drop = max(0, old - morning["height"])
                revision = predict(models["revision"], {**morning, "decrease": drop})
    if pm["base"] is not None:
        if "east" in morning:
            turn = hypot(
                morning["east"] - noon["east"], morning["north"] - noon["north"]
            )
            change = predict(models["change"], {**noon, "turn": turn})
        theta = 2 * radians(points[13]["ec_d"])
        joint = predict(
            models["joint"],
            {
                **noon,
                "pm": 1,
                "sin2": noon["height"] * sin(theta),
                "cos2": noon["height"] * cos(theta),
            },
        )
    return {
        "am": {
            "base": base,
            "prior": prior,
            "window": window,
            "revision": revision,
            "trial": _combined(prior, window, revision),
        },
        "pm": {
            "base": pm["base"],
            "prior": pm["trial"],
            "change": change,
            "joint": joint,
            "trial": _combined(pm["trial"], change, joint),
        },
    }


def mikura_noon_v3(points, base, v2):
    """Match ops/ferry_analysis/mikura_v3.sql, including circular directions."""
    if base is None or v2 is None:
        return base, False
    am, pm = points.get(6, {}), points.get(13, {})
    a, b = am.get("ec_d"), pm.get("ec_d")
    high, low = am.get("ec_hs"), pm.get("ec_hs")
    easing = (
        None not in (a, b, high, low)
        and 0 <= a <= 360
        and 0 <= b <= 360
        and 0 <= low < min(2, high)
        and high <= 40
        and abs((b - a + 180) % 360 - 180) <= 15
    )
    return ((base + v2) / 2 if easing else v2), easing


def operational_risk(trip, key, base):
    """Only the lead studied before sailing is eligible for promotion."""
    if trip.get("legacy") or trip["lead"] != 0 or base is None or key == "mikura_am":
        return base, None
    try:
        if key in ("miyake_am", "miyake_pm"):
            pair = compare_miyake(trip)[key[-2:]]
            winner = max(
                (k for k in ("base", "night", "daytime") if pair[k] is not None),
                key=pair.get,
            )
            return pair["trial"], {
                "base": "基本",
                "night": "夜間の波高変化",
                "daytime": "朝昼の波高変化",
            }[winner]
        if key == "mikura_pm":
            pm = compare_mikura_v2(trip)["pm"]
            risk, easing = mikura_noon_v3(route_inputs(trip)[0], base, pm["trial"])
            return risk, "回復条件に該当" if easing else "回復条件に非該当"
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        logging.getLogger(__name__).exception(
            "追加モデルを利用できません。基本モデルで計算します。"
        )
    return base, "基本モデルに切替"


def trial_history(path, now, trip, key=TRIAL_KEY, *, earlier=None):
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
        if key == MIKURA_V2_KEY:
            estimates = compare_mikura_v2(trip, earlier)
        elif key == MIYAKE_KEY:
            estimates = compare_miyake(trip)
        else:
            estimates = compare_mikura(trip)
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        logging.getLogger(__name__).exception("%s の並行試算を保留します。", key)
        if key != TRIAL_KEY:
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
