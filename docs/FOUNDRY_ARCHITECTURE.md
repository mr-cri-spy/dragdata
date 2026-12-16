# Palantir Foundry Architecture

## Status: offline adapter + native integration contracts. **Not deployed.**

No Foundry tenant is available to this project. The only Palantir item in the project mailbox is an *AIP Now* access request confirmation (26 Nov 2026), and it is still pending. Nothing here was run in Foundry, and no local graph is presented as a deployed Foundry ontology.

**What is needed to deploy:** a Foundry enrollment, either AIP Now or a developer tier, with:
1. permission to create a Project and upload datasets (Editor on a Project),
2. Ontology Manager access to create object types, link types and action types in an ontology,
3. Workshop access,
4. optionally, a Developer Console application for an OSDK client (third-party app token, OAuth client credentials).

No subscription has been purchased. That needs approval.

The checked-in `ontology.json` is a DragData manifest, not a directly deployable Foundry Ontology definition. In particular, logical endpoint unions and wildcards must be expanded to concrete native link types, and action-role intent must be translated into tenant permissions/submission criteria. The detailed gap-closure plan is [FOUNDRY_NATIVE_READINESS_2026-12-16.md](FOUNDRY_NATIVE_READINESS_2026-12-16.md). See also the [action governance](FOUNDRY_ACTION_GOVERNANCE.md), [OSDK contract](FOUNDRY_OSDK_APPLICATION_CONTRACT.md), [Workshop acceptance](FOUNDRY_WORKSHOP_ACCEPTANCE.md) and [SuperRepo bootstrap](FOUNDRY_SUPERREPO_BOOTSTRAP.md) documents.

> **2026-12-13 correction:** the committed `foundry/datasets/ontology.json` had fallen behind the source specification, so preflight on the committed folder returned `BLOCKED` (39 `invalid_verification_status` errors) while CI, which validates a fresh export, stayed green. The folder is regenerated and a test now checks it.

## Current offline adapter status (16 December 2026)

The native relationship adapter is now merged. The export includes 17 object datasets, 835 DependencyBinding rows, 24 type-specific endpoint FK properties, 34 concrete endpoint-type pairs and 34 pair-specific validation projections. These remain local build/validation artifacts; no Foundry tenant has been configured or accepted. The new governance, OSDK, Workshop and SuperRepo documents specify the next tenant work.

## What is ready

| Artifact | Location | Produced by |
|---|---|---|
| Ontology manifest: 17 object types (16 tax-domain types plus internal DependencyBinding), 10 logical link types expanded into 34 concrete pairs, 5 actions with typed parameters and roles, 4 functions, 12 Workshop views | `src/dragdata/foundry/ontology.json` (`GET /v2/foundry/ontology`) | hand-authored, tested |
| Backing datasets (generated): all 17 ontology-declared object datasets, `objects_Dependency.csv`, `objects_CalculationRun.csv`, `links.csv`, plus raw `calculation_runs_synthetic.csv` | `foundry/datasets/` | `python -m dragdata.foundry_export --out foundry/datasets` (full rebuild each run; checked-in generated object CSV parity is covered by tests) |
| Supplemental backing datasets added for `TaxCase`, `TaxForm`, `TaxDocumentType`, `SourceDocument`, `TaxConcept`, `ReconciliationResult` and `TaxRule` | `foundry/datasets/objects_*.csv` | deterministic synthetic/public seed rows in the exporter; `ReconciliationResult` rows remain `NOT_RUN` / `not_evaluated` examples |

All exported rows are **synthetic or IRS-public**. Real-package reconciliation stays local; at most its `ReconciliationResult` statuses (check id + PASS/REVIEW) could be imported.

## Data model mapping

```
TaxDocumentType ─CONTAINS_FIELD─▶ TaxField ─DEPENDS_ON─▶ Calculation ─CALCULATED_BY─▶ OutputField
                                    │                       │                          │
                                 MAPS_TO               GOVERNED_BY                  MAPS_TO
                                    ▼                       ▼                          ▼
                                OutputField          TaxRule / RuleVersion        OutputField
Evidence ─DEPENDS_ON─▶ Calculation        everything ─VALID_FOR─▶ TaxYear
CalculationRun ─DERIVED_FROM─▶ SourceDocument;  ─SUPPORTED_BY─▶ Evidence ─EVIDENCED_BY─▶ SourceDocument
(document instances relate to fields only through Evidence; CONTAINS_FIELD is a form-type relationship)
ReconciliationResult ─RECONCILED_AGAINST─▶ OutputField
```

Columns actually exported:

- **Object datasets** (`objects_*.csv` from the catalog, and `objects_Dependency.csv`): `version_id`, `logical_id`, `label`, `tax_year`, `valid_from`, `valid_to`, `system_recorded_at`, `superseded_at`, `jurisdiction`, `source_reference`, `source_title`, `source_publication_date`, `confidence`, `verification_status`, the declared typed properties as their own columns (for example `printed_line`, `form`, `formula`, `parameter_value`), and `properties_json` for anything else.
- **`links.csv`**: `link_row_id` (key), `link_version_id`, `link_logical_id`, `link_type`, `source_version_id` and `target_version_id` (object primary keys, resolved by valid-time overlap and system time), `source_logical_id` and `target_logical_id` (kept for lineage), `tax_year`, `rule_version`, `conditional`, `condition`, `valid_from`, `valid_to`, `system_recorded_at`, `superseded_at`, `source_reference`, `source_publication_date`, `jurisdiction`, `confidence`, `verification_status`, `properties_json`.
- **`objects_CalculationRun.csv`**: includes `version_id`, `logical_id`, `label`, `tax_year`, `valid_from`, `valid_to`, `system_recorded_at` (the single `as_of` instant of the export: the catalog's knowledge instant, or the `--as-of` value), `superseded_at`, run fields (`calc_id`, `formula`, `inputs`, `value`, `status`, `blocked_by`, ...) and `reproducibility_hash`. The exporter projects valid-time bounds from `tax_year`; this is generated export behavior, not a deployed Foundry transform.
- **`calculation_runs_synthetic.csv`**: the raw run records with `case_id` and `as_of`.

Casting types does not create missing columns: anything listed in the ontology but absent above must be derived by a transform or left null. The preflight lists these as `declared_property_not_in_dataset` warnings; the current export has none (`RuleVersion.formula`, `Dependency.properties_json` and `CalculationRun.properties_json` are now exported).

`source_publication_date` is a `string` in every object type, as in the SHACL shape (`xsd:string`) and the OKF schema. IRS sources give a year (`2025`), a month (`2024-12`) or a day (`2024-12-16`); keeping the text avoids inventing a day. The preflight checks that each value has one of those three forms.

Primary key = `version_id` (for example `param:salt-limit@2025`). It is immutable. The logical id is a separate property.

**Year views select by valid-time coverage, not by the `tax_year` column.** Shared rows (for example a W-2 box 1 field valid from 2024 with no end) have an empty `tax_year`, so a `tax_year = Y` filter would drop them. Every Workshop view, for objects and links alike, uses:

```
valid_from <= date(Y,1,1) AND (valid_to IS NULL OR valid_to >= date(Y,12,31))
AND system_recorded_at <= as_of AND (superseded_at IS NULL OR as_of < superseded_at)
```

This is the same rule as `TemporalKnowledgeGraph.snapshot()`, and gives append-only history inside Foundry without needing time-travel on the dataset itself.

Foundry supports both ordinary foreign-key/join-table links and **object-backed link types**. Object-backed links use an intermediary object to store metadata about the relationship and can expose that metadata in Object Explorer, Vertex and Workshop. DragData already exports `objects_Dependency.csv` and `links.csv`, but this is not yet a tenant-validated object-backed relationship: `objects_Dependency.csv` has one row per arc version with logical endpoint IDs, while exact endpoint-version pairs are in `links.csv`. The native adapter now exports a version-resolved DependencyBinding object per arc-version/source-version/target-version combination (one row per arc-version/source-version/target-version) with exact foreign keys, then configure the projection as the backing object and create the two endpoint-to-backing-object links required by Foundry. Keep `links.csv` as a generic join-table fallback and parity check. This pattern must be validated in a real tenant before claiming native object-backed temporal links. See [the Foundry native-readiness plan](FOUNDRY_NATIVE_READINESS_2026-12-16.md).

## Pipeline

1. **Raw.** Upload `foundry/datasets/*.csv` (synthetic) to a Project folder `dragdata/raw`.
2. **Clean** (Pipeline Builder or a Python transform). Cast the exported columns listed above; derive any ontology property that is not exported; check `valid_to >= valid_from`; reject rows whose `verification_status` is not in the allowed set. These are the same constraints as the SHACL shapes.
3. **Ontology.** Back all 17 object types, including the internal DependencyBinding intermediary, with their clean datasets, key it on `version_id`, and create the link types from `Dependency`.
4. **Functions.** These can be TypeScript Functions on Objects or an external service via OSDK.
   - `lineage(logicalId, taxYear, direction, asOf)`.
   - `compareYears(logicalId, years)`: returns `arc_added`, `arc_removed`, `rule_changed`, `layout_changed`, `unchanged` and `node_property_changed`.
   - `resolvePrintedLine(form, line, year)`.
   - The reference implementation is `temporal_kg.lineage` / `compare_years`.
5. **Actions** (each with typed parameters, submission criteria and a required role in `ontology.json`):
   - `recordRuleVersion` (`dragdata-rule-editor`) appends a candidate version and closes the old one.
   - `approveCandidateMapping` (`dragdata-rule-approver`) appends a verified copy of a candidate with the reviewer's citation and supersedes the candidate. Separation of duties: the two rule actions need different roles, and nobody approves a version they recorded.
   - `attachEvidence` (`dragdata-preparer`) links a synthetic `SourceDocument` to an `Evidence` item (`EVIDENCED_BY`).
   - `markEvidenceMissing` and `runCalculations` (`dragdata-preparer`) call the `runCase` function and write new `CalculationRun` objects; nothing is edited.
   - `dragdata-viewer` reads everything and submits nothing.
   The preflight rejects an action whose object type, parameter property or type, function, link type or role is not declared, and a separation-of-duties pair that shares a role. These are checks on the specification; no action has run in a tenant.
6. **Workshop app "DragData Tax Graph Explorer", 12 views:**
   1. Case overview
   2. Document inventory
   3. Field lineage (Vertex graph)
   4. Upstream/downstream trace
   5. Year-over-year compare
   6. Rule register
   7. Calculation runs + blocked chain
   8. Missing-evidence queue
   9. Reconciliation results
   10. Printed-line resolver
   11. Provenance panel
   12. As-of time travel

## Integration boundary (OSDK)

The calculation engine stays in this repository and is exposed as a service. Foundry calls it through a function-backed action with the case's object set, and writes back `CalculationRun` objects. This keeps the tested Python engine as the single implementation, rather than porting tax logic into Foundry Functions.

## Security

- Marking `SYNTHETIC_ONLY` on the Project.
- No real taxpayer documents, values, names, SSNs, addresses or accounts are allowed in Foundry. Uploading any of them needs explicit approval.
- Private reconciliation runs locally. Only check ids and statuses may cross the boundary.

## Deploy steps (once a tenant exists)

```
pip install -e .
python -m dragdata.foundry_export --out foundry/datasets
# In Foundry: create an approved synthetic-only Project; upload foundry/datasets/*.csv; build and validate clean datasets
# Generate/deploy concrete Ontology-as-code definitions (or configure them in Ontology Manager from the native adapter plan)
# Configure object-backed relationships, action permissions/submission criteria and OSDK resources in the tenant
# Workshop: implement and acceptance-test the 12 proposed views; the manifest is a view plan, not a deployed app
# Follow docs/FOUNDRY_NATIVE_READINESS_2026-12-16.md
```


## Reproducible export

The calculation runs are evaluated at the catalog's **knowledge instant**: the latest system-recorded or superseded time of any node or arc version (currently `2026-12-15T11:27:28+00:00`), not the wall clock. The same catalog therefore always produces the same files, and `tests/test_foundry_export_reproducible.py` checks that two exports, and the checked-in `foundry/datasets/` folder, are identical byte for byte. CSV files use RFC 4180 CRLF line endings; `.gitattributes` marks them `-text` so git does not rewrite them on commit. To evaluate the runs at another knowledge time:

```bash
python -m dragdata.foundry_export --out /tmp/export --as-of 2027-01-01T00:00:00Z
```

`--as-of` must include a timezone; it changes only `calculation_runs_synthetic.csv` and `objects_CalculationRun.csv`.

## Export preflight gate

Before any dataset is uploaded, regenerate the synthetic export and run the fail-closed validator:

```bash
python -m dragdata.foundry_export --out foundry/datasets
python -m dragdata.foundry_preflight --dir foundry/datasets
```

The validator compares every ontology-declared object type with its backing CSV, checks primary/title and temporal columns, duplicate object keys, temporal intervals, link schema, link-type declarations and endpoint resolution. It also checks:

- **typed columns:** every non-empty cell parses as its declared ontology type (`integer`, `double`, `decimal`, `date`, timezone-aware `timestamp`, `boolean`);
- **publication dates:** `source_publication_date` is `YYYY`, `YYYY-MM` or a real `YYYY-MM-DD` date;
- **system time:** `superseded_at`, when set, is later than `system_recorded_at`, for objects and links;
- **link direction:** each link's source belongs to one of the link type's declared `from` object types and its target to a `to` type, so a reversed edge is rejected;
- **link valid time:** link `valid_from`/`valid_to` parse and are ordered.

Its report contains only error codes, object/dataset names, column names, row positions and aggregate counts; it does not echo row values.

The merged export now includes the supplemental backing datasets and CalculationRun valid-time projection. The configured CI workflow regenerates the synthetic export and runs the fail-closed preflight on the merge commit; the verified push workflow completed successfully. This confirms the repository's configured structural checks only. Re-run the exporter and preflight from a clean checkout before any upload, inspect the sanitized report, and independently verify the generated artifacts. `READY_FOR_REVIEW` is not a Foundry deployment or tax-correctness certification. Issue #4 is closed, but live tenant validation, object/link configuration, functions/actions, Workshop implementation and reviewer acceptance remain unverified.
