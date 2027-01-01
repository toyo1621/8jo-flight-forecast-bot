import math
from datetime import date
from itertools import pairwise

import pytest

from flight_forecast.forecast_engine import predict_flight_probability
from flight_forecast.web_app import (
    build_daily_forecasts,
    calculate_ensemble_evaluation,
    deterministic_risk_summary,
)


def history(wind_speed, wind_gusts):
    return [
        {
            "status": "運航",
            "wind_direction": 90.0,
            "wind_speed": wind_speed,
            "wind_gusts": wind_gusts,
        }
    ] * 5


@pytest.mark.parametrize(
    "gust,factor,label",
    [
        (9.99, 1.0, None),
        (10.0, 0.975, "突風注意小"),
        (14.99, 0.975, "突風注意小"),
        (15.0, 0.9625, "突風注意中"),
        (19.99, 0.9625, "突風注意中"),
        (20.0, 0.80, "突風注意大"),
        (23.0, 0.80, "突風注意大"),
        (24.0, 0.775, "突風注意大"),
        (24.999, 0.750025, "突風注意大"),
        (25.0, 0.75, "突風注意特大"),
        (26.0, 0.725, "突風注意特大"),
        (27.0, 0.70, "突風注意特大"),
        (29.999, 0.70, "突風注意特大"),
        (30.0, 0.60, "突風注意特大"),
        (35.0, 0.60, "突風注意特大"),
    ],
)
def test_gust_risk_tiers(gust, factor, label):
    result = predict_flight_probability(
        90.0, 3.0, gust, 20.0, 15.0, history=history(3.0, gust)
    )

    assert result["weather_factor"] == factor
    assert result["probability"] == round(min(97.0, 100.0 * factor), 1)
    if label:
        assert label in result["warning_msg"]
        assert deterministic_risk_summary(result) == label
    else:
        assert "突風注意" not in result["warning_msg"]


def test_ensembles_score_gusts_per_member_and_group_the_two_highest_tiers():
    members = [
        {"_model": "gfs_seamless", "wind_gusts": gust} for gust in (24.99, 25, 30)
    ] + [{"_model": "ecmwf_ifs025", "wind_gusts": 30}]
    baseline = {"wind_direction": 90, "wind_speed": 3, "wind_gusts": 28,
                "cloud_cover_low": 20, "visibility": 15}
    result = calculate_ensemble_evaluation(members, baseline, history=history(3, 28))
    assert result.model_probabilities == {"gfs_seamless": 75, "ecmwf_ifs025": 60}
    assert result.model_risks == {
        "gfs_seamless": "突風注意特大 (2/3通り)、突風注意大 (1/3通り)",
        "ecmwf_ifs025": "突風注意特大 (1/1通り)",
    }


@pytest.mark.parametrize(
    "speed,factor,label",
    [
        (3.99, 1.0, None),
        (4.0, 0.975, "強風注意小"),
        (6.49, 0.975, "強風注意小"),
        (6.5, 0.95, "強風注意中"),
        (9.99, 0.95, "強風注意中"),
        (10.0, 0.90, "強風注意大"),
    ],
)
def test_wind_risk_tiers(speed, factor, label):
    result = predict_flight_probability(
        90.0, speed, 5.0, 20.0, 15.0, history=history(speed, 5.0)
    )

    assert result["weather_factor"] == factor
    assert result["probability"] == min(97.0, 100.0 * factor)
    if label:
        assert label in result["warning_msg"]
    else:
        assert "強風注意" not in result["warning_msg"]


@pytest.mark.parametrize(
    "precipitation,factor,label",
    [
        (1.49, 1.0, None),
        (1.5, 0.90, "降水注意弱"),
        (5.99, 0.90, "降水注意弱"),
        (6.0, 0.7, "降水注意強"),
        (7.99, 0.7, "降水注意強"),
        (8.0, 0.7, "降水注意強"),
    ],
)
def test_precipitation_risk_tiers(precipitation, factor, label):
    result = predict_flight_probability(
        90.0,
        3.0,
        5.0,
        20.0,
        15.0,
        precipitation=precipitation,
        history=history(3.0, 5.0),
    )

    assert result["weather_factor"] == factor
    assert result["probability"] == min(97.0, 100.0 * factor)
    if label:
        assert label in result["warning_msg"]
    else:
        assert "降水注意" not in result["warning_msg"]


def test_gust_and_wind_show_both_labels_with_half_secondary_penalty():
    result = predict_flight_probability(
        90.0, 10.0, 12.0, 20.0, 15.0, history=history(10.0, 12.0)
    )

    assert result["weather_factors"] == {"wind": 0.90, "gust": 0.99375}
    assert result["weather_factor"] == 0.894375
    assert result["probability"] == 89.4
    assert "突風注意小" in result["warning_msg"]
    assert "強風注意大" in result["warning_msg"]


