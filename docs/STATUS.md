# Project status

Last updated: 2026-12-15

## Current repository state — 2026-12-15 (six-workstream audit)

This is the canonical current-state summary. The full record, with evidence, is [AUDIT_2026-12-15_SIX_WORKSTREAMS.md](AUDIT_2026-12-15_SIX_WORKSTREAMS.md).

- **`main`:** `d558635` (merge of PR #91). [CI run 49490139557](https://github.com/mr-cri-spy/dragdata/actions/runs/49490139557) passed all four jobs: 421 tests, Foundry preflight with 0 errors and 0 warnings, and UI acceptance including the Content-Security-Policy checks. PRs #72–#91 are merged, including the Apache-2.0 licence (#78).
- **Audit PRs, merged on 2026-12-15:**
  - [#88](https://github.com/mr-cri-spy/dragdata/pull/88) (`4c32d21`): Form 1040 lines 27–38 and three evidence gates.
  - [#89](https://github.com/mr-cri-spy/dragdata/pull/89) (`3620257`): Foundry properties, typed actions and roles.
  - [#90](https://github.com/mr-cri-spy/dragdata/pull/90) (`2f34a74`): Content-Security-Policy on the app's pages.
  - [#91](https://github.com/mr-cri-spy/dragdata/pull/91) (`d558635`): the audit and the issue #5 procedure.
- **Hosted demo: not accepted.** It serves a build without the HTTP hardening or build identity. `render.yaml` deploys `deploy/render-free-demo` (`0b38fa9`), which is 168 commits behind `main`.
- **Issue #5:** closed in GitHub, but the two date discrepancies are unresolved. Reopen it and follow [PRIVATE_EVIDENCE_RECONCILIATION_PROCEDURE.md](PRIVATE_EVIDENCE_RECONCILIATION_PROCEDURE.md).
- **Verdict:** a synthetic demonstrator. Not production-ready, not filing-ready, and not approved for real taxpayer data.

## Repository state — 2026-12-15 (final execution; superseded)

Superseded by the section above. The record of that pass is [FINAL_RELEASE_READINESS_REPORT.md](FINAL_RELEASE_READINESS_REPORT.md); its pull requests (#72–#77) have since been merged.

- **Verified baseline:** `main` at `734def7a50e31d484618c1dd327aec993ae4ac7b` (merge of PR #71). Post-merge quality run [49392976909](https://github.com/mr-cri-spy/dragdata/actions/runs/49392976909) passed all three jobs, with 284 tests.
- **Pull requests awaiting owner review:**
  - [#72](https://github.com/mr-cri-spy/dragdata/pull/72): reproducible Foundry export and a stronger preflight.
  - [#73](https://github.com/mr-cri-spy/dragdata/pull/73): `mypy` and privacy-scan CI gates.
  - [#74](https://github.com/mr-cri-spy/dragdata/pull/74): PyMuPDF out of the runtime image, and the build commit in `/health`.
  - [#75](https://github.com/mr-cri-spy/dragdata/pull/75): year-pinned IRS citations and generated tax docs; stacked on #72.
  - [#76](https://github.com/mr-cri-spy/dragdata/pull/76): UI error, loading and keyboard fixes, and a CI `ui` job.
  - The CI for each PR passed. Merged together on `main`: 356 tests, `mypy` clean, privacy scan PASS, export byte-identical, reviewer demo 15/15, browser checks 37/37.
- **Privacy:** all-refs scan of 376 commits and 528 file versions, plus 177 GitHub texts: no findings. The owner's comparison of historical test values against the private package is still pending.
- **Security:** no known Python dependency vulnerabilities. The image has 0 CRITICAL and 47 HIGH findings, all without a published fix and mostly in the util-linux family. `main` is still unprotected.
- **Not done, and needing the owner:**
  - production identity, authorization, tenancy and storage (designed in [PRODUCTION_READINESS_DESIGN.md](PRODUCTION_READINESS_DESIGN.md), not built);
  - qualified tax review;
  - hosted UI acceptance ([procedure](HOSTED_UI_ACCEPTANCE_PROCEDURE.md));
  - Foundry tenant deployment ([checklist](FOUNDRY_DEPLOYMENT_ACCEPTANCE.md));
  - the PyMuPDF and repository licence decisions;
  - the private Form 8949 date review (issue #5).
- **Verdict:** not production-ready. A synthetic demonstrator only.

## Repository state — 2026-12-15 (verified after PR #69, superseded)

Superseded by the 2026-12-15 final-execution section above. Older dated snapshots below are historical audit notes and must not be read as current repository state. The latest verified baseline includes PR #69; later commits may advance `main`. Detailed release gates remain in [ACCEPTANCE_CHECKLIST.md](ACCEPTANCE_CHECKLIST.md) and the [final engineering handoff](FINAL_HANDOFF_2026-12-14.md).

- Latest verified `main` baseline: PR #69 merge commit `a72e0e1c01ad03941e45b794e91c9d68726f9228`; `main` matched this commit at verification.
- PR #67 post-merge quality run [49385224182](https://github.com/mr-cri-spy/dragdata/actions/runs/49385224182) completed successfully: test, container and dependency-audit jobs passed.
- PR #68 post-merge quality run [49389966531](https://github.com/mr-cri-spy/dragdata/actions/runs/49389966531) completed successfully: test, container and dependency-audit jobs passed. PR #68 was merged as `6409e5d`.
- PR #64–#66 complete the court/source registry relationship export sequence. PR #66 corrected the assessment-to-source-version edge direction and removed the stale `ASSESSED_BY` test expectation; its PR and post-merge workflows passed.
- PR #69's pull-request quality run [49390900137](https://github.com/mr-cri-spy/dragdata/actions/runs/49390900137) passed all three jobs. Its post-merge push run [49391257849](https://github.com/mr-cri-spy/dragdata/actions/runs/49391257849) also passed all three jobs. Issue #5 was closed by the repository owner; its closure does not prove the private Form 8949 transaction-date discrepancy was resolved.
- `main` is not branch-protected and has no required status checks. Enabling branch protection is a repository-administrator action; no settings change is claimed.
- The reviewer-first UI is merged and covered by automated tests, but hosted desktop and mobile browser acceptance remains pending. Verify the deployed build, responsive layout, keyboard access, selected-line trace, year/as-known-on redraw and comparison before claiming UI acceptance.
- The calculation engine remains a narrow synthetic demonstrator, not a complete Form 1040 calculator. The documented Schedule 1 line 8 and AGI limitations remain; do not claim complete return calculation or amount owed.
- Keep the private Form 8949 transaction-date exception unresolved until the private reviewer verifies broker statements/trade confirmations locally. Do not publish private values or source documents.
- Qualified tax-domain review, complete source-to-output lineage, production security/privacy controls, PyMuPDF licensing disposition, and authorized Foundry tenant deployment remain outstanding.
- Public repository, CI and demo data must remain synthetic/public. No taxpayer PDFs, private case values, identifiers, private manifests or credentials may be committed or uploaded.


## Repository state — 2026-12-14 (morning snapshot, superseded)

This section reflects the repository state captured on 14 December 2026 after PR #23 was merged. Earlier dated entries below are retained as historical worklog notes and may describe superseded states.

- `main` HEAD at this status snapshot: `86de6995d0c60e4de9ef5455be9d98fc70f67a86`.
- PRs #17–#23 are merged. The sequence adds the IRS ontology and multi-LLM architecture evaluation, ontology interoperability crosswalk, README corrections, RDF provenance parity, and reconciled status/ontology documentation.
- Main CI run [#49282961095](https://github.com/mr-cri-spy/dragdata/actions/runs/49282961095) passed: **136 tests passed, 2 warnings**; synthetic Foundry preflight returned `READY_FOR_REVIEW` with zero errors and zero preflight warnings; Ruff passed. This is repository CI evidence, not a production deployment or tax validation.
- RDF export now serializes all seven runtime provenance fields for node and arc versions. SHACL constraints cover source title, optional publication date, confidence bounds, note and verification status. The latest RDF parity branch run passed before merge. PR #24 further hardens the SHACL contract and passed CI with 137 tests; PR #25 extends explicit OWL domain-class projection and passed CI with 140 tests. PR #26 updates the interview/demo claims and adds an executive evaluation brief; its current head requires final CI verification before merge.
- README v0.2 heading formatting is corrected.
- The architecture evaluation documents a reproducible multi-LLM review protocol. Claude, Copilot and Gemini baseline outputs and peer reviews have **not** yet been collected; no model consensus is claimed.
- The ontology crosswalk is a mapping specification with tests. Some RDF/OWL/Foundry mappings remain specification-only; do not infer complete semantic equivalence or live platform integration from the crosswalk.

### Verified implementation boundary

The current implementation remains a demonstrator. There is no live Foundry tenant or deployment, no Fabric IQ adapter, no durable production persistence, and no production authentication or tenant-isolated evidence storage. The manual Cloud Run workflow has not been triggered. No production readiness, customer validation, tax-professional approval or legal sign-off is claimed.

### Current engineering priorities

1. Extend RDF/OWL semantic projection beyond generic `dd:NodeVersion` and `dd:Arc`; test semantic round trips and mapping loss explicitly.
2. Add durable, tenant-isolated storage and auditable correction/review workflows before any real taxpayer evidence is processed.
3. Complete source-to-field coordinates, document coverage and the tax-year-specific rule register; obtain qualified tax review before expanding executable tax logic.
4. Keep the Form 8949 transaction-date discrepancy visible. GitHub issue #5 has been reopened because the recorded reviewer note says the correct dates remain undetermined pending source-level review. Do not treat closure as resolution or normalize the dates.
5. Obtain an authorized Foundry tenant only if deployment is approved; validate Fabric IQ separately and do not claim platform parity without a same-workload benchmark.
6. Execute the independent Claude, Copilot and Gemini baseline/review protocol; publish raw outputs and disagreements before claiming multi-model validation.

### Reproducibility hash clarification

The calculation engine fingerprints the full content of each selected node and edge version, including properties and provenance, in addition to the case and calculation runs. It excludes `superseded_at` so a later closure of an old version does not alter a historical result. This supersedes the earlier v0.2 note below that said same-ID property/provenance changes were not covered.

## Implemented in the public repository

- Public project overview and shareable documentation.
- Python package and FastAPI demonstrator.
- Interactive browser graph explorer with 2025 package map and 2024/2025 synthetic calculation view.
- Sanitised 2025 package map representing 17 input-document categories, 18 output forms, selected field versions, conditional branches and missing-evidence nodes.
- Field-level lineage examples for Form 1040 line 7a, HSA reporting, QBI deduction and Additional Medicare Tax/withholding.
- In-memory directed graph with separate source, rule, formula, calculation-run, concept, output-form and field-version nodes.
- Valid-time and system-recorded-time metadata with an as-of rule selector.
- Bitemporal graph snapshot query that independently filters nodes and relationships by valid date and system-recorded timestamp; latest main CI verification passed.
- Deterministic capital-gains calculation component for normalized 1099-B transactions: holding-period classification, Form 8949 A/B/D/E routing, category totals, Schedule D lines and Form 1040 line 7a. Synthetic unit tests added.
- Starter RDF/OWL vocabulary and SHACL shapes.
- Local metadata-only PDF inventory CLI with AcroForm structure counts; no extracted text or taxpayer values are written to the manifest.
- Template-specific 2025 W-2 and Form 1040 AcroForm mappings.
- Private reconciliation tool for W-2 box 1 -> Form 1040 line 1a and W-2 box 2 -> Form 1040 line 25a. Both checks reconciled against the supplied sample; no values are published.
- Dockerfile and local Docker Compose setup.
- Manual Google Cloud Run deployment workflow prepared; it has not been triggered and no cloud resources have been created.
- Unit/API tests and GitHub Actions quality workflow.
- Architecture, ontology, temporal model, research, rule governance, privacy, development, demo, field map and reconciliation documentation.

## Added in v0.2 — bitemporal knowledge graph (merged into main)

- `temporal_kg.py`: append-only store with time on **nodes and arcs** (valid time + system time), `supersede()`, `snapshot(tax_year, as_of)`, lineage traversal (downstream/upstream), and year comparison. Comparison reports `unchanged`, `layout_changed`, `rule_changed`, `arc_added` and `arc_removed`.
- `tax_catalog.py`: 2024 and 2025 graph with IRS citations. It has 134 node versions and 257 arc versions, covering 1040, Schedule A and Schedule B, the SALT 2025 worksheet, standard deduction and Schedule 1-A. It also records 2026 printed-line identities for lines 13a and 13b.
- `calc_engine.py`: a deterministic engine with explicit `MISSING_EVIDENCE` / `BLOCKED` root causes and a reproducibility hash over the case, the runs, and the version IDs of all graph nodes and arcs. Provenance or property changes that keep the same version ID are not covered by the hash.
- `temporal_rdf.py` + `ontology/temporal-shapes.ttl`: RDF export with reified arcs, validated by SHACL that includes SPARQL constraints.
- `foundry_export.py` + `foundry/ontology.json`: Foundry ontology spec and dataset export. This is **not deployed**; there is no tenant.
- `pdf_locator.py` + `reconcile_package.py` + `mappings/2025/package_checks.json`: private whole-package reconciliation with 39 checks. **Result on the supplied package: 39 PASS.** Only statuses are reported.
- API v2: `/v2/lineage`, `/v2/compare`, `/v2/resolve-line`, `/v2/history`, `/v2/calculate/synthetic`, `/v2/foundry/ontology`.
- The ingest classifier now picks the earliest form title rather than the first pattern. All 18 TO documents and all 17 FROM documents are now classified.
- Automated coverage has since expanded beyond the original v0.2 test count; see the current GitHub Actions run for the authoritative result.

## Verification

GitHub Actions run [#48847733277](https://github.com/mr-cri-spy/dragdata/actions/runs/48847733277) on main commit `dc50065e51c2f41a7e4351f5db9ecff31b9d1467` completed successfully. The test and static-check steps both passed. Earlier run #48847417235 failed on the temporary K-1 test-file syntax issue; the subsequent `dc50065` correction is green. PR #1 is merged. PR #2 was closed as superseded after verifying its substantiation change and test are already on main.

## Not yet implemented

- OCR and field-level source coordinates for scanned or flattened documents.
- Complete mapping of all 17 input documents and 18 output documents.
- Complete dependency graph and field-version inventory for every output field.
- Tax-reviewed IRS rule inventory and executable formulas beyond the narrow demonstration. The capital-gains component is a limited calculation slice, not a complete tax-reviewed ruleset.
- Durable bitemporal persistence and historical correction workflow (the model and `supersede()` are implemented in memory).
- Durable graph database storage.
- Computation (not just consistency checks) of tax tables, credits, SE tax, passive-activity limits and K-1 allocations. The 39-check private package reconciliation verifies consistency only.
- Field-level source coordinates and page/region provenance for non-AcroForm source PDFs. The supplied 2025 archive was rechecked: all 17 source PDFs and all 18 output PDFs had extractable text, so OCR was not required for this archive. OCR remains a future-input capability for scanned/flattened documents; five source PDFs have AcroForm fields, 17 output PDFs have AcroForm fields, and Form 1040-V does not.
- Resolution of the date mismatch between one 1099-B statement and its Form 8949 transcription.
- Palantir Foundry deployment (not deployed; no authorized Foundry tenant was available to verify during this execution. The export/specification is not a live Foundry ontology or Workshop app).
- Production authentication, tenant isolation, encrypted document storage and cloud deployment.

## Important distinction

The current synthetic wage aggregation is an engineering demonstration only. The two W-2 reconciliation checks are narrow arithmetic validations, not proof that the full return is correct. No tax return should be treated as ready to file without qualified tax-domain review.


## K-1 milestone — 2026-12-11

- Added src/dragdata/k1.py: typed K-1 item kinds, activity identity, evidence-state model and conservative candidate routing/review gates.
- Added synthetic tests in tests/test_k1.py for rental loss limitations, guaranteed payment/self-employment separation, QBI statement requirements and input validation.
- Reviewed the two private K-1 documents against the supplied Schedule E and Form 8582. The sample includes distinct operating-business and rental-real-estate paths; no private values or identifiers are retained in this repository.
- Supporting activity statements referenced by the K-1 PDFs were not present in the supplied archive. Outside basis, at-risk details, activity allocations, and QBI supporting detail remain evidence gaps.
- The completed Form 8582 activity row lacks a visible activity name; retain as a review exception.
- No K-1 tax calculation or tax approval is claimed.
- GitHub returned no push-triggered workflow run for the latest K-1 test commit; CI remains unverified.


## Partnership follow-on — 2026-12-11

- Added `src/dragdata/partnership_calculations.py` with a limited 2025 Schedule SE Part I calculator and a review-gated QBI candidate assessment.
- Schedule SE helper consumes Box 14 code A once; it does not separately add guaranteed payments already reflected in that figure.
- QBI assessment keeps complete Section 199A statement, taxable-income inclusion, activity/SSTB classification, and suspended/disallowed-item checks as explicit gates.
- Expanded K-1 item classes and candidate routes for charitable contributions, Section 179, nondeductible expenses and tax-exempt income, while retaining distribution, guaranteed-payment and Box 14 paths separately.
- Added synthetic tests for Schedule SE arithmetic, QBI review gates, charitable contribution routing and Section 179 limitations.
- The implementation does not decide partner status, outside basis, at-risk amounts, passive-loss allowance, Section 179 eligibility, or the final QBI deduction. Supporting K-1 statements are still missing.
- GitHub Actions quality runs were observed queued for the latest commits; no passing result is claimed until completed.


## Current verification and operational notes — 2026-12-11

- Current main head at verification: `dc50065e51c2f41a7e4351f5db9ecff31b9d1467`.
- Latest GitHub Actions run completed successfully: test and static-check steps passed.
- K-1 routing now models substantiation and the additional limitation/evidence gates; gates without verified or explicitly not-applicable evidence remain unresolved.
- PR #2 was closed as superseded; its branch was retained. No branch deletion or history rewrite was performed.
- The private 39-check reconciliation result is a previously reported local result. It has not been rerun in this execution, and this document does not publish taxpayer values.
- Historical Git history still requires a separate, complete review for previously committed sample-derived values. The current sanitized files do not by themselves remove older commits from public history. No partial history rewrite was attempted.
- Foundry remains a specification/export only until a tenant and suitable project/ontology permissions are available.


## Acceptance-readiness handoff — 2026-12-12

- Added `docs/ACCEPTANCE_CHECKLIST.md` on branch `docs/acceptance-readiness-2026-12` and opened draft PR #3 for review.
- Current main head at this check: `215c0715c5b4cf6bb93c40f63aa5d50a7701856f`. CI run [#48848045714](https://github.com/mr-cri-spy/dragdata/actions/runs/48848045714) completed successfully; Install, Test and Static checks passed.
- Current branches observed: `main`, `feature/temporal-kg-foundry`, `fix/k1-charitable-gate`, and the new documentation branch. The feature branch is 20 commits behind main with no unique commits; the K-1 branch is 11 commits behind and 1 commit ahead. Its unique changes require review before any branch cleanup.
- Corrected a prior privacy-review lead: commit `47d5902b6e59f5276c0a4c938128086749eab54e` adds synthetic capital-gains unit tests. Inspection of that commit does not show taxpayer values. It should not be cited as proof of an exposure. A complete all-refs privacy audit remains outstanding.
- The Foundry architecture document was inspected. It explicitly describes specification/export artifacts only, identifies object types without generated datasets, and notes that no tenant is available. Dataset-to-ontology completeness and deployment transforms still require validation in a real authorized workspace.
- The Foundry export documentation describes 16 object types, 10 link types, 5 actions, 3 functions and 12 Workshop views. These counts differ from an earlier handoff summary; use the repository's current `docs/FOUNDRY_ARCHITECTURE.md` as the authoritative specification.
- No live Foundry deployment, paid cloud resource, private document upload, branch deletion, force-push or history rewrite was performed.


## Private package verification update — 2026-12-12

- Independently reproduced the 39 check definitions from the current main-branch package check specification against the original email ZIP in a private local working directory. Result: **39/39 PASS** (8 source-to-output, 16 cross-form, 15 arithmetic); zero REVIEW_REQUIRED and zero NOT_EVALUATED.
- This was an independent local reproduction of the current published check definitions and locator/formula logic, not a direct invocation of the repository CLI. No private values, names, identifiers, filenames or PDF content were published or retained in this status note.
- Rechecked PDF extraction using the repository's pypdf-based inventory approach: 17/17 source PDFs and 18/18 output PDFs had extractable text. Five source PDFs and 17 output PDFs contain AcroForm fields; Form 1040-V does not. No PDF in this supplied archive was OCR-required by text extraction. Source-field mapping and page/region provenance remain incomplete.
- A separate private source-to-Form 8949 review found one-calendar-day date differences for both transaction records. The 39 checks do not test this condition. Tracking issue: [#5](https://github.com/mr-cri-spy/dragdata/issues/5). Keep this as an unresolved review exception.
- Foundry exporter preflight gap tracked in [issue #4](https://github.com/mr-cri-spy/dragdata/issues/4): seven ontology-declared object backing datasets are absent from the current generated dataset set, and CalculationRun valid-time semantics need a tested transform.
- Acceptance checklist was merged through [PR #3](https://github.com/mr-cri-spy/dragdata/pull/3), merge commit `34700fd873dcbfa2680465e6174d737665f1733e`. PR-head CI run [#48855338177](https://github.com/mr-cri-spy/dragdata/actions/runs/48855338177) passed; the merge-commit CI run is being checked separately.
- Palantir mailbox review found only AIP Now/contact acknowledgements and a learning-platform signup email; no Foundry tenant access was provided. No signup, paid subscription or deployment was performed.


## Foundry preflight and latest CI — 2026-12-12

- Added and merged `src/dragdata/foundry_preflight.py` with tests in `tests/test_foundry_preflight.py`, documented in `docs/FOUNDRY_ARCHITECTURE.md`. It is a fail-closed gate that checks ontology backing datasets, primary/title and temporal columns, duplicate keys, temporal intervals, link schema/types and endpoint resolution. It reports structural metadata only.
- PR #7 merged as `d4a58b499af286cf4ae1b10349b33e5407b2ee32`. PR-head CI run [#48856599798](https://github.com/mr-cri-spy/dragdata/actions/runs/48856599798) passed. Main merge CI run [#48856727047](https://github.com/mr-cri-spy/dragdata/actions/runs/48856727047) passed: **81 tests passed**, static checks passed.
- The preflight intentionally returns BLOCKED for the current export: seven ontology-declared object datasets are absent and CalculationRun lacks valid-time interval columns. This is a protective deployment gate; the missing datasets/temporal projection remain open in [issue #4](https://github.com/mr-cri-spy/dragdata/issues/4).
- The private 39-check rerun remains 39/39 PASS, with the separate Form 8949 one-day date discrepancies still unresolved in [issue #5](https://github.com/mr-cri-spy/dragdata/issues/5). See the sanitized case worklog for scope and verification boundaries.


## Post-merge verification — 2026-12-13

This section supersedes earlier status statements where they describe the pre-PR #8 Foundry export. Earlier dated entries below are retained as historical execution notes, not the current repository state.

- Current `main` HEAD at verification: `876ee09954c3a0d7817d4020f6b5b42be1407e0e`.
- PR #8 merged the supplemental synthetic/public backing datasets, CalculationRun valid-time projection, stronger preflight checks, and generated-dataset parity regression test.
- The push-triggered GitHub Actions workflow on the merge commit completed successfully: [run #49011818149](https://github.com/mr-cri-spy/dragdata/actions/runs/49011818149). This verifies the configured repository checks, not a live Foundry deployment or tax correctness.
- All 16 ontology-declared object backing datasets are now present in the repository export. The exporter generates the CalculationRun valid-time bounds from the tax year. The preflight is configured to fail closed on missing datasets, schema, keys, titles, temporal values, status vocabulary, invalid intervals, unknown link types and unresolved endpoints.
- PR #8 is merged and closed. GitHub's PR timeline records the merge event under account `mr-cri-spy`; no submitted review records were present. The audit trail does not establish who was operating the account.
- GitHub issues #4 and #5 are currently closed. Issue #5's closure does not itself establish that the two previously observed transaction-date differences were resolved in the private case. Preserve the discrepancy as a review exception unless the private reviewer record documents an explicit resolution. Do not publish taxpayer details.
- Foundry remains a specification and export only. No authorized tenant, live dataset import, ontology deployment, Functions/Actions, Workshop app, or reviewer acceptance journey has been verified.
- The 39-check private reconciliation result remains a separately reported local result. It does not establish complete tax-return correctness; the previously observed date mismatch was outside those 39 checks.
- Remaining release gates are listed in `docs/ACCEPTANCE_CHECKLIST.md`: complete all-refs privacy/history review, dependency and container vulnerability review, full field-level source-to-output lineage, tax-domain review, durable bitemporal persistence, production security and operational controls, and documented rollback/reviewer acceptance.
- No private PDFs, taxpayer values, manifests, credentials, paid resources, or Foundry uploads were used for this documentation update.

## Reviewer-readiness audit — 2026-12-13 (branch `fix/reviewer-readiness-2026-12-13`)

Baseline on `main` at `247f3f9`: 93 tests and static checks passed; PRs #8, #9 and #10 merged.

**Defects found and fixed**

1. Committed Foundry folder failed its own preflight (39 errors).
2. An `as_of` before any recorded knowledge returned an empty, successful calculation.
3. A mistyped `drop` id was silently ignored.
4. NaN/Infinity amounts returned `null` results with HTTP 200.
5. `/v2/compare` accepted unknown ids and years, and reported 2025 arcs as removed in 2026, where no rules are catalogued.
6. `supersede()` allowed a correction to change the logical id.
7. The 2024 medical floor cited the 2025 instructions.
8. The knowledge fingerprint covered version ids but not their content.
9. A historical result could not be demonstrated after a correction, because the engine always rebuilt the catalogue.

**Added:** `POST /v2/calculate/evidence`, `GET /v2/demo/correction-replay`, `scripts/reviewer_demo.py`, `docs/API.md`, `docs/DEMO_TRANSCRIPT.md`, regression tests.

**Implemented and tested:** items above; 117 tests locally.
**Demonstrated:** 11-step scripted run against a live local server; v2 browser panel (D3 served locally).
**Not verified:** Docker image, Cloud Run, live Foundry, tax-domain review, the private 39-check result (not rerun; no private files were used).


## Provenance separation — 2026-12-13 (PR #12)

A follow-up audit found that 2025 W-2 calculation entries used `private_reconciled`, a status defined as checked against a supplied return. That status propagated into the public synthetic graph and synthetic calculation-run export. This is a provenance-labeling defect; the audit did not establish that private taxpayer values or documents were exported.

Draft [PR #12](https://github.com/mr-cri-spy/dragdata/pull/12) separates the claims:
- 2025 W-2 mapping/rule provenance uses `verified_irs_instructions`; 2024 retains `verified_irs_form`.
- Every synthetic calculation-run row uses `illustrative_synthetic`, while source references and rule versions remain separate.
- Public synthetic graph datasets contain no `private_reconciled` status.
- Regression coverage checks generated and checked-in synthetic execution provenance.

CI run [#99](https://github.com/mr-cri-spy/dragdata/actions/runs/49040384111) reported 117 passed and one generated-dataset parity failure; the failure was traced to the initial patch changing the 2024 status as well. The correction now preserves 2024 provenance and marks every checked-in synthetic calculation-run row as illustrative. Quality run [#104](https://github.com/mr-cri-spy/dragdata/actions/runs/49040619588) completed successfully: **118 tests passed**, Foundry export regeneration completed, preflight returned READY_FOR_REVIEW, and static checks passed. One Starlette/httpx deprecation warning remains; it did not fail CI.

No private taxpayer data was added. PR #12 was subsequently merged into `main`.


## Post-merge verification — 2026-12-14

- PR [#12](https://github.com/mr-cri-spy/dragdata/pull/12) is merged and closed.
- Merge commit: [`0c627834b28622e2f8bdac6c2758e5d272963a4b`](https://github.com/mr-cri-spy/dragdata/commit/0c627834b28622e2f8bdac6c2758e5d272963a4b).
- The push-triggered quality workflow for the merge commit completed successfully: [run #108](https://github.com/mr-cri-spy/dragdata/actions/runs/49156289992).
- The PR #12 changes are now part of `main`; this resolves the earlier draft/pre-merge wording above. The dated audit history is retained for traceability.
- Branch protection was not changed as part of this documentation correction. It remains a separate repository-settings action and must be configured with an appropriate required-check policy.



## OKF v0.3 portable bundle — 2026-12-14 (PR #14)

- Added `src/dragdata/okf_bundle.py`: versioned JSON envelope for temporal node/edge metadata, tax years, provenance, rule references, conditions and graph properties.
- Added canonical UTF-8 JSON serialization, SHA-256 content-integrity validation, verified loading and round-trip import into the existing in-memory temporal graph.
- Validation rejects unsupported versions, count mismatches, malformed temporal values, invalid temporal ordering, unresolved edge endpoints, duplicate version IDs, invalid provenance confidence and content tampering.
- Added synthetic-only tests for 2024/2025 round-trip, node history preservation, deterministic serialization, tamper detection, endpoint validation, unsupported versions and invalid temporal intervals.
- Added `docs/OKF_BUNDLE_V0.3.md` and README capability summary.
- Scope is metadata-only. No IRS source bytes, taxpayer documents, private case values, credentials or external uploads are included.
- This is a portable interchange implementation, not a replacement for RDF/OWL, hybrid RAG, source authorities or deterministic tax calculations. The SHA-256 digest is an integrity check, not a digital signature.
- PR #14 is open as a draft. CI verification is pending; no merge or deployment has occurred.



## OKF v0.3 schema contract — 2026-12-14

- Published the Draft 2020-12 JSON Schema at `src/dragdata/schemas/okf-bundle-0.3.0.schema.json`.
- Added schema-level tests for a generated synthetic bundle, unknown envelope fields, boolean tax years and the source-document exclusion invariant.
- Added `jsonschema` as a development-only dependency and included the schema in package data.
- Tightened runtime validation to reject boolean node tax years (Python booleans otherwise pass integer type checks).
- Documented compatibility and validation boundaries: schema validation is structural; application validation still enforces graph semantics and SHA-256 integrity.
- No production dependency, taxpayer data, source-document bytes, external upload, paid service or deployment was added.
- This work is in a separate feature branch and requires CI before review/merge.


## Post-merge verification — 2026-12-15

This entry records the current repository state and supersedes earlier statements above where they describe open or unmerged work from the December 14 baseline. The earlier dated audit history is retained for traceability.

- **Current `main`:** `41187d6bb2c3e9e8be6aff508e8f545d006d0e5f`, merge commit for PR [#66](https://github.com/mr-cri-spy/dragdata/pull/66).
- **PR #61–#66 exporter sequence:** the court/source registry projection, registry relationship exports, assessment-to-source-version direction correction and matching regression assertion are merged. PR #66 removed the obsolete `ASSESSED_BY` expectation and preserves the `ASSESSES_SOURCE_VERSION` relationship.
- **PR #66 CI:** [run 49379706487](https://github.com/mr-cri-spy/dragdata/actions/runs/49379706487) passed all three configured jobs: tests/synthetic Foundry export/static checks, dependency audit, and container build/smoke/security scan.
- **Post-merge CI:** [run 49379889371](https://github.com/mr-cri-spy/dragdata/actions/runs/49379889371) completed successfully on the merge commit. All three jobs passed, including the test suite, regenerated synthetic Foundry export, dependency audit, container health check and Trivy scan.
- **Repository queue:** the GitHub open-PR search returned no open pull requests; the open-issues endpoint returned no open issues at this verification. This does not mean every product-readiness gate is resolved.
- **Branch protection:** the `main` branch currently reports `protected: false`; required status checks are not enforced. Enabling branch protection is a repository-administration action and remains outstanding.
- **Foundry:** the ontology and CSV export remain specifications/artifacts only. No tenant deployment, dataset upload, Workshop app or live Foundry validation is claimed.
- **Private case and history decisions:** closure of GitHub issue #5 does not establish resolution of the private Form 8949 date discrepancy. The private reviewer must retain or update that exception locally. Any decision about historical fixture values must likewise be made by the owner against the private source material; no history rewrite is claimed here.
- **Data boundary:** this verification used repository metadata and synthetic/public CI artifacts only. No private taxpayer PDFs, values, identifiers, credentials, paid resources or Foundry uploads were used.

### Next readiness gates

1. Have a repository administrator enable branch protection for `main` and require the `test`, `dependency-audit` and `container` checks.
2. Complete the owner-only private fixture/history review and preserve the Form 8949 discrepancy decision locally.
3. Record an owner decision for base-image findings without a published fix and the PyMuPDF licensing question before any hosted or client use.
4. Obtain qualified tax-domain review and complete field-level evidence coverage before any real tax reliance.
5. Design and independently assess identity, authorization, tenant isolation, encrypted durable storage, retention/deletion, audit logging, incident response and rollback before processing real taxpayer evidence.
6. Obtain explicit authorization and tenant access before any Foundry upload or deployment.

Passing the configured CI establishes only the repository checks listed above. It does not establish tax correctness, legal approval, production security or Foundry deployment.
