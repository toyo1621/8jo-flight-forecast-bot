import json
import re
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest
from flask import render_template

from flight_forecast.app_config import LOW_PROBABILITY_THRESHOLD
from flight_forecast.forecast_cache import (
    is_cached_forecast_fresh,
    load_cached_forecast_bundle,
    save_forecast_bundle,
)
from flight_forecast.forecast_engine import (
    MAX_PROBABILITY,
    find_similar_flights,
    predict_flight_probability,
)
from flight_forecast.presentation import (
    active_forecast_days,
    build_forecast_board,
    decorate_flight_for_display,
)
from flight_forecast.web_app import (
    BASE_DIR,
    FORECAST_DAYS,
    _select_evenly,
    _supplement_primary_forecast,
    _with_typhoon_impact,
    _with_typhoon_probability_adjustment,
    _with_typhoon_risk_summary,
    app,
    build_daily_forecasts,
    calculate_confidence,
    calculate_model_reference_probabilities,
    calculate_model_reference_risks,
    create_app,
    deterministic_risk_summary,
    fallback_confidence,
    fetch_forecast,
    fetch_typhoon_impacts,
    load_forecast_bundle,
    wind_direction_label,
)

JST = timezone(timedelta(hours=9))


SAMPLE_WEATHER = {
    "2026-06-20T08:00": {
        "wind_direction": 180.0,
        "wind_speed": 4.0,
        "wind_gusts": 7.0,
        "cloud_cover_low": 20.0,
        "visibility": 15.0,
        "pressure_msl": 1012.0,
        "surface_pressure": 1002.0,
    }
}


def typhoon_impact(level):
    return {
        "risk_level": level,
        "track_status": "confirmed",
        "score": 72,
        "factors": {"wind": 20, "rain": 10},
        "inputs": {"windSpeedMps": 8, "rainfallMm24h": 12},
    }


def test_build_daily_forecasts():
    result = {
        "probability": 88.0,
        "alert_required": False,
        "warning_msg": "なし",
        "data_count": 10,
        "step_used": 1,
    }
    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            SAMPLE_WEATHER,
            reference_date=date(2026, 6, 19),
            current_time=datetime(2026, 6, 19, 12, 0, tzinfo=JST),
        )

    assert days[0]["date_label"] == "6/20"
    assert days[0]["flights"][0]["number"] == "ANA1891(1便)"
    assert days[0]["flights"][0]["probability"] == 88.0
    assert days[0]["flights"][0]["jma_probability"] == 88.0
    assert [model["label"] for model in days[0]["flights"][0]["model_probabilities"]] == ["JMA"]
    assert days[0]["flights"][0]["wind_direction_label"] == "南"
    assert days[0]["confidence"]["grade"] is None
    assert days[0]["confidence"]["source"] == "lead_time_caution"


@pytest.mark.parametrize("day,weekday", [(20, "日"), (21, "月")])
def test_announced_cancellations_keep_scores_and_mark_all_three_flights(day, weekday):
    weather = {
        f"2026-09-{day}T{hour:02d}:00": {
            "wind_direction": 180.0,
            "wind_speed": 8.0,
            "wind_gusts": 15.0,
            "cloud_cover_low": 40.0,
            "visibility": 10.0,
            "precipitation": 0.0,
        }
        for hour in (8, 13, 17)
    }
    result = {
        "probability": 72.0,
        "alert_required": False,
        "warning_msg": "なし",
        "data_count": 10,
        "step_used": 1,
    }
    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            weather,
            reference_date=date(2026, 9, 18),
            current_time=datetime(2026, 9, 18, 12, 0, tzinfo=JST),
        )

    assert days[0]["service_announcement"]["label"] == "全便欠航（発表済み）"
    assert len(days[0]["flights"]) == 3
    assert [flight["probability"] for flight in days[0]["flights"]] == [72.0] * 3
    assert [flight["probability_symbol"] for flight in days[0]["flights"]] == ["△"] * 3
    assert {
        flight["service_announcement"]["flight_label"]
        for flight in days[0]["flights"]
    } == {"欠航（発表済み）"}

    with app.test_request_context("/"):
        body = render_template(
            "index.html",
            board=build_forecast_board(days, date(2026, 9, day)),
            error=None,
            updated_at="2026/09/18 12:00",
        )

    assert "全便欠航（発表済み）" in body
    assert f"9/{day}（{weekday}）はANA1891・ANA1893・ANA1895の全便欠航" in body
    assert body.count("欠航（発表済み）") == 4
    assert body.count("72.0") >= 3
    assert "参考スコアは予測値として残しています。" in body
    assert body.count('class="forecast-tile__score score-value score-value--cancelled"') == 3
    assert body.count('<span class="probability-symbol">×</span>') == 3
    assert body.count('<span class="probability-inline-symbol">×</span>') >= 3
    assert '<span class="probability-inline-symbol">△</span>' not in body
    assert '<span class="probability-inline-symbol">〇</span>' not in body
    assert "forecast-tile--cancelled" in body
    stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
    assert "text-decoration: line-through" not in stylesheet


def test_partial_cancellation_keeps_first_flight_and_all_prediction_scores():
    weather = {
        f"2026-10-06T{hour:02d}:00": {
            "wind_direction": 180.0, "wind_speed": 8.0, "wind_gusts": 15.0,
            "cloud_cover_low": 40.0, "visibility": 10.0, "precipitation": 0.0,
        }
        for hour in (8, 13, 17)
    }
    result = {
        "probability": 72.0, "alert_required": False, "warning_msg": "なし",
        "data_count": 10, "step_used": 1,
    }
    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            weather, reference_date=date(2026, 10, 6),
            current_time=datetime(2026, 10, 6, 7, tzinfo=JST),
        )
    flights = days[0]["flights"]
    assert [flight["probability"] for flight in flights] == [72.0] * 3
    assert flights[0]["service_announcement"] is None
    assert all(flight["service_announcement"]["status"] == "cancelled" for flight in flights[1:])
    with app.test_request_context("/"):
        body = render_template("index.html", board=build_forecast_board(days, date(2026, 10, 6)),
                               error=None, updated_at="2026/10/06 07:00")
    assert "2便・3便欠航（発表済み）" in body
    assert "全便欠航" not in body
    assert body.count('class="forecast-tile__score score-value score-value--cancelled"') == 2
    assert body.count('<span class="probability-symbol">×</span>') == 2
    assert body.count('<span class="probability-symbol score-symbol--caution">△</span>') == 1


