# Foundry deployment and acceptance checklist

**Status: not started. No Foundry tenant is available, and nothing has been uploaded or deployed.** This checklist is for the owner and a Foundry administrator once a tenant and written approval exist. Tick a box only when its evidence is recorded in the final section.

## Related design contracts

Use these documents when configuring the tenant:
- [SuperRepo bootstrap](FOUNDRY_SUPERREPO_BOOTSTRAP.md)
- [Action governance and separation-of-duties tests](FOUNDRY_ACTION_GOVERNANCE.md)
- [OSDK and OAuth application contract](FOUNDRY_OSDK_APPLICATION_CONTRACT.md)
- [12-view Workshop acceptance](FOUNDRY_WORKSHOP_ACCEPTANCE.md)

The blank [deployment evidence template](../foundry/deployment/deployment_record.template.json) is a record structure, not evidence that a deployment has happened.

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

- [ ] Tests pass and the preflight reports `READY_FOR_REVIEW` with zero errors and zero warnings. The preflight also checks every action's object type, parameters, function or link type, required role and the separation of duties declared in `ontology.json`.
- [ ] The fresh export is byte-identical to `foundry/datasets/`.
- [ ] Row counts match the release export. For the current catalog they are (`tests/test_foundry_docs_current.py` keeps this table equal to the committed export):

| Dataset | Rows | Dataset | Rows |
|---|---:|---|---:|
| `objects_Calculation` | 107 | `objects_CalculationRun` | 111 |
| `objects_Dependency` | 835 | `objects_DependencyBinding` | 835 |
| `objects_Evidence` | 63 | `objects_OutputField` | 113 |
| `objects_ReconciliationResult` | 2 | `objects_RuleParameter` | 14 |
| `objects_RuleVersion` | 107 | `objects_SourceDocument` | 12 |
| `objects_TaxCase` | 2 | `objects_TaxConcept` | 7 |
| `objects_TaxDocumentType` | 5 | `objects_TaxField` | 7 |
| `objects_TaxForm` | 8 | `objects_TaxRule` | 3 |
| `objects_TaxYear` | 2 | `links` | 835 |
| `calculation_runs_synthetic` | 111 |  |  |
## 2. Raw and clean datasets

- [ ] Upload the 19 root CSV datasets (17 object datasets, `links.csv` and `calculation_runs_synthetic.csv`) plus `ontology.json` and `native_ontology_plan.json` to `dragdata/raw`; record each dataset's resource ID and transaction ID. The plan is a local integration contract, not a deployable Ontology definition.
- [ ] Keep the 34 `native_link_backings/` pair-projection CSVs as supplementary validation artifacts (or place them in a separate validation staging path). They are not extra Ontology object types and are not the datasource configured as the object-backed link.
- [ ] Clean transforms cast the 17 root object datasets to their declared ontology property types. The 34 pair-projection CSVs are checked separately against `links.csv` and the typed `DependencyBinding` FK properties; they are not separate object-type datasets.
- [ ] `source_publication_date` stays a string (`YYYY`, `YYYY-MM` or `YYYY-MM-DD`).
- [ ] Clean-layer checks reject `valid_to < valid_from`, `superseded_at <= system_recorded_at`, unknown `verification_status` values and duplicate primary keys, the same rules as the preflight and the SHACL shapes.
- [ ] Clean row counts equal the 19 root-dataset counts in section 1. The 34 pair-specific projection CSVs contain 835 rows in total and must match `links.csv` exactly, as checked by the local preflight; do not count them as additional graph edges.

## 3. Ontology

- [ ] 17 object types, each keyed on `version_id` with title `label`, backed by its clean dataset: the 16 tax-domain types plus the internal `DependencyBinding` relationship-backing type. `DependencyBinding` is an implementation object, not a new tax-domain concept.
- [ ] Expand the 10 logical relationship types (`CONTAINS_FIELD`, `MAPS_TO`, `DEPENDS_ON`, `CALCULATED_BY`, `GOVERNED_BY`, `VALID_FOR`, `DERIVED_FROM`, `SUPPORTED_BY`, `EVIDENCED_BY`, `RECONCILED_AGAINST`) into the 34 concrete source/target object-type pairs in `native_ontology_plan.json`. For each pair, use the type-specific source and target FK properties on `DependencyBinding` to create the two required many-to-one side links, then configure the object-backed link through that intermediary object. Treat the 34 `native_link_backings/` files as per-pair validation projections; the backing object dataset is `objects_DependencyBinding.csv`.
- [ ] The `Dependency` object type carries the logical arc version's valid time, system time and provenance; each `DependencyBinding` row identifies the resolved source/target object versions for one relationship binding.
- [ ] Every object view and link traversal filters by valid-time coverage and the as-of instant, as documented in `docs/FOUNDRY_ARCHITECTURE.md`, not by the `tax_year` column.

