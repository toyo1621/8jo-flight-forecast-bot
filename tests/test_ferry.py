from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest

from flight_forecast.app_config import JST
from flight_forecast.ferry import (
    HORIZON,
    _decision,
    make_board,
    render_ferry,
)
from flight_forecast.ferry_alerts import analyze, past_example, yaene_advisory
from flight_forecast.ferry_history import _training_rows
from flight_forecast.ferry_model import score_trip
from flight_forecast.ferry_odpt import CANCELLED, REVIEW, Notice, Report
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


@pytest.mark.parametrize(
    ("height", "direction", "expected"),
    [
        (2.49, 45, False),
        (2.50, 0, True),
        (2.50, 89.9, True),
        (3.00, 90, False),
        (3.58, 68, True),
        (3.00, 359, False),
        (3.00, 360, True),
        (3.00, None, False),
    ],
)
def test_yaene_uses_only_hachijo_at_nine(height, direction, expected):
    points = route({3: 4, 9: height, 14: 5})
    for point in points:
        point["ec_d"] = direction if point["hr"] == 9 else 45
    hint = yaene_advisory(points)
    assert (hint is not None) is expected
    if expected:
        assert hint == {"height": height, "direction": direction % 360}


def test_yaene_is_for_upcoming_cards_only_and_does_not_change_scores(tmp_path):
    now = datetime(2026, 12, 31, 12, tzinfo=JST)
    rows = weather(now.date())
    for trip in rows:
        trip.update(route=route({9: 3.2}), h9w=3.2, hachijo_m=3.2, allmax=3.2)
    baseline, _ = make_board(rows, now)
    for trip in rows:
        next(p for p in trip["route"] if p["hr"] == 9)["ec_d"] = 70
    board, _ = make_board(rows, now)
    for before, after in zip(baseline["near"], board["near"], strict=True):
        assert before["yaene"] is None and after["yaene"]
        for key in ("score", "symbol", "risk", "display_parts", "sea"):
            assert before[key] == after[key]
    assert all(not row.get("yaene") for row in board["week"])
    cache = tmp_path / "ferry.json"
    with app.app_context(), patch("flight_forecast.ferry.fetch_ferry_weather") as fetch:
        fetch.return_value = rows
        html = render_ferry(now, "/", cache=cache)
        assert html.count("八重根港入港の可能性あり") == 3
        assert "波向70°、波高3.20 m" in html
        stops, hachijo = html.split('id="island-hachijo"', 1)
        assert "八重根港" not in stops
        assert "八重根港" not in hachijo.split('class="forecast-week"', 1)[1]
        tomorrow = now + timedelta(days=1)
        fetch.return_value = weather(tomorrow.date())
        saved = render_ferry(tomorrow, "/", cache=cache)
        assert 'data-proof="today"' in saved and "八重根港" not in saved


