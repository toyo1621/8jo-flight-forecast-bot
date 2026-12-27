"""Frozen shadow scores. Only the analytics job imports this module."""

import json
from datetime import date
from functools import cache
from math import isfinite
from pathlib import Path

from flight_forecast.ferry_islands import predict
from flight_forecast.ferry_model import ferry_score

FIRST_ARRIVAL = date(2026, 12, 28)
FIELD = "weighted_v1_score"


@cache
def models():
    return json.loads(
        Path(__file__).with_name("weighted_v1.json").read_text(encoding="utf-8")
    )


def _hachijo(model, points, inputs):
    pressure = "hachijo_msl_hpa"
    values = {
        pressure: min(inputs["pressure"], model["bounds"][pressure][1]),
        "allmax": inputs["peak"],
    }
    for hour, island in ((5, "miyake"), (6, "mikura"), (9, "hachijo")):
        values[island + "_m"] = points[hour]["ec_hs"]
        values[island + "_s"] = points[hour]["ec_t"]
    return predict(model, values)


def _miyake(stages, trip, points, inputs):
    # Public HTML omits the night series. Wait for the matching cache.
    peak = trip.get("miyake_night_peak")
    if (
        type(peak) not in (float, int)
        or not isfinite(peak)
        or not inputs["w5"] <= peak <= 40
    ):
        return None
    base = predict(stages["base"], inputs)
    if base is None:
        return None
    values = {
        **inputs,
        "night_drop": round(peak - inputs["w5"], 6),
        "day_drop": round(max(0, inputs["w5"] - points[14]["ec_hs"]), 6),
    }
    night = predict(stages["night"], values)
    day = predict(stages["daytime"], values)
    return max(p for p in (base, night, day) if p is not None)


def add_score(call, trip, points, inputs):
    """Append to the existing JSON envelope, never change published or trial fields."""
    if (
        call["island"] not in ("hachijo", "miyake")
        or call["lead_days"] != 1
        or call["model_score"] is None
        or date.fromisoformat(call["arrival_date"]) < FIRST_ARRIVAL
        or "cached_at" in trip
    ):
        return
    hour = call["hour_jst"]
    stages = models()[call["island"] + "_" + call["leg"]]
    if call["island"] == "hachijo":
        risk = _hachijo(stages["model"], points, inputs)
    else:
        # The historical base_risk is a single model. Only pair the actual
        # three-model reference and the new three-model estimate.
        if str(hour) not in trip.get("port_scores", {}):
            return
        risk = _miyake(stages, trip, points, inputs)
    if risk is None:
        return
    data = json.loads(call.get("components", "{}"))
    data[FIELD] = ferry_score(risk, 1, points[hour].get("gust"))
    call["components"] = json.dumps(data, allow_nan=False)
