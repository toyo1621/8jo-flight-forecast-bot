"""Synthetic GTFS and GTFS-RT. No carrier data or ODPT credentials required."""

import io
from datetime import datetime, timedelta
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from google.transit import gtfs_realtime_pb2 as gt

from flight_forecast import ferry_odpt as odpt
from flight_forecast.app_config import JST
from flight_forecast.ferry import make_board, render_ferry
from flight_forecast.ferry_departures import save_departure
from flight_forecast.web_app import app
from tests.test_ferry import weather

NOW = datetime(2026, 12, 23, 11, 34, tzinfo=JST)
ISSUE = NOW - timedelta(minutes=1)
EPOCH = int(ISSUE.timestamp())


def timetable(*, exceptions="", arrival="32:55:00", duplicate=False):
    files = {
        "stops": "stop_id,stop_name\nT,東京・竹芝\nM,三宅島\nK,御蔵島\nH,八丈島\n",
        "routes": "route_id,agency_id,route_type\nr,ship,4\n",
        "trips": "trip_id,service_id,route_id,direction_id\nout,s,r,0\nback,s,r,1\n",
        "stop_times": (
            "trip_id,stop_id,stop_sequence,departure_time,arrival_time\n"
            "out,T,1,22:30:00,\nout,M,2,29:05:00,29:00:00\nout,K,3,30:05:00,30:00:00\n"
            f"out,H,4,,{arrival}\nback,H,1,09:40:00,\nback,K,2,12:40:00,12:35:00\nback,M,3,13:45:00,13:40:00\nback,T,4,,19:00:00\n"
        ),
        "calendar": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "s,1,1,1,1,1,1,1,20261201,20270130\n"
        ),
        "calendar_dates": "service_id,date,exception_type\n" + exceptions,
    }
    if duplicate:
        files["trips"] += "extra,s,r,0\n"
        files["stop_times"] += "extra,T,1,22:30:00,\nextra,H,2,,32:55:00\n"
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        for name, text in files.items():
            z.writestr(f"test/{name}.txt", text.encode("utf-8-sig"))
    return stream.getvalue()


def alert(
    day="20261223", *, trip="out", stop="", effect=gt.Alert.NO_SERVICE, text="欠航"
):
    a = gt.Alert(effect=effect)
    s = a.informed_entity.add()
    s.trip.trip_id = trip
    s.trip.start_date = day
    if stop:
        s.stop_id = stop
    a.header_text.translation.add(language="ja", text=text)
    return a


def review(day="20261223", text="御蔵島・八丈島は天候調査中"):
    return alert(day, effect=gt.Alert.UNKNOWN_EFFECT, text=text)


def feed(*alerts, issued=EPOCH, delta=False):
    f = gt.FeedMessage()
    f.header.gtfs_realtime_version = "2.0"
    f.header.timestamp = issued
    if delta:
        f.header.incrementality = gt.FeedHeader.DIFFERENTIAL
    for index, a in enumerate(alerts):
        f.entity.add(id=str(index)).alert.CopyFrom(a)
    return f.SerializeToString()


def report(*alerts, schedule=None):
    with (
        patch.object(odpt, "fetch_alerts", return_value=feed(*alerts)),
        patch.object(
            odpt, "fetch_timetable", return_value=schedule or timetable()
        ) as fetch,
    ):
        result = odpt.load_report("fake", NOW)
        fetch.assert_called_once()
        return result


def test_two_nights_same_trip_id_separate_arrivals_and_unchanged_review_score():
    notices = report(alert("20261222"), review(), alert(trip="back")).notices
    assert {d: n.status for d, n in notices.items()} == {
        "2026-12-23": "欠航発表済み",
        "2026-12-24": "天候調査中",
    }
    rows = weather(NOW.date())
    before, payload = make_board(rows, NOW)
    after, new_payload = make_board(rows, NOW, notices=notices)
    assert after["today"]["state"] == "欠航発表済み"
    assert "score" not in after["today"]
    assert after["near"][0]["review"]
    assert after["near"][0]["confirmed"] == "12/23 11:33"
    assert after["near"][0]["score"] == before["near"][0]["score"]
    assert after["near"][0]["history"] == before["near"][0]["history"]
    assert new_payload == payload


