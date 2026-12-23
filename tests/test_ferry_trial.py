import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from flight_forecast.app_config import JST
from flight_forecast.ferry import render_ferry
from flight_forecast.ferry_departures import load_departures, save_departure
from flight_forecast.ferry_islands import island_boards
from flight_forecast.ferry_trial import TRIAL_KEY, compare_mikura
from flight_forecast.web_app import app
from tests.test_ferry import weather

NOW = datetime(2026, 12, 23, 21, 30, tzinfo=JST)


def example():
    trip = weather(NOW.date())[0]
    for point in trip["route"]:
        if point["hr"] == 6:
            point.update(ec_hs=2.6, ec_d=350)
        if point["hr"] == 13:
            point.update(ec_hs=1.9, ec_d=10)
    trip.update(allmax=2.6, mikura_m=2.6, k6w=2.6)
    return trip


def test_published_noon_model_is_not_changed_by_conditional_model():
    trip = example()
    before = island_boards([trip])
    pair = compare_mikura(trip)
    assert pair["eligible"]
    assert pair["base"] == pytest.approx(0.5235986158184606)
    assert pair["trial"] == pytest.approx(0.7433052081940201)
    assert before == island_boards([trip])
    assert before[1]["days"][0]["calls"][1]["score"] == pytest.approx(
        100 * (1 - pair["base"])
    )


@pytest.mark.parametrize(
    ("height", "direction", "eligible"),
    [
        (1.9, 280, True),
        (2.0, 100, True),
        (2, 101, False),
        (1.89, 10, False),
        (2, None, False),
    ],
)
def test_only_persistent_waves_and_never_less_cautious(height, direction, eligible):
    trip = example()
    am = next(p for p in trip["route"] if p["hr"] == 6)
    am.update(ec_hs=height, ec_d=direction)
    with patch("flight_forecast.ferry_trial.predict", return_value=0.1) as dual:
        pair = compare_mikura(trip)
    assert pair["eligible"] is eligible and dual.called is eligible
    assert pair["base"] == pair["trial"]


def test_missing_inputs_keep_baseline_or_abstain_and_no_long_range_trial():
    trip = example()
    next(p for p in trip["route"] if p["hr"] == 6)["ec_t"] = None
    pair = compare_mikura(trip)
    assert pair["dual"] is None and pair["trial"] == pair["base"] > 0
    next(p for p in trip["route"] if p["hr"] == 13)["ec_d"] = None
    pair = compare_mikura(trip)
    assert pair["trial"] is pair["base"] is None
    with pytest.raises(ValueError):
        compare_mikura(weather(NOW.date())[1])


def test_parallel_cache_rollover_and_no_shadow_data_in_page(tmp_path, capsys):
    path = tmp_path / "forecast.json"
    rows = weather(NOW.date())
    rows[0] = example()
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        page = render_ferry(NOW, "/", cache=path)
    record = json.loads(
        capsys.readouterr().out.split("MIKURA_TRIAL_V1 ")[1].splitlines()[0]
    )
    assert record["trial"] > record["base"]
    assert str(record["trial"]) not in page and TRIAL_KEY not in page
    last = NOW + timedelta(minutes=59)
    save_departure(last, {}, rows[0], path)
    save_departure(last + timedelta(minutes=1), {}, rows[0], path)
    tomorrow = NOW + timedelta(days=1)
    save_departure(
        tomorrow, load_departures(tomorrow, path), weather(tomorrow.date())[0], path
    )
    history = json.loads(path.read_text())[TRIAL_KEY]
    assert list(history) == ["2026-12-24", "2026-12-25"]
    assert history["2026-12-24"] == {**record, "captured": last.isoformat()}


def test_shadow_error_does_not_prevent_saving_predeparture_data(tmp_path):
    path = tmp_path / "forecast.json"
    with patch(
        "flight_forecast.ferry_trial._dual_model", side_effect=ValueError("broken")
    ):
        save_departure(NOW, {}, example(), path)
    saved = load_departures(NOW + timedelta(days=1), path)
    assert saved[(NOW + timedelta(days=1)).date()]["trip"] == example()
