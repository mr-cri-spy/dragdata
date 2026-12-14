# DragData acceptance checklist

This checklist defines the evidence required before DragData can be described as production-ready. A checked box means the evidence has been produced and reviewed; it must not be inferred from the presence of code or a passing unit-test suite.

## 1. Repository and release integrity

- [ ] Review every reachable branch, tag, pull-request ref and commit for taxpayer data, credentials, private manifests, source-document content and sample-derived values.
- [ ] Record the exact findings and affected object IDs without copying sensitive values into the report.
- [ ] If sensitive content is found, prepare a complete history-remediation plan covering all refs and GitHub cached/fork exposure; verify the rewritten repository before declaring the incident remediated.
- [ ] Confirm no private PDFs, extracted taxpayer values, manifests, credentials or production connection strings are present in the release tree.
- [ ] Run the full CI workflow on the exact release commit and preserve the run URL and commit SHA.
- [ ] Review dependency and container-image vulnerabilities; record accepted exceptions and remediation owners.
- [ ] Confirm release tag, changelog, rollback point and repository access policy.

## 2. Private document ingestion and evidence

- [ ] Process the authorized source package only in an approved private environment.
- [ ] Inventory all source and output documents; record file hashes, page counts, candidate form types and extraction status without publishing taxpayer content.
- [ ] Identify scanned/flattened pages and complete OCR with page-region coordinates where needed.
- [ ] Review OCR confidence and manually resolve low-confidence or ambiguous fields.
- [ ] Map every source field to its document, page/region, field identity, tax year and evidence status.
- [ ] Preserve the distinction between verified, estimated, conflicting, missing and explicitly not-applicable evidence.
- [ ] Confirm that private artifacts and logs are excluded from GitHub, public Confluence content, telemetry and demo exports.

## 3. Source-to-output lineage

For every supported output field:

- [ ] Identify the output form, tax year, form revision and printed line/box.
- [ ] Trace the field upstream to source document evidence and intermediate fields.
- [ ] Show every calculation dependency and the exact calculation run.
- [ ] Show the IRS rule/version, citation, effective dates and review status used.
- [ ] Show unresolved dependencies and why the output is blocked.
- [ ] Demonstrate that changing a source field changes only the expected downstream nodes and outputs.
- [ ] Demonstrate that a missing source value is not silently treated as zero.
- [ ] Demonstrate that a reviewer can navigate both upstream and downstream.

## 4. Temporal and reproducibility requirements

- [ ] Every versioned node and relationship has valid-time and system-recorded-time metadata.
- [ ] Historical snapshots filter both nodes and relationships consistently for the selected tax year and as-of timestamp.
- [ ] Superseding a rule or relationship appends a new version and preserves the old version.
- [ ] Year comparison distinguishes unchanged, rule-changed, layout-changed, node-property-changed, arc-added and arc-removed cases.
- [ ] Re-running the same case with the same evidence and rule-version set produces the same reproducibility hash.
- [ ] A historical case still reproduces its original result after a later-year rule update.
- [ ] Hash inputs cover all result-affecting properties and provenance; any exclusions are documented and tested.

## 5. Tax calculations and professional review

- [ ] Maintain a tax-year-specific rule register with primary IRS source links, publication/form revision, effective dates, formula, dependencies and reviewer status.
- [ ] Independently validate every executable formula against official IRS instructions and authoritative examples.
- [ ] Add positive, negative, boundary, missing-evidence and conflicting-evidence tests for each supported calculation.
- [ ] Validate rounding, carryovers, phase-outs, limitations, filing-status conditions and spouse/activity attribution where applicable.
- [ ] Reconcile every supported source-to-form and inter-form path using the private package.
- [ ] Record discrepancies as review exceptions; do not tune logic merely to force agreement with a completed return.
- [ ] Obtain qualified tax-domain review and documented approval for the supported calculation scope.
- [ ] Clearly label unsupported calculations and prevent them from being represented as final tax conclusions.

## 6. Foundry deployment acceptance