def test_cancellation_replaces_review_and_disappears_with_withdrawal():
    rows = weather(NOW.date())
    for alert_list, status in [
        ([review()], "review"),
        ([alert(stop="H")], "cancelled"),
        ([], "unknown"),
    ]:
        data = report(*alert_list)
        item = make_board(rows, NOW, notices=data.notices)[0]["near"][0]
        assert (item["score"] is None) == (status == "cancelled")
        assert bool(item.get("review")) == (status == "review")
        assert bool(item.get("official")) == (status == "cancelled")
        if status == "cancelled":
            assert item["state"] == "欠航発表済み"
            assert "history" not in item


@pytest.mark.parametrize(
    "a",
    [
        alert(stop="M"),
        alert(stop="K"),
        alert(trip="back"),
        alert(day=""),
        alert(trip=""),
        alert(day="20261221"),
        alert(day="20260101"),
        alert(text="御蔵島のみ欠航"),
        alert(text="八丈島行きは御蔵島のみ欠航"),
        alert(text="御蔵島欠航、八丈島は就航"),
        alert(text="欠航取消"),
        alert(text="条件付き出航"),
        alert(text="欠航の可能性"),
        alert(text="天候調査中"),
        alert(effect=gt.Alert.SIGNIFICANT_DELAYS, text="遅延"),
        review(text="八丈島行きは三宅島のみ天候調査中"),
        review(text="船体調査中"),
        review(text="天候調査終了"),
        review(text="天候調査の結果、就航予定"),
    ],
)
def test_no_notice_for_other_ports_reverse_or_ambiguous_text(a):
    assert not report(a).notices


def test_selector_fields_cannot_be_combined_and_contradictions_are_suppressed():
    a = alert(stop="M")
    a.informed_entity.add().CopyFrom(alert(day="", stop="H").informed_entity[0])
    assert not report(a).notices
    assert not report(alert(), review()).notices
    assert not report(
        alert(), alert(effect=gt.Alert.NO_EFFECT, text="運航再開")
    ).notices


@pytest.mark.parametrize(
    ("target", "name", "value"),
    [
        ("selector", "agency_id", "other"),
        ("selector", "route_type", 1),
        ("selector", "route_id", "other"),
        ("selector", "direction_id", 1),
        ("trip", "direction_id", 1),
        ("trip", "route_id", "other"),
        ("trip", "start_time", "23:00:00"),
        ("trip", "schedule_relationship", gt.TripDescriptor.ADDED),
    ],
)
def test_reject_inconsistent_selector(target, name, value):
    a = alert()
    s = a.informed_entity[0]
    setattr(s if target == "selector" else s.trip, name, value)
    assert not report(a).notices


def test_display_period_and_expiry():
    a = alert(stop="H")
    a.active_period.add(start=EPOCH, end=EPOCH + 60)
    a.active_period.add(start=EPOCH + 61)
    assert not report(a).notices
    a.active_period.add(start=EPOCH + 60, end=EPOCH + 90)
    assert report(a).notices["2026-12-24"].until == EPOCH + 90
    assert report(alert()).notices["2026-12-24"].until == EPOCH + odpt.DISPLAY_LIMIT
    # communication_period is unknown to gtfs-realtime-bindings 1.0.0.
    a.MergeFromString(b"\x12\x02\x10\x01")
    assert not report(a).notices


def test_require_unique_overnight_sailing_and_honor_calendar_exceptions():
    assert not report(alert(), schedule=timetable(duplicate=True)).notices
    assert not report(alert(), schedule=timetable(arrival="08:55:00")).notices
    assert not report(alert(), schedule=timetable(exceptions="s,20261223,2\n")).notices
    assert not report(alert(), schedule=b"broken").issued
    assert odpt._services(
        NOW.date(),
        [],
        [{"date": "20261223", "service_id": "extra", "exception_type": "1"}],
    ) == {"extra"}


