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

- **Object datasets** (all 17 objects, including DependencyBinding): version_id, logical_id, label, tax_year, valid_from, valid_to, system_recorded_at, superseded_at, jurisdiction, source_reference, source_title, source_publication_date, confidence, verification_status, each declared typed property as its own column, and properties_json for additional properties.
- **links.csv**: link_row_id (binding key), link_version_id, link_logical_id, link_type, relationship, concrete source_object_type and target_object_type, exact source_version_id and target_version_id primary keys, source/target logical IDs, tax_year, rule_version, conditional, condition, temporal fields, provenance and properties_json.
- **objects_DependencyBinding.csv**: one row per resolved arc-version/source-version/target-version binding (835 in the current export), with the stable binding key, relationship metadata, temporal/provenance fields and 24 type-specific nullable FK properties. Each row populates only its exact source-type and target-type foreign-key property.
- **native_link_backings/**: 34 pair-specific validation projections containing the relevant typed endpoint FK columns. Their combined membership must match links.csv exactly; they are not separate Ontology object types or the backing datasource.
- **objects_CalculationRun.csv**: includes version_id, logical_id, label, tax_year, valid_from, valid_to, system_recorded_at (the export's knowledge instant or the --as-of value), superseded_at, run fields and reproducibility_hash.
- **calculation_runs_synthetic.csv**: raw run records with case_id and as_of.

Casting types does not create missing columns: anything listed in the ontology but absent above must be derived by a transform or left null. The preflight lists these as `declared_property_not_in_dataset` warnings; the current export has none (`RuleVersion.formula`, `Dependency.properties_json` and `CalculationRun.properties_json` are now exported).

`source_publication_date` is a `string` in every object type, as in the SHACL shape (`xsd:string`) and the OKF schema. IRS sources give a year (`2025`), a month (`2024-12`) or a day (`2024-12-16`); keeping the text avoids inventing a day. The preflight checks that each value has one of those three forms.

Primary key = `version_id` (for example `param:salt-limit@2025`). It is immutable. The logical id is a separate property.

**Year views select by valid-time coverage, not by the `tax_year` column.** Shared rows (for example a W-2 box 1 field valid from 2024 with no end) have an empty `tax_year`, so a `tax_year = Y` filter would drop them. Every Workshop view, for objects and links alike, uses:

```
valid_from <= date(Y,1,1) AND (valid_to IS NULL OR valid_to >= date(Y,12,31))
AND system_recorded_at <= as_of AND (superseded_at IS NULL OR as_of < superseded_at)
```

This is the same rule as `TemporalKnowledgeGraph.snapshot()`, and gives append-only history inside Foundry without needing time-travel on the dataset itself.

Foundry supports **object-backed link types** using an intermediary object to store relationship metadata and expose it in Object Explorer, Vertex and Workshop. DragData's offline adapter now emits 835 immutable DependencyBinding objects, one per resolved arc-version/source-version/target-version triple. The plan declares 24 type-specific FK properties on the intermediary, 16 source-side and 8 target-side many-to-one side-link proposals, and 34 concrete object-backed link definitions. The 34 files under native_link_backings/ are validation projections; the single backing object dataset is objects_DependencyBinding.csv. No object-backed link has yet been configured or exercised in a Foundry tenant. See the native-readiness plan and the SuperRepo bootstrap sequence.

## Pipeline

1. **Raw.** Upload the 17 root object CSVs plus links.csv and calculation_runs_synthetic.csv (19 root CSVs) and ontology.json plus native_ontology_plan.json to a Project folder dragdata/raw. Keep the 34 native_link_backings/ CSVs as separate validation extracts; they are not additional Ontology object types or backing-object datasources.
2. **Clean** (Pipeline Builder or a Python transform). Cast the exported columns listed above; derive any ontology property that is not exported; check valid_to >= valid_from; reject rows whose verification_status is not in the allowed set. These are the same constraints as the SHACL shapes.
3. **Ontology.** Back all 17 object types, including the internal DependencyBinding intermediary, with their clean datasets. Key each type on version_id and title it on label. Create the 24 many-to-one endpoint-to-intermediary side links and the 34 object-backed relationships from native_ontology_plan.json.
4. **Functions.** These can be TypeScript Functions on Objects or an external service via OSDK.
   - lineage(logicalId, taxYear, direction, asOf).
   - compareYears(logicalId, years): returns arc_added, arc_removed, rule_changed, layout_changed, unchanged and node_property_changed.
   - resolvePrintedLine(form, line, year).
   - runCase remains the deterministic engine entry point; the reference implementation is the Python service.
5. **Actions.** Use the action-by-action permissions, submission criteria, role separation and negative tests in FOUNDRY_ACTION_GOVERNANCE.md. The manifest's role names are policy intents only until tenant groups and action permissions are configured.
6. **Workshop.** Implement the 12 views listed in the manifest and acceptance-test them against FOUNDRY_WORKSHOP_ACCEPTANCE.md. The manifest is a view plan, not a deployed app.

## Integration boundary (OSDK)

The deterministic Python tax engine remains the single implementation of calculations. The OSDK contract separates a user-permission reviewer client from an optional restricted backend service client and specifies resource/operation restrictions, typed request/response contracts, idempotency, timeout/retry behavior and audit requirements. No Developer Console application, OAuth client or generated OSDK exists yet. See FOUNDRY_OSDK_APPLICATION_CONTRACT.md.

## Security

- Mark the Foundry Project SYNTHETIC_ONLY.
- Configure Workshop module roles, object/property permissions, action permissions and function permissions separately. A hidden UI control is not an authorization boundary.
- Enforce group membership, action submission criteria and rule-editor/approver separation of duties in the tenant. See FOUNDRY_ACTION_GOVERNANCE.md.
- No real taxpayer documents, values, names, SSNs, addresses or account identifiers are allowed in Foundry. Private reconciliation runs locally; only approved status metadata may cross the boundary.

## Deploy steps (once a tenant exists)

```bash
pip install -e ".[dev]"
pytest -q
python -m dragdata.foundry_export --out /tmp/dragdata-foundry
python -m dragdata.foundry_preflight --dir /tmp/dragdata-foundry
diff -r /tmp/dragdata-foundry foundry/datasets
```

Then follow the dataset-backed Ontology import and SuperRepo steps in FOUNDRY_SUPERREPO_BOOTSTRAP.md. Configure object-backed relationships from native_ontology_plan.json, actions from FOUNDRY_ACTION_GOVERNANCE.md, OSDK resources from FOUNDRY_OSDK_APPLICATION_CONTRACT.md and the 12 Workshop views from FOUNDRY_WORKSHOP_ACCEPTANCE.md. Record tenant build, approvals, dataset transactions, application resources and rollback evidence in foundry/deployment/deployment_record.template.json.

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
