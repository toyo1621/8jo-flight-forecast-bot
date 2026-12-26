import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
import requests

from flight_forecast.app_config import JST
from flight_forecast.ferry import _weather_for_board, make_board, render_ferry
from flight_forecast.ferry_cache import MAX_AGE
from flight_forecast.ferry_islands import island_boards
from flight_forecast.ferry_odpt import CANCELLED, Notice, Report
from flight_forecast.ferry_weather import missing_trip
from flight_forecast.web_app import app
from ops.ferry_analysis.records import collect, published
from tests.test_ferry import weather

NOW = datetime(2026, 12, 31, 18, 3, tzinfo=JST)
TIMEOUT = requests.ReadTimeout("TLS handshake timed out")


def page(when, path, result=TIMEOUT, report=None):
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", side_effect=[result]),
        patch("flight_forecast.ferry.load_report", return_value=report or Report()),
    ):
        return render_ferry(when, "/", cache=path)


def test_tls_failure_reuses_scores_without_changing_age_or_predeparture_trial(tmp_path):
    path = tmp_path / "cache.json"
    fresh = page(NOW, path, weather(NOW.date()))
    stored = path.read_bytes()
    original = published(fresh)
    assert 'data-ferry-refresh="needed"' not in fresh
    for minutes in (30, 60, 120):
        later = NOW + timedelta(minutes=minutes)
        html = page(later, path)
        assert 'data-ferry-refresh="needed"' in html
        assert "海況予報の更新が遅れています" in html
        assert "12/31 18:03に取得した予報" in html
        assert html.count('data-island="') == 4
        payload = published(html)
        assert payload["fetched_at"] == NOW.isoformat()
        assert collect(payload, {}, later, "test") == ([], [])
        for trip in payload["trips"]:
            assert trip.pop("cached_at") == NOW.isoformat()
        assert payload == original
        assert path.read_bytes() == stored
    expired = NOW + MAX_AGE + timedelta(seconds=1)
    assert "スコアの表示を見合わせます" in page(expired, path)
    recovered = page(expired, path, weather(expired.date()))
    assert "更新が遅れています" not in recovered
    assert 'data-ferry-refresh="needed"' not in recovered
    assert published(recovered)["fetched_at"] == expired.isoformat()
    assert path.read_bytes() != stored


def test_year_change_keeps_models_caps_and_saved_arrival_without_shifting_dates(tmp_path):
    path = tmp_path / "cache.json"
    evening = NOW.replace(hour=23)
    rows = weather(evening.date())
    page(NOW, path, weather(NOW.date()))
    saved = path.read_bytes()
    page(evening, path, rows)
    assert path.read_bytes() == saved
    now = evening + timedelta(hours=1)
    html = page(now.astimezone(UTC), path, ValueError("missing pressure"))
    assert "出港前 12/31 18:03" in html
    assert "12/31 23:03に取得した予報" in html
    assert 'id="ferry-2027-01-01"' in html
    assert 'id="ferry-2027-01-12"' in html
    assert "予報なし" in html
    payload = published(html)
    assert collect(payload, {}, now, "test") == ([], [])
    assert payload["trips"][0]["arr"] == "2027-01-02"
    assert payload["trips"][-1]["route"] == []
    assert path.read_bytes() == saved
    with patch("flight_forecast.ferry.fetch_ferry_weather", side_effect=TIMEOUT):
        restored = _weather_for_board(now, path.with_suffix(".weather.json"))
    old, _ = make_board(rows, evening)
    new, _ = make_board(restored, now)
    for a, b in zip((old["near"] + old["week"])[1:], (new["near"] + new["week"])[:-1], strict=True):
        assert a["arr"] == b["arr"] and a["lead"] == b["lead"] + 1
        assert a["score"] == b["score"] and a["brier"] == b["brier"]
    for a, b in zip(island_boards(rows), island_boards(restored), strict=True):
        assert [d["calls"] for d in a["days"][1:]] == [d["calls"] for d in b["days"][:-1]]


