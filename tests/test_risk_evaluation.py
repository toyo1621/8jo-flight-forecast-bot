import json
from datetime import date
from itertools import product

import pytest

from flight_forecast import risk_evaluation as risk
from flight_forecast.forecast_engine import predict_flight_probability
from flight_forecast.forecast_evaluation import evaluate_rows, markdown_report

DAY = date(2026, 12, 16)
WEATHER = {"wind_direction": 45, "wind_speed": 9, "wind_gusts": 20, "visibility": 10,
               "cloud_cover_low": 0, "precipitation": 0}


def _row(**overrides):
    return {
        "forecast_target_date": DAY, "flight_number": "ANA1891", "model": "jma_seamless",
        "snapshot_id": "one", "publication_status": "published", "calculation_status": "available",
        "weather_retrieved_at": "2026-12-16T06:00:00+09:00",
        "prediction_generated_at": "2026-12-16T06:20:00+09:00",
        "published_at": "2026-12-16T06:25:00+09:00",
        "weather_valid_at": "2026-12-16T08:00:00+09:00",
        "result_recorded_at": "2026-12-16T09:00:00+09:00",
        "provenance_status": "known", "probability": 70, "outcome_status": "運航",
        "weather_json": json.dumps({"weather": WEATHER}),
        "factor_breakdown_json": json.dumps({"base_probability": 100}),
        **overrides,
    }


def _review(rows, history=()):
    report = evaluate_rows(rows, generated_at="2026-12-16T23:00:00Z", history=history)
    assert "気象リスク係数の比較" in markdown_report(report)
    return report["six_months"]["risk_review"]


def test_weather_factor_replay_agrees_with_engine_at_tier_boundaries():
    for direction, speed, gust in product(
        [29, 30, 60, 61, 120, 190, 191, 240, 241], [3.9, 4, 6.5, 9, 10],
        [9, 10, 15, 20, 24.999, 25, 29.999, 30]
    ):
        weather = dict(WEATHER, wind_direction=direction, wind_speed=speed, wind_gusts=gust)
        _check_engine(weather)
    for visibility, cloud, precipitation in product(
        [None, 0.9, 1, 2, 3, 5], [None, 80, 81, 95], [None, 1.49, 1.5, 6]
    ):
        _check_engine(dict(WEATHER, visibility=visibility, cloud_cover_low=cloud, precipitation=precipitation))


def _check_engine(weather):
    actual = predict_flight_probability(**weather, history=[dict(weather, status="運航")] * 5)
    assert actual["weather_factor"] == round(risk._multiplier(risk._terms(weather)[0]), 6)


@pytest.mark.parametrize("direction,speed,gust,raw", [
    (90, 3.99, 10, 0.975), (90, 4, 10, 0.9875),
    (90, 7.5, 15, 0.9625), (90, 7.51, 15, 0.9625),
    (90, 10, 10, 0.9875), (90, 10.01, 10, 0.975),
    (69.6, 13, 19.99, 0.9625), (249.6, 13, 19.99, 0.9625), (249.6, 13, 20, 0.80),
    (339.6, 5, 10, 0.975), (340, 5, 10, 0.9875), (340, 5, 11, 0.975),
    (29.99, 5, 10, 0.9875), (30, 5, 10, 0.975), (60, 5, 10, 0.975), (60.01, 5, 10, 0.9875),
    (119.99, 5, 10, 0.9875), (120, 5, 10, 0.975), (240, 5, 10, 0.975), (240.01, 5, 10, 0.9875),
])
def test_gust_relief_uses_unrounded_inputs_before_wind_combination(direction, speed, gust, raw):
    weather = dict(WEATHER, wind_direction=direction, wind_speed=speed, wind_gusts=gust)
    factors, groups = risk._terms(weather)
    assert factors["gust"] == raw
    assert ("gust_relief" in groups) == (raw in (0.9875, 0.9625))
    _check_engine(weather)


@pytest.mark.parametrize("changes,expected", [
    ({"wind_direction": 107.6}, 0.9625),  # estimated crosswind 9.85 m/s
    ({"wind_direction": 108.6}, 0.925),   # estimated crosswind 10.07 m/s
    ({"wind_direction": 220}, 0.925),
    ({"visibility": 4.99}, 0.925),
    ({"precipitation": 1.5}, 0.925),
    ({"cloud_cover_low": 81}, 0.925),
    ({"wind_speed": 9, "precipitation": 1.5}, 0.9625),  # existing relief
    ({"wind_speed": 9}, 0.9625),  # both rules, applied once
    ({"wind_gusts": 24.5}, 0.7625),
    ({"wind_gusts": 25.5}, 0.7375),
])
def test_additional_gust_relief_is_limited_to_isolated_low_crosswind(changes, expected):
    weather = dict(WEATHER, wind_direction=90, wind_speed=6, wind_gusts=16) | changes
    factors, groups = risk._terms(weather)
    assert factors["gust"] == expected
    assert ("gust_relief" in groups) == (expected == 0.9625)
    _check_engine(weather)


