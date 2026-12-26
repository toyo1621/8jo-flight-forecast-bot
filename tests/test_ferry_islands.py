from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from flight_forecast.app_config import JST
from flight_forecast.ferry import make_board, render_ferry
from flight_forecast.ferry_islands import _history_features, _models, island_boards
from flight_forecast.ferry_odpt import CANCELLED, Notice, Report
from flight_forecast.web_app import app
from tests.test_ferry import weather

NOW = datetime(2026, 12, 22, 19, tzinfo=JST)


def test_38_precomputed_scores_for_saved_waves():
    trip = weather(NOW.date())[0]
    # Score through the public interface, using the forecasts of 2026-12-22 13:10 JST.
    trip["hachijo_msl_hpa"] = 1029.7
    for p in trip["route"]:
        if p["hr"] in (6, 13):
            am = p["hr"] == 6
            p.update(
                ec_hs=1.48 if am else 1.44,
                ec_t=7.9 if am else 7.95,
                ec_d=76 if am else 84,
            )
    m, k = island_boards([trip])
    assert [c["score"] for c in m["days"][0]["calls"]] == [97, 97]
    assert [c["score"] for c in k["days"][0]["calls"]] == pytest.approx(
        [89.84, 89.39], abs=0.005
    )
    assert [c["hour"] for c in m["days"][0]["calls"]] == [5, 14]
    assert [c["hour"] for c in k["days"][0]["calls"]] == [6, 13]


def test_island_inputs_do_not_change_hachijo_and_exclude_outer_islands():
    rows = weather(NOW.date())
    before = make_board(rows, NOW)
    initial = island_boards(rows)
    assert make_board(rows, NOW) == before
    rows[0]["route"][0]["ec_hs"] = 8
    assert island_boards(rows) == initial
    next(p for p in rows[0]["route"] if p["hr"] == 13)["ec_d"] = 275
    m, k = island_boards(rows)
    assert initial[0] == m
    assert initial[1]["days"][0]["calls"][0] == k["days"][0]["calls"][0]
    assert (
        initial[1]["days"][0]["calls"][1]["score"] > k["days"][0]["calls"][1]["score"]
    )


def test_island_direction_missing_and_bounds_are_local():
    rows = weather(NOW.date())
    for r in rows:
        next(p for p in r["route"] if p["hr"] == 6)["ec_d"] = None
    rows[2]["route"] = []
    rows[3]["hachijo_msl_hpa"] = 1070
    m, k = island_boards(rows)
    assert k["days"][0]["calls"][0]["score"] is None
    assert k["days"][0]["calls"][1]["score"] is not None
    assert k["days"][1]["calls"][0]["score"] is not None
    assert m["days"][3]["calls"][0]["score"] is None
    assert k["days"][3]["calls"][0]["score"] is not None
    for island in (m, k):
        assert all(c["score"] is None for c in island["days"][2]["calls"])
        assert all(c["score"] is not None for c in island["days"][4]["calls"])
        assert all(
            c["score"] is not None and c["wave"] == 2
            for d in island["days"][5:]
            for c in d["calls"]
        )


def test_island_calls_not_cancelled_by_hachijo_notice(tmp_path):
    rows = weather(NOW.date())
    path = tmp_path / "cache.json"
    notice = Notice(CANCELLED, NOW, int(NOW.timestamp()) + 3600)
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather") as fetch,
        patch(
            "flight_forecast.ferry.load_report",
            return_value=Report({rows[0]["arr"]: notice}, NOW),
        ),
    ):
        fetch.return_value = rows
        page = render_ferry(NOW, "/", cache=path)
        assert page.count('data-island="') == 4
        assert page.count('data-call-date="2026-12-23"') == 2
        stops, hachijo = page.split('id="island-hachijo"', 1)
        assert "欠航発表済み" not in stops
        assert "欠航発表済み" in hachijo
        assert "三宅島の寄港の目安" in stops and "御蔵島の寄港の目安" in stops
        next_day = NOW + timedelta(days=1)
        fetch.return_value = weather(next_day.date())
        saved = render_ferry(next_day, "/", cache=path)
        assert saved.count('data-call-saved="2026-12-23"') == 2
        assert saved.count('data-overview-today="2026-12-23"') == 1


def test_malformed_island_weights_do_not_take_down_hachijo():
    with (
        app.app_context(),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(NOW.date()),
        ),
        patch(
            "flight_forecast.ferry.island_boards",
            side_effect=ValueError("invalid model"),
        ),
    ):
        html = render_ferry(NOW, "/")
    assert 'id="island-switch"' not in html
    assert 'id="ferry-2026-12-23"' in html
    assert "海況予報を取得できませんでした" not in html


def test_island_details_share_the_dialog_and_keep_separate_evidence():
    with (
        app.app_context(),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(NOW.date()),
        ),
    ):
        html = render_ferry(NOW, "/")
    assert html.count('id="ferry-dialog"') == 1
    assert html.count('class="forecast-week"') == 3
    for slug in ("mikura", "miyake"):
        for lead in range(3):
            assert html.count(f'id="proof-{slug}-{lead}"') == 1
        assert html.count(f'data-port="{slug}"') == 11
    assert html.count('class="stop-long"') == 12
    assert html.count('class="forecast-tile stop-tile"') == 4
    assert html.count('class="forecast-tile stop-tile arrival-next"') == 2
    assert html.count('class="arrival-route"') == 3