- [ ] Obtain an authorized Foundry tenant and approved project; confirm required permissions before deployment.
- [ ] Confirm that only synthetic or public IRS data is uploaded.
- [ ] Regenerate the Foundry export from the release commit and validate its schema and row counts.
- [ ] Create clean datasets with typed columns and validation for temporal intervals, keys, references and allowed statuses.
- [ ] Instantiate every configured object and link type from the reviewed ontology specification.
- [ ] Resolve every declared object type to a backing dataset or explicitly mark it intentionally unconfigured.
- [ ] Confirm link endpoints resolve to the intended immutable object-version keys.
- [ ] Implement and test lineage, year comparison, printed-line resolution and as-of selection.
- [ ] Implement reviewer-gated actions for evidence changes, rule versioning and candidate mapping approval.
- [ ] Build the Workshop views and verify permissions and navigation.
- [ ] Demonstrate the complete source → evidence → calculation → rule version → output journey.
- [ ] Record deployment IDs, dataset versions, ontology version, test evidence and rollback procedure.

## 7. Production security and operations

- [ ] Complete threat modelling and privacy/legal review for the intended jurisdiction and data categories.
- [ ] Implement authentication, tenant isolation, least-privilege roles and reviewer separation of duties.
- [ ] Encrypt data in transit and at rest; use managed secrets and key rotation.
- [ ] Define secure document storage, retention, deletion and subject-rights workflows.
- [ ] Ensure logs, metrics, traces and error reports do not expose taxpayer data.
- [ ] Add audit trails for access, evidence changes, rule approvals, calculations and exports.
- [ ] Test backup/restore, incident response, monitoring, rate limits and abuse controls.
- [ ] Establish budget alerts and explicit approval for cloud resources and external services.

## 8. Final release gate

A release may be called production-ready only when:

1. Repository privacy review is complete and any exposure is remediated.
2. The documented supported scope has complete evidence-backed lineage.
3. All supported calculations and tax-year rules have passed automated and qualified human review.
4. Historical results are reproducible.
5. The live Foundry deployment passes the reviewer acceptance journey.
6. Security, operational, privacy and rollback controls are approved.
7. Known limitations, owners and residual risks are accepted in writing.

## Current known status at checklist creation