def test_yaene_respects_cancellations_and_coexists_with_review():
    now = datetime(2026, 12, 20, 16, tzinfo=JST)
    rows = weather(now.date())
    for trip in rows[:3]:
        trip.update(route=route({9: 4}), h9w=4, hachijo_m=4, allmax=4)
        next(p for p in trip["route"] if p["hr"] == 9)["ec_d"] = 30
    until = int(now.timestamp()) + 3600
    notices = {
        rows[1]["arr"]: Notice(CANCELLED, now, until),
        rows[2]["arr"]: Notice(REVIEW, now, until),
    }
    board, _ = make_board(rows, now, notices=notices)
    manual, official, review = board["near"]
    assert not manual.get("yaene") and not official.get("yaene")
    assert review["review"] and review["low"] and review["yaene"]
    with (
        app.app_context(),
        patch("flight_forecast.ferry.load_report", return_value=Report(notices, now)),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "/")
    assert html.count("八重根港入港の可能性あり") == 1
    assert "八重根港" not in html.split('id="ferry-2026-12-23"', 1)[0]
    assert "天候調査中" in html and 'data-yaene-arrival="2026-12-23"' in html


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
    assert board["week"][-1]["risk"] == board["near"][0]["risk"]
    assert board["week"][-1]["score"] == 87
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "https://example.org/project/38/")
    assert '<link rel="canonical" href="https://example.org/project/38/">' in html
    assert html.count("お問い合わせフォーム（Googleフォーム）を開く") == 1
    assert "過去7日間のアクセス数" in html and "現在取得できません" in html
    assert "data-cf-beacon" in html
    assert "三御八航路" in html
    assert "「あ、しばらく船来てないんだ」" in html
    assert "それだけでホッとします。" in html
    assert "内訳の計算方法と学習時の平均値" not in html
    assert (
        "参考スコアは、過去の運航実績と海況予報から計算した独自の指標です。"
        "公式の欠航発表ではありません。最新の運航状況は"
        '<a href="https://www.tokaikisen.co.jp/schedule/#Hachijojima"'
    ) in html
    assert ">東海汽船公式</a>でご確認ください。" in html
    hachijo = html.split('id="island-hachijo"', 1)[1]
    assert "海況のみ" not in hachijo and "7日以上先" in hachijo
    assert html.count('class="ferry-far"') == 5
    assert html.count('class="week-value') == 8
    assert 'id="ferry-2026-12-31"' in html
    assert "出港前の予報記録なし" in html
    for trip in rows:
        assert f'id="ferry-{trip["arr"]}"' in html
        assert f'datetime="{trip["arr"]}"' in html
        start = f'data-proof="{trip["lead"]}"'
        proof = html.split(start, 1)[1].split("往復9地点", 1)[0]
        assert "標準点からの加減点" in proof
        assert "押し上げ" not in proof and "押し下げ" not in proof
        assert "計算対象の過去実績" in proof
        assert "371便中、運航285便／欠航86便" in proof
        assert "条件が近い10便" in proof
        assert proof.count("<time datetime=") == 10


def test_hachijo_week_shows_forecast_pressure_and_keeps_offshore_waves_in_details():
    now = datetime(2026, 12, 23, 9, tzinfo=JST)
    rows = weather(now.date())
    rows[3]["hachijo_msl_hpa"] = 1030.2  # Above the model's 1029.6 hPa cap.
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "/")
    week = html.split('id="ferry-week"', 1)[1].split('class="forecast-board__footer"', 1)[0]
    header, *days = week.split('<details class="week-day"')
    assert header.index("9地点最大") < header.index("海面気圧") < header.index("根拠")
    assert "hPa" in header
    assert "大島沖" not in header and "新島沖" not in header
    for day, row in zip(days, rows[3:], strict=True):
        summary, evidence = day.split("</summary>", 1)
        assert summary.index("9地点最大") < summary.index("ferry-pressure") < summary.index("week-toggle")
        assert f'{row["hachijo_msl_hpa"]:.1f}' in summary
        for island in ("大島沖", "新島沖"):
            assert island not in summary and island in evidence


def test_suppressed_scores_and_midnight_rollover():
    now = datetime(2026, 12, 20, 14, tzinfo=JST)
    rows = weather(now.date())
    rows[2]["hachijo_msl_hpa"] = 986.9
    board, data = make_board(rows, now)
    assert board["near"][0]["state"] == "欠航発表済み"
    assert board["near"][0]["score"] is None
    assert board["near"][2]["score"] is None
    assert "学習範囲外" in board["near"][2]["reason"]
    assert all("risk" not in trip for trip in data["trips"])
    midnight = datetime(2026, 12, 21, tzinfo=JST)
    rows = weather(midnight.date())
    board, _ = make_board(rows, midnight)
    assert board["today"]["state"] == "欠航発表済み"
    assert board["near"][0]["score"] is not None
    assert "history" not in board["today"]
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
        html = render_ferry(now, "https://example.org/project/38/")
    assert "欠航発表済み" in html and "予報なし" in html
    assert html.count('class="ferry-far"') == 4
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", side_effect=TimeoutError),
    ):
        html = render_ferry(now, "https://example.org/project/38/")
    assert (
        "12/21 八丈島着は欠航発表済み" in html
        and "海況予報を取得できませんでした" in html
    )


