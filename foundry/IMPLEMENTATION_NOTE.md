# Foundry synthetic backing datasets — implementation note

This branch adds the seven missing ontology backing CSVs using synthetic case metadata and IRS-public references only. It contains no private tax package values, source PDFs, names, account identifiers, or private reconciliation outcomes.

The ReconciliationResult seed rows are deliberately `NOT_RUN` / `not_evaluated`; they are schema examples, not claims that any tax reconciliation was performed.

## CalculationRun temporal projection

The committed `objects_CalculationRun.csv` projection now contains:
- `valid_from = YYYY-01-01`
- `valid_to = YYYY-12-31`
- `superseded_at = NULL`

These fields are derived from each row's `tax_year`. `system_recorded_at` is retained as the independent system-time instant. The accompanying SQL example is intended for a Foundry clean dataset if the raw run dataset is uploaded under the stated name.

## Important remaining integration work

The repository exporter currently performs a full rebuild and removes stale `objects_*.csv` files. The seven new CSVs in this branch therefore need to be wired into `src/dragdata/foundry_export.py` before a future exporter rebuild can be considered reproducible. This PR is a draft and does not close issue #4. Export preflight, exporter regeneration, CI, and human review remain required. No Foundry tenant or deployment is available.
