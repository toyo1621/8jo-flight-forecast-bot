from datetime import date, datetime, timedelta

import pytest

from flight_forecast.app_config import JST, flights_on
from flight_forecast.data_collector import get_scheduled_flights
from flight_forecast.import_user_csv import build_import_items
from flight_forecast.presentation import build_forecast_board
from flight_forecast.web_app import build_daily_forecasts


@pytest.mark.parametrize("day, winter", [
    ("2026-10-24", False), ("2026-10-25", True),
    ("2027-03-27", True), ("2027-03-28", False),
])
def test_schedule_uses_service_date_without_changing_forecast_hours(day, winter):
    times = ["08:20", "13:25", "16:50"] if winter else ["08:30", "13:10", "16:40"]
    assert [f["time"] for f in flights_on(day)] == times
    assert [f["scheduled_time"] for f in get_scheduled_flights(day)] == times
    rows = build_import_items(
        [{"dates": [day], "statuses": ["運航"] * 3}],
        {(day, hour): {} for hour in (8, 13, 17)},
    )
    assert [f["scheduled_time"] for f in rows] == times


def test_week_across_timetable_boundary_uses_each_dates_arrivals():
    board = build_forecast_board([{"date": "2027-03-24", "flights": []}], date(2027, 3, 24))
    assert board["mixed_week"]
    assert [day["slots"][1]["spec"]["time"] for day in board["week"]] == ["13:25"] + ["13:10"] * 7


def test_winter_flight_expires_only_after_arrival_plus_thirty_minutes():
    cutoff = datetime(2026, 12, 14, 8, 50, tzinfo=JST)
    def first(now):
        return build_daily_forecasts({"2026-12-14T08:00": {}}, current_time=now)[0]["flights"][0]

    assert first(cutoff)["calculation_status"] != "expired"
    assert first(cutoff + timedelta(seconds=1))["calculation_status"] == "expired"
