from datetime import date, timedelta
from unittest.mock import Mock

import pytest
import requests

from flight_forecast.ferry_weather import fetch_ferry_weather

TODAY = date(2026, 12, 31)
TIMES = [
    f"{TODAY + timedelta(days=day)}T{hour:02}:00"
    for day in range(12)
    for hour in range(24)
]


def _site(lat, lon, **fields):
    return {
        "latitude": lat,
        "longitude": lon,
        "timezone": "Asia/Tokyo",
        "utc_offset_seconds": 32400,
        "hourly_units": {key: unit for key, (unit, _) in fields.items()},
        "hourly": {
            "time": TIMES.copy(),
            **{key: [value] * len(TIMES) for key, (_, value) in fields.items()},
        },
    }


@pytest.fixture()
def forecasts():
    cells = [
        (33.15, 139.82),
        (34.06, 139.5),
        (33.85, 139.54),
        (34.76, 139.67),
        (34.34, 139.52),
    ]
    waves = [
        _site(
            *xy,
            wave_height=("m", i + 1),
            wave_period=("s", 7 + i),
            wave_direction=("°", 120),
        )
        for i, xy in enumerate(cells)
    ]
    air = _site(
        33.1,
        139.75,
        pressure_msl_jma_msm=("hPa", 1001),
        pressure_msl_jma_gsm=("hPa", 1002),
        pressure_msl_ecmwf_ifs025=("hPa", 1003),
    )
    extras = [
        _site(
            *xy,
            wave_height_meteofrance_wave=("m", 2),
            wave_period_meteofrance_wave=("s", 8),
            ocean_current_velocity_meteofrance_currents=("m/s", 0.75),
        )
        for xy in cells[:3]
    ]
    return waves, air, extras


def _session(*payloads):
    client = Mock()
    client.get.side_effect = [
        payload
        if isinstance(payload, Exception)
        else Mock(json=Mock(return_value=payload))
        for payload in (*payloads, [], [], [])
    ]
    return client


def test_arrival_hours_and_scores_use_only_original_points(forecasts):
    waves, air, extras = forecasts
    waves[4]["hourly"]["wave_height"][24 + 15] = 6.5
    waves[2]["hourly"]["wave_height"][24 + 13] = 3.5
    waves[0]["hourly"]["wave_height"][11 * 24 + 9] = 0.25
    air["hourly"]["pressure_msl_jma_msm"][24 + 9] = 1010
    extras[0]["hourly"]["wave_height_meteofrance_wave"][11 * 24 + 9] = None
    client = _session(*forecasts)
    trips = fetch_ferry_weather(TODAY, session=client)
    assert [t["lead"] for t in trips] == list(range(11))
    first, last = trips[0], trips[-1]
    assert first["dep"] == "2026-12-31"
    assert first["arr"] == "2027-01-01"
    assert last["arr"] == "2027-01-11"
    assert last["hachijo_m"] == 0.25
    assert [p["hr"] for p in first["points"]] == [5, 6, 9, 13, 14]
    assert [p["hr"] for p in first["route"]] == [3, 4, 5, 6, 9, 13, 14, 15, 16]
    assert [p["island"] for p in first["route"]] == [
        "大島",
        "新島",
        "三宅島",
        "御蔵島",
        "八丈島",
        "御蔵島",
        "三宅島",
        "新島",
        "大島",
    ]
    assert first["route"][7]["change"] == 1.5
    assert first["route"][5]["change"] == 0.5
    assert first["miyake_m"] == 2
    assert first["mikura_s"] == 9
    assert first["allmax"] == 3.5
    assert first["points"][2]["u"] == 0.75
    assert first["points"][2]["flux"] == pytest.approx(15.696, abs=0.02)
    assert last["points"][2]["flux"] is None
    assert last["points"][2]["t"] is None
    assert [t["hachijo_msl_hpa"] for t in trips] == [1010, 1001] + [1002] * 8 + [1003]
    queries = [c.kwargs["params"] for c in client.get.call_args_list]
    assert queries[0]["models"] == "ecmwf_wam"
    assert queries[0]["latitude"] == "33.15,34.08,33.89,34.75,34.37"
    assert queries[0]["longitude"] == "139.87,139.48,139.56,139.65,139.55"
    assert queries[1]["models"] == "jma_msm,jma_gsm,ecmwf_ifs025"
    assert queries[2]["wind_speed_unit"] == "ms"
    assert all(
        q["forecast_days"] == 12 and q["timezone"] == "Asia/Tokyo" for q in queries
    )