def test_missing_next_quarter_does_not_disable_previous_night():
    now = datetime(2027, 1, 1, 0, 10, tzinfo=JST)
    stream = feed(alert("20261231"), review("20270101"), issued=int(now.timestamp()))
    with (
        patch.object(odpt, "fetch_alerts", return_value=stream),
        patch.object(
            odpt, "fetch_timetable", side_effect=[timetable(), TimeoutError()]
        ) as fetch,
    ):
        data = odpt.load_report("fake", now)
    assert fetch.call_count == 2
    assert data.partial
    assert list(data.notices) == ["2027-01-01"]


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"\xff",
        feed(alert(), delta=True),
        feed(alert(), issued=EPOCH - 1800),
        feed(alert(), issued=EPOCH + 300),
        feed(alert()) + b"\x82\x32\x00",
    ],
)
def test_invalid_feeds_are_isolated_and_never_require_a_timetable(bad):
    with (
        patch.object(odpt, "fetch_alerts", return_value=bad) as fetch,
        patch.object(odpt, "fetch_timetable") as schedule,
    ):
        assert not odpt.load_report("", NOW).issued
        fetch.assert_not_called()
        assert not odpt.load_report("fake", NOW).issued
        schedule.assert_not_called()


@pytest.mark.parametrize("outage", [False, True])
def test_status_survives_weather_failure_no_raw_data_or_key(tmp_path, outage):
    cache = tmp_path / "forecast.json"
    previous = NOW - timedelta(days=1)
    save_departure(previous, {}, weather(previous.date())[0], cache)
    stream = feed(
        review("20261222"), alert(text="非公開テスト原文 欠航"), review("20261224")
    )
    with (
        app.app_context(),
        patch.object(odpt, "fetch_alerts", return_value=stream),
        patch.object(odpt, "fetch_timetable", return_value=timetable()),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(NOW.date()),
        ) as fetch,
    ):
        if outage:
            fetch.side_effect = TimeoutError()
        html = render_ferry(NOW, "/", cache=cache, odpt_key="dummy-secret")
    assert "非公開テスト原文" not in html and "dummy-secret" not in html
    assert "運航情報配信 12/23 11:33" in html
    assert "公共交通オープンデータセンター" in html
    today = html.split('id="arrival-notice"', 1)[1].split('data-proof="today"', 1)[0]
    assert "天候調査中" in today.split("</summary>")[0]
    assert "week-value" not in today.split("</summary>")[0]
    assert "天候調査中" in today and "出港前 12/22" in today and "week-value" in today
    if outage:
        assert "12/24 八丈島着は欠航発表済み" in html
        assert "12/25 八丈島着は天候調査中" in html
    else:
        cancelled = html.split('id="ferry-2026-12-24"', 1)[1].split("</article>", 1)[0]
        assert "欠航発表済み" in cancelled and "forecast-tile__score" not in cancelled
        assert "data-odpt-until=" in cancelled
        review_day = html.split('id="ferry-2026-12-25"', 1)[1].split("</article>", 1)[0]
        assert "天候調査中" in review_day and "forecast-tile__score" in review_day


def test_odpt_failure_continues_forecasts_and_preserves_manual_priority(caplog):
    now = NOW.replace(day=20, hour=16)
    with (
        app.app_context(),
        patch.object(odpt, "fetch_alerts", side_effect=TimeoutError("private-link")),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(now.date()),
        ),
    ):
        html = render_ferry(now, "/", odpt_key="fake")
    assert "private-link" not in caplog.text
    assert "運航情報を取得できませんでした" in html
    assert "欠航発表済み" in html and "forecast-tile__score" in html
    conflicting = {
        "2026-12-21": odpt.Notice(odpt.REVIEW, now, int(now.timestamp()) + 100)
    }
    row = make_board(weather(now.date()), now, notices=conflicting)[0]["near"][0]
    assert row["state"] == "欠航発表済み" and not row.get("review")
    assert "odpt_until" not in row


