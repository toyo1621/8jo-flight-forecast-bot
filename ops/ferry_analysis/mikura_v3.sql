-- Compare the three Mikura noon estimates on the same archived forecasts.
WITH latest AS (
  SELECT arrival_date, captured_at, trial_version, base_risk, trial_risk
  FROM `hachijo-flight-forecast.flight_forecast.ferry_analysis_predictions`
  WHERE arrival_date BETWEEN @start AND @end
    AND island = 'mikura' AND leg = 'pm' AND lead_days = 1
    AND DATE(captured_at, 'Asia/Tokyo') = DATE_SUB(arrival_date, INTERVAL 1 DAY)
    AND TIME(captured_at, 'Asia/Tokyo') < TIME '22:30:00'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY arrival_date ORDER BY captured_at DESC) = 1
), waves AS (
  SELECT arrival_date, captured_at,
    MAX(IF(hour_jst = 6, wave_m, NULL)) AS morning_m,
    MAX(IF(hour_jst = 13, wave_m, NULL)) AS noon_m,
    MAX(IF(hour_jst = 6, wave_from_deg, NULL)) AS morning_deg,
    MAX(IF(hour_jst = 13, wave_from_deg, NULL)) AS noon_deg
  FROM `hachijo-flight-forecast.flight_forecast.ferry_analysis_sea`
  WHERE arrival_date BETWEEN @start AND @end
    AND lead_days = 1 AND point = '御蔵島' AND hour_jst IN (6, 13)
  GROUP BY arrival_date, captured_at
), estimates AS (
  SELECT arrival_date, p.base_risk, p.trial_risk AS v2_risk,
    IF(
      w.morning_m BETWEEN 0 AND 40 AND w.noon_m >= 0
      AND w.noon_m < 2.0 AND w.noon_m < w.morning_m
      AND w.morning_deg BETWEEN 0 AND 360 AND w.noon_deg BETWEEN 0 AND 360
      AND LEAST(ABS(w.noon_deg - w.morning_deg), 360 - ABS(w.noon_deg - w.morning_deg)) <= 15,
      (p.base_risk + p.trial_risk) / 2.0,
      p.trial_risk
    ) AS v3_risk
  FROM latest AS p
  LEFT JOIN waves AS w USING (arrival_date, captured_at)
  -- Keep the latest issue even if its trial is missing. Do not select a stale pair.
  WHERE p.trial_version = 'mikura_trial_v2'
    AND p.base_risk BETWEEN 0 AND 1 AND p.trial_risk BETWEEN p.base_risk AND 1
), actuals AS (
  SELECT arrival_date,
    MAX(IF(leg = 'pm', CAST(cancelled AS INT64), NULL)) AS y,
    COUNTIF(leg = 'am' AND cancelled) > 0 AS morning_cancelled
  FROM `hachijo-flight-forecast.flight_forecast.ferry_analysis_outcomes`
  WHERE arrival_date BETWEEN @start AND @end AND island = 'mikura'
  GROUP BY arrival_date
), compared AS (
  SELECT DATE_TRUNC(arrival_date, MONTH) AS arrival_month, cohort,
    a.y, e.base_risk, e.v2_risk, e.v3_risk
  FROM actuals AS a
  LEFT JOIN estimates AS e USING (arrival_date)
  CROSS JOIN UNNEST(['all_calls', 'morning_cancelled']) AS cohort
  WHERE a.y IS NOT NULL AND (cohort = 'all_calls' OR a.morning_cancelled)
)
SELECT
  cohort,
  COALESCE(FORMAT_DATE('%Y-%m', arrival_month), 'total') AS period,
  COUNT(*) AS confirmed_calls,
  COUNT(v3_risk) AS paired_calls,
  COUNTIF(y = 1 AND v3_risk IS NOT NULL) AS paired_cancellations,
  COUNTIF(v3_risk < v2_risk) AS reduced_risk,
  ROUND(AVG(POW(y - base_risk, 2)), 6) AS base_brier,
  ROUND(AVG(POW(y - v2_risk, 2)), 6) AS v2_brier,
  ROUND(AVG(POW(y - v3_risk, 2)), 6) AS v3_brier,
  COUNTIF(y = 1 AND base_risk < 0.5) AS base_missed,
  COUNTIF(y = 1 AND v2_risk < 0.5) AS v2_missed,
  COUNTIF(y = 1 AND v3_risk < 0.5) AS v3_missed,
  COUNTIF(y = 0 AND base_risk >= 0.5) AS base_false_alerts,
  COUNTIF(y = 0 AND v2_risk >= 0.5) AS v2_false_alerts,
  COUNTIF(y = 0 AND v3_risk >= 0.5) AS v3_false_alerts,
  COUNTIF(y = 1 AND v2_risk >= 0.5 AND v3_risk < 0.5) AS v3_new_misses,
  COUNTIF(y = 0 AND v2_risk >= 0.5 AND v3_risk < 0.5) AS v3_avoided_false_alerts
FROM compared
GROUP BY GROUPING SETS ((cohort, arrival_month), (cohort))
ORDER BY cohort, arrival_month
