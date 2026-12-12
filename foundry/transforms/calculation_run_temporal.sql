-- Foundry clean projection for objects_CalculationRun.
-- Source: raw objects_CalculationRun.csv generated from synthetic calculation runs.
-- The tax year defines legal applicability; system_recorded_at remains the
-- independent system-time axis. Never derive one from the other.
SELECT
  *,
  CAST(CONCAT(CAST(tax_year AS STRING), '-01-01') AS DATE) AS valid_from,
  CAST(CONCAT(CAST(tax_year AS STRING), '-12-31') AS DATE) AS valid_to,
  CAST(NULL AS TIMESTAMP) AS superseded_at
FROM objects_CalculationRun_raw
WHERE tax_year IS NOT NULL;
