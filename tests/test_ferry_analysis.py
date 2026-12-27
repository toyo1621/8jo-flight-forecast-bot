import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import NotFound

from flight_forecast.app_config import JST
from flight_forecast.ferry import make_board
from flight_forecast.ferry_departures import save_departure
from flight_forecast.ferry_islands import island_boards
from ops.ferry_analysis import records, run, storage
from tests.test_ferry import weather

NOW = datetime(2026, 12, 31, 21, 55, tzinfo=JST)


def sample():
    trips = weather(NOW.date())
    board, payload = make_board(trips, NOW)
    html = (
        '<script id="ferry-data" type="application/json">'
        + json.dumps(payload)
        + "</script>"
    )
    return trips, board, records.published(html)


def test_match_11_day_public_models_and_all_nine_sea_points():
    trips, board, payload = sample()
    calls, seas = records.collect(payload, {}, NOW, "sha")
    assert len(calls) == 55 and len(seas) == 99
    assert all(r["analysis_sha"] == "sha" for r in calls)
    expected = {(d["arr"], 9): d["score"] for d in board["near"] + board["week"]}
    for island in island_boards(trips):
        for day in island["days"]:
            expected.update({(day["arr"], v["hour"]): v["score"] for v in day["calls"]})
    assert expected == {
        (r["arrival_date"], r["hour_jst"]): r["model_score"] for r in calls
    }
    assert {r["lead_days"] for r in calls} == set(range(1, 12))
    assert not any("trial_risk" in r for r in calls)
    assert {r["hour_jst"] for r in seas} == {3, 4, 5, 6, 9, 13, 14, 15, 16}
    assert all(r["current_mps"] is None for r in seas)


def test_matching_predeparture_cache_only_and_post_midnight_recovery(tmp_path):
    trips, _, payload = sample()
    path = tmp_path / "cache.json"
    save_departure(NOW, {}, trips[0], path)
    stored = json.loads(path.read_text())
    later = NOW + timedelta(hours=3)
    calls, seas = records.collect(payload, stored, later, "sha")
    assert len(calls) == 55 and len(seas) == 99
    pairs = [r for r in calls if r.get("trial_risk") is not None]
    assert len(pairs) == 4 and all(p["lead_days"] == 1 for p in pairs)
    assert {p["trial_version"] for p in pairs} == {"mikura_trial_v2", "miyake_trial_v1"}
    assert all(p["trial_risk"] >= p["base_risk"] for p in pairs)
    calls, _ = records.collect(None, stored, later, "sha")
    assert len(calls) == 5
    # Stale trial data must not be attached to another forecast of the same day.
    stored["_mikura_trial_v2"]["2027-01-01"]["captured"] = (
        NOW - timedelta(minutes=30)
    ).isoformat()
    calls, _ = records.collect(None, stored, later, "sha")
    assert sum("trial_risk" in c for c in calls) == 2


def test_cutoff_and_missing_or_invalid_inputs():
    trips, _, payload = sample()
    cutoff = NOW.replace(hour=22, minute=30)
    payload["fetched_at"] = cutoff.isoformat()
    calls, _ = records.collect(payload, {}, cutoff, "sha")
    assert len(calls) == 50 and min(c["lead_days"] for c in calls) == 2
    with pytest.raises(ValueError, match="issue time"):
        records.collect(payload, {}, NOW, "sha")
    payload["trips"][1]["route"] = []
    assert len(records.collect(payload, {}, cutoff, "sha")[0]) == 45
    payload["trips"][2]["route"][0]["hr"] = 13
    with pytest.raises(ValueError, match="route"):
        records.collect(payload, {}, cutoff, "sha")
    with pytest.raises(ValueError, match="horizon"):
        records.forecast(
            trips[0], (NOW - timedelta(days=1)).isoformat(), NOW, {}, "pages", "sha"
        )


def transit(day="2026/12/30", dest="御蔵島", am="〇 御蔵島港", pm="×"):
    return f"""<table><tr><td> </td><td>{dest}行き</td><td>{dest}発</td><td>風</td></tr>
        <tr><td>日時</td><td>大型客船</td><td>大型客船</td><td>風速</td></tr>
        <tr><td>{day}（水）</td><td>{am}</td><td>{pm}</td><td>西</td></tr></table>"""