def test_build_daily_forecasts_evaluates_each_ensemble_member_once():
    members = [
        {"_model": "gfs_seamless", "_member_id": "gfs_seamless:01", "wind_speed": 5.0},
        {"_model": "gfs_seamless", "_member_id": "gfs_seamless:02", "wind_speed": 6.0},
    ]
    calls = []

    def predictor(**weather):
        calls.append(weather)
        return {
            "probability": weather.get("wind_speed", 0.0),
            "alert_required": False,
            "warning_msg": "特になし",
            "data_count": 10,
            "step_used": 1,
        }

    with (
        patch("flight_forecast.web_app.predict_flight_probability", side_effect=predictor),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        build_daily_forecasts(
            SAMPLE_WEATHER,
            ensembles_by_time={"2026-06-20T08:00": members},
            reference_date=date(2026, 6, 19),
            current_time=datetime(2026, 6, 19, 12, 0, tzinfo=JST),
        )

    assert len(calls) == 1 + len(members)
    assert [call["wind_speed"] for call in calls] == [4.0, 5.0, 6.0]


def test_forecast_period_reaches_ten_days_ahead():
    assert FORECAST_DAYS == 11


def test_main_forecast_uses_jma_and_supplements_unavailable_fields():
    jma_response = Mock()
    jma_response.json.return_value = {
        "hourly": {
            "time": ["2026-06-20T08:00"],
            "wind_speed_10m": [5.0],
            "wind_direction_10m": [180.0],
            "wind_gusts_10m": [None],
            "cloud_cover_low": [20.0],
            "visibility": [None],
            "precipitation": [0.0],
        }
    }
    supplemental_response = Mock()
    supplemental_response.json.return_value = {
        "hourly": {
            "time": ["2026-06-20T08:00"],
            "wind_speed_10m": [7.0],
            "wind_direction_10m": [90.0],
            "wind_gusts_10m": [8.0],
            "cloud_cover_low": [80.0],
            "visibility": [15000.0],
            "precipitation": [3.0],
        }
    }
    with patch(
        "flight_forecast.web_app.requests.get",
        side_effect=[jma_response, supplemental_response],
    ) as get:
        result = fetch_forecast()

    jma_response.raise_for_status.assert_called_once()
    supplemental_response.raise_for_status.assert_called_once()
    assert get.call_args_list[0].kwargs["params"]["models"] == "jma_seamless"
    assert "models" not in get.call_args_list[1].kwargs["params"]
    assert get.call_args_list[0].kwargs["timeout"] == 10
    assert get.call_args_list[1].kwargs["timeout"] == 30
    assert result["2026-06-20T08:00"]["wind_speed"] == 5.0
    assert result["2026-06-20T08:00"]["wind_direction"] == 180.0
    assert result["2026-06-20T08:00"]["wind_gusts"] == 8.0
    assert result["2026-06-20T08:00"]["visibility"] == 15.0
    assert result["2026-06-20T08:00"]["precipitation"] == 0.0
    assert result["2026-06-20T08:00"]["pressure_msl"] is None
    assert result["2026-06-20T08:00"]["_primary_supplement_status"] == "complete"
    assert result["2026-06-20T08:00"]["_weather_field_sources"] == {
        "wind_direction": "jma",
        "wind_speed": "jma",
        "wind_gusts": "open_meteo_supplement",
        "cloud_cover_low": "jma",
        "visibility": "open_meteo_supplement",
        "precipitation": "jma",
    }


def test_main_forecast_keeps_jma_when_supplement_is_unavailable():
    primary = {
        "2026-06-20T08:00": {
            **SAMPLE_WEATHER["2026-06-20T08:00"],
            "wind_gusts": None,
            "visibility": None,
        }
    }

    with patch(
        "flight_forecast.web_app._fetch_deterministic_forecast",
        side_effect=[primary, ValueError("bad supplement")],
    ):
        result = fetch_forecast()

    weather = result["2026-06-20T08:00"]
    assert weather["wind_speed"] == 4.0
    assert weather["wind_gusts"] is None
    assert weather["visibility"] is None
    assert weather["_primary_supplement_status"] == "unavailable"
    assert weather["_weather_field_sources"]["wind_gusts"] == "missing"
    assert weather["_weather_field_sources"]["visibility"] == "missing"


def test_forecast_cache_write_failure_does_not_discard_live_forecast():
    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=SAMPLE_WEATHER),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", return_value={}),
        patch("flight_forecast.web_app.fetch_typhoon_impacts", return_value={}),
        patch("flight_forecast.web_app.save_forecast_bundle", side_effect=OSError("read-only cache")),
    ):
        bundle = load_forecast_bundle(lambda message: None)

    assert bundle["weather"] == SAMPLE_WEATHER
    assert bundle["source"] == "live"


def test_typhoon_impacts_use_jma_flight_risk_levels():
    response = Mock()
    response.json.return_value = {
        "source": "jma",
        "days": [
            {
                "date": "2026-07-13",
                "summaryRiskLevel": "severe",
                "targets": {"flight": {"riskLevel": "low"}},
            },
            {
                "date": "2026-07-14",
                "summaryRiskLevel": "high",
                "targets": {
                    "flight": {
                        "riskLevel": "medium",
                        "score": 42,
                        "factors": {"wind": 20},
                        "inputs": {"windSpeedMps": 8},
                    }
                },
            },
        ],
    }

    with patch("flight_forecast.web_app.requests.get", return_value=response) as get:
        impacts = fetch_typhoon_impacts()

    response.raise_for_status.assert_called_once()
    assert get.call_args.kwargs["params"] == {"source": "jma"}
    assert impacts["2026-07-13"]["risk_level"] == "low"
    assert impacts["2026-07-13"]["factor_breakdown_available"] is False
    assert impacts["2026-07-14"]["risk_level"] == "medium"
    assert impacts["2026-07-14"]["factors"] == {"wind": 20}
    assert impacts["2026-07-14"]["inputs"] == {"windSpeedMps": 8}


def test_typhoon_impacts_do_not_fall_back_to_summary_risk():
    response = Mock()
    response.json.return_value = {
        "source": "jma",
        "days": [
            {
                "date": "2026-07-13",
                "summaryRiskLevel": "severe",
                "targets": {"flight": {}},
            },
            {
                "date": "2026-07-14",
                "summaryRiskLevel": "low",
                "targets": {"flight": {"riskLevel": "medium"}},
            },
        ],
    }

    with patch("flight_forecast.web_app.requests.get", return_value=response):
        impacts = fetch_typhoon_impacts()

    assert list(impacts) == ["2026-07-14"]
    assert impacts["2026-07-14"]["risk_level"] == "medium"


def test_primary_supplement_reports_fields_that_remain_missing():
    primary = {
        "2026-06-20T08:00": {
            "wind_direction": 180.0,
            "wind_speed": 5.0,
            "wind_gusts": None,
            "cloud_cover_low": 20.0,
            "visibility": None,
            "precipitation": 0.0,
        }
    }
    supplement = {
        "2026-06-20T08:00": {
            "wind_direction": 90.0,
            "wind_speed": 9.0,
            "wind_gusts": 8.0,
            "cloud_cover_low": 80.0,
            "visibility": None,
            "precipitation": 4.0,
        }
    }

    result = _supplement_primary_forecast(primary, supplement)["2026-06-20T08:00"]

    assert result == {
        "wind_direction": 180.0,
        "wind_speed": 5.0,
        "wind_gusts": 8.0,
        "cloud_cover_low": 20.0,
        "visibility": None,
        "precipitation": 0.0,
        "_primary_supplement_status": "partial",
        "_weather_field_sources": {
            "wind_direction": "jma",
            "wind_speed": "jma",
            "wind_gusts": "open_meteo_supplement",
            "cloud_cover_low": "jma",
            "visibility": "missing",
            "precipitation": "jma",
        },
    }


def test_daily_forecast_keeps_target_flights_when_required_weather_is_missing():
    weather = {
        "2026-06-20T08:00": {
            **SAMPLE_WEATHER["2026-06-20T08:00"],
            "wind_direction": None,
        }
    }

    days = build_daily_forecasts(
        weather,
        reference_date=date(2026, 6, 19),
        current_time=datetime(2026, 6, 19, 12, 0, tzinfo=JST),
    )

    assert len(days) == 1
    assert len(days[0]["flights"]) == 3
    assert days[0]["flights"][0]["calculation_status"] == "weather_missing"
    assert days[0]["flights"][0]["probability"] is None


def test_daily_forecast_keeps_a_missing_intermediate_date_as_unavailable():
    weather = {
        "2026-06-20T08:00": SAMPLE_WEATHER["2026-06-20T08:00"],
        "2026-06-22T08:00": SAMPLE_WEATHER["2026-06-20T08:00"],
    }

    with (
        patch(
            "flight_forecast.web_app.predict_flight_probability",
            return_value={"probability": 88.0, "calculation_status": "available"},
        ),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            weather,
            current_time=datetime(2026, 6, 19, 12, 0, tzinfo=JST),
        )

    assert [day["date"] for day in days] == ["2026-06-20", "2026-06-21", "2026-06-22"]
    assert days[1]["unavailable_flight_count"] == 3
    assert all(flight["calculation_status"] == "weather_missing" for flight in days[1]["flights"])


def test_typhoon_risk_uses_external_impact_multipliers():
    result = {"probability": 97.0, "warning_msg": "特になし", "alert_required": False}

    quiet = _with_typhoon_impact(result, typhoon_impact("low"))
    small = _with_typhoon_impact(result, typhoon_impact("medium"))
    medium = _with_typhoon_impact(result, typhoon_impact("high"))
    large = _with_typhoon_impact(result, typhoon_impact("severe"))

    assert quiet["probability"] == result["probability"]
    assert quiet["typhoon_factor"] == 1.0
    assert quiet["typhoon_adjustment_status"] == "not_applicable"
    assert small["probability"] == 87.3
    assert small["warning_msg"] == "台風接近リスク小"
    assert medium["probability"] == 77.6
    assert medium["warning_msg"] == "台風接近リスク中"
    assert large["probability"] == 67.9
    assert large["warning_msg"] == "台風接近リスク大"
    assert all(item["alert_required"] is True for item in (small, medium, large))
    assert _with_typhoon_risk_summary("台風接近リスク", typhoon_impact("severe")) == "台風接近リスク大"


def test_typhoon_factor_is_kept_separate_from_weather_factor():
    result = {
        "probability": 72.0,
        "base_probability": 80.0,
        "weather_factor": 0.9,
        "weather_factors": {"low_cloud": 0.9},
        "warning_msg": "低層雲の影響注意",
        "alert_required": True,
    }

    adjusted = _with_typhoon_impact(result, typhoon_impact("severe"))

    assert adjusted["probability"] == 50.4
    assert adjusted["typhoon_factor"] == 0.7
    assert adjusted["factor_ablation"] == {
        "base": 80.0,
        "weather_only": 72.0,
        "typhoon_only": 56.0,
        "combined": 50.4,
    }