def test_replay_excludes_the_extra_relief_while_typhoon_multiplier_is_applied():
    weather = dict(WEATHER, wind_direction=90, wind_speed=3, wind_gusts=16)
    detail = {"typhoon_adjustment_status": "applied", "typhoon_factor": 0.8, "base_probability": 100}
    replay = risk._replay(_row(weather_json=weather, target_date=DAY, outcome=1, factor_breakdown_json=detail))
    assert replay["scores"]["current"] == 74.0


@pytest.mark.parametrize("key", ["wind_direction", "wind_speed", "wind_gusts"])
def test_incomplete_history_does_not_qualify_for_gust_relief(key):
    weather = dict(WEATHER, wind_direction=90, wind_speed=8, wind_gusts=15)
    del weather[key]
    factors, groups = risk._terms(weather)
    assert "gust_relief" not in groups
    assert factors.get("gust") == (None if key == "wind_gusts" else 0.925)


@pytest.mark.parametrize("gust,score", [(20, 76), (25, 71.2), (30, 57)])
def test_mild_risk_trials_leave_all_severe_gusts_unchanged(gust, score):
    weather = dict(WEATHER, wind_direction=288, wind_speed=12, wind_gusts=gust)
    replay = risk._replay(_row(weather_json=weather, target_date=DAY, outcome=1))
    scores = replay["scores"]
    assert scores["current"] == scores["half_mild"] == scores["half_mild_alone"] == score


def test_replay_restores_general_wind_and_preserves_typhoon_and_cap():
    morning = _review([_row()])["windows"]["morning"]
    scores = morning["scenarios"]
    assert scores["current"]["mean_score"] == 74.4
    assert scores["omit_northeast_gust"]["mean_score"] == 78
    assert scores["omit_wind"]["mean_score"] == 74.4
    assert scores["no_weather"]["mean_score"] == 97
    assert scores["published"]["brier"] == 0.09
    assert scores["half_mild"]["changed"] == 0
    assert "northeast_gust_3" in morning["groups"]
    for status, expected in [("warning_only", 97), ("applied", 80)]:
        row = _row(factor_breakdown_json={"base_probability": 100, "typhoon_adjustment_status": status,
                                          "typhoon_factor": 0.8})
        assert _review([row])["windows"]["morning"]["scenarios"]["no_weather"]["mean_score"] == expected


def test_cutoffs_use_publication_time_and_keep_one_forecast_per_flight():
    rows = [
        _row(), _row(snapshot_id="two", probability=90, prediction_generated_at="2026-12-16T06:50:00+09:00",
                     published_at="2026-12-15T21:55:00Z"),
        _row(probability=5, prediction_generated_at="2026-12-16T06:51:00+09:00",
             published_at="2026-12-16T06:55:01+09:00"),
        _row(flight_number="ANA1893", publication_status="candidate"),
        _row(flight_number="ANA1895", result_recorded_at="2026-12-16T06:24:00+09:00"),
        _row(flight_number="ANA1895", weather_retrieved_at=None),
        _row(flight_number="ANA1895", published_at=None),
        _row(flight_number="ANA1895", model="gfs_seamless"),
    ]
    result = _review(rows)["windows"]
    assert result["morning"]["flights"] == 1
    assert result["morning"]["scenarios"]["published"]["brier"] == 0.01
    assert result["before_flight"]["scenarios"]["published"]["brier"] == 0.09
    assert result["evening_before"]["flights"] == 0
    assert result["three_days_before"]["scenarios"] == {}


def test_history_is_independent_no_replacing_a_missing_forecast_with_collected_weather():
    history = [
        dict(WEATHER, date=DAY, status="欠航", flight_number="ANA1891", outcome_state="confirmed"),
        {"date": DAY, "status": "運航(条件付)", "flight_number": "ANA1893"},
        {"date": DAY, "status": "予定", "flight_number": "ANA1895"},
        {"date": date(2026, 6, 16), "status": "欠航", "flight_number": "ANA1891"},
    ]
    review = _review([_row(), _row(weather_json="invalid", snapshot_id="two")], history)
    actual = review["history"]
    assert actual["flights"] == 2 and actual["legacy"] == 1
    assert actual["non_operated"] == actual["groups"]["northeast_gust"]["flights"] == 1
    window = review["windows"]["morning"]
    assert window["missing_inputs"] == 1 and window["flights"] == 0


