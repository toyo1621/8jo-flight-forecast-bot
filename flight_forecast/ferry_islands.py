"""Experimental Miyake and Mikura calls. No Hachijo outcome or ODPT status is an input."""

import json
from datetime import date, datetime
from functools import lru_cache
from math import cos, exp, isfinite, radians, sin
from pathlib import Path

from flight_forecast.app_config import JST
from flight_forecast.ferry_alerts import ORIGINAL
from flight_forecast.ferry_model import display_score, score_floor

ISLANDS = {"miyake": ("三宅島", 5, 14), "mikura": ("御蔵島", 6, 13)}
SCORE_DAYS = 11


@lru_cache(maxsize=1)
def _models():
    path = Path(__file__).with_name("ferry_island_models.json")
    return json.loads(path.read_text(encoding="utf-8"))


def predict(model, inputs):
    """Return the uncapped probability of a recorded non-call, or abstain."""
    for key in model["features"]:
        value = inputs.get(key)
        if not isinstance(value, (int, float)) or not isfinite(value):
            return None
        if key in model["bounds"]:
            lo, hi = model["bounds"][key]
            if not lo <= value <= hi:
                return None
    z = model["intercept"] + sum(
        (inputs[k] - center) * weight
        for k, (center, weight) in model["features"].items()
    )
    return 1 / (1 + exp(-z))


def wave_inputs(point):
    height = point.get("ec_hs")
    direction = point.get("ec_d")
    inputs = {"height": height, "period": point.get("ec_t")}
    if height is not None and direction is not None and 0 <= direction <= 360:
        inputs.update(
            east=height * sin(radians(direction)),
            north=height * cos(radians(direction)),
        )
    return inputs


def mikura_am_risk(inputs):
    return predict(_models()["mikura_am"]["next"], inputs)


def mikura_pm_risk(inputs):
    return predict(_models()["mikura_pm"]["next"], inputs)


def miyake_risk(leg, inputs):
    return predict(_models()["miyake_" + leg]["next"], inputs)


def route_inputs(trip):
    """Share the public five-point wave maximum with the pre-departure trial."""
    points = {p["hr"]: p for p in trip["route"] if p["hr"] in ORIGINAL}
    heights = [points.get(hr, {}).get("ec_hs") for hr in ORIGINAL]
    return points, {
        "w5": points.get(5, {}).get("ec_hs"),
        "peak": None if None in heights else max(heights),
        "pressure": trip.get("hachijo_msl_hpa"),
    }


def _call(key, hour, points, trip, route):
    point = points.get(hour, {})
    stages = _models()[key]
    # lead=0 means tomorrow's call. Only that lead has validated direction data.
    model = stages["next"] if not trip["lead"] else stages.get("later", stages["next"])
    inputs = {**wave_inputs(point), **route}
    score = None
    if 0 <= trip["lead"] < SCORE_DAYS and inputs["height"] is not None:
        risk = predict(model, inputs)
        if risk is not None:
            score = display_score(100 * (1 - risk), score_floor(trip["lead"] + 1))
    return {
        "hour": hour,
        "wave": inputs["height"],
        "period": inputs["period"],
        "direction": point.get("ec_d"),
        "score": score,
        "n": model["n"],
        "miss": model["miss"],
    }


def _day(trip, slug, am, pm):
    points, route = route_inputs(trip)
    day = date.fromisoformat(trip["arr"])
    return {
        "arr": trip["arr"],
        "date": day.strftime("%m/%d") + "（" + "月火水木金土日"[day.weekday()] + "）",
        "departure": date.fromisoformat(trip["dep"]).strftime("%m/%d"),
        "lead": trip["lead"],
        "peak": route["peak"],
        "pressure": route["pressure"],
        "calls": [
            _call(slug + "_am", am, points, trip, route),
            _call(slug + "_pm", pm, points, trip, route),
        ],
    }


def _saved(saved, slug, am, pm):
    if not saved:
        return None
    try:
        row = _day(saved["trip"], slug, am, pm)
        stamp = datetime.fromisoformat(saved["captured"]).astimezone(JST)
        return {**row, "captured": stamp.strftime("%m/%d %H:%M")}
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


def island_boards(weather, saved=None):
    return [
        {
            "slug": slug,
            "name": name,
            "saved": _saved(saved, slug, am, pm),
            "days": [_day(t, slug, am, pm) for t in weather],
            "score_days": SCORE_DAYS,
        }
        for slug, (name, am, pm) in ISLANDS.items()
    ]
