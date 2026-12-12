# Foundry synthetic backing datasets — implementation note

This branch adds seven ontology backing datasets through `src/dragdata/foundry_export.py`. The exporter rebuilds all declared object datasets from the in-memory catalog plus deterministic synthetic/public seed rows. The examples contain no private tax-package values, source PDFs, names, account identifiers, or private reconciliation outcomes.

The `ReconciliationResult` seed rows are deliberately `NOT_RUN` / `not_evaluated`; they are schema examples, not claims that any tax reconciliation was performed.

## CalculationRun temporal projection

The exporter writes `valid_from = YYYY-01-01`, `valid_to = YYYY-12-31`, and blank `superseded_at`, derived from `tax_year`. `system_recorded_at` remains the independent system-time instant. The SQL example is a proposed Foundry clean-dataset projection; it is not deployed.

## Reproducibility and remaining review

The exporter performs a full rebuild and removes stale `objects_*.csv` files. The supplemental exporter now defines the same 12 IRS-public source-document identities present in the checked-in seed CSV. The checked-in files still need a full exporter regeneration and byte-level diff review in a full checkout; matching row counts alone do not prove that every generated value is current. Do not hand-edit or infer generated rows.

Preflight checks ontology backing coverage, required schema, non-empty datasets, primary-key uniqueness and presence, title presence, required temporal values and intervals, allowed verification statuses, link types, and link endpoints. `READY_FOR_REVIEW` is not a Foundry deployment or a tax-correctness certification.

This PR remains a draft and does not close issue #4. Full export regeneration, end-to-end reviewer traversal, CI, human review, and tenant authorization remain required. No Foundry tenant or deployment is available.
