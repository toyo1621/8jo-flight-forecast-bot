from datetime import datetime

import pytest
from flask import render_template

from flight_forecast.app_config import JST
from flight_forecast.prediction_provenance import build_prediction_snapshot_rows
from flight_forecast.presentation import (
    build_forecast_board,
    decorate_flight_for_display,
)
from flight_forecast.web_app import app, build_daily_forecasts

WEATHER = {
    "wind_direction": 46, "wind_speed": 9.27, "wind_gusts": 21.8,
    "cloud_cover_low": 77, "visibility": 8.9, "precipitation": 0.3,
}
NOTICE = "北東寄りの風に注意"


@pytest.mark.parametrize("direction,gust,expected", [
    (30, 20, True), (60, 20, True), (46, 21.8, True),
    (29.99, 21, False), (60.01, 21, False), (45, 19.99, False),
    (None, 25, False), (45, None, False), (45, float("inf"), False),
])
def test_notice_uses_unrounded_main_forecast(direction, gust, expected):
    flight = decorate_flight_for_display({
        **WEATHER, "wind_direction": direction, "wind_gusts": gust, "probability": 80,
    })
    assert (flight.get("northeast_gust_notice") == NOTICE) is expected


def test_notice_is_display_only_and_keeps_scores_factors_and_other_warnings():
    now = datetime(2026, 12, 15, 6, tzinfo=JST)
    history = [
        {**WEATHER, "date": f"2026-12-0{i}", "flight_number": "ANA1891",
         "status": "欠航" if i == 1 else "運航"}
        for i in range(1, 6)
    ]
    days = build_daily_forecasts(
        {"2026-12-15T08:00": WEATHER, "2026-12-18T08:00": WEATHER},
        current_time=now, history=history,
    )
    first = days[0]["flights"][0]
    assert first["probability"] == first["jma_probability"] == 62.4
    assert first["weather_factors"] == {"gust": 0.8, "wind": 0.975}
    assert "突風注意大" in first["warning_msg"] and "強風注意中" in first["warning_msg"]
    with app.app_context():
        home = render_template("index.html", board=build_forecast_board(days, now.date()))
        daily = render_template("index.html", days=days[:1], page_variant="date")
    tile = home.split("</article>", 1)[0]
    assert "突風注意大" in tile and NOTICE not in tile
    assert NOTICE not in home.split('id="proof-2026-12-18-ANA1891"', 1)[1].split("</section>", 1)[0]
    assert NOTICE not in daily.split("</article>", 1)[0]
    for page in (home, daily):
        dialog = page.split('id="detail-2026-12-15-ANA1891"', 1)[1].split("</dialog>", 1)[0]
        assert f'{first["warning_msg"]}<small>（{NOTICE}）</small>' in dialog
        assert 'class="official-link"' not in dialog and "過去に欠航した便があります" not in dialog
        assert "強風注意中" in dialog and "62.4" in dialog

    snapshots = build_prediction_snapshot_rows(days, {}, generated_at=now.isoformat(), run_id="test")
    for day in days:
        for flight in day["flights"]:
            flight.pop("northeast_gust_notice", None)
    assert snapshots == build_prediction_snapshot_rows(days, {}, generated_at=now.isoformat(), run_id="test")


def test_insufficient_history_keeps_notice_but_cancellation_expiry_and_missing_weather_do_not():
    now = datetime(2026, 10, 6, 6, tzinfo=JST)
    weather = {"2026-10-06T08:00": WEATHER, "2026-10-06T13:00": WEATHER}
    first, second, third = build_daily_forecasts(weather, current_time=now, history=[])[0]["flights"]
    assert first["calculation_status"] == "insufficient_history"
    assert first["probability"] is None and first["northeast_gust_notice"] == NOTICE
    assert second["service_announcement"]["status"] == "cancelled"
    assert not second.get("northeast_gust_notice")
    assert third["calculation_status"] == "weather_missing" and not third.get("northeast_gust_notice")
    expired = build_daily_forecasts(weather, current_time=now.replace(hour=10), history=[])[0]["flights"][0]
    assert expired["calculation_status"] == "expired" and not expired.get("northeast_gust_notice")


def test_tile_keeps_existing_visibility_warning_without_gust_note():
    flight = decorate_flight_for_display({
        **WEATHER, "probability": 58.1, "raw_number": "ANA1891",
        "warning_msg": "視程不良リスク小（4.6km）、突風注意大 (予報突風: 21.8 m/s)",
    })
    with app.app_context():
        tile = render_template("_forecast_board_flight.html", flight=flight, day={"date": "2026-12-15"})
    assert NOTICE not in tile and "視程不良リスク小" in tile
