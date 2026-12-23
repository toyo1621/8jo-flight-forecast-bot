-- Tokyo local arrival days. Compare the last forecasts of each lead, before departure.
WITH chosen AS (
  SELECT *
  FROM `hachijo-flight-forecast.flight_forecast.ferry_analysis_predictions`
  WHERE arrival_date BETWEEN @start AND @end
    AND captured_at < TIMESTAMP(DATETIME(DATE_SUB(arrival_date, INTERVAL 1 DAY), TIME '22:30:00'), 'Asia/Tokyo')
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY arrival_date, island, leg, lead_days ORDER BY captured_at DESC
  ) = 1
), matched AS (
  SELECT p.*, CAST(o.cancelled AS INT64) AS y, s.wave_m, s.wave_from_deg, s.period_s,
         s.pressure_hpa, o.port, s.swell_m, s.current_mps
  FROM chosen AS p
  JOIN `hachijo-flight-forecast.flight_forecast.ferry_analysis_outcomes` AS o
    USING (arrival_date, island, leg)
  JOIN `hachijo-flight-forecast.flight_forecast.ferry_analysis_sea` AS s
    USING (arrival_date, captured_at, hour_jst)
  WHERE o.arrival_date BETWEEN @start AND @end AND s.arrival_date BETWEEN @start AND @end
    AND p.base_risk IS NOT NULL AND o.cancelled IS NOT NULL
), grouped AS (
  SELECT island, leg, lead_days, trial_version, y, base_risk, trial_risk, prior_risk,
    CASE @group_by
      WHEN 'season' THEN ['winter','spring','summer','autumn'][OFFSET(DIV(MOD(EXTRACT(MONTH FROM arrival_date), 12), 3))]
      WHEN 'wave' THEN IF(wave_from_deg IS NULL, 'unknown',
          ['N','NE','E','SE','S','SW','W','NW'][OFFSET(MOD(CAST(FLOOR((wave_from_deg+22.5)/45) AS INT64),8))])
      ELSE 'all' END AS stratum
  FROM matched
)
SELECT island, leg, lead_days, stratum, trial_version, COUNT(*) AS calls,
  SUM(y) AS cancellations, ROUND(AVG(POW(y-base_risk,2)),6) AS brier,
  COUNTIF(y=1 AND base_risk<0.5) AS missed, COUNTIF(y=0 AND base_risk>=0.5) AS false_alerts,
  COUNT(trial_risk) AS paired,
  ROUND(AVG(IF(trial_risk IS NOT NULL, POW(y-base_risk,2), NULL)),6) AS paired_brier,
  ROUND(AVG(POW(y-trial_risk,2)),6) AS trial_brier,
  COUNTIF(trial_risk IS NOT NULL AND y=1 AND base_risk<0.5) AS paired_missed,
  COUNTIF(trial_risk IS NOT NULL AND y=0 AND base_risk>=0.5) AS paired_false_alerts,
  COUNTIF(y=1 AND trial_risk<0.5) AS trial_missed,
  COUNTIF(y=0 AND trial_risk>=0.5) AS trial_false_alerts,
  COUNT(prior_risk) AS prior_count, ROUND(AVG(POW(y-prior_risk,2)),6) AS prior_brier
FROM grouped
GROUP BY island, leg, lead_days, stratum, trial_version
ORDER BY island, leg, lead_days, stratum, trial_version
