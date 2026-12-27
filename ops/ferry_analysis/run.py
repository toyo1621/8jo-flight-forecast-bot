"""Independent ferry analytics. Run from the repository root with python -m."""

import argparse
import csv
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from time import sleep

import requests
from google.api_core.exceptions import GoogleAPICallError
from google.cloud import bigquery

from flight_forecast.app_config import JST
from ops.ferry_analysis import records, storage, weighted

ROOT = Path(__file__).parent
CACHE = Path(".cache/ferry_departures.json")
MIKURA_V3_FIRST_ARRIVAL = date(2026, 12, 25)


def backtests():
    result = []
    with (ROOT / "backtest_20261223.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            row["month_start"] = row.pop("month") + "-01"
            result.append(row)
    return result


def fetch(url):
    response = requests.get(url, timeout=(6, 20), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"Failed to read public data ({response.status_code})")
    return response.content.decode("utf-8")


def actuals(now):
    months = sorted(
        {(now.date() - timedelta(days=d)).strftime("%Y%m") for d in range(1, 36)}
    )
    rows = []
    failures = []
    for island in records.SLUGS:
        for month in months:
            try:
                html = fetch(records.record_url(island, month))
                rows.extend(records.outcomes(html, island, month, now))
            except (requests.RequestException, ValueError, IndexError):
                failures.append(f"{island}-{month}")
            sleep(1)
    return rows, failures


def forecasts(now):
    cache = {}
    if CACHE.is_file():
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    else:
        print("::warning::No ferry forecast cache. Trial comparisons may be missing.")
    payload = None
    try:
        payload = records.published(fetch(records.SITE))
    except (requests.RequestException, KeyError, TypeError, ValueError):
        print("::warning::Public forecasts unavailable. Retaining cached forecasts.")
    return records.collect(payload, cache, now, os.environ.get("GITHUB_SHA", "local"))


def report(client, today, group_by="all"):
    sql = (ROOT / "evaluation.sql").read_text(encoding="utf-8")
    params = storage.dates(today - timedelta(days=365), today - timedelta(days=1))
    params.append(bigquery.ScalarQueryParameter("group_by", "STRING", group_by))
    stats, _ = storage.query(client, sql, params)
    print("EVALUATION groups", len(stats), "matched", sum(r["calls"] for r in stats))
    for r in stats:
        print("METRICS", json.dumps(dict(r.items()), default=str))
    if group_by == "all":
        report_mikura_v3(client, today)
        report_weighted(client, today)


def report_weighted(client, today):
    first = max(weighted.FIRST_ARRIVAL, today - timedelta(days=365))
    last = today - timedelta(days=1)
    if first > last:
        print("WEIGHTED_V1", "first_arrival", first.isoformat(), "awaiting outcomes")
        return
    sql = (ROOT / "weighted.sql").read_text(encoding="utf-8")
    stats, _ = storage.query(client, sql, storage.dates(first, last))
    print("WEIGHTED_V1", "first_arrival", first.isoformat(), "groups", len(stats))
    for row in stats:
        print("WEIGHTED_V1_METRICS", json.dumps(dict(row.items()), default=str))


def report_mikura_v3(client, today):
    # Keep this prospective comparison separate from the data used to pick the rule.
    first = max(MIKURA_V3_FIRST_ARRIVAL, today - timedelta(days=365))
    last = today - timedelta(days=1)
    sql = (ROOT / "mikura_v3.sql").read_text(encoding="utf-8")
    stats, _ = storage.query(client, sql, storage.dates(first, last))
    print("MIKURA_V3", "first_arrival", first.isoformat(), "groups", len(stats))
    for row in stats:
        print("MIKURA_V3_METRICS", json.dumps(dict(row.items()), default=str))


def verify(client, today):
    # Read back aggregate counts only. Do not print forecast rows, ports or raw sources.
    counts = []
    for name, spec in storage.TABLES.items():
        key = spec.keys[0]
        counts.append(f"""SELECT '{name}' AS dataset_key, COUNT(*) AS n,
                COUNT(DISTINCT TO_JSON_STRING(STRUCT({",".join(spec.keys)}))) AS distinct_n
             FROM `{storage.path(name)}` WHERE {key} BETWEEN @start AND @end""")
    rows, _ = storage.query(
        client,
        " UNION ALL ".join(counts),
        storage.dates(today - timedelta(days=365), today + timedelta(days=11)),
    )
    for row in rows:
        print("CHECK", row["dataset_key"], row["n"], "unique", row["distinct_n"])
        if row["n"] != row["distinct_n"]:
            raise ValueError("Unexpected duplicate analysis keys")


def run(client, now, mode):
    if mode.startswith("report-"):
        report(client, now.date(), mode.split("-")[1])
        return
    for name in storage.TABLES:
        storage.ensure(client, name)
    errors = []
    try:
        calls, seas = forecasts(now)
        if not calls:
            raise ValueError("No eligible ferry forecasts")
        storage.merge(client, "sea", seas)
        storage.merge(client, "predictions", calls)
        print("TRIAL calls", sum(c.get("trial_risk") is not None for c in calls))
        print(
            "WEIGHTED_V1 snapshots",
            sum(weighted.FIELD in json.loads(c.get("components", "{}")) for c in calls),
        )
    except (
        GoogleAPICallError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
    ) as exc:
        print("::error::Forecast archive failed", type(exc).__name__)
        errors.append("forecasts")
    if mode == "full":
        storage.merge(client, "backtests", backtests())
        results, failed = actuals(now)
        storage.merge(client, "outcomes", results)
        errors.extend(failed)
        if not results:
            errors.append("no confirmed calls")
        verify(client, now.date())
        report(client, now.date())
    if errors:
        raise RuntimeError("Incomplete ferry analysis: " + ", ".join(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        default="full",
        choices=("full", "snapshots", "report-all", "report-season", "report-wave"),
    )
    args = parser.parse_args()
    run(
        bigquery.Client(project=storage.PROJECT, location=storage.LOCATION),
        datetime.now(JST),
        args.mode,
    )
