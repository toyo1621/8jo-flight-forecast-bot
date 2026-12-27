-- One common forecast instant per call. Select the last snapshot even if the
-- new score is missing, so an older run never substitutes for this one.
WITH latest AS (
  SELECT arrival_date, island, leg, model_score,
    SAFE_CAST(JSON_VALUE(components, '$.weighted_v1_score') AS FLOAT64) AS weighted_score
  FROM `hachijo-flight-forecast.flight_forecast.ferry_analysis_predictions`
  WHERE arrival_date BETWEEN @start AND @end AND lead_days = 1
    AND island IN ('hachijo', 'miyake')
    AND DATE(captured_at, 'Asia/Tokyo') = DATE_SUB(arrival_date, INTERVAL 1 DAY)
    AND TIME(captured_at, 'Asia/Tokyo') < TIME '22:30:00'
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY arrival_date, island, leg ORDER BY captured_at DESC
  ) = 1
), paired AS (
  SELECT o.island, o.leg, DATE_TRUNC(o.arrival_date, MONTH) AS arrival_month,
    IF(o.cancelled, 1, 0) AS y,
    IF(p.model_score BETWEEN 0 AND 100 AND p.weighted_score BETWEEN 0 AND 100,
       1 - p.model_score / 100, NULL) AS ref_p,
    IF(p.model_score BETWEEN 0 AND 100 AND p.weighted_score BETWEEN 0 AND 100,
       1 - p.weighted_score / 100, NULL) AS new_p
  FROM `hachijo-flight-forecast.flight_forecast.ferry_analysis_outcomes` AS o
  LEFT JOIN latest AS p USING (arrival_date, island, leg)
  WHERE o.arrival_date BETWEEN @start AND @end AND o.cancelled IS NOT NULL
    AND (o.island = 'miyake' OR (o.island = 'hachijo' AND o.leg = 'am'))
)
SELECT island, leg, IF(island = 'hachijo', 'A', 'B') AS variant,
  COALESCE(FORMAT_DATE('%Y-%m', arrival_month), 'total') AS period,
  COUNT(*) AS confirmed_calls, COUNT(new_p) AS paired_calls,
  COUNTIF(new_p IS NOT NULL AND y = 1) AS cancellations,
  ROUND(AVG(POW(y - ref_p, 2)), 6) AS current_brier,
  ROUND(AVG(POW(y - new_p, 2)), 6) AS trial_brier,
  COUNTIF(y = 1 AND ref_p < 0.5) AS current_missed,
  COUNTIF(y = 1 AND new_p < 0.5) AS trial_missed,
  COUNTIF(y = 0 AND ref_p >= 0.5) AS current_false_alerts,
  COUNTIF(y = 0 AND new_p >= 0.5) AS trial_false_alerts,
  COUNTIF(y = 1 AND ref_p < 0.3) AS current_high_score_misses,
  COUNTIF(y = 1 AND new_p < 0.3) AS trial_high_score_misses
FROM paired
GROUP BY GROUPING SETS ((island, leg, arrival_month), (island, leg))
ORDER BY island, leg, period
