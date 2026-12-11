# Palantir Foundry Architecture

## Status: specification + export artifacts. **Not deployed.**

No Foundry tenant is available to this project. The only Palantir item in the project mailbox is an *AIP Now* access request confirmation (26 Nov 2026), and it is still pending. Nothing here was run in Foundry, and no local graph is presented as a deployed Foundry ontology.

**What is needed to deploy:** a Foundry enrollment, either AIP Now or a developer tier, with:
1. permission to create a Project and upload datasets (Editor on a Project),
2. Ontology Manager access to create object types, link types and action types in an ontology,
3. Workshop access,
4. optionally, a Developer Console application for an OSDK client (third-party app token, OAuth client credentials).

No subscription has been purchased. That needs approval.

## What is ready

| Artifact | Location | Produced by |
|---|---|---|
| Ontology spec: 16 object types, 9 link types, 5 actions, 3 functions, 12 Workshop views | `src/dragdata/foundry/ontology.json` (`GET /v2/foundry/ontology`) | hand-authored, tested |
| Backing datasets: one CSV per object type, plus `links.csv` and `calculation_runs_synthetic.csv` | `foundry/datasets/` | `python -m dragdata.foundry_export --out foundry/datasets` |

All exported rows are **synthetic or IRS-public**. Real-package reconciliation stays local; at most its `ReconciliationResult` statuses (check id + PASS/REVIEW) could be imported.

## Data model mapping

```
SourceDocument ─CONTAINS_FIELD─▶ TaxField ─DEPENDS_ON─▶ Calculation ─CALCULATED_BY─▶ OutputField
                                    │                       │                          │
                                 MAPS_TO               GOVERNED_BY                  MAPS_TO
                                    ▼                       ▼                          ▼
                                OutputField          TaxRule / RuleVersion        OutputField
Evidence ─DEPENDS_ON─▶ Calculation        everything ─VALID_FOR─▶ TaxYear
CalculationRun ─DERIVED_FROM─▶ SourceDocument;  ─SUPPORTED_BY─▶ Evidence
ReconciliationResult ─RECONCILED_AGAINST─▶ OutputField
```

Bitemporal columns on every object and link dataset: `valid_from`, `valid_to`, `tax_year`, `system_recorded_at`, `superseded_at`, plus `rule_version`, `source_reference`, `source_publication_date`, `jurisdiction`, `confidence`, `verification_status`.

Primary key = `version_id` (for example `param:salt-limit@2025`). It is immutable. The logical id is a separate property, and the Workshop views filter by `tax_year` and `system_recorded_at <= as_of < coalesce(superseded_at, ∞)`. This gives append-only history inside Foundry without needing time-travel on the dataset itself.

Foundry links do not carry properties. The Foundry convention for an edge with properties is an intermediary object. So `links.csv` is the backing dataset for a **`Dependency` object type** that carries the arc's time and provenance, and the simple link types are derived from it by filter. This is the Foundry equivalent of the RDF arc reification.

## Pipeline

1. **Raw.** Upload `foundry/datasets/*.csv` (synthetic) to a Project folder `dragdata/raw`.
2. **Clean** (Pipeline Builder or a Python transform). Cast types; check `valid_to >= valid_from`; reject rows whose `verification_status` is not in the allowed set. These are the same constraints as the SHACL shapes.
3. **Ontology.** Back each object type with its clean dataset, key it on `version_id`, and create the link types from `Dependency`.
4. **Functions.** These can be TypeScript Functions on Objects or an external service via OSDK.
   - `lineage(logicalId, taxYear, direction, asOf)`.
   - `compareYears(logicalId, years)`.
   - `resolvePrintedLine(form, line, year)`.
   - The reference implementation is `temporal_kg.lineage` / `compare_years`.
5. **Actions.**
   - `recordRuleVersion` appends a version and closes the old one.
   - `markEvidenceMissing` / `attachEvidence` change evidence status.
   - `approveCandidateMapping` promotes a candidate mapping; reviewer group only.
   - `runCalculations` is function-backed and calls `calc_engine.run_case` through OSDK.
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
# In Foundry: create Project "DragData" → upload foundry/datasets/*.csv → build clean datasets
# Ontology Manager: create object/link/action types exactly as in ontology.json
# Workshop: build the 12 views listed in ontology.json["workshopApp"]
```