@pytest.mark.parametrize("hour,minute", [(0, 0), (9, 0), (23, 59)])
@pytest.mark.parametrize("outage", [False, True])
def test_today_cancellation_supersedes_saved_score_all_day_jst(
    tmp_path, hour, minute, outage
):
    cache = tmp_path / "departures.json"
    day = datetime(2026, 12, 20, 12, tzinfo=JST)
    with app.app_context(), patch("flight_forecast.ferry.fetch_ferry_weather") as fetch:
        fetch.return_value = weather(day.date())
        render_ferry(day, "/", cache=cache)
        assert cache.is_file()
        today = datetime(2026, 12, 21, hour, minute, tzinfo=JST)
        fetch.return_value = weather(today.date())
        if outage:
            fetch.side_effect = TimeoutError()
        html = render_ferry(today.astimezone(UTC), "/", cache=cache)
        fetch.assert_called_with(today.date(), allow_partial=True)
        notice = html.split('data-arrival="2026-12-21"', 1)[1].split("</div>", 1)[0]
        assert 'id="ferry-2026-12-21"' in notice
        assert "12/21（月）" in notice
        assert "欠航発表済み" in notice
        assert "現地海上不良" not in notice
        assert "week-value" not in notice and "根拠" not in notice
        assert 'data-proof="today"' not in html
        assert ("海況予報を取得できませんでした" in html) == outage
        tomorrow = datetime(2026, 12, 22, tzinfo=JST)
        fetch.return_value = weather(tomorrow.date())
        html = render_ferry(tomorrow, "/", cache=cache)
        assert 'data-arrival="2026-12-22"' in html
        assert "欠航発表済み" not in html


def test_high_pressure_only_uses_training_limit_without_changing_forecast():
    now = datetime(2026, 12, 21, 1, tzinfo=JST)
    rows = weather(now.date())
    # 12/23 arrival, forecast at 12/21 01:16 JST.
    trip = rows[1]
    trip.update(
        miyake_m=1.72,
        mikura_m=1.68,
        hachijo_m=1.56,
        miyake_s=7.6,
        mikura_s=7.85,
        hachijo_s=8.1,
        hachijo_msl_hpa=1029.8,
        allmax=1.72,
        m5w=1.72,
        k6w=1.68,
        h9w=1.56,
        route=route({5: 1.72, 6: 1.68, 9: 1.56, 13: 1.50, 14: 1.54}),
    )
    for location, period in zip(trip["route"][2:5], (7.6, 7.85, 8.1), strict=True):
        location["ec_t"] = period
    board, payload = make_board(rows, now)
    row = board["near"][1]
    assert trip["hachijo_msl_hpa"] == row["hachijo_msl_hpa"] == 1029.8
    assert payload["trips"][1]["hachijo_msl_hpa"] == 1029.8
    expected = score_trip({**trip, "hachijo_msl_hpa": 1029.6})
    assert row["pressure_used"] == 1029.6
    assert row["parts"] == expected["parts"]
    assert row["score"] == 95.0 and row["score_label"] == "95.0"
    assert row["cap_reduction"] == pytest.approx(100 * (1 - expected["risk"]) - 95)
    assert row["history"]["similar_operated"] == 10
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "/")
    proof = html.split('id="proof-1"', 1)[1].split("</template>", 1)[0]
    assert "判定保留" not in proof
    assert "標準点からの加減点" in proof
    assert "平均気圧でも表示上限の95.0点" in proof
    assert "<dt>標準点</dt><dd>89.9</dd>" in proof
    assert "<dt>海面気圧</dt><dd>0.0</dd>" in proof
    assert "1029.8 hPa" in proof and "1029.6 hPa" in proof
    assert "運航 10" in proof and "欠航 0" in proof


def test_cap_also_applies_to_normal_pressure_and_weekly_forecasts():
    now = datetime(2026, 12, 21, tzinfo=JST)
    rows = weather(now.date())
    rows[-1]["hachijo_msl_hpa"] = 1029.6
    board, _ = make_board(rows, now)
    near, week = board["near"][0], board["week"][-1]
    assert near["score"] == pytest.approx(100 * (1 - score_trip(rows[0])["risk"]))
    assert near["cap_reduction"] == 0
    assert week["pressure_used"] is None
    assert week["score"] == 87 and week["cap_reduction"] > 0


