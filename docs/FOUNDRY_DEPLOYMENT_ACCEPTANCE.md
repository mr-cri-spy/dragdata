# Foundry deployment and acceptance checklist

**Status: not started. No Foundry tenant is available, and nothing has been uploaded or deployed.** This checklist is for the owner and a Foundry administrator once a tenant and written approval exist. Tick a box only when its evidence is recorded in the final section.

## 0. Approvals and access (owner)

- [ ] Written approval to use a named Foundry enrollment (AIP Now or a developer tier). No paid subscription is bought without it.
- [ ] Project created with the `SYNTHETIC_ONLY` marking; reviewer group named.
- [ ] Permissions confirmed: Editor on the Project (datasets), Ontology Manager (object, link and action types), Workshop, and, if the calculation service is called, a Developer Console application.
- [ ] Confirmation that only synthetic or IRS-public data will be uploaded. Private taxpayer documents, values, identifiers and manifests stay out of Foundry.

## 1. Local gates on the release commit

Run from a clean checkout of the commit to deploy. Record the commit SHA.

```bash
pip install -e ".[dev]"
pytest -q
python -m dragdata.foundry_export --out /tmp/dragdata-foundry
python -m dragdata.foundry_preflight --dir /tmp/dragdata-foundry
diff -r /tmp/dragdata-foundry foundry/datasets      # must print nothing
```

- [ ] Tests pass and the preflight reports `READY_FOR_REVIEW` with zero errors. The three expected warnings are `declared_property_not_in_dataset` for `RuleVersion.formula`, `Dependency.properties_json` and `CalculationRun.properties_json`.
- [ ] The fresh export is byte-identical to `foundry/datasets/`.
- [ ] Row counts match the release export. For the current catalog they are:

| Dataset | Rows | Dataset | Rows |
|---|---:|---|---:|
| `objects_Calculation` | 42 | `objects_SourceDocument` | 12 |
| `objects_CalculationRun` | 46 | `objects_TaxCase` | 2 |
| `objects_Dependency` | 317 | `objects_TaxConcept` | 7 |
| `objects_Evidence` | 18 | `objects_TaxDocumentType` | 5 |
| `objects_OutputField` | 48 | `objects_TaxField` | 6 |
| `objects_ReconciliationResult` | 2 | `objects_TaxForm` | 8 |
| `objects_RuleParameter` | 6 | `objects_TaxRule` | 3 |
| `objects_RuleVersion` | 42 | `objects_TaxYear` | 2 |
| `links` | 317 | `calculation_runs_synthetic` | 46 |

## 2. Raw and clean datasets

- [ ] Upload the 18 CSV files (16 object datasets, `links.csv` and `calculation_runs_synthetic.csv`) and `ontology.json` to `dragdata/raw`; record each dataset's resource ID and transaction ID.
- [ ] Clean transform casts every column to its ontology type. Expected result: no nulls introduced by casting, because the preflight already parsed every typed cell.
- [ ] `source_publication_date` stays a string (`YYYY`, `YYYY-MM` or `YYYY-MM-DD`).
- [ ] Clean-layer checks reject `valid_to < valid_from`, `superseded_at <= system_recorded_at`, unknown `verification_status` values and duplicate primary keys, the same rules as the preflight and the SHACL shapes.
- [ ] Clean row counts equal the raw row counts in section 1.

## 3. Ontology

- [ ] 16 object types, each keyed on `version_id` with title `label`, backed by its clean dataset.
- [ ] 10 link types created from `links` with the declared direction: `CONTAINS_FIELD`, `MAPS_TO`, `DEPENDS_ON`, `CALCULATED_BY`, `GOVERNED_BY`, `VALID_FOR`, `DERIVED_FROM`, `SUPPORTED_BY`, `EVIDENCED_BY`, `RECONCILED_AGAINST`. Every link endpoint resolves to an object version key.
- [ ] The `Dependency` object type carries each arc's valid time, system time and provenance.
- [ ] Every object view and link traversal filters by valid-time coverage and the as-of instant, as documented in `docs/FOUNDRY_ARCHITECTURE.md`, not by the `tax_year` column.

## 4. Functions, actions and Workshop

- [ ] Functions `lineage`, `compareYears` and `resolvePrintedLine` return the same results as the repository API for the cases in section 5.
- [ ] Actions `recordRuleVersion`, `markEvidenceMissing`, `attachEvidence`, `approveCandidateMapping` and `runCalculations` are restricted to the reviewer group; `recordRuleVersion` appends a version and closes the old one.
- [ ] The 12 Workshop views in `ontology.json["workshopApp"]` open, and their permissions and navigation work.

## 5. End-to-end synthetic journey

Compare each Foundry answer with the repository API on the same commit.

- [ ] Downstream lineage of `src:w2:box1` for 2025 (`GET /v2/lineage/src:w2:box1?tax_year=2025`): 3 paths ending at `out:1040:taxable-income`. The longest runs `src:w2:box1 → calc:wages → out:1040:wages → calc:wages-1z → out:1040:wages-total → calc:total-income → out:1040:total-income → calc:agi → out:1040:agi → … → calc:taxable-income → out:1040:taxable-income`, with rule versions `wages@2025`, `wages-1z@2025`, `total-income@2025`, `agi@2025` and so on.
- [ ] Printed-line resolution: Form 1040 line 11 in 2024 and line 11a in 2025 resolve to the same logical field.
- [ ] Year comparison 2024 vs 2025 for `out:1040:agi` matches `GET /v2/compare/out:1040:agi?years=2024&years=2025&direction=upstream`.
- [ ] As-of selection: an as-of instant before `2026-12-11T12:00:00Z` shows no calculation rules (the API answers 422), rather than zeros.
- [ ] A `BLOCKED` calculation run shows its root-cause evidence (for example, the synthetic case with `src:evidence:state-local-taxes` dropped).

## 6. Evidence to record

- [ ] Release commit SHA, CI run URL and the local preflight report.
- [ ] Foundry Project path, dataset resource and transaction IDs, ontology version, function and action versions, Workshop app version.
- [ ] Screenshots of the section 5 journey, checked for personal data before sharing.
- [ ] Reviewer sign-off with name and date.

## 7. Rollback

- [ ] Before each change, note the previous dataset transaction and ontology version.
- [ ] Roll back by reverting the dataset transactions and restoring the previous ontology version, then rerun section 5.
- [ ] If anything other than synthetic or IRS-public data is found in the tenant, stop, delete the affected dataset transactions, notify the owner and treat it as a privacy incident.

Passing this checklist would show that the synthetic demonstrator deploys and behaves as specified. It would not show tax correctness, production security or suitability for real taxpayer data.