def test_results_are_not_approximated_from_status_or_the_other_leg():
    data = records.outcomes(transit(), "mikura", "202612", NOW)
    assert [(r["leg"], r["cancelled"], r["port"]) for r in data] == [
        ("am", False, "御蔵島港"),
        ("pm", True, None),
    ]
    assert records.outcomes(transit("2026/12/31"), "mikura", "202612", NOW) == []
    assert (
        records.outcomes(
            transit(am="〇 ---", pm="〇 11時頃決定"), "mikura", "202612", NOW
        )
        == []
    )
    h = records.outcomes(
        transit(dest="八丈島", am="〇 八重根港"), "hachijo", "202612", NOW
    )
    assert len(h) == 1 and h[0]["port"] == "八重根港"
    with pytest.raises(ValueError, match="Unexpected island"):
        records.outcomes(transit(), "miyake", "202612", NOW)
    with pytest.raises(ValueError, match="date"):
        records.outcomes(transit(), "mikura", "202611", NOW)


def test_analysis_only_tables_with_parameterized_merges_and_bounds():
    client = Mock()
    client.get_table.side_effect = NotFound("missing")
    client.create_table.side_effect = lambda table, exists_ok: table
    client.query.return_value.result.return_value = []
    for name in storage.TABLES:
        storage.ensure(client, name)
        table = client.create_table.call_args.args[0]
        assert table.table_id == "ferry_analysis_" + name
        assert table.time_partitioning.field == storage.TABLES[name].keys[0]
    with pytest.raises(ValueError, match="Not a ferry"):
        storage.path("flight_weather_logs")
    rows = records.outcomes(transit(), "mikura", "202612", NOW)
    storage.merge(client, "outcomes", rows)
    query = client.query.call_args
    sql = query.args[0]
    assert "MERGE " in sql and "IS DISTINCT FROM" in sql and "御蔵島港" not in sql
    config = query.kwargs["job_config"]
    assert config.maximum_bytes_billed == 64 * 1024 * 1024
    assert len(config.query_parameters) == 3
    with pytest.raises(ValueError, match="Duplicate"):
        storage.merge(client, "outcomes", rows + rows)
    for name in ("sea", "backtests", "predictions"):
        sql = storage.merge_sql(name)
        assert "DELETE" not in sql and "UPDATE SET base_risk" not in sql
    client.get_table.side_effect = None
    table.labels = {}
    client.get_table.return_value = table
    with pytest.raises(ValueError, match="refusing"):
        storage.ensure(client, "backtests")


def test_backtest_and_workflow_separation():
    rows = run.backtests()
    assert (
        len(rows) == 135
        and len({(r["month_start"], r["sample"], r["model"]) for r in rows}) == 135
    )
    assert all(set(r) == set(storage.TABLES["backtests"].fields) for r in rows)
    workflows = Path(".github/workflows")
    job = (workflows / "ferry_analysis.yml").read_text()
    assert "actions/cache/restore@" in job and "pages: write" not in job
    assert "secrets." not in job and "deploy-pages" not in job
    assert "ferry_analysis" not in (workflows / "pages.yml").read_text()
    sql = (run.ROOT / "evaluation.sql").read_text()
    assert "QUALIFY ROW_NUMBER()" in sql and "ferry_analysis_backtests" not in sql
    assert "22:30:00" in sql and "Asia/Tokyo" in sql


def test_report_does_not_write_or_collect(monkeypatch):
    report = Mock()
    monkeypatch.setattr(run, "report", report)
    client = Mock()
    run.run(client, NOW, "report-wave")
    report.assert_called_once_with(client, NOW.date(), "wave")
    assert client.mock_calls == []


def test_report_all_adds_the_prospective_mikura_comparison(monkeypatch, capsys):
    query = Mock(
        side_effect=[([], 0), ([{"paired_calls": 2, "v3_new_misses": 1}], 0), ([], 0)]
    )
    monkeypatch.setattr(storage, "query", query)
    client = Mock()
    run.run(client, NOW, "report-all")

    assert client.mock_calls == []
    assert query.call_count == 3
    _, sql, params = query.call_args_list[1].args
    assert sql == (run.ROOT / "mikura_v3.sql").read_text(encoding="utf-8")
    assert {param.name: param.value for param in params} == {
        "start": run.MIKURA_V3_FIRST_ARRIVAL,
        "end": NOW.date() - timedelta(days=1),
    }
    assert "MIKURA_V3_METRICS" in capsys.readouterr().out
    _, sql, params = query.call_args_list[2].args
    assert sql == (run.ROOT / "weighted.sql").read_text(encoding="utf-8")
    assert {p.name: p.value.isoformat() for p in params} == {
        "start": "2026-12-28",
        "end": "2026-12-30",
    }