@pytest.mark.parametrize(
    "conditions",
    [
        {"hachijo_msl_hpa": 986.9},
        {"hachijo_s": 14.0},
        {"hachijo_msl_hpa": 1030.2, "hachijo_s": 14.0},
    ],
)
def test_other_out_of_range_conditions_still_on_hold(conditions):
    now = datetime(2026, 12, 21, tzinfo=JST)
    rows = weather(now.date())
    rows[0].update(conditions)
    row = make_board(rows, now)[0]["near"][0]
    assert row["state"] == "判定保留"
    assert row["pressure_used"] is None and row["score"] is None
    assert "history" not in row


def test_display_floors_follow_arrival_dates_and_preserve_raw_risks():
    now = datetime(2026, 12, 29, 12, tzinfo=JST)
    rows = weather(now.date())
    yesterday = now - timedelta(days=1)
    saved = weather(yesterday.date())[0]
    for row in [saved, *rows]:
        row.update(
            route=route({5: 4, 6: 4, 9: 4, 13: 4, 14: 4}),
            miyake_m=4, mikura_m=4, hachijo_m=4, allmax=4,
            m5w=4, k6w=4, h9w=4, hachijo_msl_hpa=1004.5,
        )
    records = {now.date(): {"captured": yesterday.isoformat(), "trip": saved}}
    board, _ = make_board(rows, now, records=records)
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
        patch("flight_forecast.ferry.load_departures", return_value=records),
    ):
        html = render_ferry(now, "/")
    assert "当日〜3日前は2.0点、4〜6日前は7.0点、7〜11日前は10.0点" in html
    days = [board["today"], *board["near"], *board["week"]]
    floors = [2.0] * 4 + [7.0] * 3 + [10.0] * 5
    for days_out, row in enumerate(days):
        label = f"{floors[days_out]:.1f}"
        model = score_trip(row, days_to_arrival=max(1, days_out))
        assert row["risk"] == model["risk"] > 0.999
        assert row["floor_applied"] and row["cap_reduction"] == 0
        assert row["score_label"] == label and row["symbol"] == "×"
        assert row["display_parts"]["海面気圧"] == 0
        section = html.split(f'id="ferry-{row["arr"]}"', 1)[1]
        summary, proof = section.split('data-proof="', 1)
        if 1 <= days_out <= 3:
            assert f"<strong>{label}</strong>" in summary
        else:
            assert f"×</span>{label}</span>" in summary
        proof = proof.split("</details>", 1)[0]
        assert f"× {label} <small>/ 100" in proof
        assert f"表示下限の{label}点を適用" in proof


@pytest.mark.parametrize(("days", "floor"), [(1, 2), (4, 7), (7, 10)])
def test_signed_display_reconciles_with_capped_score_across_training_sample(days, floor):
    for trip in _training_rows():
        model = score_trip(trip, days_to_arrival=days)
        decision = _decision({**model, "route": [True], "lead": days - 1}, {})
        raw = 100 * (1 - model["risk"])
        expected = max(floor, min({1: 97, 4: 91, 7: 87}[days], raw))
        assert decision["floor_applied"] == (raw < floor)
        assert decision["score"] == expected
        amounts = decision["display_parts"]
        assert round(decision["display_base"], 1) + sum(amounts.values()) == pytest.approx(
            round(expected, 1)
        )
        assert decision["score_label"] == f"{expected:.1f}"
        pressure = trip["hachijo_msl_hpa"] - model["center"]["hachijo_msl_hpa"]
        assert pressure * amounts["海面気圧"] >= 0
        assert round(decision["neutral_score"], 1) + amounts["海面気圧"] == pytest.approx(
            round(expected, 1)
        )


def test_signed_pressure_uses_the_same_waves_once():
    model = score_trip({
        "miyake_m": 2.5, "mikura_m": 2.72, "hachijo_m": 2.62, "allmax": 2.72,
        "miyake_s": 7.2, "mikura_s": 7.6, "hachijo_s": 7.8, "hachijo_msl_hpa": 1023.6,
    })
    decision = _decision({**model, "route": [True], "lead": 0}, {})
    assert decision["score_label"] == "84.9" and decision["short"] == "波高 −33.2点"
    assert decision["display_parts"] == {
        "波高": -33.2, "波周期": -1.1, "海面気圧": 29.3,
    }


