import math

import pytest

from flight_forecast.ferry_model import score_trip

FIELDS = (
    "miyake_m",
    "mikura_m",
    "hachijo_m",
    "miyake_s",
    "mikura_s",
    "hachijo_s",
    "hachijo_msl_hpa",
    "allmax",
)

# The original December simulation, 2026-12-21 to 12-31 Hachijo arrivals.
# Each row holds the eight model inputs followed by the raw cancellation risk.
REFERENCE = [
    (4.14, 4.28, 4.08, 8.6, 9.3, 8.95, 1015.6, 4.28, 0.9980060105670191),
    (2.6, 2.6, 2.74, 7.8, 8.3, 7.95, 1027.5, 2.74, 0.13670127021760575),
    (1.7, 1.62, 1.6, 7.7, 8.05, 7.95, 1030.2, 1.7, 0.0010756517574821776),
    (1.98, 2.14, 1.86, 6.0, 6.15, 6.25, 1022.5, 2.14, 0.02528013414487826),
    (1.86, 1.86, 1.94, 6.7, 7.05, 6.7, 1017.9, 2.34, 0.08780950374173216),
    (3.16, 3.44, 3.3, 6.45, 6.4, 7.1, 1005.0, 4.02, 0.9958476479517038),
    (2.68, 2.88, 2.56, 7.05, 6.9, 7.4, 1015.7, 2.88, 0.5067358303709357),
    (2.6, 2.66, 2.08, 6.6, 6.35, 6.6, 1021.5, 2.66, 0.1477430406318483),
    (1.96, 1.86, 1.42, 5.8, 5.55, 6.15, 1024.6, 1.96, 0.005215563735170206),
    (1.34, 1.32, 1.52, 6.25, 5.95, 5.9, 1017.8, 2.3, 0.03187322709137808),
    (4.04, 4.32, 3.54, 7.65, 7.5, 7.85, 994.1, 4.32, 0.9999004218870648),
]


def inputs(i):
    return dict(zip(FIELDS, REFERENCE[i][:-1], strict=True))


@pytest.mark.parametrize("lead", range(11))
def test_frozen_model_reproduces_original_forecasts(lead):
    result = score_trip(inputs(lead))
    expected = REFERENCE[lead][-1]
    assert result["risk"] == pytest.approx(expected, abs=1e-12)
    assert result["outside"] == (["hachijo_msl_hpa"] if lead == 2 else [])
    assert result["extrapolate"] is (lead == 2)
    total = result["avg"] + sum(result["parts"].values())
    assert total == pytest.approx(100 * (1 - expected), abs=1e-10)


def test_original_contributions_and_offshore_alerts_are_independent():
    row = inputs(1)
    result = score_trip(row)
    assert result["avg"] == pytest.approx(89.93003739804563, abs=1e-10)
    assert result["parts"] == pytest.approx(
        {
            "波高": -25.936802765863685,
            "波周期": -4.222605700712262,
            "海面気圧": 26.55924404676974,
        },
        abs=1e-10,
    )
    assert score_trip({**row, "o3": 4.8, "n15": 7.5}) == result
    assert all(v == 0 for v in score_trip(result["center"])["parts"].values())


def test_training_bounds_include_endpoints_and_list_all_outliers():
    row = inputs(1)
    bounds = score_trip(row)["bounds"]
    assert bounds["hachijo_msl_hpa"] == [987.0, 1029.6]
    for endpoint in (0, 1):
        assert not score_trip({k: limits[endpoint] for k, limits in bounds.items()})[
            "extrapolate"
        ]
    row.update(miyake_s=5.14, hachijo_msl_hpa=1030)
    assert score_trip(row)["outside"] == ["miyake_s", "hachijo_msl_hpa"]


@pytest.mark.parametrize("bad", [None, True, math.inf, -math.inf, math.nan, ""])
def test_bad_or_missing_weather_fails_instead_of_producing_a_score(bad):
    row = inputs(1)
    if bad is None:
        del row["allmax"]
    else:
        row["allmax"] = bad
    with pytest.raises(ValueError, match="allmax"):
        score_trip(row)


# Forecasts saved on December 22 for arrivals on December 26–28.
@pytest.mark.parametrize(
    "days, values, expected, outward",
    [
        (4, (2.84, 3.1, 2.84, 6.1, 6.05, 6.7, 1007.6, 3.88), 0.9815655589838198, False),
        (5, (2.86, 3.06, 2.74, 7.6, 7.2, 7.4, 1015.4, 3.2), 0.7868637558315409, False),
        (6, (2.2, 2.2, 1.86, 6.7, 6.5, 6.7, 1022.8, 2.2), 0.04207338190097201, True),
    ],
)
def test_dual_forecast_keeps_higher_risk_and_matching_wave_scores(
    days, values, expected, outward
):
    row = dict(zip(FIELDS, values, strict=True))
    original = score_trip(row)
    result = score_trip(row, days_to_arrival=days)
    assert tuple(row.values()) == values
    assert result["dual"] is True
    assert result["outward"] is outward
    assert result["risk"] == pytest.approx(expected, abs=1e-12)
    assert result["risk"] >= original["risk"]
    neutral = {**row, "hachijo_msl_hpa": result["center"]["hachijo_msl_hpa"]}
    expected_neutral = score_trip(neutral, days_to_arrival=days)
    assert expected_neutral["outward"] is outward
    assert result["wave_scores"]["both"] == pytest.approx(
        100 * (1 - expected_neutral["risk"]), abs=1e-10
    )


def test_return_waves_affect_only_the_round_trip_model():
    row = dict(zip(FIELDS, (2.2, 2.2, 1.86, 6.7, 6.5, 6.7, 1022.8, 2.3), strict=True))
    for days in (4, 5, 6):
        result = score_trip(row, days_to_arrival=days)
        assert result["risk"] == pytest.approx(0.04207338190097201, abs=1e-12)
    rough = {**row, "allmax": 4.0}
    assert score_trip(rough, days_to_arrival=5)["risk"] == score_trip(rough)["risk"]


@pytest.mark.parametrize("days", [0, 1, 2, 3, 7, 8, 9, 10, 11])
def test_other_horizons_keep_original_result(days):
    row = inputs(1)
    assert score_trip(row, days_to_arrival=days) == score_trip(row)


def test_dual_forecast_requires_both_models_in_range():
    # The original five-passage maximum can be valid when the outbound
    # maximum is below the outbound training minimum of 0.88 m.
    calm = {**inputs(1), "miyake_m": 0.8, "mikura_m": 0.8, "hachijo_m": 0.87}
    for row in (calm, inputs(2), {**inputs(1), "allmax": 9.0}):
        assert score_trip(row, days_to_arrival=4) == score_trip(row)
