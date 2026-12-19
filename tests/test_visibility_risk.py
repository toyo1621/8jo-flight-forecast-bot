import pytest

from flight_forecast.ensemble_evaluation import format_risk_summary, risk_labels
from flight_forecast.forecast_engine import predict_flight_probability


@pytest.mark.parametrize("visibility,label,factor", [
    (0, "特大", .6), (0.5, "特大", .6), (0.999, "特大", .6),
    (1, "大", .7), (1.3, "大", .7), (1.999, "大", .7),
    (2, "中", .8), (2.3, "中", .8), (2.999, "中", .8),
    (3, "小", .95), (4.3, "小", .95), (4.999, "小", .95),
    (5, None, 1), (10, None, 1), (None, None, 1),
])
def test_visibility_tiers(visibility, label, factor):
    result = predict_flight_probability(90, 3, 8, 20, visibility,
        history=[{"status": "運航", "wind_direction": 90, "wind_speed": 3, "wind_gusts": 8}] * 5)
    assert result["weather_factor"] == factor
    assert result["probability"] == min(97, factor * 100)
    if label:
        expected = f"視程不良リスク{label}"
        assert result["warning_msg"] == f"{expected}（{visibility:g}km）"
        assert risk_labels(result["warning_msg"]) == [expected]
        assert format_risk_summary({expected: 2}, 3) == f"{expected} (2/3通り)"
        assert result["weather_factors"] == {"visibility": factor}
    else:
        assert "視程不良リスク" not in result["warning_msg"]
        assert "visibility" not in result["weather_factors"]


def test_visibility_multiplies_southerly_risk():
    result = predict_flight_probability(185, 6.02, 13, 20, 2.3,
        history=[{"status": "運航", "wind_direction": 185, "wind_speed": 6.02, "wind_gusts": 13}] * 5)
    assert result["weather_factors"] == {"visibility": .8, "southerly": .9, "gust": .9875}
    assert result["probability"] == 71.1


@pytest.mark.parametrize("direction,speed,visibility,vis_factor,south_factor", [
    (210, 4, 1.999, .7, .975),
    (210, 4, 2, .8, .95),
    (210, 4, 2.999, .8, .95),
    (210, 4, 3, .90, .95),
    (210, 6.5, 4.999, .90, .90),
    (210, 6.5, 5, None, .95),
    (210, 4, None, None, .975),
    (190, 4, 3, .90, .90),   # small raised to medium
    (190, 6.5, 3, .95, .85),  # medium raised to large, no overlap
    (190, 9, 3, .95, .80),
])
def test_visibility_overlap_uses_final_southerly_tier(direction, speed, visibility, vis_factor, south_factor):
    weather = {"wind_direction": direction, "wind_speed": speed, "wind_gusts": 9,
               "visibility": visibility, "cloud_cover_low": 20}
    result = predict_flight_probability(**weather, history=[dict(weather, status="運航")] * 5)
    factors = {"southerly": south_factor}
    if vis_factor is not None:
        factors["visibility"] = vis_factor
    assert result["weather_factors"] == factors
    assert result["weather_factor"] == pytest.approx(south_factor * (vis_factor or 1))