def test_overview_shows_all_five_scores_through_day_eleven():
    rows = weather(NOW.date())
    notice = Notice(CANCELLED, NOW, int(NOW.timestamp()) + 3600)
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=rows),
        patch(
            "flight_forecast.ferry.load_report",
            return_value=Report({rows[0]["arr"]: notice}, NOW),
        ),
    ):
        html = render_ferry(NOW, "/")
    assert html.index('data-island="overview"') < html.index('data-island="miyake"')
    overview = html.split('id="island-overview"', 1)[1].split("</section>", 1)[0]
    assert overview.count('data-overview-date="') == 11
    assert overview.count('data-overview-show="') == 33
    today, near, middle, far = overview.split("</table>", 3)
    assert middle.count('class="call-score') == 20
    assert 'class="overview-wave"' not in near
    assert far.count('class="overview-wave"') == 0
    assert far.count('class="call-score') == 30
    assert "本日着" in today and "明日着" in near
    assert today.count('data-island-link="') == 3
    first = near.split('data-overview-date="', 1)[1]
    stops, arrival = first.split('data-target="hachijo"')
    assert "欠航発表済み" not in stops and "欠航発表済み" in arrival
    assert 'data-odpt-until="' in arrival
    assert stops.count('class="call-score') == 4


@pytest.mark.parametrize(
    ("risk", "expected"),
    [(1, [2.0] * 3 + [7.0] * 3 + [10.0] * 5), (0, [97.0, 95.0, 93.0, 91.0, 90.0, 90.0] + [87.0] * 5), (None, [None] * 11)],
)
def test_same_display_limits_as_hachijo_and_no_floor_on_missing_data(risk, expected):
    rows = weather(NOW.date())
    with (patch("flight_forecast.ferry_islands.predict", return_value=risk),
          patch("flight_forecast.ferry_trial.predict", return_value=risk)):
        for board in island_boards(rows):
            for call in (0, 1):
                assert [d["calls"][call]["score"] for d in board["days"]] == expected


def test_long_horizon_uses_separate_models_and_local_holds():
    rows = weather(NOW.date())
    last = rows[-1]
    next(p for p in last["route"] if p["hr"] == 13).update(ec_hs=3, ec_d=None)
    next(p for p in last["route"] if p["hr"] == 6).update(ec_hs=1, ec_d=None)
    last["hachijo_msl_hpa"] = None
    m, k = island_boards(rows)
    assert all(c["score"] is None for c in m["days"][-1]["calls"])
    am, pm = k["days"][-1]["calls"]
    assert am["score"] > pm["score"]
    assert am["wave"] == 1 and pm["wave"] == 3


def test_similar_cases_use_the_corresponding_training_rows():
    for key, hour in {"miyake_am": 5, "miyake_pm": 14, "mikura_am": 6, "mikura_pm": 13}.items():
        for model in _models()[key].values():
            cases, _ = _history_features(
                key, hour, tuple(model["features"]), model["through"]
            )
            assert len(cases) == model["n"]
            assert sum(row[key] == 0 for row, _ in cases) == model["miss"]

    early, = [t for t in weather(date(2025, 11, 18)) if t["lead"] == 0]
    for island in island_boards([early]):
        for c in island["days"][0]["calls"]:
            assert all(row["date"] < early["arr"] for row in c["history"]["examples"])

    miyake, mikura = island_boards(weather(NOW.date()))
    for day in (miyake["days"][0], mikura["days"][0], mikura["days"][1]):
        assert [len(c["history"]["examples"]) for c in day["calls"]] == [10, 10]
    assert mikura["days"][0]["calls"][0]["history"]["columns"] == ("height", "period", "direction")
    assert mikura["days"][1]["calls"][0]["history"]["columns"] == ("height",)


@pytest.mark.parametrize("gust,factor", [(None, 1), (17.9, 1), (18, .98), (20.9, .98), (21, .95)])
def test_gust_applies_once_before_bounds_to_all_calls(gust, factor):
    now = datetime(2026, 12, 25, tzinfo=JST)
    trips = weather(now.date())
    for trip in trips:
        for point in trip["route"]:
            point["gust"] = gust
    with (patch("flight_forecast.ferry_islands.predict", return_value=.2),
          patch("flight_forecast.ferry_trial.predict", return_value=.2)):
        for board in island_boards(trips):
            for day in board["days"]:
                for call in day["calls"]:
                    assert call["score"] == pytest.approx(80 * factor)
                    assert call["gust_factor"] == factor
    board, _ = make_board(trips, now)
    for i, row in enumerate(board["near"] + board["week"]):
        cap = ([97, 95, 93, 91, 90, 90] + [87] * 5)[i]
        assert row["score"] == pytest.approx(min(cap, 100 * (1 - row["risk"]) * factor))
        assert row["gust_factor"] == factor
