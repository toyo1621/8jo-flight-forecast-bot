"""Illustrative past Hachijo arrivals from the frozen ferry model's training set."""

import csv
from datetime import date
from functools import cache
from math import fsum
from pathlib import Path

from flight_forecast.ferry_model import _FEATURES, _OUTWARD_FEATURES, outward_max


@cache
def _training_rows():
    """Read the 371 arrivals used for the December 2026 fit once per process."""
    path = Path(__file__).with_suffix(".csv")
    with path.open(encoding="utf-8", newline="") as source:
        return tuple(
            {
                "arr": record["arr"],
                **{key: float(record[key]) for key in _FEATURES},
                "cancel": int(record["cancel"]),
            }
            for record in csv.DictReader(source)
        )


def similar_history(row, *, outward=False):
    """Describe up to ten earlier arrivals. The examples do not set the score."""
    eligible = [past for past in _training_rows() if past["arr"] < row["arr"]]
    features = _OUTWARD_FEATURES if outward else _FEATURES
    if outward:
        row = {**row, "outmax": outward_max(row)}
        eligible = [{**p, "outmax": outward_max(p)} for p in eligible]

    def ranking(past):
        # Subtracting two standardized values cancels the training mean.
        distance = fsum(
            ((row[key] - past[key]) / feature[1]) ** 2
            for key, feature in features.items()
        )
        return distance, -date.fromisoformat(past["arr"]).toordinal()

    # Return copies so presentation changes cannot mutate cached training records.
    examples = [past.copy() for past in sorted(eligible, key=ranking)[:10]]
    cancelled = sum(past["cancel"] for past in eligible)
    similar_cancelled = sum(past["cancel"] for past in examples)
    return {
        "outward": outward,
        "total": len(eligible),
        "operated": len(eligible) - cancelled,
        "cancelled": cancelled,
        "examples": examples,
        "similar_operated": len(examples) - similar_cancelled,
        "similar_cancelled": similar_cancelled,
    }
