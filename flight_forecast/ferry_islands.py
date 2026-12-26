"""Experimental Miyake and Mikura calls. No Hachijo outcome or ODPT status is an input."""

import csv
import json
from datetime import date, datetime
from functools import cache, lru_cache
from math import cos, exp, fsum, isfinite, radians, sin
from pathlib import Path
from statistics import pstdev

from flight_forecast.app_config import JST
from flight_forecast.ferry_alerts import ORIGINAL
from flight_forecast.ferry_model import ferry_score, gust_adjustment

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


@cache
def _history_rows():
    path = Path(__file__).with_name("ferry_island_history.csv")
    with path.open(encoding="utf-8", newline="") as source:
        return tuple(
            {
                "date": date.fromisoformat(record["date"]),
                **{
                    key: float(value) if value else None
                    for key, value in record.items()
                    if key != "date"
                },
            }
            for record in csv.DictReader(source)
        )


@cache
def _history_features(key, hour, features, through):
    """Use the same rows and standardization as the corresponding frozen model."""
    cases = []
    for row in _history_rows():
        if row[key] is None or row["date"].isoformat() > through:
            continue
        direction = row.get(f"d{hour}")
        values = {
            **row,
            **wave_inputs({
                "ec_hs": row.get(f"w{hour}"),
                "ec_t": row.get(f"t{hour}"),
                "ec_d": direction,
            }),
            "direction": direction,
        }
        if all(values.get(feature) is not None for feature in features):
            cases.append((values, tuple(values[feature] for feature in features)))
    scales = tuple(pstdev(column) or 1.0 for column in zip(*(v for _, v in cases)))
    return cases, scales


def _similar_history(key, hour, model, inputs, arrival):
    features = tuple(model["features"])
    cases, scales = _history_features(key, hour, features, model["through"])
    current = tuple(inputs[feature] for feature in features)

    def rank(case):
        row, values = case
        distance = fsum(
            ((actual - past) / scale) ** 2
            for actual, past, scale in zip(current, values, scales, strict=True)
        )
        return distance, -row["date"].toordinal()

    # Published score uses the fitted coefficients, while the table lists examples.
    eligible = (case for case in cases if case[0]["date"] < arrival)
    shown = ("w5", "peak", "pressure") if key.startswith("miyake") else (
        ("height", "period", "direction") if "east" in features else ("height",)
    )
    return {
        "columns": shown,
        "examples": [
            {
                "date": row["date"].isoformat(),
                "cancelled": row[key] == 0,
                "values": [row[c] for c in shown],
            }
            for row, _ in sorted(eligible, key=rank)[:10]
        ],
    }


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


def _call(key, hour, points, trip, route, arrival):
    point = points.get(hour, {})
    stages = _models()[key]
    # lead=0 means tomorrow's call. Only that lead has validated direction data.
    model = stages["next"] if not trip["lead"] else stages.get("later", stages["next"])
    inputs = {**wave_inputs(point), **route}
    gust = point.get("gust")
    level, factor = gust_adjustment(gust)
    from flight_forecast.ferry_trial import operational_risk

    score = method = None
    if 0 <= trip["lead"] < SCORE_DAYS and inputs["height"] is not None:
        risk, method = operational_risk(trip, key, predict(model, inputs))
        if risk is not None:
            score = ferry_score(risk, trip["lead"] + 1, gust)
    return {
        "hour": hour,
        "method": method,
        "comparison": trip.get("comparison", {}).get(str(hour)),
        "gust": gust,
        "gust_level": level,
        "gust_factor": factor,
        "wave": inputs["height"],
        "period": inputs["period"],
        "direction": point.get("ec_d"),
        "score": score,
        "n": model["n"],
        "miss": model["miss"],
        "history": (
            _similar_history(key, hour, model, inputs, arrival)
            if score is not None else None
        ),
    }


def _day(trip, slug, am, pm):
    points, route = route_inputs(trip)
    day = date.fromisoformat(trip["arr"])
    display_lead = trip["lead"]
    if "forecast_lead" in trip:
        trip = {**trip, "lead": trip["forecast_lead"]}
    return {
        "arr": trip["arr"],
        "date": day.strftime("%m/%d") + "（" + "月火水木金土日"[day.weekday()] + "）",
        "departure": date.fromisoformat(trip["dep"]).strftime("%m/%d"),
        "lead": display_lead,
        "forecast_lead": trip["lead"],
        "night_peak": trip.get("miyake_night_peak"),
        "peak": route["peak"],
        "pressure": route["pressure"],
        "calls": [
            _call(slug + "_am", am, points, trip, route, day),
            _call(slug + "_pm", pm, points, trip, route, day),
        ],
    }


def _saved(saved, slug, am, pm):
    if not saved:
        return None
    try:
        # A legacy departure cache must retain its original model on arrival day.
        row = _day({**saved["trip"], "legacy": "port_scores" not in saved["trip"]}, slug, am, pm)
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
