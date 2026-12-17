from datetime import date

from flask import render_template

from flight_forecast.presentation import (
    build_forecast_board,
    decorate_flight_for_display,
)
from flight_forecast.web_app import app


def test_horizons_follow_calendar_dates_across_new_year_not_positions_in_the_feed():
    dates = ["2027-01-10", "2027-01-09", "2027-01-07", "2027-01-06", "2026-12-29", "2027-01-02", "2027-01-01"]
    board = build_forecast_board([{"date": d, "flights": []} for d in dates], date(2026, 12, 30))
    assert board["reference_date"] == "2026-12-30"
    assert [(d["date"], d["relative_label"]) for d in board["near"]] == [
        ("2026-12-30", "今日"), ("2026-12-31", "明日"), ("2027-01-01", "明後日"),
    ]
    assert [d["date"] for d in board["week"]] == [f"2027-01-0{i}" for i in range(2, 10)]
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
    assert "<span data-forecast-relative hidden>3〜10日先の早見表</span>" in html
    assert "<span data-forecast-absolute>12/4〜12/11の早見表</span>" in html


def test_tenth_day_shows_scores_and_links_to_each_flight():
    flights = [
        decorate_flight_for_display({"raw_number": number, "probability": score})
        for number, score in [("ANA1891", 84.5), ("ANA1893", 65.2), ("ANA1895", 50.3)]
    ]
    day = {"date": "2027-01-09", "date_label": "1/9", "weekday": "土", "flights": flights}
    board = build_forecast_board([day], date(2026, 12, 30))
    with app.app_context():
        html = render_template("_forecast_week.html", board=board, has_date_pages=True)
    assert html.count("data-week-day") == 8
    summary, details = html.split('id="date-2027-01-09"', 1)[1].split("</summary>", 1)
    for flight in flights:
        assert str(flight["probability"]) in summary
        assert f'forecast/2027-01-09/#flight-2027-01-09-{flight["raw_number"]}' in details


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


def test_compact_model_scores_are_only_on_the_near_cards():
    today = date(2026, 12, 8)
    flight = {"raw_number": "ANA1891", "number": "ANA1891(1便)", "time": "08:20",
              "probability": 70.1, "jma_probability": 70.1, "gfs_probability": 68.5, "ecmwf_probability": 71.3}
    days = [
        {"date": f"2026-12-{day:02}", "date_label": f"12/{day}", "weekday": "火", "confidence": {}, "flights": [
            decorate_flight_for_display({**flight, **extra})
        ]}
        for day, extra in [(8, {}), (9, {"ecmwf_probability": None}),
                           (10, {"calculation_status": "expired"}), (11, {})]
    ]
    with app.app_context():
        html = render_template("index.html", board=build_forecast_board(days, today), page_variant="home")
    assert html.count('class="forecast-tile__models"') == 2
    assert "（冬ダイヤ）" in html
    assert all(f"{time} 着" in html for time in ("08:20", "13:25", "16:50"))
    assert html.count('src="static/flags/us.svg" alt="GFS" width="14" height="10"><span>68.5</span>') == 2
    assert html.count('src="static/flags/eu.svg" alt="ECMWF" width="14" height="10"><span>71.3</span>') == 1
    assert "height=\"10\"><span>70.1</span>" not in html


def test_week_shows_daily_confidence_and_distinguishes_missing_data_from_low_confidence():
    days = [
        {"date": f"2027-01-0{i}", "date_label": f"1/{i}", "flights": [], "confidence": {"grade": grade}}
        for i, grade in enumerate(["A", "E", None], start=2)
    ]
    board = build_forecast_board(days, date(2026, 12, 30))
    with app.app_context():
        html = render_template("_forecast_week.html", board=board)
    assert html.count('class="week-confidence ') == 8
    assert html.count("week-confidence confidence--unavailable") == 6
    for day, grade in [("02", "A"), ("03", "E"), ("04", "評価不可"), ("09", "評価不可")]:
        row = html.split(f'id="date-2027-01-{day}"', 1)[1].split("</details>", 1)[0]
        summary, reasons = row.split("</summary>")
        assert "天候信頼度" in summary and grade in summary.split("天候信頼度", 1)[1]
        assert f"天候信頼度 <strong>{grade}</strong>" in reasons
