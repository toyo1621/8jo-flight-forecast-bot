from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from flight_forecast.app_config import JST
from flight_forecast.ferry import HORIZON, make_board, render_ferry
from flight_forecast.ferry_alerts import analyze, past_example
from flight_forecast.ferry_weather import ISLANDS, PASSAGES
from flight_forecast.web_app import app


def route(heights):
    return [
        {
            "hr": hour,
            "island": ISLANDS[island],
            "north": island >= 3,
            "ec_hs": heights.get(hour, 2),
            "ec_t": 7,
            "ec_d": 112,
            "leg": "往路" if hour <= 9 else "復路",
            "change": None if hour <= 9 else 0,
        }
        for hour, island in PASSAGES
    ]


def weather(today):
    return [
        {
            "arr": (today + timedelta(days=i + 1)).isoformat(),
            "dep": (today + timedelta(days=i)).isoformat(),
            "lead": i,
            "route": route({}),
            "miyake_m": 2,
            "mikura_m": 2,
            "hachijo_m": 2,
            "miyake_s": 7,
            "mikura_s": 7,
            "hachijo_s": 7,
            "hachijo_msl_hpa": 1015,
            "allmax": 2,
            "m5w": 2,
            "k6w": 2,
            "h9w": 2,
            "air_source": "気象庁 GSM",
        }
        for i in range(11)
    ]


@pytest.mark.parametrize(
    ("heights", "expected"),
    [
        ({3: 2.99, 9: 4}, []),
        ({3: 3, 9: 2.99}, []),
        ({3: 3, 9: 3}, ["high"]),
        ({3: 4, 9: 3}, ["severe"]),
        ({4: 4, 9: 2}, ["severe"]),
        ({4: 1.07, 15: 2.56}, []),
        ({4: 1.07, 15: 2.57}, ["rise"]),
        ({16: 4, 9: 4}, ["severe", "rise"]),
    ],
)
def test_alerts_use_area_peaks_and_paired_increases(heights, expected):
    assert analyze(route(heights))["alerts"] == expected


def test_history_example():
    demo = past_example()
    assert demo["alerts"] == ["severe", "rise"]
    assert demo["rise_island"] == "新島"
    assert demo["max_delta"] == 2.76


def test_arrival_days_across_year_boundary_and_long_range_numbers():
    now = datetime(2026, 12, 31, 15, tzinfo=JST)
    rows = weather(now.date())
    rows[-1]["route"] = route({3: 4.5})
    board, data = make_board(rows, now)
    assert board["near"][0]["arrival"] == "01/01（金）"
    assert board["near"][0]["relative"] == "明日"
    assert board["near"][0]["brier"] == HORIZON[0][0]
    assert board["week"][-1]["brier"] == HORIZON[10][0]
    assert len(data["trips"]) == 11
    assert board["week"][-1]["sea"]["alerts"] == ["severe"]
    assert board["week"][-1]["score"] == board["near"][0]["score"]
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "https://example.org/project/ferry/")
    assert "三御八航路" in html
    assert "海況のみ" not in html and "7日以上先" in html
    assert html.count('class="ferry-far"') == 5
    assert html.count('class="week-value') == 8
    assert 'id="ferry-2026-12-31"' not in html
    for trip in rows:
        assert f'id="ferry-{trip["arr"]}"' in html
        assert f'datetime="{trip["arr"]}"' in html


def test_suppressed_scores_and_midnight_rollover():
    now = datetime(2026, 12, 20, 14, tzinfo=JST)
    rows = weather(now.date())
    rows[2]["hachijo_msl_hpa"] = 1030.2
    board, data = make_board(rows, now)
    assert board["near"][0]["state"] == "欠航発表済み"
    assert board["near"][0]["score"] is None
    assert board["near"][2]["score"] is None
    assert "学習範囲外" in board["near"][2]["reason"]
    assert all("risk" not in trip for trip in data["trips"])
    midnight = datetime(2026, 12, 21, tzinfo=JST)
    rows = weather(midnight.date())
    board, _ = make_board(rows, midnight)
    assert "12/21 八丈島着は欠航発表済み" in board["today_notice"]
    assert board["near"][0]["score"] is not None
    assert not make_board(rows, midnight.replace(hour=9))[0]["today_notice"]
    rows[0]["arr"] = date(2026, 12, 21).isoformat()
    with pytest.raises(ValueError, match="dates"):
        make_board(rows, midnight)


def test_confirmed_cancellations_override_missing_weather():
    now = datetime(2026, 12, 20, 16, tzinfo=JST)
    rows = weather(now.date())
    for index in [0, 2, 9]:
        rows[index]["route"] = []
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "https://example.org/project/ferry/")
    assert "欠航発表済み" in html and "予報なし" in html
    assert html.count('class="ferry-far"') == 4
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", side_effect=TimeoutError),
    ):
        html = render_ferry(now, "https://example.org/project/ferry/")
    assert (
        "12/21 八丈島着は欠航発表済み" in html
        and "海況予報を取得できませんでした" in html
    )
