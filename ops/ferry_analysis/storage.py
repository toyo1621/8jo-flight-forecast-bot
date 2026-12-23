"""Isolated ferry tables in the existing Tokyo dataset. No flight dependencies."""

import json
from dataclasses import dataclass

from google.api_core.exceptions import NotFound
from google.cloud import bigquery as bq

PROJECT = "hachijo-flight-forecast"
DATASET = "flight_forecast"
LOCATION = "asia-northeast1"
LABEL = {"purpose": "ferry-analysis"}
CAP = 64 * 1024 * 1024


@dataclass(frozen=True)
class Spec:
    keys: tuple
    fields: dict
    description: str


COMMON = {
    "arrival_date": "DATE",
    "captured_at": "TIMESTAMP",
    "lead_days": "INTEGER",
    "input_source": "STRING",
    "analysis_sha": "STRING",
}
CALL = {"island": "STRING", "leg": "STRING"}
TABLES = {
    "predictions": Spec(
        ("arrival_date", "island", "leg", "captured_at"),
        dict(
            **COMMON,
            **CALL,
            hour_jst="INTEGER",
            base_risk="FLOAT",
            model_score="FLOAT",
            trial_version="STRING",
            prior_risk="FLOAT",
            trial_risk="FLOAT",
            components="STRING",
        ),
        "出港前の欠航推定値と試作値。公式情報による上書き前。model_score は表示上下限適用後。",
    ),
    "sea": Spec(
        ("arrival_date", "hour_jst", "captured_at"),
        dict(
            **COMMON,
            hour_jst="INTEGER",
            point="STRING",
            direction="STRING",
            wave_m="FLOAT",
            period_s="FLOAT",
            wave_from_deg="FLOAT",
            pressure_hpa="FLOAT",
            wind_wave_m="FLOAT",
            wind_wave_from_deg="FLOAT",
            swell_m="FLOAT",
            swell_from_deg="FLOAT",
            swell_period_s="FLOAT",
            current_mps="FLOAT",
            current_direction_deg="FLOAT",
            wave_power_kwm="FLOAT",
        ),
        "往復9地点。海面気圧は八丈島9時の予報。地点の時刻と寄港日は日本時間。",
    ),
    "outcomes": Spec(
        ("arrival_date", "island", "leg"),
        dict(
            arrival_date="DATE",
            **CALL,
            cancelled="BOOLEAN",
            port="STRING",
            source_url="STRING",
            checked_at="TIMESTAMP",
        ),
        "東京諸島の運航記録を基にした寄港実績。未確定分を除き、欠航には抜港を含む。",
    ),
    "backtests": Spec(
        ("month_start", "sample", "model"),
        {
            "month_start": "DATE",
            "sample": "STRING",
            "model": "STRING",
            "n": "INTEGER",
            "cancelled": "INTEGER",
            "missed": "INTEGER",
            "false_alerts": "INTEGER",
            "sum_p2": "FLOAT",
            "sum_p_cancelled": "FLOAT",
        },
        "2026年12月23日時点の過去検証の月別統計。実運用後の予測には混ぜない。",
    ),
}


def path(name):
    if name not in TABLES:
        raise ValueError("Not a ferry analysis table")
    return f"{PROJECT}.{DATASET}.ferry_analysis_{name}"


def ensure(client, name):
    spec = TABLES[name]
    schema = [
        bq.SchemaField(k, t, mode="REQUIRED" if k in spec.keys else "NULLABLE")
        for k, t in spec.fields.items()
    ]
    try:
        table = client.get_table(path(name))
    except NotFound:
        new = bq.Table(path(name), schema=schema)
        new.labels = LABEL.copy()
        new.description = spec.description
        new.time_partitioning = bq.TimePartitioning(field=spec.keys[0])
        new.clustering_fields = list(spec.keys[1:3])
        table = client.create_table(new, exists_ok=True)
    if (
        table.labels.get("purpose") != LABEL["purpose"]
        or [(f.name, f.field_type, f.mode) for f in table.schema]
        != [(f.name, f.field_type, f.mode) for f in schema]
        or not table.time_partitioning
        or table.time_partitioning.field != spec.keys[0]
    ):
        raise ValueError(f"Unexpected table {name}, refusing to write")
    if table.expires or table.time_partitioning.expiration_ms:
        print(f"::warning::Check dataset expiration for ferry_analysis_{name}")


SQL_TYPES = {"INTEGER": "INT64", "BOOLEAN": "BOOL", "FLOAT": "FLOAT64"}


def merge_sql(name):
    spec = TABLES[name]
    fields = ", ".join(spec.fields)
    values = ", ".join("s." + k for k in spec.fields)
    cast = ", ".join(
        f"CAST(JSON_VALUE(doc,'$.{k}') AS {SQL_TYPES.get(t, t)}) AS {k}"
        for k, t in spec.fields.items()
    )
    match = " AND ".join(f"t.{k}=s.{k}" for k in spec.keys)
    date_key = spec.keys[0]
    # Outcomes may be corrected later. Predictions and backtests stay immutable.
    update = ""
    if name == "outcomes":
        update = """WHEN MATCHED AND s.checked_at > t.checked_at AND
          (s.cancelled IS DISTINCT FROM t.cancelled OR s.port IS DISTINCT FROM t.port)
          THEN UPDATE SET cancelled=s.cancelled, port=s.port, checked_at=s.checked_at, source_url=s.source_url"""
    elif name == "predictions":
        # The page may arrive before the same build's trial cache.
        update = """WHEN MATCHED AND t.trial_version IS NULL AND s.trial_version IS NOT NULL
          AND (ABS(t.base_risk-s.base_risk)<1e-10 OR (t.base_risk IS NULL AND s.base_risk IS NULL))
          THEN UPDATE SET trial_version=s.trial_version, prior_risk=s.prior_risk,
          trial_risk=s.trial_risk, components=s.components"""
    return f"""MERGE `{path(name)}` AS t
        USING (SELECT {cast} FROM UNNEST(JSON_QUERY_ARRAY(@payload)) AS doc) AS s
        ON t.{date_key} BETWEEN @start AND @end AND {match}
        {update}
        WHEN NOT MATCHED THEN INSERT ({fields}) VALUES ({values})"""


def query(client, sql, params):
    job = client.query(
        sql,
        location=LOCATION,
        job_config=bq.QueryJobConfig(
            maximum_bytes_billed=CAP, query_parameters=params, labels=LABEL.copy()
        ),
    )
    rows = list(job.result(timeout=120))
    print("BQ", job.statement_type, "billed_bytes", job.total_bytes_billed)
    return rows, job.num_dml_affected_rows


def dates(first, last):
    return [
        bq.ScalarQueryParameter("start", "DATE", first),
        bq.ScalarQueryParameter("end", "DATE", last),
    ]


def merge(client, name, rows):
    spec = TABLES[name]
    if not rows:
        return 0
    keys = {tuple(r[k] for k in spec.keys) for r in rows}
    if len(keys) != len(rows) or any(set(r) - spec.fields.keys() for r in rows):
        raise ValueError(f"Duplicate keys or unknown fields in {name}")
    days = [r[spec.keys[0]] for r in rows]
    payload = json.dumps(rows, ensure_ascii=False, allow_nan=False)
    params = [
        *dates(min(days), max(days)),
        bq.ScalarQueryParameter("payload", "STRING", payload),
    ]
    _, changed = query(client, merge_sql(name), params)
    print("SAVED", name, "input", len(rows), "changed", changed)
    return changed
