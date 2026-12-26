"""Historic cancellations for Tokyo to Hachijo, using the local 09:00 JST forecasts."""

import csv
import itertools
from bisect import bisect_right
from datetime import date
from math import isfinite
from pathlib import Path

from flight_forecast.wind_statistics import (
    LIMITED_SAMPLE,
    MINIMUM_PUBLIC_SAMPLE,
    _finalize_cell,
)

# Lower bounds are inclusive. Keep the tails together where records are scarce.
WAVE_HEIGHTS = (1.5, 2.0, 2.5, 3.0, 3.5, 4.0)
FINE_HEIGHTS = tuple(i / 4 for i in range(4, 17))
PRESSURES = (1010, 1015, 1020)
# Rounded terciles of the 935 forecast periods (6.94 and 7.95 seconds).
PERIODS = (7, 8)
LOW_WAVE_LIMIT = 2.5


def _statistics_rows():
    """Load the same-grid history independently of the score's training set."""
    with Path(__file__).with_suffix(".csv").open(encoding="utf-8", newline="") as source:
        return [
            {
                "arr": row["arr"],
                "hachijo_m": float(row["hachijo_m"]),
                "hachijo_s": float(row["hachijo_s"]),
                "hachijo_msl_hpa": float(row["hachijo_msl_hpa"]),
                "cancel": int(row["cancel"]),
            }
            for row in csv.DictReader(source)
        ]


def _labels(edges):
    return [
        f"{edges[0]}未満",
        *(f"{left}〜{right}" for left, right in itertools.pairwise(edges)),
        f"{edges[-1]}以上",
    ]


def _matrix(records, key, edges, heights):
    rows = [
        {
            "label": label,
            "sample_count": 0,
            "cells": [{"sample_count": 0, "cancelled_count": 0} for _ in range(len(edges) + 1)],
        }
        for label in _labels(heights)
    ]
    for record in records:
        row = rows[bisect_right(heights, record["hachijo_m"])]
        cell = row["cells"][bisect_right(edges, record[key])]
        row["sample_count"] += 1
        cell["sample_count"] += 1
        cell["cancelled_count"] += record["cancel"]
    for row in rows:
        for cell in row["cells"]:
            _finalize_cell(cell, MINIMUM_PUBLIC_SAMPLE)
    return rows


def _measure(records, key, edges):
    rows = _matrix(records, key, edges, WAVE_HEIGHTS)
    return {
        "columns": _labels(edges),
        "edges": edges,
        "rows": rows,
        "detail": _matrix(records, key, edges, FINE_HEIGHTS),
        "example": rows[WAVE_HEIGHTS.index(2.0) + 1],
    }


def build_ferry_cancellation_summary():
    """Count the same complete arrivals in both tables without live requests."""
    records = _statistics_rows()
    dates = [date.fromisoformat(record["arr"]) for record in records]
    if (
        not records
        or len(set(dates)) != len(records)
        or any(
            row["cancel"] not in (0, 1)
            or not all(isfinite(row[k]) for k in ("hachijo_m", "hachijo_s", "hachijo_msl_hpa"))
            or row["hachijo_m"] < 0
            or row["hachijo_s"] <= 0
            or row["hachijo_msl_hpa"] <= 0
            for row in records
        )
    ):
        raise ValueError("Invalid Hachijo ferry history")
    cancelled = sum(record["cancel"] for record in records)
    first, last = min(dates), max(dates)
    period = _measure(records, "hachijo_s", PERIODS)
    # Pool the voyages, not the percentages of the individual wave-height bands.
    period["low_waves"] = _matrix(records, "hachijo_s", PERIODS, (LOW_WAVE_LIMIT,))[0]
    period["low_wave_limit"] = LOW_WAVE_LIMIT
    return {
        "first_date": first.isoformat(),
        "last_date": last.isoformat(),
        "excluded_days": (last - first).days + 1 - len(dates),
        "sample_count": len(records),
        "cancelled_count": cancelled,
        "operated_count": len(records) - cancelled,
        "rate": round(cancelled * 100 / len(records), 1),
        "minimum_sample": MINIMUM_PUBLIC_SAMPLE,
        "limited_sample": LIMITED_SAMPLE,
        "pressure": _measure(records, "hachijo_msl_hpa", PRESSURES),
        "period": period,
    }
