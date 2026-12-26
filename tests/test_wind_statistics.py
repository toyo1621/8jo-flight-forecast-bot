import pytest

from flight_forecast.wind_statistics import (
    build_wind_cancellation_summary,
    direction_index,
)


def row(**changes):
    return {
        "date": "2026-09-01",
        "status": "運航",
        "wind_direction": 180.0,
        "wind_speed": 5.0,
        "wind_gusts": 12.0,
        "status_reason_category": "not_applicable",
        **changes,
    }


def test_direction_index_wraps_north_and_uses_sixteen_compass_points():
    assert direction_index(0) == 0
    assert direction_index(360) == 0
    assert direction_index(11.24) == 0
    assert direction_index(11.25) == 1
    assert direction_index(180) == 8
    assert direction_index(348.75) == 0
    assert direction_index(True) is None
    assert direction_index(float("nan")) is None


def test_summary_counts_operated_and_cancelled_outcomes_by_speed_and_gust():
    history = [row()] * 3 + [
        row(status="欠航", status_reason_category="weather"),
        row(status="条件付き→引返欠航", status_reason_category="unknown"),
        row(status="運航(条件付)"),
    ]

    summary = build_wind_cancellation_summary(history)
    south = summary["rows"][8]

    assert summary["sample_count"] == 6
    assert summary["operated_count"] == 4
    assert summary["cancelled_count"] == 2
    assert summary["weather_reason_count"] == 1
    assert south["speed_cells"][1] == {
        "key": "4-to-6",
        "label": "4〜6m/s未満",
        "sample_count": 6,
        "cancelled_count": 2,
        "rate": 33.3,
        "evidence": "limited",
        "tone": "high",
    }
    assert south["gust_cells"][2]["rate"] == 33.3


def test_seven_bands_assign_exact_boundaries_once_per_measure():
    speed_edges = [0, 4, 6, 8, 10, 12, 14]
    gust_edges = [0, 10, 12, 15, 18, 20, 25]
    history = []
    for speed, gust in zip(speed_edges, gust_edges, strict=True):
        history.append(row(wind_speed=speed, wind_gusts=gust))
        if speed > 0:
            history.append(row(wind_speed=speed - 0.01, wind_gusts=gust - 0.01, status="欠航"))

    summary = build_wind_cancellation_summary(history)
    south = summary["rows"][8]
    assert summary["sample_count"] == 13
    for cells in (south["speed_cells"], south["gust_cells"]):
        assert [cell["sample_count"] for cell in cells] == [2, 2, 2, 2, 2, 2, 1]
        assert [cell["cancelled_count"] for cell in cells] == [1, 1, 1, 1, 1, 1, 0]


@pytest.mark.parametrize(
    ("count", "evidence"),
    [(1, "insufficient"), (2, "insufficient"), (3, "limited"), (4, "limited"),
     (19, "limited"), (20, "available")],
)
def test_wind_rate_boundaries_for_average_and_gust(count, evidence):
    summary = build_wind_cancellation_summary([row(status="欠航")] + [row()] * (count - 1))
    south = summary["rows"][8]
    assert south["center_degrees_label"] == "180"
    assert summary["rows"][1]["center_degrees_label"] == "22.5"
    for cell in (south["speed_cells"][1], south["gust_cells"][2]):
        assert cell["sample_count"] == count
        assert cell["rate"] == round(100 / count, 1)
        assert cell["evidence"] == evidence
        assert (cell["tone"] == "insufficient") == (count < 3)


def test_summary_excludes_invalid_weather_and_unknown_statuses():
    summary = build_wind_cancellation_summary(
        [
            row(wind_direction=None),
            row(wind_speed=-1),
            row(wind_gusts=None),
            row(status="予定"),
            "invalid",
        ]
    )

    assert summary["sample_count"] == 0
    assert summary["first_date"] is None
    assert summary["last_date"] is None
    assert summary["excluded_count"] == 5
    assert summary["well_sampled_directions"] == []


def test_direction_summary_prioritizes_sample_size_not_cancellation_rate():
    summary = build_wind_cancellation_summary(
        [row()] * 25 + [row(wind_direction=90, status="欠航")] * 20
        + [row(wind_direction=0, status="欠航")] * 4
    )
    assert [r["label"] for r in summary["well_sampled_directions"]] == ["南", "東"]
    assert summary["well_sampled_directions"][0]["rate"] == 0


@pytest.mark.parametrize("index", range(8))
def test_eight_directions_assign_every_boundary_clockwise(index):
    lower = (index * 45 - 22.5) % 360
    upper = (lower + 45) % 360
    assert direction_index(lower, 8) == index
    assert direction_index(upper - 0.01, 8) == index
    assert direction_index(upper, 8) == (index + 1) % 8


def test_overview_uses_raw_angles_and_counts_each_flight_once_per_table():
    history = [
        row(wind_direction=360),
        row(wind_direction=340),
        row(wind_direction=22.4, status="欠航"),
        row(wind_direction=22.5, status="条件付き→引返欠航"),
        row(wind_direction=361),
        row(wind_direction=None),
    ]
    summary = build_wind_cancellation_summary(iter(history))
    overview, detail = summary["overview_rows"], summary["rows"]
    assert [r["label"] for r in overview] == ["北", "北東", "東", "南東", "南", "南西", "西", "北西"]
    assert [r["center_degrees_label"] for r in overview] == [str(i * 45) for i in range(8)]
    assert len(detail) == 16 and detail[1]["label"] == "北北東"
    assert summary["excluded_count"] == 2
    for key, band in (("speed_cells", 1), ("gust_cells", 2)):
        # 22.4 and 22.5 degrees share one 16-point sector but split at 8 points.
        assert detail[1][key][band]["sample_count"] == 2
        assert detail[1][key][band]["evidence"] == "insufficient"
        assert overview[0][key][band]["sample_count"] == 3
        assert overview[0][key][band]["rate"] == 33.3
        assert overview[0][key][band]["evidence"] == "limited"
        assert overview[1][key][band]["cancelled_count"] == 1
        for matrix in (overview, detail):
            cells = [cell for direction in matrix for cell in direction[key]]
            assert sum(c["sample_count"] for c in cells) == summary["sample_count"] == 4
            assert sum(c["cancelled_count"] for c in cells) == summary["cancelled_count"] == 2


def test_most_frequent_directions_use_the_eight_direction_overview():
    summary = build_wind_cancellation_summary(
        [row(wind_direction=350)] * 12 + [row(wind_direction=20, status="欠航")] * 8
    )
    assert summary["well_sampled_directions"] == [summary["overview_rows"][0]]
    assert summary["well_sampled_directions"][0]["rate"] == 40.0
