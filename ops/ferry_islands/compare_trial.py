"""Compare Mikura noon predictions in an Actions log or cache against confirmed calls."""

import argparse
import csv
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
DEPARTURE = time(22, 30)


def log_records(lines):
    for line in lines:
        _, marker, payload = line.partition("MIKURA_TRIAL_V1 ")
        if marker:
            yield json.loads(payload)


def latest_pairs(records):
    latest = {}
    for row in records:
        arr = date.fromisoformat(row["arr"])
        captured = datetime.fromisoformat(row["captured"])
        if captured.tzinfo is None:
            raise ValueError("captured must include a timezone")
        captured = captured.astimezone(JST)
        if captured.date() != arr - timedelta(days=1) or captured.time() >= DEPARTURE:
            continue
        # Keep nulls until after selection: never fall back to an earlier pair.
        if arr not in latest or captured >= latest[arr][0]:
            latest[arr] = captured, row.get("base"), row.get("trial")
    return latest


def metrics(pairs):
    n = len(pairs)
    missed = sum(p < 0.5 and y == 1 for p, y in pairs)
    false_alerts = sum(p >= 0.5 and y == 0 for p, y in pairs)
    return {
        "brier": sum((p - y) ** 2 for p, y in pairs) / n if n else None,
        "missed": missed,
        "false_alerts": false_alerts,
        "accuracy": (n - missed - false_alerts) / n if n else None,
    }


def compare(records, outcomes):
    latest = latest_pairs(records)
    seen = set()
    base, trial = [], []
    for row in csv.DictReader(outcomes):
        arr = date.fromisoformat(row["date"])
        if arr in seen:
            raise ValueError(f"Duplicate outcome date: {arr}")
        seen.add(arr)
        if arr not in latest or row["mikura_pm"] not in ("0", "1"):
            continue
        _, p, q = latest[arr]
        if not all(type(x) in (int, float) and 0 <= x <= 1 for x in (p, q)):
            continue
        cancelled = 1 - int(row["mikura_pm"])
        base.append((p, cancelled))
        trial.append((q, cancelled))
    return {"n": len(base), "base": metrics(base), "trial": metrics(trial)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="Actions log or ferry_departures.json"
    )
    parser.add_argument("outcomes", type=Path)
    args = parser.parse_args()
    with (
        args.source.open(encoding="utf-8-sig") as source,
        args.outcomes.open(encoding="utf-8-sig", newline="") as outcomes,
    ):
        if args.source.suffix == ".json":
            records = json.load(source).get("_mikura_trial_v1", {}).values()
        else:
            records = log_records(source)
        print(json.dumps(compare(records, outcomes), indent=2))


if __name__ == "__main__":
    main()
