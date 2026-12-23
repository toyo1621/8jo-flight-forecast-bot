import json
from datetime import timedelta
from unittest.mock import patch

import pytest

from flight_forecast.ferry import render_ferry
from flight_forecast.ferry_departures import load_departures, save_departure
from flight_forecast.ferry_islands import island_boards
from flight_forecast.ferry_trial import (
    MIKURA_V2_KEY,
    MIYAKE_KEY,
    TRIAL_KEY,
    compare_mikura,
    compare_mikura_v2,
)
from flight_forecast.web_app import app
from tests.test_ferry import weather
from tests.test_ferry_trial import NOW, example


def sample():
    trip = example()
    morning = next(p for p in trip["route"] if p["hr"] == 6)
    trip["mikura_window"] = [
        {**morning, "hr": h, "ec_d": 350 if h % 2 == 0 else 10} for h in range(3, 10)
    ]
    return trip


def test_mikura_v2_uses_vector_means_and_keeps_original_trials():
    trip = sample()
    before = island_boards([trip])
    old = compare_mikura(trip)
    pair = compare_mikura_v2(trip, {"arr": trip["arr"], "height": 2.9})
    assert pair["am"] == pytest.approx(
        {
            "base": 0.9370155733201128,
            "prior": 0.9370155733201128,
            "window": 0.9177230717934735,
            "revision": 0.9735865070151513,
            "trial": 0.9553010401676321,
        }
    )
    assert pair["pm"] == pytest.approx(
        {
            "base": old["base"],
            "prior": old["trial"],
            "change": 0.523690919912785,
            "joint": 0.6613204038234404,
            "trial": old["trial"],
        }
    )
    assert before == island_boards([trip])
    with pytest.raises(ValueError):
        compare_mikura_v2(weather(NOW.date())[1])


def test_rise_threshold_and_missing_components_are_leg_specific():
    trip = example()
    am, pm = [p for p in trip["route"] if p["hr"] in (6, 13)]
    am.update(ec_hs=1.4, ec_d=35)
    pm.update(ec_hs=2.4, ec_d=50)
    result = compare_mikura_v2(trip)
    assert result["am"]["prior"] == (result["am"]["base"] + result["pm"]["base"]) / 2
    assert result["am"]["trial"] == result["am"]["prior"] > result["am"]["base"]
    pm["ec_hs"] = 2.39
    pair = compare_mikura_v2(trip)
    assert pair["am"]["trial"] == pair["am"]["base"]
    am["ec_d"] = None
    pair = compare_mikura_v2(trip)
    assert pair["am"]["trial"] is pair["pm"]["change"] is None
    assert pair["pm"]["trial"] >= pair["pm"]["base"]
    pm["ec_t"] = 50
    assert compare_mikura_v2(trip)["pm"]["trial"] is None


@pytest.mark.parametrize(
    "other",
    [
        None,
        {},
        {"arr": "2026-12-25", "height": 2.8},
        {"arr": "2026-12-24", "height": 5.2},
    ],
)
def test_no_invented_data_for_a_missing_window_or_prior_forecast(other):
    trip = sample()
    trip["mikura_window"][0]["ec_d"] = None
    am = compare_mikura_v2(trip, other)["am"]
    assert am["revision"] is am["window"] is None
    assert am["base"] == am["trial"]


def test_v2_rollover_preserves_v1_and_does_not_publish_any_trial_values(
    tmp_path, capsys
):
    cache = tmp_path / "ferry.json"
    yesterday = NOW - timedelta(days=1)
    prior = weather(yesterday.date())[0]
    prior["mikura_lead2"] = {"arr": "2026-12-24", "height": 2.9}
    save_departure(yesterday, {}, prior, cache)
    prior["mikura_lead2"]["height"] = 4
    save_departure(yesterday.replace(hour=22, minute=30), {}, prior, cache)
    capsys.readouterr()
    trips = weather(NOW.date())
    trips[0] = sample()
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=trips),
    ):
        page = render_ferry(NOW, "/", cache=cache)
    log = capsys.readouterr().out
    comparison = json.loads(log.split("MIKURA_TRIAL_V2 ")[1].splitlines()[0])
    assert comparison["am"]["revision"] == pytest.approx(0.9735865070151513)
    assert "MIKURA_TRIAL_V1 " in log and "MIYAKE_TRIAL_V1 " in log
    assert all(
        word not in page
        for word in (
            MIKURA_V2_KEY,
            "mikura_lead2",
            "mikura_window",
            str(comparison["am"]["trial"]),
        )
    )
    stored = json.loads(cache.read_text())
    for k in (MIKURA_V2_KEY, MIYAKE_KEY, TRIAL_KEY):
        assert list(stored[k]) == ["2026-12-23", "2026-12-24"]
    assert stored[MIKURA_V2_KEY][trips[0]["arr"]] == comparison
    assert stored[TRIAL_KEY][trips[0]["arr"]]["trial"] == comparison["pm"]["prior"]


def test_v2_failure_does_not_affect_v1_or_public_cache(tmp_path):
    cache = tmp_path / "ferry.json"
    trip = sample()
    with patch("flight_forecast.ferry_trial._mikura_models", side_effect=ValueError):
        save_departure(NOW, {}, trip, cache)
    stored = json.loads(cache.read_text())
    assert stored[MIKURA_V2_KEY][trip["arr"]]["am"] == {}
    assert stored[TRIAL_KEY][trip["arr"]]["base"] is not None
    assert stored[MIYAKE_KEY][trip["arr"]]["am"]["base"] is not None
    assert load_departures(NOW, cache)[NOW.date() + timedelta(days=1)]["trip"] == trip
