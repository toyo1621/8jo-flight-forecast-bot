import pytest

from flight_forecast import ferry_statistics as stats


def test_hachijo_both_tables_use_every_arrival_once_at_each_resolution():
    result = stats.build_ferry_cancellation_summary()
    assert (result["first_date"], result["last_date"]) == ("2025-11-18", "2026-11-29")
    assert (result["operated_count"], result["cancelled_count"], result["rate"]) == (285, 86, 23.2)
    for name, columns in (("pressure", 6), ("period", 4)):
        for resolution, count in (("rows", 7), ("detail", 14)):
            rows = result[name][resolution]
            assert len(rows) == count
            assert all(len(r["cells"]) == columns for r in rows)
            assert all(r["sample_count"] == sum(c["sample_count"] for c in r["cells"]) for r in rows)
            assert sum(r["sample_count"] for r in rows) == result["sample_count"] == 371
            assert sum(c["cancelled_count"] for r in rows for c in r["cells"]) == 86
    for name, expected in [
        ("pressure", [(1, 1), (9, 16), (3, 13), (1, 11), (1, 21), (0, 2)]),
        ("period", [(9, 22), (5, 22), (1, 9), (0, 11)]),
    ]:
        example = result[name]["example"]
        assert example["label"] == "2.0〜2.5"
        assert [(c["cancelled_count"], c["sample_count"]) for c in example["cells"]] == expected


def test_pressure_bands_include_lower_bound_and_keep_both_tails():
    pressures = (1004.9, 1005, 1009.9, 1010, 1015, 1020, 1025, 1029.6)
    records = [{"hachijo_m": 2, "hachijo_msl_hpa": p, "cancel": 0} for p in pressures]
    result = stats._measure(records, "hachijo_msl_hpa", stats.PRESSURES)
    assert result["columns"] == [
        "1005未満", "1005〜1010", "1010〜1015", "1015〜1020", "1020〜1025", "1025以上",
    ]
    assert [c["sample_count"] for c in result["example"]["cells"]] == [1, 2, 1, 1, 1, 2]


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
    monkeypatch.setattr(stats, "_training_rows", lambda: records)
    result = stats.build_ferry_cancellation_summary()
    for name, col, few_col in (("pressure", 2, 3), ("period", 2, 1)):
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
    row = stats._training_rows()[0]
    monkeypatch.setattr(stats, "_training_rows", lambda: [row | bad] if bad else [row, row])
    with pytest.raises(ValueError, match="Invalid Hachijo"):
        stats.build_ferry_cancellation_summary()