def test_cloud_rain_visibility_overlap_and_chronological_sensitivity():
    weather = dict(WEATHER, wind_speed=3, wind_gusts=8, visibility=2.5, precipitation=2, cloud_cover_low=96)
    rows = [_row(weather_json=weather, outcome_status="条件付き→引返欠航")]
    old = _row(weather_json=weather, forecast_target_date=date(2026, 10, 16), outcome_status="運航(条件付)")
    for key in ("weather_retrieved_at", "prediction_generated_at", "published_at",
                "weather_valid_at", "result_recorded_at"):
        old[key] = old[key].replace("-12-", "-10-")
    window = _review([*rows, old])["windows"]["morning"]
    assert window["groups"]["wet_overlap"]["flights"] == 2
    assert window["groups"]["visibility_2"]["non_operated"] == 1
    assert window["scenarios"]["current"]["mean_score"] == 54
    assert window["scenarios"]["strongest_wet"]["mean_score"] == 75
    assert window["scenarios"]["strongest_wet"]["non_operated_ge75"] == 1
    assert window["scenarios"]["half_mild_alone"]["mean_score"] == 54
    assert window["earlier"]["scenarios"]["current"]["brier"] == pytest.approx(0.46 ** 2)
    assert window["last_30_days"]["scenarios"]["current"]["brier"] == pytest.approx(0.54 ** 2)
    assert window["scenarios"]["strongest_wet"]["leave_one_week_out_delta"] == [-0.1491, 0.2709]


def test_earlier_forecasts_and_no_duplicate_outcomes():
    night = _row(weather_retrieved_at="2026-12-15T15:30:00+09:00",
                 prediction_generated_at="2026-12-15T16:00:00+09:00",
                 published_at="2026-12-15T22:00:00+09:00")
    early = _row(weather_retrieved_at="2026-12-13T00:00:00+09:00",
                 prediction_generated_at="2026-12-13T06:30:00+09:00",
                 published_at="2026-12-13T06:45:00+09:00")
    windows = _review([night, early])["windows"]
    assert windows["morning"]["flights"] == 0
    assert windows["three_days_before"]["flights"] == windows["evening_before"]["flights"] == 1
    history = [{"date": DAY, "flight_number": "ANA1891", "status": "欠航"}] * 2
    duplicate = _review([night], history)
    assert duplicate["windows"]["evening_before"]["flights"] == 0
    assert duplicate["history"]["duplicate_flights_excluded"] == 1


def test_mild_only_with_southerly_fallback_and_a_new_high_scored_cancellation():
    weather = dict(WEATHER, wind_direction=150, wind_speed=5, wind_gusts=8,
                   visibility=6, cloud_cover_low=85)
    review = _review([_row(weather_json=weather, outcome_status="欠航",
                           factor_breakdown_json={"base_probability": 87})])
    morning = review["windows"]["morning"]
    scores = morning["scenarios"]
    assert morning["groups"]["southerly_2"]["flights"] == 1
    assert scores["previous"]["mean_score"] == 70.5
    assert scores["current"]["mean_score"] == 74.4
    assert scores["omit_southerly"]["mean_score"] == 76.3
    assert scores["half_southerly"]["new_non_operated_ge75"] == 1
    assert scores["half_mild_alone"]["changed"] == 0
    assert scores["half_mild"]["mean_score"] == 78.5