@pytest.mark.parametrize("stop,island", [("M", "miyake"), ("K", "mikura")])
@pytest.mark.parametrize(
    "trip,day,leg", [("out", "20261222", "am"), ("back", "20261223", "pm")]
)
def test_port_scope_and_lifetime(stop, island, trip, day, leg):
    target = ("2026-12-23", island, leg)
    cancel = alert(day, trip=trip, stop=stop)
    cancel.active_period.add(start=EPOCH, end=EPOCH + 180)
    data = report(cancel)
    assert not data.notices
    assert data.calls == {target: odpt.Notice(odpt.CANCELLED, ISSUE, EPOCH + 180)}
    survey = alert(
        day, trip=trip, stop=stop, effect=gt.Alert.UNKNOWN_EFFECT, text="天候調査中"
    )
    assert report(survey).calls[target].status == odpt.REVIEW
    assert not report(survey, cancel).calls
    survey.informed_entity[0].trip.start_time = "23:00:00"
    assert not report(survey).calls
    cancel.active_period[0].end = EPOCH + 59
    assert not report(cancel).calls


@pytest.mark.parametrize(
    "item",
    [
        alert(),
        alert(stop="M", text="御蔵島は欠航"),
        alert(stop="K", text="条件付き出航"),
        alert(stop="M", text="欠航の可能性"),
        alert(stop="K", text="欠航解除"),
        alert(stop="K", text="天候調査終了"),
        alert(day="", stop="K"),
        alert(day="20261222", trip="back", stop="M"),
        review(text="三宅島・御蔵島方面 天候調査中"),
    ],
)
def test_ambiguous_port_notices_are_withheld(item):
    assert not report(item).calls


def test_single_named_island_and_all_sections():
    assert set(report(review(text="御蔵島は天候調査中")).calls) == {
        ("2026-12-24", "mikura", "am")
    }
    assert len(report(alert(text="全区間欠航")).calls) == 2


def test_port_display_and_fallback(tmp_path):
    cache = tmp_path / "cache.json"
    previous = NOW - timedelta(days=1)
    save_departure(previous, {}, weather(previous.date())[0], cache)
    notices = report(
        alert(day="20261222", stop="K"),
        alert(stop="M", trip="back", effect=gt.Alert.UNKNOWN_EFFECT, text="天候調査中"),
        alert(stop="M"),
        alert(day="20261224", trip="back", stop="K"),
    )
    with (
        app.app_context(),
        patch("flight_forecast.ferry.load_report", return_value=notices),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(NOW.date()),
        ) as fetch,
    ):
        page = render_ferry(NOW, "/", cache=cache)
        without_cache = render_ferry(NOW, "/")
        fetch.side_effect = TimeoutError()
        outage = render_ferry(NOW, "/")
    assert "12/23 御蔵島 朝　欠航発表済み" in outage
    assert "12/23 三宅島 昼　天候調査中" in outage
    # No saved prediction is needed for the two current call results.
    current = without_cache.split('data-overview-today="2026-12-23"')[1].split("</table>")[0]
    miyake, mikura = current.split('data-island-link="mikura"')
    assert "天候調査中" in miyake and "欠航発表済み" not in miyake
    assert "欠航発表済み" in mikura and "天候調査中" not in mikura
    today = page.split('data-overview-today="2026-12-23"')[1].split("</table>")[0]
    assert today.count("欠航発表済み") == today.count("天候調査中") == 1
    assert 'class="call-score' not in today
    tomorrow = page.split('data-overview-date="2026-12-24"')[1].split("</table>")[0]
    assert tomorrow.count("欠航発表済み") == 2
    assert tomorrow.count('class="call-score') == 3
    for island, leg in [("miyake", "朝"), ("mikura", "昼")]:
        proof = page.split(f'id="proof-{island}-0"')[1].split("</template>")[0]
        assert leg + "　欠航発表済み" in proof
        assert proof.count('class="call-score') == 1
        assert f'data-odpt-until="{EPOCH + odpt.DISPLAY_LIMIT}"' in proof


def test_scheduled_call_clocks_use_the_arrival_day_and_direction():
    times = report(alert()).times
    assert times["2026-12-23", "miyake", "am"] == "05:00"
    assert times["2026-12-23", "mikura", "am"] == "06:00"
    assert times["2026-12-23", "miyake", "pm"] == "13:45"
    assert times["2026-12-23", "mikura", "pm"] == "12:40"
