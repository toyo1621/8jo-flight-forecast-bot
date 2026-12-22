import csv
from datetime import date
from pathlib import Path
from statistics import mean, pstdev

import pytest

from flight_forecast import ferry_history
from flight_forecast.ferry_history import similar_history
from flight_forecast.ferry_model import _FEATURES, _OUTWARD_FEATURES, outward_max

FORECAST = {
    "arr": "2026-12-26",
    "miyake_m": 2.64,
    "mikura_m": 2.84,
    "hachijo_m": 2.6,
    "miyake_s": 5.9,
    "mikura_s": 5.75,
    "hachijo_s": 6.45,
    "hachijo_msl_hpa": 1005.0,
    "allmax": 3.68,
}


def test_training_data_are_limited_to_the_fitted_sample_and_fields():
    path = Path(ferry_history.__file__).with_suffix(".csv")
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        assert reader.fieldnames == ["arr", *_FEATURES, "cancel"]
        records = list(reader)
    dates = [date.fromisoformat(r["arr"]) for r in records]
    assert len(dates) == len(set(dates)) == 371
    assert min(dates) == date(2025, 11, 18)
    assert max(dates) == date(2026, 11, 29)
    assert {r["cancel"] for r in records} == {"0", "1"}
    assert all(len(r) == 10 for r in records)
    for key, (center, scale, _, lower, upper) in _FEATURES.items():
        values = [float(r[key]) for r in records]
        assert mean(values) == pytest.approx(center, abs=1e-12)
        assert pstdev(values) == pytest.approx(scale, abs=1e-12)
        assert min(values) == lower
        assert max(values) == upper


def test_standardized_neighbors_and_outcome_counts():
    result = similar_history(FORECAST)
    assert result["total"] == 371
    assert result["operated"] == 285
    assert result["cancelled"] == 86
    assert result["similar_operated"] == 1
    assert result["similar_cancelled"] == 9
    assert [r["arr"] for r in result["examples"]] == [
        "2026-05-01",
        "2026-09-06",
        "2026-04-24",
        "2026-10-01",
        "2026-01-11",
        "2026-11-28",
        "2026-02-08",
        "2026-05-22",
        "2026-11-20",
        "2026-06-15",
    ]
    for example in result["examples"]:
        assert set(example) == {"arr", *_FEATURES, "cancel"}
        assert type(example["cancel"]) is int
        assert all(isinstance(example[k], float) for k in _FEATURES)
    assert similar_history({**FORECAST, "o3": 5, "n15": 6, "cancel": 0}) == result


@pytest.mark.parametrize(
    ("arrival", "count"),
    [("2025-01-01", 0), ("2025-11-18", 0), ("2025-11-21", 3), ("2026-11-29", 370)],
)
def test_excludes_current_and_later_arrivals_from_totals_and_examples(arrival, count):
    result = similar_history({**FORECAST, "arr": arrival})
    assert result["total"] == result["operated"] + result["cancelled"] == count
    assert len(result["examples"]) == min(10, count)
    assert result["similar_operated"] + result["similar_cancelled"] == min(10, count)
    assert all(r["arr"] < arrival for r in result["examples"])


def test_ties_prefer_more_recent_dates_and_ignore_outcomes(monkeypatch):
    rows = [
        {**FORECAST, "arr": f"2026-11-{day:02d}", "cancel": day % 2}
        for day in range(1, 13)
    ]
    monkeypatch.setattr(ferry_history, "_training_rows", lambda: rows)
    assert similar_history(FORECAST)["examples"] == rows[::-1][:10]


def test_training_data_loaded_once_and_protected_from_mutation():
    ferry_history._training_rows.cache_clear()
    similar_history(FORECAST)["examples"][0]["arr"] = "2026-01-01"
    assert similar_history(FORECAST)["examples"][0]["arr"] == "2026-05-01"
    assert ferry_history._training_rows.cache_info().misses == 1


def test_outward_history_uses_the_fitted_three_point_maximum():
    past = ferry_history._training_rows()
    heights = [outward_max(r) for r in past]
    center, scale, _, low, high = _OUTWARD_FEATURES["outmax"]
    assert (mean(heights), pstdev(heights), min(heights), max(heights)) == pytest.approx(
        (center, scale, low, high), abs=1e-12
    )
    original = similar_history(FORECAST)
    result = similar_history(FORECAST, outward=True)
    assert result == similar_history({**FORECAST, "allmax": 7.0}, outward=True)
    assert all(r["outmax"] == outward_max(r) for r in result["examples"])
    assert [r["arr"] for r in result["examples"]] != [
        r["arr"] for r in original["examples"]
    ]
    assert similar_history(FORECAST) == original
    assert all("outmax" not in r for r in past)
