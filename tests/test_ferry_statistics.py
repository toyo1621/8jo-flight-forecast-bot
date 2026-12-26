import csv
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from flight_forecast import ferry_statistics as stats


def test_statistics_coverage_and_pre_departure_wave_files():
    with Path(stats.__file__).with_suffix(".csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    first, last = date(2024, 6, 1), date(2026, 12, 25)
    excluded = {date(2024, 9, 19), date(2025, 9, 6), date(2025, 12, 31)}
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    assert [date.fromisoformat(r["arr"]) for r in rows] == [d for d in days if d not in excluded]
    for row in rows:
        arrival = date.fromisoformat(row["arr"])
        modified = datetime.fromisoformat(row["wave_file_modified_utc"])
        assert modified.tzinfo == UTC
        assert modified.date() == arrival - timedelta(days=1)
        assert modified.hour < 13  # 22:00 JST, before the scheduled Tokyo departure.
        fallback = date(2026, 4, 6) <= arrival <= date(2026, 4, 10)
        assert row["pressure_source"] == ("ecmwf_ifs025" if fallback else "jma_msm")


def test_hachijo_both_tables_use_every_arrival_once_at_each_resolution():
    result = stats.build_ferry_cancellation_summary()
    assert (result["first_date"], result["last_date"]) == ("2024-06-01", "2026-12-25")
    assert result["excluded_days"] == 3
    assert (result["operated_count"], result["cancelled_count"], result["rate"]) == (767, 168, 18.0)
    for name, columns in (("pressure", 4), ("period", 3)):
        for resolution, count in (("rows", 7), ("detail", 14)):
            rows = result[name][resolution]
            assert len(rows) == count
            assert all(len(r["cells"]) == columns for r in rows)
            assert all(r["sample_count"] == sum(c["sample_count"] for c in r["cells"]) for r in rows)
            assert sum(r["sample_count"] for r in rows) == result["sample_count"] == 935
            assert sum(c["cancelled_count"] for r in rows for c in r["cells"]) == 168
    for name, expected in [
        ("pressure", [(7, 39), (1, 43), (1, 43), (0, 38)]),
        ("period", [(2, 65), (6, 57), (1, 41)]),
    ]:
        example = result[name]["example"]
        assert example["label"] == "2.0〜2.5"
        assert [(c["cancelled_count"], c["sample_count"]) for c in example["cells"]] == expected


def test_pressure_bands_include_lower_bound_and_keep_both_tails():
    pressures = (1004.9, 1005, 1009.9, 1010, 1015, 1020, 1025, 1029.6)
    records = [{"hachijo_m": 2, "hachijo_msl_hpa": p, "cancel": 0} for p in pressures]
    result = stats._measure(records, "hachijo_msl_hpa", stats.PRESSURES)
    assert result["columns"] == ["1010未満", "1010〜1015", "1015〜1020", "1020以上"]
    assert [c["sample_count"] for c in result["example"]["cells"]] == [3, 1, 1, 3]


def test_low_waves_compare_period_bands_using_pooled_counts():
    period = stats.build_ferry_cancellation_summary()["period"]
    assert period["columns"] == ["7未満", "7〜8", "8以上"]
    assert period["low_wave_limit"] == 2.5
    low = period["low_waves"]
    assert low["sample_count"] == 609
    assert [(c["cancelled_count"], c["sample_count"], c["rate"]) for c in low["cells"]] == [
        (2, 269, 0.7), (8, 179, 4.5), (2, 161, 1.2),
    ]


def test_period_boundaries_and_low_wave_cutoff(monkeypatch):
    records = [
        {
            "arr": f"2026-01-{i:02}", "hachijo_m": height, "hachijo_s": period,
            "hachijo_msl_hpa": 1020, "cancel": 1,
        }
        for i, (height, period) in enumerate(
            [(2.49, 6.99), (2.49, 7), (2.49, 7.99), (2.49, 8), (2.49, 9), (2.5, 10)], 1
        )
    ]
    monkeypatch.setattr(stats, "_statistics_rows", lambda: records)
    period = stats.build_ferry_cancellation_summary()["period"]
    low = period["low_waves"]
    assert low["sample_count"] == 5
    assert [c["sample_count"] for c in low["cells"]] == [1, 2, 2]
    assert all(c["evidence"] == "insufficient" for c in low["cells"])
    for resolution in ("rows", "detail"):
        assert [sum(r["cells"][i]["sample_count"] for r in period[resolution]) for i in range(3)] == [1, 2, 3]


def test_edges_sample_sizes_and_local_measurements(monkeypatch):
    records = [
        {
            "arr": f"2026-01-{i:02}",
            "hachijo_m": 2.25,
            "hachijo_msl_hpa": 1010,
            "hachijo_s": 8,
            "allmax": 5,
            "cancel": int(i == 1),
        }
        for i in range(1, 21)
    ]
    records.extend(
        [
            {"arr": "2026-01-21", "hachijo_m": 1.5, "hachijo_msl_hpa": 1015, "hachijo_s": 7, "cancel": 0},
            {
                "arr": "2026-01-22",
                "hachijo_m": 1.99,
                "hachijo_msl_hpa": 1019.9,
                "hachijo_s": 7.99,
                "cancel": 1,
            },
        ]
    )
    records.extend(
        {"arr": f"2026-01-{i}", "hachijo_m": 4, "hachijo_msl_hpa": 1025, "hachijo_s": 9, "cancel": 1}
        for i in range(23, 26)
    )
    monkeypatch.setattr(stats, "_statistics_rows", lambda: records)
    result = stats.build_ferry_cancellation_summary()
    for name, col, few_col in (("pressure", 1, 2), ("period", 2, 1)):
        rows = result[name]["rows"]
        few = rows[1]["cells"][few_col]
        assert (few["sample_count"], few["tone"], few["evidence"]) == (2, "insufficient", "insufficient")
        cell = rows[2]["cells"][col]
        assert (cell["rate"], cell["evidence"], cell["tone"]) == (5, "available", "low")
        fine = next(r for r in result[name]["detail"] if r["label"] == "2.25〜2.5")
        assert fine["cells"][col] == cell
        last = rows[-1]["cells"][-1]
        assert (last["sample_count"], last["rate"], last["evidence"], last["tone"]) == (
            3,
            100,
            "limited",
            "high",
        )


@pytest.mark.parametrize("bad", [{"hachijo_s": float("nan")}, {"hachijo_m": -1}, {"cancel": 2}, {}])
def test_invalid_or_duplicate_arrivals_do_not_create_misleading_counts(monkeypatch, bad):
    row = stats._statistics_rows()[0]
    monkeypatch.setattr(stats, "_statistics_rows", lambda: [row | bad] if bad else [row, row])
    with pytest.raises(ValueError, match="Invalid Hachijo"):
        stats.build_ferry_cancellation_summary()