@pytest.mark.parametrize(
    "direction,speed,gust,factors,combined",
    [
        (150, 10, 16, {"southerly": 0.80, "gust": 0.9625}, 0.77),
        (210, 5, 21, {"gust": 0.80, "southerly": 0.9875}, 0.79),
        (90, 6.5, 20, {"gust": 0.80, "wind": 0.975}, 0.78),
        (278, 10.31, 27.9, {"gust": 0.70, "wind": 0.95}, 0.665),
        (288, 12.11, 28, {"gust": 0.70, "wind": 0.95}, 0.665),
        (288, 12.11, 30, {"gust": 0.60, "wind": 0.95}, 0.57),
        (45, 10, 30, {"gust": 0.60, "northeast_gust": 0.93}, 0.558),
        (150, 10, 21, {"southerly": 0.80, "gust": 0.90}, 0.72),
        (90, 10, 16, {"wind": 0.90, "gust": 0.98125}, 0.883125),
        (45, 10, 16, {"wind": 0.90, "gust": 0.98125}, 0.883125),
        (45, 10, 12, {"wind": 0.90, "gust": 0.9875}, 0.88875),
        (150, 10, 9.99, {"southerly": 0.80}, 0.80),
        (90, 3.99, 20, {"gust": 0.80}, 0.80),
        (90, 3.99, 9.99, {}, 1.0),
    ],
)
def test_mean_wind_and_gust_combine_without_counting_southerly_and_wind_twice(
    direction, speed, gust, factors, combined
):
    rows = [{**row, "wind_direction": direction} for row in history(speed, gust)]
    result = predict_flight_probability(direction, speed, gust, 20, 15, history=rows)

    assert result["weather_factors"] == factors
    assert result["weather_factor"] == combined
    assert result["probability"] == round(min(97, 100 * combined), 1)
    assert result["data_count"] == 5


@pytest.mark.parametrize("speed", [3.99, 4, 6.49, 6.5, 8.99, 9, 9.99, 10, 15])
def test_directional_penalties_with_severe_gusts_and_clear_visibility(speed):
    def factor(direction):
        rows = [{**row, "wind_direction": direction} for row in history(speed, 20)]
        return predict_flight_probability(direction, speed, 20, 20, 15, history=rows)["weather_factor"]

    if speed < 4:
        assert factor(45) == factor(90) == factor(210) == 0.80
    elif speed < 9:
        # At 210° the new small/medium tier matches the ordinary wind factor.
        assert factor(180) < factor(45) < factor(210) == factor(90)
    else:
        assert factor(180) < factor(210) < factor(45) < factor(90)


@pytest.mark.parametrize("direction", [45, 90, 150, 210])
def test_wind_boundaries_keep_factor_product_and_only_raise_score_on_entering_relief(direction):
    results = []
    speeds = (3.99, 4.0, 6.49, 6.5, 8.99, 9.0, 9.99, 10.0)
    gusts = (9.99, 10.0, 14.99, 15.0, 19.99, 20.0, 24.99, 25.0, 29.99, 30.0)
    for speed in speeds:
        row = []
        for gust in gusts:
            rows = [{**item, "wind_direction": direction} for item in history(speed, gust)]
            result = predict_flight_probability(direction, speed, gust, 20, 15, history=rows)
            assert math.prod(result["weather_factors"].values()) == pytest.approx(
                result["weather_factor"]
            )
            row.append(result["probability"])
        results.append(row)

    # Increasing gusts cannot raise the score at a fixed mean wind.
    for scores in results:
        assert scores == sorted(scores, reverse=True)
    # At 90° only, raising the mean from 6.5 to 8.99 narrows the gap
    # below 7.5 at 14.99. At 15 the isolated gust already gets relief.
    increases = [
        (gust, speed, a, b)
        for gust, scores in zip(gusts, zip(*results))
        for speed, (a, b) in zip(speeds[1:], pairwise(scores))
        if b > a
    ]
    assert increases == ([(14.99, 8.99, 93.8, 94.4)] if direction == 90 else [])


@pytest.mark.parametrize("applied,expected", [(False, 96.2), (True, 74.0)])
def test_typhoon_penalty_blocks_extra_relief_for_main_and_ensemble_forecasts(applied, expected):
    timestamp = "2026-06-20T08:00"
    weather = {"wind_direction": 90, "wind_speed": 3, "wind_gusts": 16,
               "cloud_cover_low": 20, "visibility": 15, "precipitation": 0}
    impact = {"risk_level": "high", "track_status": "confirmed"}
    if applied:
        impact.update(inputs={"windSpeedMps": 8}, factors={"wind": 20})
    days = build_daily_forecasts(
        {timestamp: weather},
        ensembles_by_time={timestamp: [
            {"_model": model, **weather} for model in ("gfs_seamless", "ecmwf_ifs025")
        ]},
        reference_date=date(2026, 6, 19),
        typhoon_impacts_by_date={"2026-06-20": impact},
        history=history(3, 16),
    )
    flight = days[0]["flights"][0]
    assert flight["typhoon_adjustment_status"] == ("applied" if applied else "warning_only")
    assert flight["jma_probability"] == flight["gfs_probability"] == flight["ecmwf_probability"] == expected
