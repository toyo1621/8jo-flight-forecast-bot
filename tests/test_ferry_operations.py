"""Synthetic, dated operating reports. No live traffic."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch

import pytest

from flight_forecast import ferry_operations as ops
from flight_forecast.app_config import JST

NOW = datetime(2026, 12, 25, 9, tzinfo=JST)
TODAY = "2026-12-25"
TOMORROW = "2026-12-26"
KEY = TODAY, "miyake", "am"


def board(
    *,
    island="Miyakejima",
    title="三宅島行き",
    port="伊ヶ谷港",
    note="04:49入港 05:05出港済 12/24(木)発便",
    origin="東京発（昨晩）発",
    clock="22:30",
    ship=3400,
    icon="ok",
    status="就航",
    issued="8:48",
):
    return f"""<div id="{island}" class="scheduleIsland__section accordion">
    <h3 class="title">{title}</h3><div class="caption">2026年12月25日（金）{issued} 現在 運航状況</div>
    <table class="stable"><tr><th>出航時刻</th></tr>
    <tr><td>{clock}</td><td>{origin}</td><td>大型客船 {ship}便橘丸</td><td>{port}</td>
    <td class="status"><i class="icon icon--{icon}"></i><span>{status}</span></td>
    <td>{note}</td></tr></table></div>"""


def test_distinguish_service_day_and_port_from_date_of_call():
    html = (
        board()
        + board(
            island="Mikurashima",
            title="御蔵島行き",
            port="御蔵島港",
            status="欠航",
            icon="ng",
            note="12/24(木)発便 接岸できない場合があります。",
        )
        + board(
            island="Hachijojima",
            title="八丈島行き",
            port="底土港",
            status="",
            icon="attention",
            note="08:35入港予定 海上の状況を確認",
        )
        + board(
            origin="東京発（今晩）発",
            status="天候調査中",
            icon="review",
            note="最終決定17：00",
            port="---",
        )
        + board(
            title="三宅島発",
            origin="東京行",
            clock="13:45",
            ship=2400,
            icon="ng",
            status="欠航",
            note="",
        )
    )
    issued = NOW - timedelta(minutes=12)
    assert ops.parse_operations(html, NOW.astimezone(timezone.utc)) == {
        KEY: ops.Operation("運航済み", issued, "伊ヶ谷港", "04:49 入港"),
        (TODAY, "mikura", "am"): ops.Operation("欠航済み", issued, "御蔵島港"),
        (TODAY, "hachijo", "am"): ops.Operation(
            "条件付き運航", issued, "底土港", "08:35 入港予定"
        ),
        (TOMORROW, "miyake", "am"): ops.Operation(
            "天候調査中", issued, event="最終決定 17:00", decision_at=NOW.replace(hour=17)
        ),
        (TODAY, "miyake", "pm"): ops.Operation("欠航発表済み", issued, "伊ヶ谷港"),
    }


def test_final_reports_last_for_that_day_only():
    html = board() + board(origin="東京発（今晩）発", note="", icon="ng", status="欠航")
    result = ops.parse_operations(html, NOW.replace(hour=23))
    assert result[KEY].status == "運航済み"
    assert result[TOMORROW, "miyake", "am"].status == "欠航発表済み"
    assert not ops.parse_operations(html, NOW + timedelta(days=1))
    assert not ops.parse_operations(board(note=""), NOW + timedelta(hours=2))


@pytest.mark.parametrize(
    "note",
    [
        "",
        "04:50入港予定",
        "04:50入港 予定",
        "04:50入港見込み",
        "東京港 05:00入港済",
        "09:20入港済",
        "04:50出港済",
    ],
)
def test_plans_and_passed_times_do_not_prove_arrival(note):
    assert ops.parse_operations(board(note=note), NOW)[KEY].status == "就航予定"


def test_only_whitelisted_facts_are_exposed():
    row = ops.parse_operations(board(port="他の港", note="04:50入港済 その他"), NOW)[
        KEY
    ]
    assert row.port == row.event == ""
    assert row.status == "就航予定"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"clock": "22:00"},
        {"ship": 2400},
        {"title": "八丈島行き"},
        {"note": "12/23(水)発便"},
        {"issued": "9:01"},
        {"origin": "東京発"},
        {"icon": "ok", "status": "欠航"},
    ],
)
def test_other_sailings_and_conflicting_records_are_not_matched(kwargs):
    assert not ops.parse_operations(board(**kwargs), NOW)
    assert not ops.parse_operations(
        board() + board(status="欠航", icon="ng", note=""), NOW
    )


def test_return_call_and_terminal_arrival():
    html = board(
        title="御蔵島発",
        island="Mikurashima",
        port="御蔵島港",
        issued="14:10",
        clock="12:40",
        origin="東京行",
        ship=2400,
        note="12:41出港済",
    ) + board(
        title="八丈島行き",
        island="Hachijojima",
        port="八重根港",
        note="12/24(木)発便　08:45入港",
    )
    result = ops.parse_operations(html, NOW.replace(hour=15))
    assert result[TODAY, "mikura", "pm"].event == "12:41 出港"
    assert result[TODAY, "hachijo", "am"].event == "08:45 入港"


def test_network_is_bounded_and_optional():
    with patch.object(ops.requests, "get") as get:
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {}
        response.iter_content.return_value = [board().encode()]
        assert ops.load_operations(NOW)[KEY].status == "運航済み"
        get.assert_called_once()
        assert not get.call_args.kwargs["allow_redirects"]
        response.iter_content.return_value = [board().encode(), b"x" * 1_000_000]
        assert not ops.load_operations(NOW)
        response.status_code = 302
        assert not ops.load_operations(NOW)
        get.side_effect = TimeoutError
        assert not ops.load_operations(NOW)


def test_rechecked_mixed_morning_decisions_preserve_announcement_time():
    from flight_forecast.ferry import _with_operations, render_ferry
    from flight_forecast.ferry_odpt import DISPLAY_LIMIT, Report
    from flight_forecast.web_app import app
    from tests.test_ferry import weather

    when = NOW.replace(hour=20, minute=33)
    issued = when.replace(hour=18, minute=52)
    night = {"origin": "東京発（今晩）発", "port": "---", "issued": "18:52"}
    cancelled = dict(night, icon="ng", status="欠航", note="海上不良のため")
    html = (
        board(
            **night, icon="attention", status="",
            note="就航できた場合、５：００頃到着予定、お客様の乗降作業完了次第、5:30頃 東京に向けて出航予定",
        )
        + board(**cancelled, island="Mikurashima", title="御蔵島行き")
        + board(**cancelled, island="Hachijojima", title="八丈島行き")
    )
    with patch.object(ops.requests, "get") as get:
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {"Date": format_datetime(when.astimezone(timezone.utc), usegmt=True)}
        response.iter_content.return_value = [html.encode()]
        rows = ops.load_operations(when)
        assert get.call_args.kwargs["headers"]["Cache-Control"] == "no-cache"
        # The next publication must not reuse any of these three decisions.
        response.iter_content.return_value = [b"<html></html>"]
        assert not ops.load_operations(when + timedelta(minutes=30))
    report = _with_operations(Report(), rows, when)
    assert set(report.calls) == {(TOMORROW, slug, "am") for slug in ("miyake", "mikura")}
    assert report.calls[TOMORROW, "miyake", "am"].status == "条件付き運航"
    assert report.calls[TOMORROW, "mikura", "am"].status == "欠航発表済み"
    assert report.notices[TOMORROW].status == "欠航発表済み"
    for item in [*report.calls.values(), *report.notices.values()]:
        assert item.issued == issued
        assert item.until == int(when.timestamp()) + DISPLAY_LIMIT
    assert _with_operations(Report(), rows, when + timedelta(seconds=DISPLAY_LIMIT)) == Report()
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=weather(when.date())),
        patch("flight_forecast.ferry.load_report", return_value=Report()),
    ):
        page = render_ferry(when, "/", operations=rows)
    table = page.split(f'data-overview-date="{TOMORROW}"')[1].split("</table>")[0]
    assert table.count("欠航発表済み") == 2 and table.count("条件付き運航") == 1
    assert table.count('class="call-score') == 3 and "昼　予測のみ" in table
    assert "接岸できれば05:30頃に東京へ折り返し予定" in table
    assert "東海汽船 12/25 18:52 発表" in page


@pytest.mark.parametrize("headers", [
    {}, {"Date": "invalid"}, {"Date": "Fri, 25 Dec 2026 00:00:00 GMT"},
    {"Date": "Fri, 25 Dec 2026 02:00:00 GMT", "Age": "600"},
    {"Date": "Fri, 25 Dec 2026 02:00:00 GMT", "Age": "invalid"},
])
def test_cached_or_undated_response_cannot_renew_decisions(headers):
    from flight_forecast.ferry import _with_operations
    from flight_forecast.ferry_odpt import Report

    now = NOW.replace(hour=11)
    row = {"origin": "東京発（今晩）発", "note": ""}
    html = board(**row, status="", icon="attention") + board(
        **row, title="八丈島行き", island="Hachijojima", status="欠航", icon="ng"
    )
    with patch.object(ops.requests, "get") as get:
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = headers
        response.iter_content.return_value = [html.encode()]
        assert _with_operations(Report(), ops.load_operations(now), now) == Report()


def test_revalidation_does_not_revive_plans_old_boards_or_ambiguous_calls():
    now = NOW.replace(hour=11)
    night = {"origin": "東京発（今晩）発", "note": ""}
    row = board(**night, status="", icon="attention")
    for html in [
        row + row,
        board(**night, status="天候調査中", icon="review"),
        board(**night, status="就航"),
        board(status="", icon="attention", note=""),
        board(title="三宅島発", origin="東京行", clock="13:45", ship=2400, status="", icon="attention", note=""),
    ]:
        assert not ops.parse_operations(html, now, revalidated=True)
    assert not ops.parse_operations(row, now + timedelta(days=1), revalidated=True)
    assert not ops.parse_operations(row, now, revalidated=False)


@pytest.mark.parametrize("note", [
    "就航できた場合、5:00頃到着予定、4:30頃 東京に向けて出航予定",
    "就航できた場合、5:00頃到着予定、5:30頃 東京に向けて出航予定を取り消します",
    "就航できた場合、5:00頃到着予定、5:30頃 八丈島に向けて出航予定",
    "05:30頃 東京に向けて出航予定",
])
def test_conditional_call_does_not_infer_a_return_from_unclear_remarks(note):
    html = board(origin="東京発（今晩）発", status="", icon="attention", note=note)
    op = ops.parse_operations(html, NOW)[TOMORROW, "miyake", "am"]
    assert op.status == "条件付き運航" and not op.event


def test_next_operator_announcement_is_not_an_arrival():
    html = board(origin="東京発（今晩）発", note="9:30頃更新", status="---", icon="---")
    result = ops.parse_operations(html, NOW)[TOMORROW, "miyake", "am"]
    assert (result.status, result.event) == ("発表待ち", "09:30頃更新")
    assert not ops.parse_operations(html, NOW.replace(minute=31))


def test_results_are_local_and_the_saved_score_is_independent(tmp_path):
    from flight_forecast.ferry import render_ferry
    from flight_forecast.ferry_departures import save_departure
    from flight_forecast.web_app import app
    from ops.ferry_analysis.records import published
    from tests.test_ferry import weather

    cache = tmp_path / "departures.json"
    yesterday = NOW - timedelta(days=1)
    save_departure(yesterday, {}, weather(yesterday.date())[0], cache)
    rows = {
        KEY: ops.Operation("運航済み", NOW, "伊ヶ谷港", "04:49 入港"),
        (TODAY, "mikura", "am"): ops.Operation("欠航済み", NOW),
        (TODAY, "hachijo", "am"): ops.Operation(
            "運航済み", NOW, "底土港", "08:51 入港"
        ),
        (TOMORROW, "miyake", "am"): ops.Operation("欠航発表済み", NOW),
        (TOMORROW, "hachijo", "am"): ops.Operation("天候調査中", NOW),
    }
    with (
        app.app_context(),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(NOW.date()),
        ),
    ):
        baseline = render_ferry(NOW, "/", cache=cache)
        html = render_ferry(NOW, "/", cache=cache, operations=rows)
    assert published(html) == published(baseline)
    hachijo = html.split('id="arrival-notice"')[1].split("</summary>")[0]
    assert "運航済み" in hachijo and "08:51 入港" in hachijo and "出港前" in hachijo
    today = html.split('data-overview-today="2026-12-25"')[1].split("</table>")[0]
    assert today.count("運航済み") == 2
    assert today.count("欠航済み") == 1
    assert today.count("出港未確認") == 2
    assert 'class="call-score' not in today
    # Today's predictions stay under the individual expandable rows.
    for slug in ("miyake", "mikura"):
        saved = html.split(f'id="island-{slug}"')[1].split('class="flights focus-days"')[0]
        assert "出港前" in saved and "寄港の目安" in saved and "ferry-proof" in saved
        assert saved.count('class="call-score') == (2 if slug == "miyake" else 1)
    tomorrow = html.split('data-overview-date="2026-12-26"')[1].split("</table>")[0]
    assert "今夜" in tomorrow and "22:30" in tomorrow
    assert tomorrow.count("天候調査中") == 1 and tomorrow.count("欠航発表済み") == 1
    assert tomorrow.count('class="call-score') == 4


def test_odpt_cancellation_is_not_overridden_and_wrong_dates_are_ignored():
    from flight_forecast.ferry import _with_operations
    from flight_forecast.ferry_odpt import CANCELLED, Notice, Report

    current = Report(calls={KEY: Notice(CANCELLED, NOW, int(NOW.timestamp()) + 60)})
    operations = {
        KEY: ops.Operation("就航予定", NOW),
        (TOMORROW, "mikura", "am"): ops.Operation("運航済み", NOW),
        (TOMORROW, "hachijo", "am"): ops.Operation(
            "欠航発表済み", NOW - timedelta(hours=2)
        ),
    }
    assert _with_operations(current, operations, NOW) == current


def test_tonight_departure_is_distinct_from_arrival():
    for note, expected in [
        ("竹芝港を 22:32 出港済み", "出港済み"),
        ("竹芝 22:30 出港予定", "就航予定"),
        ("東京港 23:15出港済", "就航予定"),
        ("22:30出港済", "就航予定"),
    ]:
        html = board(origin="東京発（今晩）発", note=note, issued="22:48")
        results = ops.parse_operations(html, NOW.replace(hour=23))
        assert results[TOMORROW, "miyake", "am"].status == expected
        assert KEY not in results


def test_tonight_decision_time_is_shown_only_before_it_is_due():
    html = board(
        origin="東京発（今晩）発",
        note="※最終決定17：00の運航状況をご確認ください",
        status="天候調査中",
        icon="pending",
        issued="16:40",
    )
    key = TOMORROW, "miyake", "am"
    before = ops.parse_operations(html, NOW.replace(hour=16, minute=50))[key]
    assert before.status == "天候調査中" and before.event == "最終決定 17:00"
    assert not ops.parse_operations(html, NOW.replace(hour=17))[key].event


HACHIJO = TODAY, "hachijo", "am"


def hachijo(*, returning=False, **changes):
    fields = {
        "island": "Hachijojima",
        "title": "八丈島行き",
        "port": "底土港",
        "note": "08:35入港予定",
        "issued": "09:03",
    }
    if returning:
        fields.update(
            title="八丈島発",
            origin="東京行",
            clock="09:40",
            ship=2400,
            note="09:20繰上出港",
        )
    return board(**(fields | changes))


@pytest.mark.parametrize(
    "note, boundary",
    [
        ("09:20繰上出港", "09:50"),
        ("", "10:10"),
        ("９：４５ 繰下げ出港予定", "10:15"),
    ],
)
def test_hachijo_uses_return_schedule_but_does_not_invent_arrival_time(note, boundary):
    now = datetime.fromisoformat(TODAY + "T" + boundary + "+09:00")
    html = hachijo(returning=True, note=note) + hachijo()
    before = ops.parse_operations(html, now - timedelta(seconds=1))
    assert before[HACHIJO].status == "就航予定"
    assert before[HACHIJO].event == "08:35 入港予定"
    assert ops.parse_operations(html, now.astimezone(timezone.utc)) == {
        HACHIJO: ops.Operation("運航済み", NOW.replace(minute=3), "底土港")
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"port": "八重根港"},
        {"port": "---"},
        {"issued": "08:00"},
        {"issued": "10:01"},
        {"status": "欠航", "icon": "ng"},
        {"status": "天候調査中", "icon": "pending"},
        {"status": "就航", "icon": "attention"},
        {"origin": "東京発"},
        {"ship": 2401},
        {"note": "12/24(木)発便"},
        {"note": "出港遅延"},
        {"note": "09:20出港予定 10:30に変更"},
        {"note": "出港見合わせ"},
        {"note": "", "clock": "未定"},
    ],
)
def test_hachijo_return_must_be_unambiguous_and_from_same_port(changes):
    html = hachijo() + hachijo(returning=True, **changes)
    result = ops.parse_operations(html, NOW.replace(hour=10))
    assert set(result) == {HACHIJO}
    assert result[HACHIJO].status == "就航予定"


def test_hachijo_pairing_is_limited_to_today_and_preserves_direct_evidence():
    now = NOW.replace(hour=10)
    back = hachijo(returning=True)
    assert not ops.parse_operations(back, now)
    assert not ops.parse_operations(back + hachijo(), now + timedelta(days=1))
    assert ops.parse_operations(hachijo() + back * 2, now)[HACHIJO].status == "就航予定"
    assert ops.parse_operations(hachijo() * 2 + back, now) == {}
    tonight = hachijo(origin="東京発(今晩)発", note="")
    assert (
        ops.parse_operations(tonight + back, now)[TOMORROW, "hachijo", "am"].status
        == "就航予定"
    )
    cancelled = hachijo(status="欠航", icon="ng")
    assert ops.parse_operations(cancelled + back, now)[HACHIJO].status == "欠航済み"
    actual = hachijo(note="08:39入港済")
    assert ops.parse_operations(actual + back, now)[HACHIJO].event == "08:39 入港"


def test_hachijo_yaene_result_does_not_override_cancellation():
    from flight_forecast.ferry import _with_operations
    from flight_forecast.ferry_odpt import CANCELLED, Notice, Report

    html = hachijo(port="八重根港") + hachijo(returning=True, port="八重根港")
    now = NOW.replace(hour=10)
    result = ops.parse_operations(html, now)
    assert result[HACHIJO].status == "運航済み"
    assert result[HACHIJO].port == "八重根港"
    report = Report(notices={TODAY: Notice(CANCELLED, now, int(now.timestamp()) + 60)})
    assert _with_operations(report, result, now) == report


def test_only_verified_local_details_are_used_in_arrival_banners():
    cancellation = {"origin": "東京発（今晩）発", "status": "欠航", "icon": "ng"}
    reason = "低気圧通過に伴う海上不良のため"
    row = board(**cancellation, note=reason)
    key = TOMORROW, "miyake", "am"
    assert ops.parse_operations(row, NOW)[key].event == reason
    other = board(**cancellation, note="別の便について " + reason)
    assert not ops.parse_operations(other, NOW)[key].event
    revised = board(
        title="三宅島発", origin="東京行", clock="13:45", ship=2400,
        note="13:15繰上げ出航予定 お手続きは 13:00までにお願いします。",
    )
    result = ops.parse_operations(revised, NOW)[TODAY, "miyake", "pm"]
    assert (result.status, result.event) == ("就航予定", "13:15 繰上予定")


@pytest.mark.parametrize("status,event", [
    ("天候調査中", "最終決定 17:00"),
    ("欠航発表済み", "低気圧通過に伴う海上不良のため"),
])
def test_tomorrow_morning_banner_never_applies_to_the_afternoon(status, event):
    from flight_forecast.ferry import render_ferry
    from flight_forecast.ferry_odpt import Notice, Report
    from flight_forecast.web_app import app
    from tests.test_ferry import weather

    until = int(NOW.timestamp()) + 1200
    odpt = Report({TOMORROW: Notice(status, NOW, until)}, NOW)
    operations = {
        (TOMORROW, slug, "am"): ops.Operation(status, NOW, event=event)
        for slug in ("miyake", "mikura", "hachijo")
    }
    with (
        app.app_context(),
        patch("flight_forecast.ferry.fetch_ferry_weather", return_value=weather(NOW.date())),
        patch("flight_forecast.ferry.load_report", return_value=odpt),
    ):
        page = render_ferry(NOW, "/", operations=operations)
    overview = page.split(f'data-overview-date="{TOMORROW}"')[1].split("</table>")[0]
    assert "arrival-news" in overview and status in overview
    assert f'data-odpt-until="{until}"' in overview
    assert "昼　予測のみ" in overview
    for slug, clock in (("miyake", "05:00"), ("mikura", "06:00"), ("hachijo", "08:55")):
        first = page.split(f'id="island-{slug}"')[1].split("</article>")[0]
        assert "22:30" in first and clock in first and status in first
        if status == "天候調査中":
            assert "最終決定 <b>17:00</b>" in first and "sea-models" in first
        else:
            assert event in first
            assert first.count("sea-models") == (0 if slug == "hachijo" else 1)
    assert overview.count('class="call-score') == (2 if status == "欠航発表済み" else 5)


def test_evening_recheck_displays_three_separate_inbound_decisions():
    from flight_forecast.ferry import _with_operations, render_ferry
    from flight_forecast.ferry_odpt import (
        CANCELLED,
        DISPLAY_LIMIT,
        REVIEW,
        Notice,
        Report,
    )
    from flight_forecast.web_app import app
    from tests.test_ferry import weather

    now = NOW.replace(hour=22, minute=3)
    issued = NOW.replace(hour=18, minute=50)
    night = {"origin": "東京発（今晩）発", "issued": "18:50", "port": "---"}
    html = (
        board(**night, status="", icon="attention", note="接岸できない場合があります。")
        + board(
            **night,
            island="Mikurashima",
            title="御蔵島行き",
            status="欠航",
            icon="ng",
            note="現地海上不良の為",
        )
        + board(**night, island="Hachijojima", title="八丈島行き", note="")
    )
    rows = ops.parse_operations(html, now, revalidated=True)
    report = _with_operations(Report(), rows, now)
    plan = report.notices[TOMORROW]
    assert plan == Notice("就航予定", issued, int(now.timestamp()) + DISPLAY_LIMIT)
    assert report.calls[TOMORROW, "miyake", "am"].status == "条件付き運航"
    assert report.calls[TOMORROW, "mikura", "am"].status == CANCELLED
    assert not _with_operations(Report(), rows, now + timedelta(minutes=75)).notices
    for status in (CANCELLED, REVIEW):
        alert = Report(notices={TOMORROW: Notice(status, now, plan.until)})
        assert _with_operations(alert, rows, now).notices == alert.notices

    with (
        app.app_context(),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(now.date()),
        ),
        patch("flight_forecast.ferry.load_report", return_value=Report()),
    ):
        page = render_ferry(now, "/", operations=rows)
    table = page.split(f'data-overview-date="{TOMORROW}"')[1].split("</table>")[0]
    for slug, status in (
        ("miyake", "条件付き運航"),
        ("mikura", CANCELLED),
        ("hachijo", "就航予定"),
    ):
        assert table.count(status) == 1
        panel = page.split(f'id="island-{slug}"')[1].split('id="island-')[0]
        banner = panel.split('class="arrival-news')[1].split("</div>")[0]
        assert f"<strong>{status}</strong>" in banner
    assert "運航済み" not in table and "未確認" not in table


def test_evening_plan_recheck_requires_unambiguous_fresh_inbound_confirmation():
    now = NOW.replace(hour=22)
    night = {"issued": "18:50", "origin": "東京発（今晩）発", "note": "", "port": "---"}
    row = board(**night)
    assert not ops.parse_operations(row, now)
    for changes in (
        {"issued": "16:59"},
        {"icon": "attention"},
        {"status": ""},
        {"note": "条件付き"},
        {"note": "12/24(木)発便"},
        {"origin": "東京発（昨晩）発"},
        {"ship": 2400},
        {"clock": "23:00"},
    ):
        assert not ops.parse_operations(
            board(**(night | changes)), now, revalidated=True
        )
    assert not ops.parse_operations(row + row, now, revalidated=True)
    assert not ops.parse_operations(row, now + timedelta(days=1), revalidated=True)


def test_tonight_plan_uses_the_published_deadline_without_implying_a_decision():
    from flight_forecast.ferry import _with_operations
    from flight_forecast.ferry_odpt import DISPLAY_LIMIT, Report

    night = {"origin": "東京発（今晩）発", "port": "---", "issued": "09:40"}
    note = "出航予定　※最終決定１６：３０の運航状況をご確認ください"
    key = TOMORROW, "miyake", "am"
    html = board(**night, note=note)
    now = NOW.replace(hour=10)
    rows = ops.parse_operations(html, now)
    assert rows[key].status == "出航予定" and rows[key].event == "※最終決定16：30"
    assert _with_operations(Report(), rows, now).calls[key].until == (
        int(rows[key].issued.timestamp()) + DISPLAY_LIMIT
    )
    deadline = NOW.replace(hour=16, minute=30)
    later = deadline - timedelta(minutes=1)
    assert not ops.parse_operations(html, later)
    rows = ops.parse_operations(html, later, revalidated=True)
    assert _with_operations(Report(), rows, later).calls[key].until == int(
        deadline.timestamp()
    )
    assert not _with_operations(Report(), rows, deadline).calls
    assert not ops.parse_operations(html, deadline, revalidated=True)
    assert not ops.parse_operations(html + html, now)
    for invalid in (
        "出航予定 ※最終決定25:00",
        "最終決定17:00",
        note + " 条件付き",
        "12/24(木)発便 " + note,
    ):
        assert not ops.parse_operations(
            board(**night, note=invalid), now, revalidated=True
        )
    assert not ops.parse_operations(board(**night, note=note, ship=2400), now)
    assert not ops.parse_operations(board(**night, note=note, icon="attention"), now)
    assert (
        ops.parse_operations(
            board(**night, note=note, status="", icon="attention"), now
        )[key].status
        == "条件付き運航"
    )
    assert (
        ops.parse_operations(board(**night, note=note, status="欠航", icon="ng"), now)[
            key
        ].status
        == "欠航発表済み"
    )


def test_tonight_plan_suppresses_duplicate_review_only_for_the_matching_island():
    from flight_forecast.ferry import _with_operations, render_ferry
    from flight_forecast.ferry_odpt import CANCELLED, REVIEW, Notice, Report
    from flight_forecast.web_app import app
    from tests.test_ferry import weather

    now = NOW.replace(hour=16, minute=45)
    deadline = int(NOW.replace(hour=17).timestamp())
    night = {"origin": "東京発（今晩）発", "port": "---", "issued": "09:40"}
    decision = "※最終決定17：00の運航状況をご確認ください"
    plan = "出航予定　" + decision
    html = (
        board(**night, note=plan)
        + board(
            **night,
            island="Mikurashima",
            title="御蔵島行き",
            note=decision,
            status=REVIEW,
            icon="pending",
        )
        + board(**night, island="Hachijojima", title="八丈島行き", note=plan)
    )
    rows = ops.parse_operations(html, now, revalidated=True)
    odpt = Report({TOMORROW: Notice(REVIEW, now, deadline - 60)}, now)
    report = _with_operations(odpt, rows, now)
    assert report.notices[TOMORROW].until == deadline - 60
    assert report.calls[TOMORROW, "miyake", "am"].until == deadline
    assert report.calls[TOMORROW, "mikura", "am"].until == deadline
    cancelled = Report({TOMORROW: Notice(CANCELLED, now, deadline)}, now)
    assert _with_operations(cancelled, rows, now).notices == cancelled.notices

    with (
        app.app_context(),
        patch(
            "flight_forecast.ferry.fetch_ferry_weather",
            return_value=weather(now.date()),
        ),
        patch("flight_forecast.ferry.load_report", return_value=odpt),
    ):
        page = render_ferry(now, "/", operations=rows)
    table = page.split(f'data-overview-date="{TOMORROW}"')[1].split("</table>")[0]
    assert table.count("出航予定") == table.count("※最終決定17：00") == 2
    assert "ODPT 天候調査中" not in page
    assert table.count("天候調査中") == 1 and "最終決定 17:00" in table
    for slug in ("miyake", "mikura", "hachijo"):
        panel = page.split(f'id="island-{slug}"')[1].split('id="island-')[0]
        banner = panel.split('class="arrival-news')[1].split("</div>")[0]
        if slug == "mikura":
            assert "<strong>天候調査中</strong>" in banner and "出航予定" not in banner
        else:
            assert "<strong>出航予定</strong>" in banner and "※最終決定17：00" in banner
            assert "天候調査中" not in banner


@pytest.mark.parametrize("port", ["底土港", "八重根港"])
def test_hachijo_rechecked_same_day_round_trip_survives_announcement_expiry(port):
    from flight_forecast.ferry import _with_operations
    from flight_forecast.ferry_odpt import CANCELLED, Notice, Report

    now = NOW.replace(hour=13, minute=2)
    issued = NOW.replace(hour=11, minute=24)
    pair = hachijo(issued="11:24", port=port, note="") + hachijo(
        returning=True, issued="11:24", port=port, note=""
    )
    assert not ops.parse_operations(pair, now)
    with patch.object(ops.requests, "get") as get:
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {
            "Date": format_datetime(now.astimezone(timezone.utc), usegmt=True)
        }
        response.iter_content.return_value = [pair.encode()]
        operations = ops.load_operations(now)
        assert operations == {HACHIJO: ops.Operation("運航済み", issued, port)}
        response.headers["Age"] = "121"
        assert not ops.load_operations(now)
    notice = _with_operations(Report(), operations, now).notices[TODAY]
    assert notice.status == "運航済み" and not notice.event
    assert notice.until == int((NOW.replace(hour=0) + timedelta(days=1)).timestamp())
    cancellation = Report({TODAY: Notice(CANCELLED, now, notice.until)}, now)
    assert _with_operations(cancellation, operations, now) == cancellation


def test_rechecked_hachijo_needs_matching_rows_and_elapsed_adjusted_departure():
    now = NOW.replace(hour=13, minute=2)
    inbound = hachijo(issued="11:24", note="12/24(木)発便")
    back = hachijo(returning=True, issued="11:24", note="12:33 繰下げ出港予定")
    for html in (
        inbound,
        back,
        inbound + back,
        inbound + inbound + back,
        inbound + back + back,
        inbound + hachijo(returning=True, issued="11:24", note="", port="八重根港"),
        inbound + hachijo(returning=True, issued="11:25", note=""),
        inbound + hachijo(returning=True, issued="11:24", note="出港見合わせ"),
        hachijo(issued="11:24", note="入港未定")
        + hachijo(returning=True, issued="11:24", note=""),
        hachijo(issued="11:24", note="", origin="東京発（今晩）発") + back,
    ):
        assert not ops.parse_operations(html, now, revalidated=True)
    later = now + timedelta(minutes=1)
    assert (
        ops.parse_operations(inbound + back, later, revalidated=True)[HACHIJO].status
        == "運航済み"
    )
    assert not ops.parse_operations(
        inbound + back, later + timedelta(days=1), revalidated=True
    )