def test_mean_conditions_show_only_the_standard_score():
    model = score_trip(score_trip(_training_rows()[0])["center"])
    decision = _decision({**model, "route": [True], "lead": 0}, {})
    assert decision["score_label"] == "89.9"
    assert decision["display_parts"] == {"波高": 0, "波周期": 0, "海面気圧": 0}


def test_pressure_bonus_on_december_28_uses_selected_model_and_no_extra_points():
    now = datetime(2026, 12, 22, 18, tzinfo=JST)
    rows = weather(now.date())
    # Wave forecasts saved on Dec 22 at 18:18 JST.
    rows[5].update(
        miyake_m=2.24, mikura_m=2.28, hachijo_m=1.74, allmax=2.28,
        miyake_s=6.55, mikura_s=6.2, hachijo_s=6.55, hachijo_msl_hpa=1022.8,
        m5w=2.24, k6w=2.28, h9w=1.74,
        route=route({5: 2.24, 6: 2.28, 9: 1.74, 13: 2.06, 14: 2.06}),
    )
    for point, period in zip(rows[5]["route"][2:5], (6.55, 6.2, 6.55), strict=True):
        point["ec_t"] = period
    row = make_board(rows, now)[0]["week"][2]
    assert row["outward"] and round(row["avg"], 1) == 88.7
    assert row["score_label"] == "90.0"
    assert row["display_parts"] == {"波高": 1.8, "波周期": -5.1, "海面気圧": 4.6}
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "/")
    proof = html.split('data-proof="5"', 1)[1].split("</details>", 1)[0]
    assert '<dt>海面気圧</dt><dd class="plus">＋4.6</dd>' in proof
    assert '1015.1 hPa なら 85.4点' in proof
    assert '1022.8 hPa を反映すると 90.0点' in proof


def test_dual_model_applies_by_arrival_day_and_keeps_actual_sea_data():
    now = datetime(2026, 12, 29, 9, tzinfo=JST)
    rows = weather(now.date())
    rows[4].update(route=route({13: 4.0}), allmax=4.0)
    rows[5]["hachijo_msl_hpa"] = 1030.0
    board, data = make_board(rows, now)
    days = board["near"] + board["week"]
    assert [d["arr"] for d in days if d.get("dual")] == [
        "2027-01-02", "2027-01-03", "2027-01-04",
    ]
    assert [d["outward"] for d in days[3:6]] == [True, False, True]
    assert days[4]["allmax"] == data["trips"][4]["sea"]["south"] == 4.0
    assert days[5]["pressure_used"] == 1029.6
    assert days[5]["risk"] == score_trip(
        {**rows[5], "hachijo_msl_hpa": 1029.6}, days_to_arrival=6
    )["risk"]
    assert days[3]["risk"] > days[2]["risk"] == days[6]["risk"]
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
    ):
        html = render_ferry(now, "/")
    assert html.count("往復と往路のみの2通り") == 3
    assert html.count("往路のみのモデル</strong>") == 2
    assert html.count("<dt>標準点</dt><dd>88.7</dd>") == 2
    assert html.count("往路3地点の最大値です。") == 2
    for expected in ("0.10377", "0.10848", "0.11068"):
        assert html.count(expected) == 2


def test_dual_window_keeps_cancelled_and_incomplete_forecasts_hidden():
    now = datetime(2026, 12, 17, 9, tzinfo=JST)
    rows = weather(now.date())
    rows[3]["hachijo_s"] = 14.0
    rows[4]["route"] = []
    notice = Notice(CANCELLED, now, int(now.timestamp()) + 3600)
    notices = {rows[5]["arr"]: notice}
    board, _ = make_board(rows, now, notices=notices)
    week = board["week"][:3]
    assert [d["state"] for d in week] == ["判定保留", "予報なし", CANCELLED]
    assert all(d["score"] is None and "history" not in d for d in week)