## 4. Functions, actions and Workshop

- [ ] Functions `lineage`, `compareYears` and `resolvePrintedLine` return the same results as the repository API for the cases in section 5.
- [ ] The four roles in `ontology.json["security"]["roles"]` exist as Foundry groups: `dragdata-viewer` (read and the read-only functions), `dragdata-preparer` (`attachEvidence`, `markEvidenceMissing`, `runCalculations`), `dragdata-rule-editor` (`recordRuleVersion`) and `dragdata-rule-approver` (`approveCandidateMapping`).
- [ ] No user is in both `dragdata-rule-editor` and `dragdata-rule-approver`, and an approver cannot approve a rule version they recorded (`security.separationOfDuties`). Test it: the same user records a candidate and is refused when approving it.
- [ ] Each action's parameters, types and submission criteria match `ontology.json["actionTypes"]`. `recordRuleVersion` and `approveCandidateMapping` append a version and set `superseded_at` on the previous one; neither edits or deletes a version. `markEvidenceMissing` and `runCalculations` call the `runCase` function and write new `CalculationRun` objects only.
- [ ] A user with only `dragdata-viewer` sees every view but cannot submit any action.
- [ ] The 12 Workshop views in `ontology.json["workshopApp"]` open, and their permissions and navigation work.

## 5. End-to-end synthetic journey

Compare each Foundry answer with the repository API on the same commit.

- [ ] Downstream lineage of `src:w2:box1` for 2025 (`GET /v2/lineage/src:w2:box1?tax_year=2025&direction=downstream`): 9 paths ending at `out:1040:amount-owed` and `out:1040:refund`. Each runs from `calc:wages` (`wages@2025`) through `out:1040:wages`, `out:1040:total-income`, `out:1040:agi`, `out:1040:taxable-income`, `out:1040:income-tax` and `out:1040:total-tax` to lines 34–37.
- [ ] Printed-line resolution: Form 1040 line 11 in 2024 and line 11a in 2025 resolve to the same logical field.
- [ ] Year comparison 2024 vs 2025 for `out:1040:agi` matches `GET /v2/compare/out:1040:agi?years=2024&years=2025&direction=upstream`.
- [ ] As-of selection: an as-of instant before `2026-12-15T11:27:28Z` shows no calculation rules (the API answers 422), rather than zeros.
- [ ] A `BLOCKED` calculation run shows its root-cause evidence (for example, the synthetic case with `src:evidence:state-local-taxes` dropped).

## 6. Evidence to record

- [ ] Release commit SHA, CI run URL and the local preflight report.
- [ ] Foundry Project path, dataset resource and transaction IDs, ontology version, function and action versions, Workshop app version.
- [ ] Screenshots of the section 5 journey, checked for personal data before sharing.
- [ ] Reviewer sign-off with name and date.
- [ ] A completed copy of `foundry/deployment/deployment_record.template.json` records the tenant, Project, release commit, dataset transactions, Ontology version, action/function versions, Workshop version, OSDK application restrictions, approvals, acceptance results and rollback references.
- [ ] The evidence record contains identifiers and secret-manager references only; no tokens, OAuth client secrets, private taxpayer information or document contents.

## 7. Rollback

Record before every deployment step: the dataset transaction IDs, the ontology version, the function and action versions and the Workshop app version. Roll back in the reverse order of deployment:

1. Unpublish the Workshop app version, or restore the previous one, so reviewers stop acting on the new state.
2. Disable the five actions, or restore their previous versions. Rule versions appended in the meantime are not deleted: supersede them with a `recordRuleVersion` that restores the earlier formula, so the audit trail keeps both.
3. Restore the previous ontology version, or remove object, link and action types the release added.
4. Revert the clean and raw dataset transactions to the recorded previous transactions.
5. Rerun section 5 against the restored state and record the results with the rollback evidence.

- [ ] Rollback rehearsed once in the tenant before reviewers are given access, with its evidence recorded.
- [ ] If anything other than synthetic or IRS-public data is found in the tenant: stop, remove reviewer access, delete the affected dataset transactions, notify the owner and treat it as a privacy incident. Do not roll forward until the owner approves.

Passing this checklist would show that the synthetic demonstrator deploys and behaves as specified. It would not show tax correctness, production security or suitability for real taxpayer data.
