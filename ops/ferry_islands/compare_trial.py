"""Compare paired Mikura or Miyake predictions in an Actions log or cache against confirmed calls."""

import argparse
import csv
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
DEPARTURE = time(22, 30)


def log_records(lines, island="mikura", version=1):
    for line in lines:
        _, marker, payload = line.partition(f"{island.upper()}_TRIAL_V{version} ")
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
            latest[arr] = captured, row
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


def compare(records, outcomes, island="mikura", version=1):
    latest = latest_pairs(records)
    seen = set()
    noon_only = island == "mikura" and version == 1
    legs = ("pm",) if noon_only else ("am", "pm")
    models = ("base", "prior", "trial") if version == 2 else ("base", "trial")
    pairs = {leg: [] for leg in legs}
    for row in csv.DictReader(outcomes):
        arr = date.fromisoformat(row["date"])
        if arr in seen:
            raise ValueError(f"Duplicate outcome date: {arr}")
        seen.add(arr)
        if arr not in latest:
            continue
        _, record = latest[arr]
        for leg in legs:
            outcome = row[f"{island}_{leg}"]
            if outcome not in ("0", "1"):
                continue
            data = record if noon_only else record.get(leg, {})
            # Keep the same set of calls for every model in this comparison.
            values = [data.get(k) for k in models]
            if all(type(x) in (int, float) and 0 <= x <= 1 for x in values):
                pairs[leg].append((data, 1 - int(outcome)))

    def summary(calls):
        return {
            "n": len(calls),
            **{k: metrics([(data[k], y) for data, y in calls]) for k in models},
        }

    if noon_only:
        return summary(pairs["pm"])
    return {
        "am": summary(pairs["am"]),
        "pm": summary(pairs["pm"]),
        "total": summary(pairs["am"] + pairs["pm"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="Actions log or ferry_departures.json"
    )
    parser.add_argument("outcomes", type=Path)
    parser.add_argument("--island", choices=("mikura", "miyake"), default="mikura")
    parser.add_argument(
        "--version",
        type=int,
        choices=(1, 2),
        default=1,
        help="Mikura v1 is noon only, v2 compares all three estimates for both calls",
    )
    args = parser.parse_args()
    if args.version == 2 and args.island != "mikura":
        parser.error("version 2 is only available for Mikura")
    with (
        args.source.open(encoding="utf-8-sig") as source,
        args.outcomes.open(encoding="utf-8-sig", newline="") as outcomes,
    ):
        if args.source.suffix == ".json":
            records = (
                json.load(source)
                .get(f"_{args.island}_trial_v{args.version}", {})
                .values()
            )
        else:
            records = log_records(source, args.island, args.version)
        print(
            json.dumps(compare(records, outcomes, args.island, args.version), indent=2)
        )


if __name__ == "__main__":
    main()