def test_typhoon_factor_breakdown_missing_keeps_warning_without_numeric_adjustment():
    result = {"probability": 80.0, "warning_msg": "特になし", "alert_required": False}

    adjusted = _with_typhoon_impact(result, {"risk_level": "severe", "track_status": "confirmed"})

    assert adjusted["probability"] == 80.0
    assert adjusted["typhoon_factor"] is None
    assert adjusted["typhoon_adjustment_status"] == "warning_only"
    assert "数値補正なし" in adjusted["warning_msg"]


@pytest.mark.parametrize(
    ("track_status", "expected"),
    [
        ("no_active_typhoon", "広域の気象影響（参考・数値補正なし）"),
        ("unconfirmed", "台風進路未確認"),
        (None, "台風進路未確認"),
    ],
)
def test_typhoon_without_verified_track_keeps_weather_score_and_warning(track_status, expected):
    result = {
        "probability": 72.0,
        "base_probability": 80.0,
        "weather_factor": 0.9,
        "warning_msg": "強風注意小",
    }
    impact = typhoon_impact("medium")
    if track_status is None:
        impact.pop("track_status")
    else:
        impact["track_status"] = track_status

    adjusted = _with_typhoon_impact(result, impact)

    assert adjusted["probability"] == 72.0
    assert adjusted["typhoon_adjustment_status"] == "warning_only"
    assert adjusted["factor_ablation"]["combined"] == 72.0
    displayed = expected if track_status == "no_active_typhoon" else f"{expected}（数値補正なし）"
    assert adjusted["warning_msg"] == f"強風注意小、{displayed}"
    assert deterministic_risk_summary(adjusted) == f"強風注意小、{expected}"
    assert _with_typhoon_probability_adjustment(87.6, impact) == 87.6
    assert _with_typhoon_risk_summary("強風注意小 (2/31通り)", impact) == f"強風注意小 (2/31通り)、{expected}"


def test_typhoon_numeric_adjustment_can_be_disabled_for_small_samples():
    result = {"probability": 80.0, "warning_msg": "特になし", "alert_required": False}

    with patch("flight_forecast.web_app.TYPHOON_NUMERIC_ADJUSTMENT_ENABLED", False):
        adjusted = _with_typhoon_impact(result, typhoon_impact("severe"))

    assert adjusted["probability"] == 80.0
    assert adjusted["typhoon_adjustment_status"] == "warning_only"


def test_typhoon_risk_does_not_turn_unavailable_into_a_number():
    result = {
        "probability": None,
        "calculation_status": "insufficient_history",
        "warning_msg": "過去実績が4件のため、統計参考値を算出できません。",
        "alert_required": False,
    }

    adjusted = _with_typhoon_impact(result, typhoon_impact("severe"))

    assert adjusted == result


def test_typhoon_risk_applies_to_all_flights_on_same_day():
    base_weather = {
        "wind_direction": 240.0,
        "wind_speed": 4.0,
        "wind_gusts": 8.0,
        "cloud_cover_low": 20.0,
        "visibility": 15.0,
        "precipitation": 0.0,
        "pressure_msl": 1010.0,
        "surface_pressure": 1000.0,
    }
    weather = {
        "2026-06-28T08:00": {**base_weather, "pressure_msl": 1004.8},
        "2026-06-28T13:00": base_weather,
        "2026-06-28T17:00": base_weather,
    }
    result = {"probability": 97.0, "warning_msg": "特になし", "alert_required": False}

    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            weather,
            reference_date=date(2026, 6, 24),
            current_time=datetime(2026, 6, 24, 10, 0, tzinfo=JST),
            typhoon_impacts_by_date={"2026-06-28": typhoon_impact("severe")},
        )

    assert [flight["probability"] for flight in days[0]["flights"]] == [67.9, 67.9, 67.9]
    assert all("台風接近リスク大" in flight["warning_msg"] for flight in days[0]["flights"])


def test_low_typhoon_impact_does_not_adjust_next_week():
    base_weather = {
        **SAMPLE_WEATHER["2026-06-20T08:00"],
        "precipitation": 0.0,
    }
    weather = {
        f"2026-06-28T{hour:02d}:00": base_weather
        for hour in (8, 13, 17)
    }
    result = {"probability": 97.0, "warning_msg": "特になし", "alert_required": False}

    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            weather,
            reference_date=date(2026, 6, 24),
            current_time=datetime(2026, 6, 24, 10, 0, tzinfo=JST),
            typhoon_impacts_by_date={"2026-06-28": "low"},
        )

    assert [flight["probability"] for flight in days[0]["flights"]] == [91.0, 91.0, 91.0]
    assert all("台風接近リスク" not in flight["warning_msg"] for flight in days[0]["flights"])


def test_missing_typhoon_impact_is_not_assumed_low():
    result = {"probability": 97.0, "warning_msg": "特になし", "alert_required": False}
    weather = {"2026-06-28T08:00": SAMPLE_WEATHER["2026-06-20T08:00"]}

    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(
            weather,
            reference_date=date(2026, 6, 24),
            current_time=datetime(2026, 6, 24, 10, 0, tzinfo=JST),
            typhoon_impacts_by_date={},
        )

    assert days[0]["flights"][0]["probability"] == 91.0
    assert "台風接近リスク" not in days[0]["flights"][0]["warning_msg"]


def test_today_flight_is_explicitly_marked_after_arrival_plus_30_minutes():
    weather = {
        f"2026-06-20T{hour:02d}:00": SAMPLE_WEATHER["2026-06-20T08:00"]
        for hour in (8, 13, 17)
    }
    current_time = datetime(2026, 6, 20, 9, 1, tzinfo=JST)

    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value={"probability": 88.0}),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(weather, current_time=current_time)

    assert [flight["raw_number"] for flight in days[0]["flights"]] == [
        "ANA1891",
        "ANA1893",
        "ANA1895",
    ]
    assert days[0]["flights"][0]["calculation_status"] == "expired"
    assert days[0]["flights"][1]["calculation_status"] == "available"


def test_ended_flights_keep_their_home_slot_without_scores_or_dialogs():
    days = build_daily_forecasts(
        SAMPLE_WEATHER, current_time=datetime(2026, 6, 20, 22, 0, tzinfo=JST)
    )
    with app.app_context():
        body = render_template(
            "index.html", board=build_forecast_board(days, date(2026, 6, 20)), error=None,
            updated_at="2026/06/20 22:00",
        )
    assert body.count('class="forecast-tile__empty">予測表示終了') == 3
    assert 'id="flight-2026-06-20-ANA1891"' in body
    assert 'id="date-2026-06-20"' in body
    assert 'class="forecast-tile__score' not in body
    assert 'id="detail-2026-06-20-ANA1891"' not in body


def test_active_forecasts_keep_missing_and_future_flights():
    days = [{"date": "2026-09-06", "flights": [
        {"calculation_status": "expired"},
        {"calculation_status": "weather_missing"},
        {"calculation_status": "available"},
    ]}]
    assert [f["calculation_status"] for f in active_forecast_days(days)[0]["flights"]] == [
        "weather_missing", "available",
    ]
    assert len(days[0]["flights"]) == 3


def test_today_flight_remains_at_exactly_arrival_plus_30_minutes():
    current_time = datetime(2026, 6, 20, 9, 0, tzinfo=JST)

    with (
        patch("flight_forecast.web_app.predict_flight_probability", return_value={"probability": 88.0}),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
    ):
        days = build_daily_forecasts(SAMPLE_WEATHER, current_time=current_time)

    assert days[0]["flights"][0]["raw_number"] == "ANA1891"


def test_wind_direction_label_uses_sixteen_points():
    assert wind_direction_label(0) == "北"
    assert wind_direction_label(45) == "北東"
    assert wind_direction_label(225) == "南西"
    assert wind_direction_label(359) == "北"
    assert wind_direction_label(None) is None


