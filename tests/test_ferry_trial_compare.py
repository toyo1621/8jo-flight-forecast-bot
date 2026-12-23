import json
from io import StringIO

import pytest

from ops.ferry_islands.compare_trial import compare, log_records, main


def entry(day, timestamp, base, trial):
    row = {
        "arr": f"2026-12-{day}",
        "captured": timestamp,
        "base": base,
        "trial": trial,
        "eligible": base != trial,
        "extra": "ignored",
    }
    return f"2026-12-23T13:31:01Z job MIKURA_TRIAL_V1 {json.dumps(row)}\n"


def test_compare_cli_uses_latest_before_departure_jst(tmp_path, monkeypatch, capsys):
    log = tmp_path / "log.txt"
    csv = tmp_path / "outcomes.csv"
    log.write_text(
        "unrelated output\n"
        + entry(24, "2026-12-23T13:29:59Z", 0.4, 0.5)
        + entry(24, "2026-12-23T21:30:00+09:00", 0.7, 0.9)
        + entry(24, "2026-12-23T22:30:00+09:00", 0.8, 0.9)
        + entry(24, "2026-12-24T00:01:00+09:00", 1, 1)
        + entry(25, "2026-12-24T21:30:00+09:00", 0.5, 0.5)
    )
    csv.write_text("date,mikura_pm\n2026-12-24,0\n2026-12-25,1\n")
    monkeypatch.setattr("sys.argv", ["compare_trial.py", str(log), str(csv)])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["n"] == 2
    assert result["base"] == pytest.approx(
        {"brier": 0.305, "missed": 1, "false_alerts": 1, "accuracy": 0}
    )
    assert result["trial"] == pytest.approx(
        {"brier": 0.25, "missed": 0, "false_alerts": 1, "accuracy": 0.5}
    )


def test_excludes_missing_latest_and_unconfirmed_without_backfill():
    log = [
        entry(24, "2026-12-23T13:00:00Z", 0.2, None),
        entry(24, "2026-12-23T12:00:00Z", 0.3, 0.4),
        entry(25, "2026-12-24T13:00:00Z", None, 0.9),
        entry(26, "2026-12-25T13:00:00Z", 0.8, 0.8),
        entry(27, "2026-12-25T13:00:00Z", 0.9, 0.9),
    ]
    csv = StringIO(
        "date,mikura_pm\n2026-12-24,1\n2026-12-25,0\n2026-12-26,\n2026-12-27,0\n"
    )
    result = compare(log_records(log), csv)
    assert result["n"] == 0
    assert result["base"]["brier"] is result["trial"]["accuracy"] is None


def test_duplicate_outcomes_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        compare([], StringIO("date,mikura_pm\n2026-12-24,1\n2026-12-24,0\n"))


def test_compare_cli_reads_only_trial_cache(tmp_path, monkeypatch, capsys):
    cache = tmp_path / "ferry_departures.json"
    csv = tmp_path / "outcomes.csv"
    pairs = {
        "2026-12-24": {
            "arr": "2026-12-24",
            "captured": "2026-12-23T22:00:00+09:00",
            "base": 0.4,
            "trial": 0.7,
        }
    }
    cache.write_text(
        json.dumps({"2026-12-24": {"trip": {}}, "_mikura_trial_v1": pairs})
    )
    csv.write_text("date,mikura_pm\n2026-12-24,0\n")
    monkeypatch.setattr("sys.argv", ["compare_trial.py", str(cache), str(csv)])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["n"] == 1
    assert result["base"]["missed"] == 1
    assert result["trial"]["brier"] == pytest.approx(0.09)


@pytest.mark.parametrize("use_cache", [False, True])
def test_miyake_counts_calls_separately_without_mixing_islands(
    tmp_path, monkeypatch, capsys, use_cache
):
    csv = tmp_path / "outcomes.csv"
    csv.write_text("date,miyake_am,miyake_pm\n2026-12-24,0,1\n2026-12-25,1,\n")
    pair = {"base": 0.3, "trial": 0.5}
    first = {
        "arr": "2026-12-24",
        "captured": "2026-12-23T13:29:00Z",
        "am": pair,
        "pm": pair,
    }
    second = {
        "arr": "2026-12-25",
        "captured": "2026-12-24T13:00:00Z",
        "am": {},
        "pm": pair,
    }
    if use_cache:
        source = tmp_path / "cache.json"
        source.write_text(
            json.dumps({"_miyake_trial_v1": {r["arr"]: r for r in (first, second)}})
        )
    else:
        source = tmp_path / "actions.log"
        rows = [
            first,
            second,
            {**second, "captured": "2026-12-24T12:00:00Z", "am": pair},
            {**first, "captured": "2026-12-23T13:30:00Z", "pm": {}},
        ]
        source.write_text(
            "".join(f"job MIYAKE_TRIAL_V1 {json.dumps(r)}\n" for r in rows)
            + entry(24, "2026-12-23T13:29:59Z", 0.8, 0.9)
        )
    monkeypatch.setattr(
        "sys.argv", ["compare_trial.py", str(source), str(csv), "--island", "miyake"]
    )
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["am"]["n"] == result["pm"]["n"] == 1
    assert result["am"]["base"]["missed"] == result["pm"]["trial"]["false_alerts"] == 1
    assert result["total"]["n"] == 2
    assert result["total"]["base"]["brier"] == pytest.approx(0.29)
    assert result["total"]["trial"]["brier"] == pytest.approx(0.25)


@pytest.mark.parametrize("use_cache", [True, False])
def test_v2_only_compares_calls_with_all_three_predictions(
    tmp_path, monkeypatch, capsys, use_cache
):
    outcomes = tmp_path / "outcomes.csv"
    outcomes.write_text("date,mikura_am,mikura_pm\n2026-12-24,0,1\n2026-12-25,0,\n")
    values = {"base": 0.1, "prior": 0.3, "trial": 0.6}
    first = {
        "arr": "2026-12-24",
        "captured": "2026-12-23T21:00:00+09:00",
        "am": values,
        "pm": values,
    }
    second = {
        "arr": "2026-12-25",
        "captured": "2026-12-24T22:00:00+09:00",
        "am": {**values, "prior": None},
        "pm": values,
    }
    if use_cache:
        source = tmp_path / "cache.json"
        source.write_text(
            json.dumps({"_mikura_trial_v2": {r["arr"]: r for r in (first, second)}})
        )
    else:
        source = tmp_path / "actions.log"
        rows = [
            first,
            {**second, "captured": "2026-12-24T20:00:00+09:00", "am": values},
            second,
        ]
        source.write_text(
            "".join(f"MIKURA_TRIAL_V2 {json.dumps(r)}\n" for r in rows)
            + entry(24, "2026-12-23T13:29:59Z", 0.8, 0.9)
        )
    monkeypatch.setattr(
        "sys.argv", ["compare_trial.py", str(source), str(outcomes), "--version", "2"]
    )
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["total"]["n"] == 2
    assert result["total"]["prior"]["brier"] == pytest.approx(0.29)
    assert result["am"]["base"]["missed"] == result["pm"]["trial"]["false_alerts"] == 1
    assert result["am"]["trial"]["missed"] == 0
