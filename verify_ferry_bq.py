"""One-time GoogleSQL comparison of monthly, pre-departure backtest totals.

Inputs are monthly sufficient statistics, never passenger-level data or raw
forecasts. The PM matched subset is separate from the all-island comparison.
Wave forecasts via Open-Meteo (ECMWF). Calls from Tokyo Islands voyage records.
Arrival dates in JST, April 14 to Dec 20 2026 (Hachijo through Dec 19).
"""

import csv
import json

from google.cloud import bigquery

SQL = """
WITH monthly AS (
  SELECT JSON_VALUE(row_json, '$.month') AS ym,
         JSON_VALUE(row_json, '$.sample') AS sample,
         JSON_VALUE(row_json, '$.model') AS model,
         CAST(JSON_VALUE(row_json, '$.n') AS INT64) AS n,
         CAST(JSON_VALUE(row_json, '$.cancelled') AS INT64) AS cancelled,
         CAST(JSON_VALUE(row_json, '$.missed') AS INT64) AS missed,
         CAST(JSON_VALUE(row_json, '$.false_alerts') AS INT64) AS false_alerts,
         CAST(JSON_VALUE(row_json, '$.sum_p2') AS NUMERIC) AS p_squared,
         CAST(JSON_VALUE(row_json, '$.sum_p_cancelled') AS NUMERIC) AS py
  FROM UNNEST(JSON_QUERY_ARRAY(@stats)) AS row_json
), totals AS (
  SELECT window_id, sector, model, SUM(n) AS n, SUM(cancelled) AS cancelled,
         SUM(missed) AS missed, SUM(false_alerts) AS false_alerts,
         SUM(p_squared - 2*py + cancelled) AS squared_error
  FROM monthly
  CROSS JOIN UNNEST(IF(sample = 'mikura_pm_paired',
              ['all', IF(ym < '2026-11', 'apr_oct', 'nov_dec')], ['all'])) AS window_id
  CROSS JOIN UNNEST(IF(sample IN ('mikura_pm_paired', 'hachijo_am'),
              [sample], [sample, SPLIT(sample, '_')[OFFSET(0)]])) AS sector
  GROUP BY window_id, sector, model
)
SELECT window_id, sector, model, n, cancelled, missed, false_alerts,
       ROUND(SAFE_DIVIDE(squared_error,n), 6) AS brier,
       ROUND(1-SAFE_DIVIDE(missed+false_alerts,n), 6) AS accuracy,
       ROUND(1-SAFE_DIVIDE(missed,cancelled), 6) AS recall,
       ROUND(SAFE_DIVIDE(squared_error,n)-SAFE_DIVIDE(cancelled,n)*(
              1-SAFE_DIVIDE(cancelled,n)), 6) AS delta_from_sample_mean
FROM totals ORDER BY sector, window_id, model
"""


def main():
    with open("ferry_monthly.csv", encoding="utf-8") as source:
        stats = list(csv.DictReader(source))
    if len({(r["month"], r["sample"], r["model"]) for r in stats}) != len(stats):
        raise ValueError("Duplicate model month")
    client = bigquery.Client(
        project="hachijo-flight-forecast", location="asia-northeast1"
    )
    config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("stats", "STRING", json.dumps(stats))
        ],
        maximum_bytes_billed=10 * 1024 * 1024,
        use_query_cache=False,
        labels={"purpose": "ferry-analysis"},
    )
    job = client.query(SQL, job_config=config)
    rows = [dict(row.items()) for row in job.result(timeout=120)]
    print(
        "BIGQUERY_FERRY",
        job.state,
        len(rows),
        "rows",
        job.total_bytes_processed,
        "bytes processed",
        job.total_bytes_billed,
        "bytes billed",
    )
    for row in rows:
        print("FERRY_METRICS", json.dumps(row, default=str))


if __name__ == "__main__":
    main()