def test_find_similar_flights_includes_all_flights_and_orders_by_weather():
    history = [
        {"date": "2026-01-01", "flight_number": "ANA1891", "flight_display_name": "ANA1891(1便)", "status": "通常", "status_reason": None, "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": 10.0},
        {"date": "2026-01-02", "flight_number": "ANA1891", "flight_display_name": "ANA1891(1便)", "status": "欠航", "status_reason": "強風", "wind_direction": 260.0, "wind_speed": 14.0, "wind_gusts": 20.0, "cloud_cover_low": 90.0, "visibility": 5.0},
        {"date": "2026-01-03", "flight_number": "ANA1893", "flight_display_name": "ANA1893(2便)", "status": "通常", "status_reason": None, "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": 10.0},
    ]
    weather = {"wind_direction": 182.0, "wind_speed": 5.2, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": 10.0}

    with patch("flight_forecast.forecast_engine.load_detailed_history", return_value=history):
        result = find_similar_flights("ANA1891", weather)

    assert [row["date"] for row in result] == ["2026-01-03", "2026-01-01"]
    assert result[0]["date_label"] == "2026/01/03"
    assert result[0]["flight_display_name"] == "ANA1893(2便)"


def test_forecast_domain_functions_accept_injected_history_without_bigquery():
    history = [{"flight_number": "ANA1891", "status": "運航", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 5
    with patch("flight_forecast.forecast_engine.load_history", side_effect=AssertionError("BigQuery called")):
        result = predict_flight_probability(
            180.0,
            5.0,
            8.0,
            20.0,
            15.0,
            flight_number="ANA1891",
            history=history,
        )

    assert result["calculation_status"] == "available"
    assert result["probability"] == 95.0


def test_similar_flight_search_accepts_injected_history_without_bigquery():
    history = [
        {
            "date": "2026-01-01",
            "flight_number": "ANA1891",
            "status": "運航",
            "wind_direction": 180.0,
            "wind_speed": 5.0,
            "wind_gusts": 8.0,
        }
    ]
    with patch("flight_forecast.forecast_engine.load_detailed_history", side_effect=AssertionError("BigQuery called")):
        result = find_similar_flights(
            "ANA1891",
            {"wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0},
            history=history,
        )

    assert result[0]["date"] == "2026-01-01"


def test_find_similar_flights_prefers_recent_date_when_wind_is_equal():
    history = [
        {"date": "2026-01-01", "flight_number": "ANA1891", "flight_display_name": "ANA1891(1便)", "status": "通常", "status_reason": None, "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": None},
        {"date": "2026-01-02", "flight_number": "ANA1891", "flight_display_name": "ANA1891(1便)", "status": "通常", "status_reason": None, "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": 10.0},
    ]
    weather = {"wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": 10.0}

    with patch("flight_forecast.forecast_engine.load_detailed_history", return_value=history):
        result = find_similar_flights("ANA1891", weather, limit=1)

    assert result[0]["date"] == "2026-01-02"


def test_find_similar_flights_excludes_outside_direction_even_with_similar_visibility():
    base = {"flight_number": "ANA1891", "flight_display_name": "ANA1891(1便)", "status": "通常", "status_reason": None}
    history = [
        {**base, "date": "2026-01-01", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 20.0, "visibility": 15.0},
        {**base, "date": "2026-01-02", "wind_direction": 210.0, "wind_speed": 6.0, "wind_gusts": 9.0, "cloud_cover_low": 90.0, "visibility": 4.0},
    ]
    weather = {"wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0, "cloud_cover_low": 95.0, "visibility": 3.0}

    with patch("flight_forecast.forecast_engine.load_detailed_history", return_value=history):
        result = find_similar_flights("ANA1891", weather, limit=1)

    assert result[0]["date"] == "2026-01-01"


def test_find_similar_flights_prioritizes_matching_strong_wind_and_direction():
    base = {"flight_number": "ANA1891", "flight_display_name": "ANA1891(1便)", "status": "通常", "status_reason": None, "cloud_cover_low": 30.0, "visibility": 15.0}
    history = [
        {**base, "date": "2026-01-01", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 8.0},
        {**base, "date": "2026-01-02", "wind_direction": 245.0, "wind_speed": 13.0, "wind_gusts": 19.0},
    ]
    weather = {"wind_direction": 250.0, "wind_speed": 14.0, "wind_gusts": 20.0, "cloud_cover_low": 30.0, "visibility": 15.0}

    with patch("flight_forecast.forecast_engine.load_detailed_history", return_value=history):
        result = find_similar_flights("ANA1891", weather, limit=1)

    assert result[0]["date"] == "2026-01-02"


def test_low_cloud_warning_uses_precise_wording():
    with patch("flight_forecast.forecast_engine.load_history", return_value=[{"status": "通常", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 5):
        result = predict_flight_probability(180.0, 5.0, 8.0, 100.0, 15.0)

    assert result["warning_msg"] == (
        "南風リスク中、低層雲の影響注意 (低層雲量 100.0%)、"
        "強風注意小 (予報風速: 5.0 m/s)"
    )


def test_probability_without_history_is_unavailable():
    with patch("flight_forecast.forecast_engine.load_history", return_value=[]):
        result = predict_flight_probability(180.0, 3.0, 5.0, 10.0, 20.0)

    assert MAX_PROBABILITY == 97.0
    assert result["probability"] is None
    assert result["calculation_status"] == "insufficient_history"
    assert result["reason_code"] == "similar_history_below_minimum"
    assert result["data_count"] == 0
    assert "算出できません" in result["warning_msg"]


def test_probability_with_fewer_than_minimum_history_rows_is_unavailable():
    with patch("flight_forecast.forecast_engine.load_history", return_value=[{"status": "通常", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 4):
        result = predict_flight_probability(180.0, 3.0, 5.0, 10.0, 20.0)

    assert result["probability"] is None
    assert result["calculation_status"] == "insufficient_history"
    assert result["reason_code"] == "similar_history_below_minimum"
    assert result["data_count"] == 4


def test_probability_history_uses_all_flight_numbers():
    history = [
        *( [{"flight_number": "ANA1891", "status": "運航", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 3 ),
        *( [{"flight_number": "ANA1891", "status": "欠航", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 2 ),
        *( [{"flight_number": "ANA1893", "status": "欠航", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 5 ),
    ]
    with patch("flight_forecast.forecast_engine.load_history", return_value=history):
        first = predict_flight_probability(180.0, 5.0, 8.0, 20.0, 15.0, flight_number="ANA1891")
        second = predict_flight_probability(180.0, 5.0, 8.0, 20.0, 15.0, flight_number="ANA1893")

    assert first["probability"] == 28.5
    assert second["probability"] == 28.5
    assert first["history_flight_number"] == "all_flights"
    assert first["history_fingerprint"] == second["history_fingerprint"]


def test_low_cloud_and_softened_secondary_wind_adjustments():
    history = [{"status": "通常", "wind_direction": 210.0, "wind_speed": 18.0, "wind_gusts": 18.5}] * 3 + [{"status": "欠航", "wind_direction": 210.0, "wind_speed": 18.0, "wind_gusts": 18.5}] * 6
    with patch("flight_forecast.forecast_engine.load_history", return_value=history):
        result = predict_flight_probability(210.0, 18.09, 18.5, 85.0, 12.2)

    assert result["data_count"] == 9
    assert result["probability"] == 24.5
    assert result["weather_factors"] == {"low_cloud": 0.9, "southerly": 0.85, "gust": 0.9625}
    assert result["weather_factor"] == 0.736313


def test_visibility_low_cloud_and_gust_adjustments_are_tiered():
    history = [{"status": "通常", "wind_direction": 210.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 10
    with patch("flight_forecast.forecast_engine.load_history", return_value=history):
        extreme_visibility = predict_flight_probability(210.0, 5.0, 8.0, 20.0, 0.9)
        severe_visibility = predict_flight_probability(210.0, 5.0, 8.0, 20.0, 1.0)
        moderate_visibility = predict_flight_probability(210.0, 5.0, 8.0, 20.0, 3.0)
        clear_visibility = predict_flight_probability(210.0, 5.0, 8.0, 20.0, 5.0)
        severe_low_cloud = predict_flight_probability(210.0, 5.0, 8.0, 96.0, 15.0)
        severe_gust = predict_flight_probability(210.0, 5.0, 20.3, 20.0, 15.0,
            history=[{**r, "wind_gusts": 20.3} for r in history])

    assert extreme_visibility["probability"] == 58.5
    assert severe_visibility["probability"] == 68.2
    assert moderate_visibility["probability"] == 85.5
    assert clear_visibility["probability"] == 97.0
    assert severe_low_cloud["probability"] == 73.1
    assert severe_gust["probability"] == 79.0


def test_adjusted_visibility_factor_keeps_heavy_rain_and_gust_penalties():
    history = [{"status": "通常", "wind_direction": 98.0, "wind_speed": 6.77, "wind_gusts": 16.5}] * 10
    with patch("flight_forecast.forecast_engine.load_history", return_value=history):
        result = predict_flight_probability(
            98.0,
            6.77,
            16.5,
            20.0,
            2.1,
            precipitation=9.1,
        )

    assert result["weather_factors"] == {
        "visibility": 0.8,
        "precipitation": 0.7,
        "gust": 0.925,
        "wind": 0.975,
    }
    assert result["weather_factor"] == 0.50505
    assert result["probability"] == 50.5


def test_light_rain_compounds_with_southerly_wind_risk():
    history = [{"status": "通常", "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 10.0}] * 10
    with patch("flight_forecast.forecast_engine.load_history", return_value=history):
        dry = predict_flight_probability(180.0, 5.0, 8.0, 20.0, 15.0, precipitation=1.49)
        rainy = predict_flight_probability(180.0, 5.0, 8.0, 20.0, 15.0, precipitation=2.0)

    assert dry["probability"] == 95.0
    assert rainy["probability"] == 85.5
    assert "降水注意弱" in rainy["warning_msg"]


def test_southerly_wind_warning_includes_boundary_values():
    with patch("flight_forecast.forecast_engine.load_history", return_value=[
        {"status": "通常", "wind_direction": direction, "wind_speed": 5.0, "wind_gusts": 10.0}
        for direction in (120, 240) for _ in range(5)
    ]):
        lower = predict_flight_probability(120.0, 5.0, 10.0, 20.0, 15.0)
        upper = predict_flight_probability(240.0, 5.0, 10.0, 20.0, 15.0)

    assert "南風リスク中" in lower["warning_msg"]
    assert "南風リスク小" in upper["warning_msg"]
    assert lower["alert_required"] is True


def test_southerly_wind_warning_requires_direction_and_speed():
    with patch("flight_forecast.forecast_engine.load_history", return_value=[{"status": "通常", "wind_direction": 180.0, "wind_speed": 9.0, "wind_gusts": 10.0}] * 5):
        weak = predict_flight_probability(180.0, 3.99, 10.0, 20.0, 15.0)
        outside = predict_flight_probability(241.0, 9.0, 10.0, 20.0, 15.0)

    assert "南風リスク" not in weak["warning_msg"]
    assert "南風リスク" not in outside["warning_msg"]


def test_september_eighth_final_flight_southerly_warning():
    with patch("flight_forecast.forecast_engine.load_history", return_value=[{"status": "通常", "wind_direction": 185.0, "wind_speed": 6.02, "wind_gusts": 10.0}] * 5):
        result = predict_flight_probability(185.0, 6.02, 13.0, 30.0, 13.0)
    assert "南風リスク中" in result["warning_msg"]
    assert result["weather_factor"] == 0.938125
    assert result["alert_required"] is True



def test_calculate_confidence_uses_ensemble_spread():
    members = [
        {
            "_model": "gfs_seamless",
            "wind_direction": 180.0,
            "wind_speed": float(value),
            "wind_gusts": 7.0,
            "cloud_cover_low": 20.0,
            "visibility": 15.0,
        }
        for value in range(40)
    ]

    with patch(
        "flight_forecast.web_app.predict_flight_probability",
        side_effect=lambda **weather: {"probability": weather["wind_speed"]},
    ):
        confidence = calculate_confidence(members)

    assert confidence["grade"] == "D"
    assert confidence["member_count"] == 40
    assert confidence["source"] == "ensemble_partial"
    assert confidence["models"]["gfs_seamless"]["valid_member_count"] == 40


def test_calculate_confidence_ignores_unavailable_member_predictions():
    members = [
        {"_model": "gfs_seamless", "wind_direction": 180.0, "wind_speed": 5.0}
        for _ in range(20)
    ]

    with patch(
        "flight_forecast.web_app.predict_flight_probability",
        return_value={"probability": None, "calculation_status": "insufficient_history"},
    ):
        confidence = calculate_confidence(members)

    assert confidence["grade"] is None
    assert confidence["source"] == "unavailable"
    assert confidence["models"]["gfs_seamless"]["status"] == "insufficient_history"


def test_model_reference_probabilities_use_each_models_median():
    members = [
        {"_model": "gfs_seamless", "wind_speed": value}
        for value in (10.0, 20.0, 30.0)
    ] + [
        {"_model": "ecmwf_ifs025", "wind_speed": value}
        for value in (40.0, 50.0)
    ]
    with patch(
        "flight_forecast.web_app.predict_flight_probability",
        side_effect=lambda **weather: {"probability": weather["wind_speed"]},
    ):
        probabilities = calculate_model_reference_probabilities(members)

    assert probabilities == {"gfs_seamless": 20.0, "ecmwf_ifs025": 45.0}


def test_model_reference_risks_summarize_each_model_members():
    members = [
        {"_model": "gfs_seamless", "wind_speed": 9.0},
        {"_model": "gfs_seamless", "wind_speed": 12.0},
        {"_model": "ecmwf_ifs025", "wind_speed": 4.0, "cloud_cover_low": 95.0},
    ]

    with patch(
        "flight_forecast.web_app.predict_flight_probability",
        side_effect=[
            {"warning_msg": "特になし"},
            {"warning_msg": "強風注意 (予報風速: 12.0 m/s)"},
            {"warning_msg": "低層雲の影響注意 (低層雲量 95.0%)"},
        ],
    ):
        risks = calculate_model_reference_risks(members, SAMPLE_WEATHER["2026-06-20T08:00"])

    assert risks == {
        "gfs_seamless": "強風注意 (1/2通り)",
        "ecmwf_ifs025": "低層雲の影響注意 (1/1通り)",
    }


def test_deterministic_risk_summary_keeps_jma_risk_labels():
    assert deterministic_risk_summary({"warning_msg": "特になし"}) == "特になし"
    assert deterministic_risk_summary(
        {"warning_msg": "突風注意 (予報突風: 16.0 m/s)、台風接近リスク小"}
    ) == "突風注意、台風接近リスク"


def test_confidence_note_uses_short_wording():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    notes = (BASE_DIR / "templates" / "_forecast_confidence_notes.html").read_text(encoding="utf-8")

    assert "予報シナリオの一致度" in template
    assert "{{ day.confidence.valid_member_count }}・期待{{ day.confidence.expected_member_count }}通り" in notes


def test_mobile_css_prevents_horizontal_overflow():
    stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")

    assert "overflow-x: clip" in stylesheet
    assert ".header::after { right: 0; width: 55%; }" in stylesheet


def test_stylesheet_url_has_cache_buster():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")

    assert 'href="{{ asset_prefix }}static/styles.css?v=' in template


def test_template_includes_quick_guide_for_non_experts():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")

    assert 'class="quick-guide"' in template
    assert "◎95以上 / 〇75以上 / △35以上 / ×35未満" in template
    assert "比較欄にはGFS・ECMWF・JMAを併記" in template
    assert ".quick-guide" in stylesheet


def test_template_includes_forecast_flight_index():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")

    assert 'class="forecast-index"' in template
    assert 'href="flights/{{ page.number|lower }}/"' in template
    assert ".forecast-index-links" in stylesheet


def test_orange_flight_style_depends_on_probability_below_sixty():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")

    assert "{% if flight.is_low_probability %} flight--low-probability{% endif %}" in template
    assert LOW_PROBABILITY_THRESHOLD == 60.0
    assert "flight.alert_required" not in template
    assert ".flight--low-probability .probability" in stylesheet
    assert ".flight--alert" not in stylesheet


def test_flight_card_shows_model_reference_probabilities_with_threshold_styles():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")

    assert 'class="model-probabilities"' in template
    assert "{% for model in flight.model_probabilities %}" in template
    assert 'src="{{ asset_prefix }}{{ model.flag_path }}"' in template
    assert "model-probability--{{ model.tone }}" in template
    assert "モデル別リスク" in template
    assert "model-risk--{{ model.risk_tone }}" in template
    assert "JMA主予報 / 過去実績×リスクによる参考スコア" in template
    assert "詳しく見る(運航実績・気象情報)" in template
    assert ".model-probability--ok" in stylesheet
    assert ".model-probability--low" in stylesheet
    assert ".flight-meta" in stylesheet
    assert ".model-flag" in stylesheet
    assert "flight.probability_symbol" in template
    assert "model.symbol" in template
    assert ".probability-symbol" in stylesheet
    assert ".probability-inline-symbol" in stylesheet
    assert ".probability small" in stylesheet


def test_probability_symbol_thresholds_render_in_template():
    flight = decorate_flight_for_display({
        "date": "2026-06-20",
        "number": "ANA1891(1便)",
        "raw_number": "ANA1891",
        "time": "08:30",
        "probability": 96.0,
        "gfs_probability": 76.0,
        "ecmwf_probability": 34.9,
        "jma_probability": 96.0,
        "warning_msg": "なし",
        "wind_direction": 180.0,
        "wind_direction_label": "南",
        "wind_speed": 4.0,
        "wind_gusts": 7.0,
        "cloud_cover_low": 20.0,
        "visibility": 15.0,
        "similar_history": [],
    })
    day = {
        "date": "2026-06-20",
        "date_label": "6/20",
        "weekday": "土",
        "flights": [flight],
        "confidence": {"grade": "A", "label": "10ポイント以内", "source": "lead_time", "lead_days": 1},
    }
    with app.test_request_context("/"):
        body = render_template("index.html", board=build_forecast_board([day], date(2026, 6, 20)),
                               error=None, updated_at="2026/06/20 00:00")

    assert "◎</span><strong>96.0" in body
    _, dialog = body.split('<dialog class="flight-dialog"', 1)
    assert "〇</span>76.0 / 100" in dialog
    assert "×</span>34.9 / 100" in dialog
    assert "JP" in body
    assert "JMA" in body


def test_home_highlights_triangle_symbols_without_recoloring_scores():
    today = date(2026, 6, 20)
    flight = decorate_flight_for_display({
        "number": "ANA1891(1便)",
        "raw_number": "ANA1891",
        "time": "08:30",
        "probability": 70.0,
        "gfs_probability": 76.0,
        "jma_probability": 70.0,
        "similar_history": [],
    })
    day = {
        "date": today.isoformat(),
        "date_label": "6/20",
        "weekday": "土",
        "flights": [flight],
        "confidence": {"grade": "A", "label": "10ポイント以内"},
    }
    weekly_day = {**day, "date": "2026-06-23", "date_label": "6/23", "weekday": "火"}
    with app.test_request_context("/"):
        home = render_template("index.html", board=build_forecast_board([day, weekly_day], today))
        daily = render_template("index.html", page_variant="date", days=[day], today_day=day)

    assert 'class="probability-symbol score-symbol--caution">△</span><strong>70.0' in home
    assert 'class="week-value">' in home
    assert 'class="week-symbol score-symbol--caution" aria-hidden="true">△</span>70.0' in home
    assert 'class="score-symbol--caution">△</span> 70.0 / 100' in home
    assert home.count('class="probability-inline-symbol score-symbol--caution">△</span>70.0 / 100') == 2
    assert 'class="probability-inline-symbol">〇</span>76.0 / 100' in home
    assert "score-symbol--caution" not in daily


@pytest.mark.parametrize("cancelled", [False, True])
def test_insufficient_probability_renders_as_unavailable_without_percent(cancelled):
    flight = decorate_flight_for_display(
        {
            "date": "2026-06-20",
            "number": "ANA1891(1便)",
            "raw_number": "ANA1891",
            "time": "08:30",
            "probability": None,
            "calculation_status": "insufficient_history",
            "warning_msg": "過去実績が4件のため、統計参考値を算出できません。",
            "wind_direction": 180.0,
            "wind_direction_label": "南",
            "wind_speed": 4.0,
            "wind_gusts": 7.0,
            "cloud_cover_low": 20.0,
            "visibility": 15.0,
            "precipitation": None,
            "pressure_msl": None,
            "similar_history": [],
        }
    )
    if cancelled:
        flight["service_announcement"] = {
            "status": "cancelled",
            "flight_label": "欠航（発表済み）",
        }
    day = {
        "date": "2026-06-20",
        "date_label": "6/20",
        "weekday": "土",
        "flights": [flight],
        "confidence": {"grade": "A", "label": "10ポイント以内", "source": "lead_time", "lead_days": 1},
    }
    with app.test_request_context("/"):
        body = render_template("index.html", board=build_forecast_board([day], date(2026, 6, 20)),
                               error=None, updated_at="2026/06/20 00:00")

    assert 'class="forecast-tile__empty">算出不可' in body
    if cancelled:
        assert "公式発表：欠航（発表済み）" in body
        stylesheet = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
        assert ".forecast-tile--cancelled .forecast-tile__empty { color: #8e99a3; }" in stylesheet
    else:
        assert "公式発表：" not in body
    assert "算出不可" in body
    assert "None%" not in body


def test_cancelled_unavailable_score_is_gray_on_flight_page():
    flight = {
        "service_announcement": {"status": "cancelled", "flight_label": "欠航（発表済み）"},
        "calculation_status": "insufficient_history",
        "warning_msg": "なし",
    }
    page = {
        "number": "ANA1893",
        "label": "ANA1893(2便)",
        "arrival_time": "13:10",
        "forecasts": [{"day": {"date": "2026-09-21", "date_label": "9/21", "weekday": "月"}, "flight": flight}],
        "confirmed_count": 0,
        "records": [],
    }
    with app.test_request_context("/flight/ANA1893/"):
        body = render_template(
            "flight_page.html", page=page, page_url="https://example.com/", structured_data={}
        )

    assert '<span class="score-value--cancelled">算出不可</span>' in body


def test_flag_icon_assets_exist():
    assert (BASE_DIR / "static" / "flags" / "us.svg").exists()
    assert (BASE_DIR / "static" / "flags" / "eu.svg").exists()
    assert (BASE_DIR / "static" / "flags" / "jp.svg").exists()


def test_forecast_cache_write_is_atomic_and_rejects_future_timestamp(tmp_path):
    cache_file = tmp_path / "nested" / "forecast.json"
    save_forecast_bundle(
        {"2026-06-20T08:00": SAMPLE_WEATHER["2026-06-20T08:00"]},
        cache_file=cache_file,
        source_updated_at={"weather": "2026-06-20T00:00:00+09:00"},
    )
    assert cache_file.exists()
    assert not list(cache_file.parent.glob(".forecast.json.*"))

    payload = json.loads(cache_file.read_text(encoding="utf-8"))
    payload["source_updated_at"]["weather"] = "2099-01-01T00:00:00+09:00"
    cache_file.write_text(json.dumps(payload), encoding="utf-8")
    assert is_cached_forecast_fresh(payload) is False


def test_forecast_cache_rejects_invalid_inner_weather_values(tmp_path):
    cache_file = tmp_path / "forecast.json"
    save_forecast_bundle(
        {"2026-06-20T08:00": SAMPLE_WEATHER["2026-06-20T08:00"]},
        cache_file=cache_file,
    )
    payload = json.loads(cache_file.read_text(encoding="utf-8"))
    payload["weather"]["2026-06-20T08:00"]["wind_speed"] = "not-a-number"
    cache_file.write_text(json.dumps(payload), encoding="utf-8")

    assert load_cached_forecast_bundle(cache_file) is None


def test_decorate_flight_for_display_builds_model_rows():
    flight = decorate_flight_for_display(
        {
            "probability": 88.0,
            "gfs_probability": 75.0,
            "ecmwf_probability": 59.9,
            "ecmwf_risk": "強風注意 (2/31通り)",
            "jma_probability": 88.0,
            "jma_risk": "特になし",
        }
    )

    assert flight["probability_symbol"] == "〇"
    assert flight["is_low_probability"] is False
    assert flight["model_probabilities"] == [
        {
            "label": "GFS",
            "probability": 75.0,
            "symbol": "〇",
            "tone": "ok",
            "risk": "特になし",
            "risk_tone": "ok",
            "flag_path": "static/flags/us.svg",
            "flag_alt": "US",
        },
        {
            "label": "ECMWF",
            "probability": 59.9,
            "symbol": "△",
            "tone": "low",
            "risk": "強風注意 (2/31通り)",
            "risk_tone": "alert",
            "flag_path": "static/flags/eu.svg",
            "flag_alt": "EU",
        },
        {
            "label": "JMA",
            "probability": 88.0,
            "symbol": "〇",
            "tone": "ok",
            "risk": "特になし",
            "risk_tone": "ok",
            "flag_path": "static/flags/jp.svg",
            "flag_alt": "JP",
        },
    ]


def test_decorate_flight_for_display_does_not_treat_missing_probability_as_low():
    flight = decorate_flight_for_display(
        {
            "probability": None,
            "calculation_status": "insufficient_history",
            "warning_msg": "過去実績が4件のため、統計参考値を算出できません。",
        }
    )

    assert flight["probability_symbol"] is None
    assert flight["is_low_probability"] is False
    assert flight["model_probabilities"] == []


def test_load_forecast_bundle_uses_cached_main_forecast_on_api_error():
    cached = {
        "cached_at": datetime.now(JST).isoformat(),
        "weather": SAMPLE_WEATHER,
        "ensembles": {"2026-06-20T08:00": []},
    }

    with (
        patch("flight_forecast.web_app.fetch_forecast", side_effect=ValueError("bad data")),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=cached),
        patch("flight_forecast.web_app.save_forecast_bundle") as save,
    ):
        bundle = load_forecast_bundle()

    assert bundle["source"] == "cache"
    assert bundle["weather"] == SAMPLE_WEATHER
    assert bundle["data_updated_at"] == cached["cached_at"]
    assert "前回取得した予報データ" in bundle["notices"][0]
    save.assert_not_called()


def test_load_forecast_bundle_reports_missing_primary_supplement():
    weather = {
        "2026-06-20T08:00": {
            **SAMPLE_WEATHER["2026-06-20T08:00"],
            "_primary_supplement_status": "partial",
        }
    }
    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=weather),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", return_value={}),
        patch("flight_forecast.web_app.fetch_typhoon_impacts", return_value={"2026-06-20": "low"}),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=None),
        patch("flight_forecast.web_app.save_forecast_bundle", return_value={}),
    ):
        bundle = load_forecast_bundle()

    assert "最大瞬間風速・視程の一部を取得できず" in bundle["notices"][0]


def test_load_forecast_bundle_reuses_cached_optional_sources():
    cached = {
        "cached_at": datetime.now(JST).isoformat(),
        "weather": SAMPLE_WEATHER,
        "ensembles": {"cached-ensemble": []},
        "typhoon_impacts": {"2026-06-20": "medium"},
    }

    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=SAMPLE_WEATHER),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", side_effect=ValueError("bad ensemble")),
        patch("flight_forecast.web_app.fetch_typhoon_impacts", side_effect=ValueError("bad typhoon")),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=cached),
        patch("flight_forecast.web_app.save_forecast_bundle") as save,
    ):
        bundle = load_forecast_bundle()

    assert bundle["source"] == "live"
    assert bundle["ensembles"] == cached["ensembles"]
    assert bundle["typhoon_impacts"] == cached["typhoon_impacts"]
    assert "アンサンブル予報は前回取得データ" in bundle["notices"][0]
    assert "台風影響度は前回取得データ" in bundle["notices"][1]
    save.assert_called_once()
    saved_sources = save.call_args.kwargs["source_updated_at"]
    assert saved_sources["ensembles"] == cached["cached_at"]
    assert saved_sources["typhoon_impacts"] == cached["cached_at"]
    assert "weather" in saved_sources


def test_load_forecast_bundle_does_not_reuse_stale_cached_optional_sources():
    cached = {
        "cached_at": "2020-01-01T00:00:00+09:00",
        "weather": SAMPLE_WEATHER,
        "ensembles": {"cached-ensemble": [{"wind_direction": 180.0, "wind_speed": 12.0}]},
        "typhoon_impacts": {"2026-06-20": "severe"},
    }

    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=SAMPLE_WEATHER),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", side_effect=ValueError("bad ensemble")),
        patch("flight_forecast.web_app.fetch_typhoon_impacts", side_effect=ValueError("bad typhoon")),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=cached),
        patch("flight_forecast.web_app.save_forecast_bundle") as save,
    ):
        bundle = load_forecast_bundle()

    assert bundle["source"] == "live"
    assert bundle["ensembles"] == {}
    assert bundle["typhoon_impacts"] == {}
    assert "アンサンブル予報を取得できませんでした。" in bundle["notices"][0]
    assert "台風影響度を取得できなかったため" in bundle["notices"][1]
    save.assert_called_once()
    assert set(save.call_args.kwargs["source_updated_at"]) == {"weather"}


def test_optional_cache_source_cannot_be_refreshed_indefinitely():
    current = datetime.now(JST)
    cached = {
        "cached_at": current.isoformat(),
        "source_updated_at": {
            "weather": current.isoformat(),
            "ensembles": (current - timedelta(hours=8)).isoformat(),
            "typhoon_impacts": current.isoformat(),
        },
        "weather": SAMPLE_WEATHER,
        "ensembles": {"stale-ensemble": []},
        "typhoon_impacts": {"2026-06-20": "low"},
    }

    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=SAMPLE_WEATHER),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", side_effect=ValueError("bad ensemble")),
        patch("flight_forecast.web_app.fetch_typhoon_impacts", return_value={"2026-06-20": "low"}),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=cached),
        patch("flight_forecast.web_app.save_forecast_bundle", return_value={}),
    ):
        bundle = load_forecast_bundle()

    assert bundle["ensembles"] == {}
    assert "アンサンブル予報を取得できませんでした。" in bundle["notices"]


def test_save_forecast_bundle_preserves_cached_source_timestamp(tmp_path):
    old_timestamp = "2026-07-15T01:00:00+09:00"

    payload = save_forecast_bundle(
        SAMPLE_WEATHER,
        ensembles={"cached-ensemble": []},
        cache_file=tmp_path / "forecast.json",
        source_updated_at={"ensembles": old_timestamp},
    )

    assert payload["source_updated_at"]["ensembles"] == old_timestamp
    assert "weather" not in payload["source_updated_at"]


def test_load_forecast_bundle_rejects_stale_main_cache():
    cached = {
        "cached_at": "2020-01-01T00:00:00+09:00",
        "weather": SAMPLE_WEATHER,
    }
    with (
        patch("flight_forecast.web_app.fetch_forecast", side_effect=ValueError("bad data")),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=cached),
    ):
        try:
            load_forecast_bundle()
        except ValueError as exc:
            assert str(exc) == "bad data"
        else:
            raise AssertionError("stale main cache must not be used")


def test_future_dated_cache_is_not_fresh():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=JST)
    payload = {"cached_at": (now + timedelta(minutes=1)).isoformat(), "weather": SAMPLE_WEATHER}

    assert is_cached_forecast_fresh(payload, now=now) is False


def test_partial_typhoon_coverage_is_reported():
    weather = {
        "2026-07-15T08:00": SAMPLE_WEATHER["2026-06-20T08:00"],
        "2026-07-16T08:00": SAMPLE_WEATHER["2026-06-20T08:00"],
    }
    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=weather),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", return_value={}),
        patch("flight_forecast.web_app.fetch_typhoon_impacts", return_value={"2026-07-15": "low"}),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=None),
        patch("flight_forecast.web_app.save_forecast_bundle", return_value={}),
    ):
        bundle = load_forecast_bundle()

    assert "2026-07-16の台風影響度は未取得" in bundle["notices"][0]


def test_select_evenly_balances_ensemble_members():
    members = list(range(51))

    selected = _select_evenly(members, 31)

    assert len(selected) == 31
    assert selected[0] == 0
    assert selected[-1] == 50
    assert selected == sorted(set(selected))


def test_fallback_confidence_decreases_with_lead_time():
    reference = date(2026, 6, 19)

    assert fallback_confidence(reference, reference)["grade"] is None
    assert fallback_confidence(date(2026, 6, 25), reference)["source"] == "lead_time_caution"


def test_index_renders_forecast():
    result = {
        "probability": 88.0,
        "alert_required": False,
        "warning_msg": "なし",
        "data_count": 10,
        "step_used": 1,
        "history_selection": {"label": "風向差±20°・平均風速差±3m/s・最大瞬間風速差±5m/s",
                              "gust_distance_weight": 1.5},
    }
    with (
        patch("flight_forecast.web_app.fetch_forecast", return_value=SAMPLE_WEATHER),
        patch("flight_forecast.web_app.fetch_ensemble_forecast", return_value={}),
        patch(
            "flight_forecast.web_app.fetch_typhoon_impacts",
            return_value={"2026-06-20": {**typhoon_impact("medium"), "track_status": "no_active_typhoon"}},
        ),
        patch("flight_forecast.web_app.predict_flight_probability", return_value=result),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
        patch("flight_forecast.web_app._flight_display_expired", return_value=False),
        create_app(now_fn=lambda: datetime(2026, 6, 20, 7, tzinfo=JST)).test_client() as client,
    ):
        response = client.get("/")

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "八丈島便 運航の目安" in body
    assert "data-forecast-board" in body
    assert "今日の運航目安" not in body
    assert "ANA公式の運航状況" in body
    assert 'href="https://www.ana.co.jp/fs/dom/jp/"' in body
    assert "運航参考スコア" in body
    assert "88.0 / 100" in body
    assert '<p class="warning">広域の気象影響（参考・数値補正なし）</p>' in body
    assert ">88.0%</strong>" not in body
    assert "羽田発ANA3便｜天気・台風・過去実績" in body
    assert "天候信頼度は、Open-Meteo APIからオープンデータ" not in body
    assert "比較欄にはGFS・ECMWF・JMAを併記" in body
    assert "主予報は気象庁（JMA）モデルをOpen-Meteo経由で使用" in body
    assert "予報取得 " in body
    assert "日中は30分ごと・夜間は1時間ごとに更新予定" in body
    assert "青：60以上" in body
    assert "オレンジ：60未満" in body
    assert "主予報: 気象庁(JMA) GSM・MSMモデル (Open-Meteo経由)" in body
    assert "主予報(JMA)での統計参考値" in body
    assert "予報シナリオの一致度" in body
    assert 'class="confidence-rating">天候信頼度 <strong>' in body
    assert 'class="confidence-context">（気象モデルの予報シナリオの一致度）</small>' in body
    assert "対象3便の類似実績とリスクから算出した統計参考値で、将来の運航確率ではありません" in body
    assert "過去の運航実績から求めた基礎値に、リスクに応じた係数を掛けた数値です。実際の運航確率ではありません。" in body
    assert "\u672a\u6821\u6b63" not in body
    assert "表示スコアが過去実績から求めた基礎値より低くなります" in body
    assert "天気予報の更新で条件が変わると、スコアも上がったり下がったりします" in body
    assert ">雲量<" not in body
    assert "なぜ作ったか" in body
    assert "八丈島で暮らす私にとって" in body
    assert "暮らしの中で繰り返し向き合う課題" in body
    assert "永久無料でご利用いただけます" in body
    assert 'href="about/">制作の背景・運営方針</a>' in body
    assert "ざっくりどういう仕組みか" in body
    assert '<a href="guide/">見方・計算方法</a>にまとめています' in body
    assert "八丈島・東京方面 台風影響目安" in body
    assert "気象業務法への配慮" in body
    assert 'href="https://www.jma.go.jp/jma/kishou/minkan/kyoka.html"' in body
    assert "適法性を保証するものではありません" in body
    assert "予報気象情報" in body
    assert "モデル別リスク" in body
    assert "候補全件・突風の近さを重視（距離の重み 1.5倍）" in body
    assert "計算対象の過去実績（最大10件・気象条件が近い順）" in body
    assert "6ポイント以内" not in body


def test_access_stats_render_in_footer_when_static_data_is_available():
    with app.app_context():
        body = render_template(
            "index.html",
            board=build_forecast_board([], date(2026, 8, 24)),
            error=None,
            updated_at="2026/08/24 00:00",
            notices=[],
            low_probability_threshold=60,
            access_stats={
                "days": [
                    {"date": "2026-08-24", "label": "8/24", "pageviews": 1234},
                    {"date": "2026-08-23", "label": "8/23", "pageviews": None},
                ],
                "generated_at": "2026-08-24T09:00+09:00",
            },
        )

    assert "過去7日間のアクセス数" in body
    assert "1,234" in body
    assert "未計測" in body
    assert "2026-08-24T09:00+09:00更新" in body


def test_access_stats_render_last_known_good_as_stale_without_zeroing_counts():
    with app.app_context():
        body = render_template(
            "index.html",
            board=build_forecast_board([], date(2026, 8, 24)),
            error=None,
            updated_at="2026/08/24 00:00",
            notices=[],
            low_probability_threshold=60,
            access_stats={
                "status": "stale",
                "days": [{"date": "2026-08-24", "label": "8/24", "pageviews": 12}],
                "generated_at": "2026-08-24T09:00+09:00",
            },
        )

    assert "12" in body
    assert "が最終取得時刻です。現在は更新できていません。" in body
    assert "0ページビュー" not in body


def test_access_stats_render_unavailable_without_fabricating_zero():
    with app.app_context():
        body = render_template(
            "index.html",
            board=build_forecast_board([], date(2026, 8, 24)),
            error=None,
            updated_at="2026/08/24 00:00",
            notices=[],
            low_probability_threshold=60,
            access_stats={
                "status": "unavailable",
                "days": [],
                "generated_at": None,
            },
        )

    assert "過去7日間のアクセス数" in body
    assert "現在取得できません。予報の公開には影響ありません。" in body
    assert "ページビュー" not in body
    assert "0ページビュー" not in body


def test_history_template_includes_flight_name_and_visibility_fallback():
    template = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")

    assert "{{ history.date_label }} {{ history.flight_display_name }}" in template
    assert "視程 {% if history.visibility is not none %}{{ history.visibility }} km{% else %}欠測{% endif %}" in template
    assert "{{ model.label }}予報での統計参考値" in template


def test_index_handles_weather_api_error():
    with (
        patch("flight_forecast.web_app.fetch_forecast", side_effect=ValueError("bad data")),
        patch("flight_forecast.web_app.load_cached_forecast_bundle", return_value=None),
    ):
        response = app.test_client().get("/")

    assert response.status_code == 200
    assert "現在、予報を取得できません" in response.get_data(as_text=True)


def test_index_uses_injected_jst_clock_for_today_selection():
    day = {"date": "2026-06-20", "flights": []}
    bundle = {
        "weather": {},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
        "data_updated_at": "2026-06-20T00:00:00+09:00",
    }
    current_time = datetime(2026, 6, 20, 12, 0, tzinfo=JST)
    test_app = create_app(now_fn=lambda: current_time)
    with (
        patch("flight_forecast.web_app.load_forecast_bundle", return_value=bundle),
        patch("flight_forecast.web_app.build_daily_forecasts", return_value=[day]) as build_days,
        patch("flight_forecast.web_app.render_template", return_value="ok") as render,
    ):
        response = test_app.test_client().get("/")

    assert response.status_code == 200
    assert build_days.call_args.kwargs["current_time"] == current_time
    assert render.call_args.kwargs["board"]["near"][0]["date"] == day["date"]


def test_health():
    response = app.test_client().get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_workflows_run_tests_and_data_quality_reports():
    ci = (BASE_DIR / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    codeql = (BASE_DIR / ".github" / "workflows" / "codeql.yml").read_text(encoding="utf-8")
    pages = (BASE_DIR / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    collection = (BASE_DIR / ".github" / "workflows" / "data_collection.yml").read_text(encoding="utf-8")
    evaluation = (BASE_DIR / ".github" / "workflows" / "forecast_evaluation.yml").read_text(encoding="utf-8")

    assert "python -m pytest -q" in ci
    assert "python -m ruff check ." in ci
    assert "python -m pip_audit -r requirements.lock" in ci
    assert "github/codeql-action/analyze@" in codeql
    assert "python -m flight_forecast.data_quality --format markdown" in pages
    assert "python -m flight_forecast.data_quality --format markdown" in collection
    assert "python -m flight_forecast.collection_monitor --days 14" in collection
    assert "--replay-run-id" in (BASE_DIR / "flight_forecast" / "data_collector.py").read_text(encoding="utf-8")
    assert "actions/upload-artifact@" in pages
    assert "actions/upload-artifact@" in collection
    assert "--fail-on error" in pages
    assert "--fail-on error" in collection
    assert "python -m flight_forecast.forecast_evaluation" in evaluation
    assert "--fail-on-insufficient-data" in evaluation
    for workflow in (ci, codeql, pages, collection, evaluation):
        assert re.search(r"uses:\s+[^\s@]+@[0-9a-f]{40}", workflow)
        assert re.search(r"uses:\s+[^\s@]+@v\d+", workflow) is None




@pytest.mark.parametrize("lead,low,high", [(0, 2, 97), (1, 2, 97), (2, 2, 95), (3, 2, 93),
                                            (4, 7, 91), (5, 7, 90), (6, 7, 90), (7, 10, 87), (10, 10, 87)])
def test_public_score_limits_by_flight_day(lead, low, high):
    today = date(2026, 6, 20) - timedelta(days=lead)
    with (
        patch("flight_forecast.web_app.predict_flight_probability",
              return_value={"probability": 97.0, "warning_msg": "なし"}),
        patch("flight_forecast.web_app.find_similar_flights", return_value=[]),
        patch("flight_forecast.web_app.calculate_ensemble_evaluation") as evaluate,
    ):
        evaluate.return_value = Mock(
            model_probabilities={"gfs_seamless": 0, "ecmwf_ifs025": 97},
            model_risks={}, members=[], confidence={"grade": None, "models": {}},
        )
        day = build_daily_forecasts(
            SAMPLE_WEATHER, reference_date=today,
            current_time=datetime.combine(today, datetime.min.time(), JST),
        )[0]
    flight = day["flights"][0]
    assert flight["probability"] == flight["jma_probability"] == high
    assert flight["gfs_probability"] == low
    assert flight["ecmwf_probability"] == high
