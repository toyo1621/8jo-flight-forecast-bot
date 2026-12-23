import json
from datetime import timedelta
from unittest.mock import patch

import pytest

from flight_forecast.ferry import render_ferry
from flight_forecast.ferry_departures import load_departures, save_departure
from flight_forecast.ferry_islands import island_boards
from flight_forecast.ferry_trial import MIYAKE_KEY, TRIAL_KEY, compare_miyake
from flight_forecast.web_app import app
from tests.test_ferry import weather
from tests.test_ferry_trial import NOW


def trip_for(night, afternoon):
    trip = weather(NOW.date())[0]
    trip["miyake_night_peak"] = night
    for p in trip["route"]:
        if p["hr"] in (5, 14):
            p["ec_hs"] = 2.8 if p["hr"] == 5 else afternoon
    trip.update(miyake_m=2.8, m5w=2.8, allmax=max(2.8, afternoon))
    return trip


@pytest.mark.parametrize(
    ("night", "afternoon", "winner"),
    [(3.8, 2.7, "night"), (2.8, 1.6, "daytime"), (2.8, 3.5, "base")],
)
def test_miyake_uses_larger_risk_per_call_without_affecting_scores(
    night, afternoon, winner
):
    trip = trip_for(night, afternoon)
    board = island_boards([trip])
    pairs = compare_miyake(trip)
    for leg, call in zip(("am", "pm"), board[0]["days"][0]["calls"], strict=True):
        pair = pairs[leg]
        assert (
            pair["trial"]
            == pair[winner]
            == max(pair[k] for k in ("base", "night", "daytime"))
        )
        assert call["score"] == pytest.approx(100 * (1 - pair["base"]))
    assert pairs["am"]["base"] != pairs["pm"]["base"]
    if winner == "night":
        assert pairs["am"]["night"] == pytest.approx(0.5017730252)
        assert pairs["pm"]["night"] == pytest.approx(0.5038857442)
    assert board == island_boards([trip])
    trip["route"][0]["ec_hs"] = 8  # Oshima is excluded.
    assert compare_miyake(trip) == pairs


@pytest.mark.parametrize("night", [None, 2.5, 6.0])
def test_miyake_partial_forecast_and_out_of_range(night):
    trip = trip_for(night, 1.6)
    for row in compare_miyake(trip).values():
        assert row["night"] is None
        assert row["trial"] == row["daytime"] > row["base"]
    for row in compare_miyake(trip_for(night, 1.1)).values():
        assert row["daytime"] is None
        assert row["trial"] == row["base"]
    trip["hachijo_msl_hpa"] = 1050
    assert all(set(row.values()) == {None} for row in compare_miyake(trip).values())
    with pytest.raises(ValueError):
        compare_miyake(weather(NOW.date())[1])


def test_miyake_history_is_paired_before_sailing_and_hidden(tmp_path, capsys):
    path = tmp_path / "departures.json"
    trips = weather(NOW.date())
    trips[0] = trip_for(3.8, 2.7)
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=trips),
    ):
        html = render_ferry(NOW, "/", cache=path)
        assert html == render_ferry(NOW, "/")
    line = next(
        s
        for s in capsys.readouterr().out.splitlines()
        if s.startswith("MIYAKE_TRIAL_V1 ")
    )
    record = json.loads(line.split(" ", 1)[1])
    assert MIYAKE_KEY not in html and "miyake_night_peak" not in html
    assert str(record["am"]["trial"]) not in html
    assert json.loads(path.read_text())[MIYAKE_KEY][record["arr"]] == record
    cutoff = NOW.replace(hour=22, minute=30)
    last = cutoff - timedelta(seconds=1)
    save_departure(last, {}, trips[0], path)
    save_departure(cutoff, {}, trip_for(None, 2.7), path)
    tomorrow = NOW + timedelta(days=1)
    save_departure(
        tomorrow, load_departures(tomorrow, path), weather(tomorrow.date())[0], path
    )
    saved = json.loads(path.read_text())
    assert (
        list(saved[MIYAKE_KEY])
        == list(saved[TRIAL_KEY])
        == ["2026-12-24", "2026-12-25"]
    )
    assert saved[MIYAKE_KEY][record["arr"]] == {**record, "captured": last.isoformat()}


def test_miyake_trial_errors_do_not_block_mikura_or_public_cache(tmp_path):
    path = tmp_path / "departures.json"
    trip = trip_for(3.8, 2.7)
    with patch("flight_forecast.ferry_trial._miyake_models", side_effect=ValueError):
        save_departure(NOW, {}, trip, path)
    saved = json.loads(path.read_text())
    assert saved[MIYAKE_KEY][trip["arr"]]["am"] == {}
    assert saved[TRIAL_KEY][trip["arr"]]["base"] is not None
    assert saved[trip["arr"]]["trip"] == trip
