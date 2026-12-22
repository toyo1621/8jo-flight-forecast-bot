"""Shadow predictions for tomorrow's Mikura noon call. No HTML or outcome inputs."""

import json
import logging
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from flight_forecast.ferry_islands import mikura_pm_risk, predict, wave_inputs

TRIAL_KEY = "_mikura_trial_v1"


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


def trial_history(path, now, trip):
    """Keep one paired forecast per arrival in the existing Actions cache."""
    try:
        history = json.loads(path.read_text(encoding="utf-8"))[TRIAL_KEY]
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
        estimates = compare_mikura(trip)
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        logging.getLogger(__name__).exception("御蔵島の並行試算を保留します。")
        estimates = {"base": None, "trial": None, "eligible": False, "dual": None}
    pair = {"arr": trip["arr"], "captured": now.isoformat(), **estimates}
    rows[trip["arr"]] = pair
    json.dumps(rows, allow_nan=False)  # Invalid history must not block the public cache.
    # Logs are a second source if an Actions cache is evicted.
    print("MIKURA_TRIAL_V1", json.dumps(pair, allow_nan=False))
    return rows
