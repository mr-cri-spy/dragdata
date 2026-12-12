# Foundry synthetic backing datasets — implementation note

PR #8 merged the supplemental backing datasets and CalculationRun temporal projection into `main`. The exporter rebuilds generated object datasets from the in-memory catalog plus deterministic synthetic/public seed rows. The examples contain no private tax-package values, source PDFs, names, account identifiers, or private reconciliation outcomes.

The `ReconciliationResult` seed rows are deliberately `NOT_RUN` / `not_evaluated`; they are schema examples, not claims that any tax reconciliation was performed.

## CalculationRun temporal projection

The exporter writes `valid_from = YYYY-01-01`, `valid_to = YYYY-12-31`, and blank `superseded_at`, derived from `tax_year`. `system_recorded_at` remains the independent system-time instant. The SQL example is a proposed Foundry clean-dataset projection; it is not deployed.

## Reproducibility and validation

The exporter performs a full rebuild and removes stale `objects_*.csv` files. The supplemental exporter defines the IRS-public source-document identities represented in the checked-in generated datasets. A regression test compares generated object CSV filenames and contents with the checked-in files, excluding `objects_CalculationRun.csv` because its execution timestamp is dynamic.

Preflight checks ontology backing coverage, required schema, non-empty datasets, primary-key uniqueness and presence, title presence, required temporal values and intervals, allowed verification statuses, link types, and link endpoints. The configured GitHub Actions workflow regenerated the synthetic export and ran preflight successfully on merge commit `876ee09954c3a0d7817d4020f6b5b42be1407e0e`. See [workflow run #49011818149](https://github.com/mr-cri-spy/dragdata/actions/runs/49011818149).

A successful preflight or `READY_FOR_REVIEW` status is not a Foundry deployment, tax-correctness certification, or approval to process private taxpayer data.

## Remaining boundary

PR #8 is merged and issue #4 is closed. No Foundry tenant or deployment is available to this project. Live dataset ingestion, typed clean datasets, ontology object/link configuration, functions/actions, Workshop views, and the complete reviewer journey remain unverified. Continue to use synthetic or IRS-public data only unless explicit authorization is obtained.
