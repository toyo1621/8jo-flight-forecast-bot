from datetime import datetime, timedelta

import pytest

from flight_forecast.app_config import FORECAST_DAYS, JST, flights_on
from ops.forecast_screenshot.capture import CARD_DAYS, TABLE_DAYS, auto_mode


def test_capture_covers_the_full_published_forecast():
    assert CARD_DAYS == 3
    assert CARD_DAYS + TABLE_DAYS == FORECAST_DAYS


@pytest.mark.parametrize("date", ["2026-09-01", "2026-12-15"])
def test_capture_switch_follows_final_arrival_for_each_schedule(date):
    arrival = datetime.fromisoformat(f"{date}T{flights_on(date)[-1]['time']}").replace(tzinfo=JST)
    cutoff = arrival + timedelta(minutes=30)
    assert auto_mode(arrival - timedelta(hours=1), arrival, False) == "day"
    assert auto_mode(cutoff, arrival, False) == "day"
    assert auto_mode(cutoff + timedelta(seconds=1), arrival, False) == "night"
    assert auto_mode(cutoff, arrival, True) == "night"