def test_same_hour_pressure_fallback_and_unavailable_marine_extras(
    forecasts, monkeypatch
):
    monkeypatch.setattr("flight_forecast.clients.http.time.sleep", lambda _: None)
    waves, air, _ = forecasts
    air["hourly"]["pressure_msl_jma_gsm"][24 * 10 + 9] = None
    air["hourly"]["pressure_msl_ecmwf_ifs025"][24 * 10 + 9] = 1024
    waves[0]["hourly"]["wave_direction"][24 + 9] = None
    trips = fetch_ferry_weather(
        TODAY, session=_session(waves, air, *[requests.Timeout() for _ in range(3)])
    )
    assert trips[9]["air_source"] == "ECMWF IFS"
    assert trips[9]["hachijo_msl_hpa"] == 1024
    assert trips[0]["points"][2]["ec_d"] is None
    assert trips[0]["points"][2]["ec_hs"] == 1
    assert all(p["u"] is None and p["flux"] is None for t in trips for p in t["points"])


@pytest.mark.parametrize("value", [None, False, -0.01, float("nan"), float("inf")])
def test_invalid_height_never_enters_model(forecasts, value):
    forecasts[0][1]["hourly"]["wave_height"][24 + 5] = value
    with pytest.raises(ValueError, match="三宅島沖"):
        fetch_ferry_weather(TODAY, session=_session(*forecasts))


@pytest.mark.parametrize("failure", ["site", "time", "unit", "pressure"])
def test_reject_mismatched_forecasts(forecasts, failure):
    waves, air, _ = forecasts
    if failure == "site":
        waves.reverse()
    elif failure == "time":
        waves[0]["hourly"]["time"][24] = TIMES[23]
    elif failure == "unit":
        waves[2]["hourly_units"]["wave_height"] = "ft"
    else:
        air["hourly"]["pressure_msl_ecmwf_ifs025"][24 * 11 + 9] = None
    with pytest.raises(ValueError):
        fetch_ferry_weather(TODAY, session=_session(*forecasts))


def test_one_missing_crossing_does_not_hide_other_arrivals(forecasts):
    forecasts[0][4]["hourly"]["wave_height"][11 * 24 + 15] = None
    trips = fetch_ferry_weather(TODAY, session=_session(*forecasts), allow_partial=True)
    assert len(trips) == 11
    assert all(len(t["route"]) == 9 for t in trips[:-1])
    assert trips[-1]["route"] == []


@pytest.mark.parametrize("phase", ["waves", "pressure", "extras"])
def test_temporary_handshake_timeout_recovers_without_restarting_other_feeds(
    forecasts, phase, monkeypatch
):
    monkeypatch.setattr("flight_forecast.clients.http.time.sleep", lambda _: None)
    responses = list(forecasts)
    where = ["waves", "pressure", "extras"].index(phase)
    responses.insert(where, requests.ReadTimeout("TLS handshake timed out"))
    client = _session(*responses)
    trips = fetch_ferry_weather(TODAY, session=client, allow_partial=True)
    assert len(trips) == 11 and all(t["route"] for t in trips)
    assert trips[0]["points"][0]["u"] == 0.75
    calls = client.get.call_args_list
    assert len(calls) == 6 and calls[where] == calls[where + 1]
    assert calls[where].kwargs["timeout"] == (8 if phase == "extras" else 15, 10)


def test_persistent_weather_timeout_stops_after_three_attempts(forecasts, monkeypatch):
    delays = []
    monkeypatch.setattr("flight_forecast.clients.http.time.sleep", delays.append)
    client = _session(forecasts[0], *[requests.Timeout() for _ in range(3)])
    with pytest.raises(requests.Timeout):
        fetch_ferry_weather(TODAY, session=client, allow_partial=True)
    assert delays == [1, 2]
    assert client.get.call_count == 4


def test_connection_is_shared_and_closed_after_build(forecasts, monkeypatch):
    session = _session(*forecasts)
    context = Mock()
    context.__enter__ = Mock(return_value=session)
    context.__exit__ = Mock(return_value=False)
    create = Mock(return_value=context)
    monkeypatch.setattr(requests, "Session", create)
    trips = fetch_ferry_weather(TODAY)
    assert trips[0]["points"][0]["u"] == 0.75
    assert session.get.call_count == 5
    create.assert_called_once_with()
    context.__exit__.assert_called_once()


