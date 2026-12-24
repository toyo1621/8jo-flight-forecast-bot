from unittest.mock import patch

import pytest

from flight_forecast.ferry import _attach_comparisons, make_board, render_ferry
from flight_forecast.ferry_islands import island_boards
from flight_forecast.ferry_model import ferry_score
from flight_forecast.ferry_odpt import CANCELLED, Notice, Report
from flight_forecast.ferry_trial import compare_mikura_v2, mikura_noon_v3
from flight_forecast.web_app import app
from ops.ferry_analysis.records import published
from tests.test_ferry import weather
from tests.test_ferry_trial import NOW, example
from tests.test_miyake_trial import trip_for


@pytest.mark.parametrize(
    "height,angle,blend", [(1.9, 5, True), (1.9, 6, False), (2, 5, False)]
)
def test_mikura_noon_public_thresholds_and_unchanged_morning(height, angle, blend):
    trip = example()
    points = {p["hr"]: p for p in trip["route"]}
    points[13].update(ec_d=angle, ec_hs=height)
    estimates = compare_mikura_v2(trip)
    base, v2 = estimates["pm"]["base"], estimates["pm"]["trial"]
    assert v2 > base
    expected = (base + v2) / 2 if blend else v2
    assert mikura_noon_v3(points, base, v2) == (expected, blend)
    am, pm = island_boards([trip])[1]["days"][0]["calls"]
    assert am["score"] == ferry_score(estimates["am"]["base"], 1, None)
    assert pm["score"] == ferry_score(expected, 1, None)


def test_comparisons_independent_and_missing_gust_local():
    rows = weather(NOW.date())
    original = make_board(rows, NOW)[0]["near"][0]["score"]
    trip = rows[0]
    other = trip_for(3.8, 2.7)
    for p in trip["route"]:
        p["gust"] = 7
    for p in other["route"]:
        p["gust"] = 22 if p["hr"] != 6 else None
    trip.update(_gfs=other, _ec_pressure=1015)
    _attach_comparisons(trip, NOW)
    values = trip["comparison"]
    assert values["9"]["ECMWF"] == original
    assert "GFS" not in values["6"] and "ECMWF" in values["6"]
    assert values["5"]["GFS"] == pytest.approx(100 * (1 - 0.5017730252) * 0.95)
    assert make_board(rows, NOW)[0]["near"][0]["score"] == original
    assert "_gfs" not in trip


def test_cancelled_comparisons_hidden_and_cache_keeps_both_sources(tmp_path):
    rows = weather(NOW.date())
    trip = rows[0] = trip_for(3.8, 2.7)
    trip["comparison"] = {
        str(h): {"GFS": 34.3, "ECMWF": 63.3} for h in (5, 6, 9, 13, 14)
    }
    notice = Notice(CANCELLED, NOW, int(NOW.timestamp()) + 3600)
    report = Report(
        {trip["arr"]: notice}, NOW, calls={(trip["arr"], "miyake", "am"): notice}
    )
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
        patch("flight_forecast.ferry.load_report", return_value=report),
    ):
        page = render_ferry(NOW, "/", cache=tmp_path / "departures.json")
    h = page.split('id="ferry-' + trip["arr"] + '"')[1].split("</article>")[0]
    m = page.split('id="island-miyake"')[1].split("<template")[0]
    assert "sea-models" not in h and m.count("sea-models") == 1
    assert "34.3" in m and "63.3" in m
    assert published(page)["trips"][0]["port_scores"]["5"] == pytest.approx(49.82269748)
    assert "ECMWF" in (tmp_path / "departures.json").read_text()
