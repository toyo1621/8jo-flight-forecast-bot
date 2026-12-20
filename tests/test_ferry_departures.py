import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from flight_forecast.app_config import JST
from flight_forecast.ferry import render_ferry
from flight_forecast.ferry_departures import load_departures, save_departure
from flight_forecast.web_app import app
from tests.test_ferry import route, weather

DEPARTURE = datetime(2026, 12, 31, 22, 30, tzinfo=JST)
ARRIVAL = datetime(2027, 1, 1, tzinfo=JST)


def test_keeps_last_valid_run_before_sailing_and_rolls_over_at_jst_midnight(tmp_path):
    cache = tmp_path / ".cache" / "ferry.json"
    trip = weather(DEPARTURE.date())[0]
    save_departure(DEPARTURE - timedelta(hours=2), {}, trip, cache)
    last = DEPARTURE - timedelta(minutes=1)
    trip["hachijo_msl_hpa"] = 1029.8
    save_departure(last, load_departures(last, cache), trip, cache)
    for minute, revision in [
        (-1, {"route": []}),
        (0, {"hachijo_msl_hpa": 1010}),
        (60, {"hachijo_msl_hpa": 1005}),
    ]:
        now = DEPARTURE + timedelta(minutes=minute)
        save_departure(now, load_departures(now, cache), {**trip, **revision}, cache)
    saved = {"trip": trip, "captured": last.isoformat()}
    assert load_departures(ARRIVAL, cache) == {ARRIVAL.date(): saved}
    next_trip = weather(ARRIVAL.date())[0]
    save_departure(ARRIVAL, load_departures(ARRIVAL, cache), next_trip, cache)
    late = ARRIVAL.replace(hour=23, minute=59, second=59)
    records = load_departures(late, cache)
    assert records[ARRIVAL.date()] == saved
    tomorrow = ARRIVAL + timedelta(days=1)
    assert records[tomorrow.date()]["trip"] == next_trip
    assert list(load_departures(tomorrow, cache)) == [tomorrow.date()]
    assert not load_departures(tomorrow + timedelta(days=1), cache)


@pytest.mark.parametrize("outage", [False, True])
def test_saved_score_and_evidence_remain_visible_until_midnight_even_on_outage(
    tmp_path, outage
):
    cache = tmp_path / "ferry.json"
    with app.app_context(), patch("flight_forecast.ferry.fetch_ferry_weather") as fetch:
        rows = weather(DEPARTURE.date())
        rows[0].update(route=route({3: 4.5}), hachijo_msl_hpa=1029.8)
        fetch.return_value = rows
        render_ferry(DEPARTURE - timedelta(minutes=30), "/", cache=cache)
        fetch.return_value = weather(ARRIVAL.date())
        if outage:
            fetch.side_effect = TimeoutError()
        html = render_ferry(ARRIVAL.replace(hour=23, minute=59), "/", cache=cache)
    assert ("海況予報を取得できませんでした" in html) == outage
    assert 'id="ferry-2027-01-01"' in html
    assert "出港前 12/31 22:00" in html
    proof = html.split('data-proof="today"', 1)[1].split('data-proof="0"', 1)[0]
    assert "97.0" in proof
    assert "1029.8 hPa" in proof and "1029.6 hPa" in proof
    assert "高波警戒" in proof and "4.50 m" in proof
    assert "計算対象の過去実績" in proof and "条件が近い10便" in proof


@pytest.mark.parametrize("bad_content", ["{", "[]", "null", '{"2027-01-01":null}'])
def test_ignores_corrupt_or_missing_cache(tmp_path, bad_content):
    cache = tmp_path / "ferry.json"
    assert not load_departures(ARRIVAL, None)
    assert not load_departures(ARRIVAL, cache)
    cache.write_text(bad_content, encoding="utf-8")
    assert not load_departures(ARRIVAL, cache)


@pytest.mark.parametrize(
    ("captured", "now"),
    [
        (DEPARTURE, ARRIVAL),
        (DEPARTURE.replace(hour=20, tzinfo=None), ARRIVAL),
        (DEPARTURE.replace(hour=20), DEPARTURE.replace(hour=19)),
        (DEPARTURE - timedelta(days=1), ARRIVAL),
    ],
)
def test_rejects_unsuitable_capture_times(tmp_path, captured, now):
    cache = tmp_path / "ferry.json"
    trip = weather(DEPARTURE.date())[0]
    record = {"trip": trip, "captured": captured.isoformat()}
    cache.write_text(json.dumps({trip["arr"]: record}), encoding="utf-8")
    assert not load_departures(now, cache)


@pytest.mark.parametrize(
    "changes",
    [
        {"dep": "2026-12-30"},
        {"lead": 1},
        {"route": route({})[:-1]},
        {"route": [{**p, "ec_t": None} for p in route({})]},
        {"route": [{**p, "change": "?"} for p in route({})]},
        {"air_source": None},
        {"hachijo_s": None},
    ],
)
def test_invalid_record_does_not_hide_new_forecasts(tmp_path, changes):
    cache = tmp_path / "ferry.json"
    trip = {**weather(DEPARTURE.date())[0], **changes}
    captured = DEPARTURE - timedelta(minutes=1)
    record = {"trip": trip, "captured": captured.isoformat()}
    cache.write_text(json.dumps({trip["arr"]: record}), encoding="utf-8")
    with (
        app.app_context(),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(ARRIVAL.date()),
        ),
    ):
        html = render_ferry(ARRIVAL, "/", cache=cache)
    assert "出港前の予報記録なし" in html
    assert 'data-proof="today"' not in html
    assert 'data-proof="0"' in html