def test_joint_trial_replays_overlap_once_and_separates_new_dates():
    weather = dict(WEATHER, wind_direction=150, wind_speed=5, wind_gusts=8, visibility=2.5)
    first = _row(weather_json=weather, outcome_status="欠航")
    second = _row(weather_json=weather, forecast_target_date=date(2026, 12, 17))
    for key in ("weather_retrieved_at", "prediction_generated_at", "published_at",
                "weather_valid_at", "result_recorded_at"):
        second[key] = second[key].replace("12-16", "12-17")
    report = evaluate_rows([first, second], generated_at="2026-12-18T03:00:00Z", history=[])
    review = report["six_months"]["risk_review"]
    trial = review["windows"]["morning"]["trial"]
    original = trial["through_cutoff"]
    assert original["flights"] == original["overlap"]["flights"] == 1
    assert original["scenarios"]["current"]["mean_score"] == 72.0
    assert original["scenarios"]["visibility_2_to_5"]["mean_score"] == 81.0
    assert original["scenarios"]["southerly_small_medium"]["mean_score"] == 76.0
    combined = original["scenarios"]["visibility_southerly"]
    assert combined["mean_score"] == 85.5
    assert combined["brier"] == 0.731025
    assert combined["new_non_operated_ge75"] == 1
    assert trial["after_cutoff"]["scenarios"]["visibility_southerly"]["brier"] == 0.021025
    assert "併用" in markdown_report(report)
    assert original["scenarios"]["previous"]["mean_score"] == 72
    assert "| 0 → 0 | 0 → 0 |" in markdown_report(report)


def test_joint_trial_matches_proposed_raw_factors_at_boundaries(monkeypatch):
    from flight_forecast import forecast_engine

    # Compare the original, unconditional trial with an engine configured for that trial.
    monkeypatch.setattr(forecast_engine, "southerly_visibility_overlap", lambda *_: False)
    monkeypatch.setattr(forecast_engine, "VISIBILITY_PROBABILITY_MULTIPLIER", 0.95)
    monkeypatch.setattr(forecast_engine, "MODERATE_VISIBILITY_PROBABILITY_MULTIPLIER", 0.90)
    monkeypatch.setattr(forecast_engine, "SOUTHERLY_MULTIPLIERS", (0.975, 0.95, 0.85, 0.80))
    for direction, speed, gust, visibility in product(
        [45, 119, 120, 190, 191, 240, 241], [3.9, 4, 6.5, 9], [8, 15, 20], [None, 1.99, 2, 3, 4.99, 5]
    ):
        weather = dict(WEATHER, wind_direction=direction, wind_speed=speed, wind_gusts=gust, visibility=visibility)
        row = _row(weather_json=weather, target_date=DAY, outcome=1)
        result = risk._replay(row)
        actual = predict_flight_probability(**weather, history=[dict(weather, status="運航")] * 5)
        expected = min(97, round(100 * actual["weather_factor"], 1))
        assert result["scores"]["visibility_southerly"] == expected
        if direction == 45 and visibility in (None, 1.99, 5):
            assert result["scores"]["current"] == expected


def test_current_matches_selected_trial_across_visibility_and_southerly_boundaries():
    for direction, speed, gust, vis in product(
        [45, 119, 120, 190, 191, 240, 241], [3.99, 4, 6.5, 9], [9, 15, 20], [None, 1.99, 2, 2.99, 3, 4.99, 5]
    ):
        weather = dict(WEATHER, wind_direction=direction, wind_speed=speed, wind_gusts=gust, visibility=vis)
        replay = risk._replay(_row(weather_json=weather, target_date=DAY, outcome=1))
        scores = replay["scores"]
        if "trial_overlap" in replay["groups"] or vis in (2, 2.99):
            expected = scores["previous"]
        elif vis in (3, 4.99):
            expected = scores["visibility_2_to_5"]
        else:
            expected = scores["southerly_small_medium"]
        assert scores["current"] == expected
        _check_engine(weather)


def test_trial_reports_previous_to_current_threshold_changes():
    weather = dict(WEATHER, wind_direction=150, wind_speed=5, wind_gusts=8, visibility=6, cloud_cover_low=85)
    risk_report = _review([_row(weather_json=weather, outcome_status="欠航",
                                factor_breakdown_json={"base_probability": 90})])
    scores = risk_report["windows"]["morning"]["scenarios"]
    assert scores["previous"]["mean_score"] == scores["visibility_2_to_5"]["mean_score"] == 72.9
    assert scores["current"]["mean_score"] == scores["southerly_small_medium"]["mean_score"] == 77
    assert "0 → 1" in "\n".join(risk.trial_markdown(risk_report))


def test_transition_in_three_day_replay_uses_jst_generation_date():
    weather = dict(WEATHER, wind_direction=150, wind_speed=10, wind_gusts=20.5)
    row = _row(weather_json=weather, weather_retrieved_at="2026-12-12T15:00:00Z",
               prediction_generated_at="2026-12-12T15:05:00Z", published_at="2026-12-12T15:06:00Z")
    window = _review([row])["windows"]["three_days_before"]
    assert window["groups"]["gust_transition"]["flights"] == 1
    assert window["scenarios"]["current"]["mean_score"] == round(100 * 0.7325, 1)