def test_miyake_shadow_peak_uses_departure_day_22_through_arrival_05(forecasts):
    waves, _, _ = forecasts
    heights = waves[1]["hourly"]["wave_height"]
    heights[21], heights[22], heights[29], heights[30] = 6, 3.4, 3.1, 7
    client = _session(*forecasts)
    trips = fetch_ferry_weather(TODAY, session=client)
    assert client.get.call_count == 5
    assert trips[0]["miyake_night_peak"] == 3.4
    assert trips[0]["allmax"] == 3.1
    assert all("miyake_night_peak" not in t for t in trips[1:])
    heights[22] = 2
    assert fetch_ferry_weather(TODAY, session=_session(*forecasts))[0][
        "miyake_night_peak"
    ] == 3.1
    heights[26] = None
    again = fetch_ferry_weather(TODAY, session=_session(*forecasts))[0]
    assert again == {**trips[0], "miyake_night_peak": None}


def test_mikura_optional_inputs_use_the_same_run_and_two_distinct_dates(forecasts):
    waves, _, _ = forecasts
    waves[2]["hourly"]["wave_height"][27:34] = [1, 2, 3, 4, 3, 2, 1]
    waves[2]["hourly"]["wave_direction"][28] = None
    waves[2]["hourly"]["wave_height"][54] = 2.58
    client = _session(*forecasts)
    first, *later = fetch_ferry_weather(TODAY, session=client)
    assert client.get.call_count == 5
    window = first["mikura_window"]
    assert [p["hr"] for p in window] == list(range(3, 10))
    assert [p["ec_hs"] for p in window] == [1, 2, 3, 4, 3, 2, 1]
    assert window[1]["ec_d"] is None
    assert window[3]["ec_hs"] == first["k6w"]
    assert first["mikura_lead2"] == {"arr": "2027-01-02", "height": 2.58}
    assert all("mikura_window" not in t and "mikura_lead2" not in t for t in later)


def test_gust_by_island_and_hour_in_ms(forecasts):
    winds = [_site(p["latitude"], p["longitude"], wind_gusts_10m=("m/s", v))
             for p, v in zip(forecasts[0][:3], [18, 21, 17.9], strict=True)]
    winds[1]["hourly"]["wind_gusts_10m"][24 + 14] = 20.9
    winds[2]["hourly"]["wind_gusts_10m"][24 + 13] = -1
    client = _session(*forecasts, winds)
    trips = fetch_ferry_weather(TODAY, session=client)
    assert [p["gust"] for p in trips[0]["route"][2:7]] == [21, 17.9, 18, None, 20.9]
    assert trips[-1]["points"][4]["gust"] == 21
    assert client.get.call_args_list[3].kwargs["params"]["wind_speed_unit"] == "ms"
    winds[1]["hourly_units"]["wind_gusts_10m"] = "km/h"
    trip = fetch_ferry_weather(TODAY, session=_session(*forecasts, winds))[0]
    assert trip["points"][0]["gust"] is None


def test_gfs_weather_keeps_wave_pressure_and_gust_separate(forecasts):
    from copy import deepcopy

    from flight_forecast.ferry_weather import HACHIJO, OFFSHORE

    gfs = deepcopy(forecasts[0])
    gfs[3]["latitude"] = 34.833336
    gfs[1]["hourly"]["wave_height"][29] = 2.8
    gfs[2]["hourly"]["wave_height"][24*2+6] = None
    sky = [_site(*xy, wind_gusts_10m=("m/s", 22), pressure_msl=("hPa", 1017+i))
           for i,xy in enumerate((*OFFSHORE[:3],HACHIJO))]
    client = _session(*forecasts, [], gfs, sky)
    trips = fetch_ferry_weather(TODAY, session=client)
    assert [c.kwargs["params"]["models"] for c in client.get.call_args_list[-2:]] == [
        "ncep_gfswave016", "gfs_global"
    ]
    day = trips[0]
    assert day["m5w"] == 2 and day["_gfs"]["m5w"] == 2.8
    assert day["_gfs"]["hachijo_msl_hpa"] == 1020
    assert day["_ec_pressure"] == 1003 and day["hachijo_msl_hpa"] == 1001
    assert day["_gfs"]["points"][0]["gust"] == 22 and day["points"][0]["gust"] is None
    assert "_gfs" not in trips[1] and trips[1]["route"]
    assert "_gfs" in trips[-1]