def test_partial_day_keeps_its_own_expiry_and_fresh_days_enter_analysis(tmp_path):
    path = tmp_path / "cache.json"
    page(NOW, path, weather(NOW.date()))
    rows = weather(NOW.date())
    rows[0] = missing_trip(NOW.date(), 0)
    rows[1]["hachijo_msl_hpa"] = 1022
    later = NOW + timedelta(minutes=40)
    html = page(later, path, rows)
    assert "01/01着分は更新が遅れています" in html
    assert 'data-ferry-refresh="needed"' not in html
    payload = published(html)
    assert payload["fetched_at"] == later.isoformat()
    assert payload["trips"][0]["cached_at"] == NOW.isoformat()
    assert payload["trips"][1]["hachijo_msl_hpa"] == 1022
    calls, _ = collect(payload, {}, later, "test")
    assert len(calls) == 50 and all(c["lead_days"] > 1 for c in calls)
    again = published(page(NOW + MAX_AGE + timedelta(minutes=1), path))
    assert not again["trips"][0]["route"]
    assert again["trips"][1]["cached_at"] == later.isoformat()


def test_new_cancellation_wins_and_previous_notice_is_not_cached(tmp_path):
    path = tmp_path / "cache.json"
    rows = weather(NOW.date())
    day = rows[0]["arr"]
    notice = Notice(CANCELLED, NOW, int(NOW.timestamp()) + 3600)
    first = Report({day: notice}, NOW, calls={(day, "mikura", "pm"): notice})
    page(NOW, path, rows, first)
    later = NOW + timedelta(minutes=15)
    assert CANCELLED not in page(later, path)
    changed = Report({day: notice}, NOW, calls={(day, "miyake", "am"): notice})
    html = page(later, path, report=changed)
    stops, hachijo = html.split('id="island-hachijo"', 1)
    miyake, mikura = stops.split('id="island-miyake"', 1)[1].split('id="island-mikura"', 1)
    assert CANCELLED in miyake and CANCELLED not in mikura
    assert CANCELLED in hachijo and "更新が遅れています" in html


@pytest.mark.parametrize("bad", ["bad_json", "future", "naive", "wrong_day", "route", "pressure"])
def test_invalid_cache_cannot_supply_a_score(tmp_path, bad):
    path = tmp_path / "cache.json"
    cache = path.with_suffix(".weather.json")
    page(NOW, path, weather(NOW.date()))
    row = json.loads(cache.read_text())["2027-01-01"]
    if bad == "future":
        row["captured"] = (NOW + timedelta(minutes=5)).isoformat()
    if bad == "naive":
        row["captured"] = NOW.replace(tzinfo=None).isoformat()
    if bad == "wrong_day":
        row["trip"]["arr"] = "2027-01-02"
    if bad == "route":
        row["trip"]["route"].reverse()
    if bad == "pressure":
        row["trip"]["hachijo_msl_hpa"] = None
    cache.write_text("{" if bad == "bad_json" else json.dumps({"2027-01-01": row}))
    assert "スコアの表示を見合わせます" in page(NOW, path)


def test_unwritable_weather_cache_does_not_remove_live_scores(tmp_path):
    path = tmp_path / "cache.json"
    path.with_suffix(".weather.json").mkdir()
    assert len(published(page(NOW, path, weather(NOW.date())))["trips"]) == 11


def test_damaged_cached_input_cannot_break_healthy_days(tmp_path):
    path = tmp_path / "cache.json"
    cache = path.with_suffix(".weather.json")
    page(NOW, path, weather(NOW.date()))
    saved = json.loads(cache.read_text())
    del saved["2027-01-01"]["trip"]["hachijo_s"]
    cache.write_text(json.dumps(saved))
    rows = weather(NOW.date())
    rows[0] = missing_trip(NOW.date(), 0)
    trips = published(page(NOW + timedelta(minutes=30), path, rows))["trips"]
    assert not trips[0]["route"]
    assert all(t["route"] for t in trips[1:])
