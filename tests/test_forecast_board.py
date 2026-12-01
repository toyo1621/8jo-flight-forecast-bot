from datetime import date

from flask import render_template

from flight_forecast.presentation import (
    build_forecast_board,
    decorate_flight_for_display,
)
from flight_forecast.web_app import app


def test_horizons_follow_calendar_dates_across_new_year_not_positions_in_the_feed():
    dates = ["2027-01-07", "2027-01-06", "2026-12-29", "2027-01-02", "2027-01-01"]
    board = build_forecast_board([{"date": d, "flights": []} for d in dates], date(2026, 12, 30))
    assert board["reference_date"] == "2026-12-30"
    assert [(d["date"], d["relative_label"]) for d in board["near"]] == [
        ("2026-12-30", "今日"), ("2026-12-31", "明日"), ("2027-01-01", "明後日"),
    ]
    assert [d["date"] for d in board["week"]] == [f"2027-01-0{i}" for i in range(2, 7)]
    assert board["week"][1]["missing_day"] and board["week"][1]["weekday"] == "日"


def test_static_forecast_board_uses_dates_until_the_browser_can_confirm_today():
    day = {"date": "2026-12-01", "date_label": "12/1", "weekday": "火", "flights": []}
    board = build_forecast_board([day], date(2026, 12, 1))
    with app.app_context():
        html = render_template("index.html", board=board)
    assert 'data-reference-date="2026-12-01"' in html
    assert '<time datetime="2026-12-01">12/1（火）</time>' in html
    assert '<span class="forecast-board__relative" data-forecast-relative hidden>今日</span>' in html
    assert html.index('id="date-2026-12-01"') < html.index('id="date-2026-12-02"') < html.index('id="date-2026-12-03"')
    assert 'aria-label="予報日を選ぶ"' not in html
    assert "<span data-forecast-relative hidden>3〜7日先の早見表</span>" in html
    assert "<span data-forecast-absolute>12/4〜12/8の早見表</span>" in html


def test_weekly_evidence_keeps_missing_slots_scores_and_airline_announcements_distinct():
    third = decorate_flight_for_display({
        "raw_number": "ANA1895", "probability": 54.2, "base_probability": 75.3, "data_count": 17,
        "weather_factors": {"gust": 0.8, "wind": 0.9},
        "typhoon_adjustment_status": "warning_only", "typhoon_factor": None,
        "warning_msg": "台風接近リスク中（数値補正なし）",
        "service_announcement": {"status": "cancelled", "flight_label": "欠航（発表済み）"},
    })
    first = decorate_flight_for_display({
        "raw_number": "ANA1891", "probability": None, "data_count": 0,
        "calculation_status": "insufficient_history", "warning_msg": "類似実績が足りません。",
    })
    day = {"date": "2027-01-02", "date_label": "1/2", "weekday": "土", "flights": [third, first]}
    board = build_forecast_board([day], date(2026, 12, 30))
    with app.app_context():
        html = render_template("_forecast_week.html", board=board, has_date_pages=True)
    row = html.split('id="date-2027-01-02"', 1)[1].split("</details>", 1)[0]
    summary, reasons = row.split("</summary>", 1)
    assert summary.index("算出不可") < summary.index("未取得") < summary.index("欠航")
    assert "0件" in reasons and "類似実績が足りません。" in reasons
    assert "× 54.2 / 100" in reasons and "17件（基礎値 75.3）" in reasons
    assert "突風 ×0.8" in reasons and "強風 ×0.9" in reasons and "台風 ×" not in reasons
    assert "数値補正なし" in reasons
    assert 'href="forecast/2027-01-02/#flight-2027-01-02-ANA1895"' in reasons
    assert 'href="forecast/2027-01-02/#flight-2027-01-02-ANA1893"' not in reasons