- GitHub main CI was verified green on commit `215c0715c5b4cf6bb93c40f63aa5d50a7701856f`; see [workflow run 48848045714](https://github.com/mr-cri-spy/dragdata/actions/runs/48848045714).
- The Foundry architecture is a specification/export only; no live tenant or deployment was verified.
- The earlier 39-check private reconciliation result is a previously reported result and has not been independently rerun in this handoff.
- OCR and complete source/output field coverage remain incomplete.
- The commit previously flagged for inspection, `47d5902b6e59f5276c0a4c938128086749eab54e`, was inspected: it adds synthetic capital-gains unit tests. That commit alone is not evidence of a taxpayer-data exposure. A complete all-refs privacy audit remains outstanding. **Correction (2026-12-14):** the all-refs review could not confirm that conclusion; it depends on the owner's private comparison, which is pending (see the 2026-12-14 update below).
- The repository currently has the branches `main`, `feature/temporal-kg-foundry` and `fix/k1-charitable-gate`; all must be included in the all-refs review.

## Reviewer-demonstration gate — 2026-12-13

This is narrower than the production gates above, which remain open.

- [x] Fresh checkout installs and runs — fresh clone of the branch, new virtual environment
- [x] Test suite and CI static checks pass — 117 tests; `ruff check --select E4,E7,E9,F src tests`
- [x] Synthetic export regenerates and passes preflight — fresh and committed folders
- [x] API starts; synthetic evidence traces to outputs — `scripts/reviewer_demo.py`
- [x] Rule versions and IRS sources identifiable — script steps 5-8
- [x] Year comparison, missing evidence, reproducibility — steps 10-12 and tests
- [x] Documentation matches implementation for the sections touched on this date
- [x] No private taxpayer data used; pattern scan clean (limits in SECURITY_PRIVACY.md)
- [x] Remaining security limitations documented
- [ ] Qualified tax-domain review
- [ ] Reviewer has reproduced the demo themselves

## Evidence update — 2026-12-14

Evaluated baseline: `main` at `19894738e069849200676f7af6aa43e2809d2ef0`. Details and screenshots: [REVIEWER_PACKAGE_2026-12-14.md](REVIEWER_PACKAGE_2026-12-14.md). Boxes in sections 1–8 stay unchecked until their full evidence exists and has been reviewed by the owner.

**Section 1 — repository and release integrity**

- *All-refs review:* the automated review covered 62 refs (31 branches, 30 PR head refs, 1 PR merge ref; no tags, releases or wiki), 257 commits and 379 file versions. It found no credentials, keys, tokens, connection strings, SSN/EIN/ITIN shapes, card or account numbers, contact details, PDFs, spreadsheets, archives, manifests or `.env` files. Push events show no force-pushes and no orphaned commits. **Still open:** historical test values that later commits replaced need the owner's local comparison against the private package. The affected object IDs were reported privately.
- *Release tree:* no private PDFs, manifests, credentials or connection strings are on `main`. The sample-derived-value question above also applies to the current test suite.
- *CI on the exact commit:* baseline `main` run [49293712546](https://github.com/mr-cri-spy/dragdata/actions/runs/49293712546) passed. No release commit exists yet.
- *Dependency and image vulnerabilities:* the resolved Python dependencies have no known vulnerabilities (PyPI and OSV advisories). PR #35 scans the image with `pip-audit` and Trivy. It fixed 15 pip/setuptools advisories and 10 fixable HIGH Trivy findings, leaving 0 CRITICAL and nothing fixable. 47 HIGH, 59 MEDIUM, 68 LOW and 16 UNKNOWN Debian findings have no published fix. No accepted exceptions or remediation owners are recorded yet.
- *Release tag, changelog, rollback point, access policy:* not started. `main` has no branch protection.

**Section 7 — production security and operations**

- Request-size limits (PR #33) and rate limiting with abuse-control headers (PR #34) are implemented and tested on open branches. They are not merged, not deployed and not production controls. Authentication, tenant isolation, encryption at rest, audit trails, backup/restore and incident response remain open.

## Reviewer-demonstration gate — 2026-12-14 (re-run on the baseline above)

This is narrower than the production gates above, which remain open.

- [x] Fresh checkout installs and runs — new clone, Python 3.11.18 virtual environment, 161 tests passed
- [x] Test suite and CI static checks pass — locally and in baseline CI
- [x] Synthetic export regenerates and passes preflight — `READY_FOR_REVIEW`, 16/16 object datasets
- [x] API starts and the scripted journey passes — 11/11 on `main`; 15/15 with the evidence-trace steps in PR #36
- [x] Live synthetic demo reproduces the journey — health, docs, years, calculation, missing-evidence blocking, comparison, correction replay, lineage, printed-line resolution, history, Foundry ontology status, SUPPORTED and BLOCKED traces, negative cases
- [x] Container builds and runs as a non-root user with a healthy `HEALTHCHECK` — PR #35 CI
- [x] Container image vulnerability scan — Trivy in PR #35: 0 CRITICAL, nothing fixable; exceptions for findings with no fix still to be recorded
- [ ] Repository privacy review closed — owner comparison pending
- [ ] Qualified tax-domain review
- [ ] Reviewer has reproduced the demo themselves



## Verification refresh — 2026-12-15 (PR #70 baseline)

This addendum records newer repository evidence. It does not close the production acceptance checklist above. Earlier dated entries remain historical snapshots.

- **Verified main HEAD:** `34a61f00ba811fbe742f8e564f38cf9e21ae0015` (PR #70 merge). The GitHub branch API confirmed that `main` pointed to this commit at the check.
- **PR #69:** PR-head quality run [49390900137](https://github.com/mr-cri-spy/dragdata/actions/runs/49390900137) and post-merge push run [49391257849](https://github.com/mr-cri-spy/dragdata/actions/runs/49391257849) both passed all three configured jobs.
- **PR #70:** PR-head quality run [49392242582](https://github.com/mr-cri-spy/dragdata/actions/runs/49392242582) and post-merge push run [49392367619](https://github.com/mr-cri-spy/dragdata/actions/runs/49392367619) both passed test/static checks, dependency audit and container build/smoke/Trivy scan.
- **Latest observed container scan:** Trivy reported 47 HIGH, 61 MEDIUM, 68 LOW and 14 UNKNOWN findings, all with no published fixed version in that image scan; no CRITICAL findings were reported. The CI gate fails on fixable HIGH/CRITICAL findings, not on findings without an available fix. These findings still need an owner risk decision and remediation tracking; a green gate is not a clean image or security approval.
- **Dependency audit:** the configured PyPI and OSV audits passed for the resolved environment in the cited quality runs. This does not replace an owner review of licenses or transitive dependency policy.
- **Branch protection:** `main` still reports `protected: false`, with required status-check enforcement off. Enabling protection and requiring `test`, `dependency-audit` and `container` remains a repository-administrator action; no setting change is claimed.
- **Open queue:** the repository API returned no open issues or open pull requests at this check.
- **Private review boundary:** closure of issue #5 is not evidence that the private Form 8949 transaction-date discrepancy was resolved. The owner must complete that review locally; do not upload private source records to GitHub or shared tools.
- **Licensing:** `pymupdf` remains a direct runtime dependency in `pyproject.toml`. Its AGPL-3.0-or-commercial licensing decision remains open before client or hosted use.
- **UI and platform acceptance:** hosted desktop/mobile browser acceptance and a live Foundry tenant journey remain unverified. No Cloud Run deployment, Foundry upload, paid infrastructure or taxpayer-data processing was performed.
- **Release status:** DragData remains a synthetic demonstrator, not production-ready tax software. Qualified tax-domain review, full evidence lineage, production identity/tenant controls, encrypted durable storage, audit/retention/backup/incident controls, legal/privacy approval and rollback evidence remain open.


## Verification refresh — 2026-12-15 (final execution)

Evidence for the sections above. No box is ticked: every section still needs owner review, outside access or professional sign-off. Details are in [FINAL_RELEASE_READINESS_REPORT.md](FINAL_RELEASE_READINESS_REPORT.md).

- **Section 1, repository and release integrity:**
  - **All-refs scan** with `scripts/privacy_scan.py --all-refs` (PR #73): 71 branches, 69 pull-request heads, no tags, 376 commits, 528 file versions. Result: 0 credential, identifier-shape or private-file findings.
  - **GitHub texts:** 177 issue and PR bodies, comments and reviews, scanned with the same rules: 0 findings.
  - **Images:** 13 images checked by eye; synthetic content only.
  - **Still open:** the owner-only comparison of historical test values with the private package.
  - **Dependencies:** no known vulnerabilities in the resolved environment.
  - **Image:** 0 CRITICAL; 47 HIGH without a published fix, listed by package in the report. No exception has been accepted yet.
  - **Release tag and branch protection:** there is no release tag, and branch protection is off.
- **Section 3, source-to-output lineage:** traced for the synthetic case only. `CALCULATION_BOUNDARIES.md` (PR #75) lists every executable calculation with its inputs, source and blocking behaviour. Full private-document lineage is not attempted.
- **Section 4, temporal and reproducibility:** with PR #72, the Foundry export is byte-reproducible and the checked-in datasets are tested against a fresh export. Run hashes are stable for an unchanged catalogue.
- **Section 5, tax calculations:**
  - Citations are pinned to each tax year's own IRS document (PR #75).
  - Standard deduction and 2025 SALT parameters were rechecked against IRS instructions and 26 U.S.C. 164(b)(7).
  - No qualified review has taken place.
- **Section 6, Foundry:** no tenant. `FOUNDRY_DEPLOYMENT_ACCEPTANCE.md` (PR #72) is the checklist. The preflight now checks typed columns and link direction.
- **Section 7, production security:** `PRODUCTION_READINESS_DESIGN.md` is a design, not an implementation.
- **Reviewer demonstration:** on `main` plus PRs #72–#76, the scripted demo passes 15 of 15 checks. Browser acceptance passes 37 of 37 checks locally and in the CI `ui` job (PR #76). Hosted acceptance has not been performed; see `HOSTED_UI_ACCEPTANCE_PROCEDURE.md`.
