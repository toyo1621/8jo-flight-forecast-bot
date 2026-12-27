import json
from datetime import timedelta

import pytest

from flight_forecast.ferry_departures import save_departure
from ops.ferry_analysis import records, run, weighted
from tests.test_ferry import weather
from tests.test_ferry_analysis import NOW


def trip_sample():
    trip = weather(NOW.date())[0]
    trip.update(
        hachijo_msl_hpa=1021.1,
        miyake_night_peak=2.18,
        port_scores={"5": 89.5, "14": 96.0},
    )
    for p in trip["route"]:
        hour = p["hr"]
        if hour in (5, 6, 9, 13, 14):
            p["ec_hs"], p["ec_t"], p["gust"] = {
                5: (2.18, 6.25, 19.8),
                6: (2, 6.2, 17.5),
                9: (2.08, 6.55, 17.3),
                13: (2.76, 7, 11),
                14: (2.6, 7, 11),
            }[hour]
    return trip


def snapshots(trip, stamp=NOW):
    calls, _ = records.forecast(trip, stamp.isoformat(), NOW, {}, "cache", "sha")
    return {
        x["hour_jst"]: json.loads(x["components"])[weighted.FIELD]
        for x in calls
        if weighted.FIELD in json.loads(x.get("components", "{}"))
    }


def test_comparisons_use_the_same_forecast_and_gust_without_replacing_existing_trials(
    tmp_path,
):
    trip = trip_sample()
    path = tmp_path / "departures.json"
    save_departure(NOW, {}, trip, path)
    cache = json.loads(path.read_text())
    calls, _ = records.collect(None, cache, NOW + timedelta(hours=4), "sha")
    assert len(calls) == 5
    by_hour = {c["hour_jst"]: c for c in calls}
    assert snapshots(trip) == pytest.approx({9: 87.3046392, 5: 96.5835042, 14: 97.0})
    for hr in (5, 14):
        row = by_hour[hr]
        assert row["trial_version"] == "miyake_trial_v1"
        assert row["model_score"] == trip["port_scores"][str(hr)]
        assert json.loads(row["components"]).keys() == {
            "night",
            "daytime",
            weighted.FIELD,
        }
    assert "trial_version" not in by_hour[9]
    for hr in (6, 13):
        assert weighted.FIELD not in by_hour[hr].get("components", "")
    assert "components" not in trip


def test_no_substitution_on_missing_or_out_of_range_inputs():
    trip = trip_sample()
    trip["hachijo_msl_hpa"] = 1032
    high = snapshots(trip)
    assert set(high) == {9}
    trip["hachijo_msl_hpa"] = 1029.6
    assert snapshots(trip)[9] == high[9]
    trip["hachijo_msl_hpa"] = 980
    assert snapshots(trip) == {}
    trip = trip_sample()
    trip["port_scores"]["5"] = None
    assert set(snapshots(trip)) == {9, 14}
    del trip["miyake_night_peak"]
    assert set(snapshots(trip)) == {9}
    trip["cached_at"] = NOW.isoformat()
    assert not snapshots(trip)


def test_only_new_arrivals_before_departure():
    stamp = NOW - timedelta(days=5)
    assert not snapshots(weather(stamp.date())[0], stamp)
    assert not snapshots(weather(NOW.date())[1])
    cutoff = NOW.replace(hour=22, minute=30)
    assert records.forecast(
        trip_sample(), cutoff.isoformat(), cutoff, {}, "cache", "sha"
    ) == ([], [])
    run.report_weighted(None, weighted.FIRST_ARRIVAL)
