# Final release-readiness report — 2026-12-15

> **Superseded for the current state** by [AUDIT_2026-12-15_SIX_WORKSTREAMS.md](AUDIT_2026-12-15_SIX_WORKSTREAMS.md), which audits `main` at `755fae1`.
>
> Changes since this report:
> - PRs #72–#87 are merged.
> - The repository is licensed Apache-2.0 (#78). The "License: None" row below records the earlier baseline.
> - Hosted acceptance was tested and **not accepted**: the service runs a stale build.
> - Issue #5 remains unresolved.

## Current implementation update — after PRs #85 and #86

This update supersedes the earlier baseline and Form 1040 scope statements below where they conflict.

- **PR #86 merge commit:** `8719e08f6fca8f5970e87d9fdc9d0a48b91932fb` (merged after PR #85; this report was updated in a later documentation-only commit).
- **Post-merge CI:** run [49475836302](https://github.com/mr-cri-spy/dragdata/actions/runs/49475836302) passed all four jobs: tests, dependency audit, container build/smoke/Trivy, and browser UI acceptance.
- **PR #85:** added a narrowly supported 2024/2025 MFJ Form 1040 line 16 calculation using the Qualified Dividends and Capital Gain Tax Worksheet path. Unsupported filing statuses, special worksheet cases, and Tax Table cases remain blocked.
- **PR #86:** extended the synthetic Form 1040 graph through line 24. Lines 17, 19, 20 and 23 are **evidence totals** supplied from Schedule 2, Schedule 8812 and Schedule 3; lines 18, 21, 22 and 24 are deterministic arithmetic aggregations. The supporting schedules and eligibility determinations are not calculated.
- **Synthetic test outputs:** line 24 is $28,145 for the 2024 baseline case and $25,007 for the 2025 baseline case. Separate synthetic bridge tests exercise nonzero schedule evidence. These are test fixtures, not taxpayer estimates.
- **Current scope:** see [SUPPORTED_SCOPE_FORM1040.md](SUPPORTED_SCOPE_FORM1040.md), [CALCULATION_CATALOGUE.md](CALCULATION_CATALOGUE.md) and [CALCULATION_BOUNDARIES.md](CALCULATION_BOUNDARIES.md). The repository remains **not production-ready and not filing-ready**. Refund/amount-owed lines 34–38, full Schedule 2/3/8812 calculations, private evidence review, hosted acceptance, tenant deployment, authentication, tenant isolation and legal/tax-professional approval remain outstanding.

**Verdict: not production-ready.** DragData is an engineering demonstrator that runs on synthetic and IRS-public data. With pull requests #72–#76 merged, it is suitable for synthetic reviewer demonstrations: reproducible Foundry export, type-checked code, a privacy gate, a runtime image without AGPL code, year-pinned IRS citations and browser-tested UI states. It is not suitable for real taxpayer data, tax reliance, a Foundry tenant or an unauthenticated public deployment beyond the synthetic demo. The reasons and the owner actions that would change this verdict are in sections 9 and 10.

Everything below was run or read on 2026-12-14/15 (UTC). Where a statement depends on an owner action that has not happened, it says so.

## 1. Verified repository state (baseline)

| Item | Value |
|---|---|
| `main` at baseline | `734def7a50e31d484618c1dd327aec993ae4ac7b` (merge of PR #71) |
| PRs #69, #70, #71 | Merged by `mr-cri-spy` as `a72e0e1`, `34a61f0`, `734def7` (docs-only) |
| Post-merge CI on `734def7` | [run 49392976909](https://github.com/mr-cri-spy/dragdata/actions/runs/49392976909): `test` (284 passed, preflight `READY_FOR_REVIEW`, ruff), `container`, `dependency-audit` — all passed |
| Open PRs / issues at baseline | None / none (issue #5 closed without a recorded reviewer decision) |
| Refs | 71 branches, 69 pull-request heads, no tags, no releases, 0 forks |
| Branch protection on `main` | Off (`protected: false`); no required checks |
| License | None (public repository, no license file) |
| Hosted demo | Up at `dragdata-demo-5b2y.onrender.com`, serving branch `deploy/render-free-demo` (`0b38fa9`), 119 commits behind `main`; `/health` gave no build identity |
| Cloud Run workflow | Manual dispatch with a confirmation input; never triggered in this work |

Local baseline on `734def7`: 284 tests passed, ruff clean on `src tests scripts`, `pip-audit` found no known vulnerabilities, the reviewer demo passed 15 of 15 checks and the earlier UI script passed. Not checked by CI before this work: type checking (19 `mypy` errors), repository privacy, `scripts/` lint, Foundry export reproducibility.

## 2. Historical changes made (PRs #72–#76; merged before the later Form 1040 work)

| PR | Branch → head | Change | Local tests | CI |
|---|---|---|---|---|
| [#72](https://github.com/mr-cri-spy/dragdata/pull/72) | `fix/foundry-export-reproducible-2026-12-15` → `b05db06` | Byte-reproducible Foundry export (knowledge-instant `as_of`, CRLF kept by `.gitattributes`); preflight checks typed columns, publication dates, system-time intervals, link direction and full link dates; `source_publication_date` schema defect fixed; export left intact on a rejected `as_of`; deployment checklist | 311 passed | [49403789152](https://github.com/mr-cri-spy/dragdata/actions/runs/49403789152) passed |
| [#73](https://github.com/mr-cri-spy/dragdata/pull/73) | `ci/type-check-privacy-gates-2026-12-15` → `aafc2a3` | `mypy` gate (19 errors fixed with annotations only); `scripts/privacy_scan.py` as a CI gate; ruff on `scripts/`; Trivy summary of unfixed findings by package | 309 passed | [49400044337](https://github.com/mr-cri-spy/dragdata/actions/runs/49400044337) passed (309 tests, mypy clean, privacy PASS) |
| [#74](https://github.com/mr-cri-spy/dragdata/pull/74) | `build/runtime-image-licence-and-build-info-2026-12-15` → `2b50649` | PyMuPDF moved to an optional `pdf` extra and asserted absent from the image; `/health` reports `build.commit`; CI checks both | 298 passed with PyMuPDF uninstalled | [49400944790](https://github.com/mr-cri-spy/dragdata/actions/runs/49400944790) passed |
| [#75](https://github.com/mr-cri-spy/dragdata/pull/75) | `fix/tax-source-citations-2026-12-15` → `8f143cf` (stacked on #72) | Each dated rule cites its own year's `irs-prior` document; generated source register, year comparison and calculation-boundaries docs | 317 passed | [49403929913](https://github.com/mr-cri-spy/dragdata/actions/runs/49403929913) passed |
| [#76](https://github.com/mr-cri-spy/dragdata/pull/76) | `fix/ui-error-loading-keyboard-2026-12-15` → `d0fc786` | Readable errors, stale-state reset, listbox keyboard support, `aria-busy`; 37 browser checks; new CI `ui` job; hosted procedure | 284 unit + 37 browser checks | [49403403938](https://github.com/mr-cri-spy/dragdata/actions/runs/49403403938) passed, including `ui` |
| Release-readiness report | `docs/final-release-readiness-2026-12-15` | Initial report, production-readiness design, status, checklist and security updates | — | — |

**Combined verification.** `main` plus all five branches merged without conflicts in a scratch worktree. On that tree: 356 tests passed, ruff and `mypy` (27 files) clean, privacy scan PASS (186 tracked files), tax docs current, fresh Foundry export byte-identical to the committed one, preflight `READY_FOR_REVIEW`, reviewer demo 15 of 15, browser acceptance 37 of 37. Suggested merge order: #72, #75, #73, #74, #76, then this PR.

Review feedback: CodeRabbit raised three minor findings on #72 (dataset count, export atomicity, truncated link dates). All three were confirmed, fixed in `b05db06` with tests that fail before the fix, and answered on their threads. CodeRabbit did not review #73–#76: it posted its free-tier "Review limit reached" notice instead.

## 3. Security findings

| # | Finding | Status | Owner action |
|---|---|---|---|
| S1 | No identity-based authentication, roles or tenant isolation; the optional API-key gate is a shared secret | Open; designed in `PRODUCTION_READINESS_DESIGN.md`, not built | Approve design before any real data |
| S2 | Public demo and Cloud Run workflow are unauthenticated (`--allow-unauthenticated`) | Accepted only for synthetic data | Keep synthetic-only; decide auth before any other use |
| S3 | Rate limit is per process and keys on the proxy address behind Render or Cloud Run | Open | Edge or gateway limit for production |
| S4 | HTML pages have no Content-Security-Policy (D3 and Swagger UI load from a CDN); Swagger assets have no SRI | Open | Self-host or pin assets, then add CSP |
| S5 | Image findings: 0 CRITICAL; 47 HIGH, 61 MEDIUM, 68 LOW, 14 UNKNOWN, none with a published fix (Debian 13.8 base). HIGH by package: util-linux family 36 (9 packages × 4), libsqlite3-0 3, ncurses 4, systemd libraries 2, libacl1 1, perl-base 1 (`fix_deferred`) — from #73's CI summary | Gate passes (it fails only on fixable HIGH/CRITICAL) | Accept with a re-scan cadence, or trial a smaller base image |
| S6 | `main` unprotected; checks not required | Open | Administrator: enable protection, require `test`, `dependency-audit`, `container`, `ui` |
| S7 | Hosted demo ran unidentified, stale code | Fixed for future deploys by #74 (`build.commit`) | Redeploy from an approved commit |
| S8 | AGPL PyMuPDF shipped in the API image | Fixed by #74 (optional extra, CI assertion) | Licence decision still needed (section 7) |
| — | Python dependencies (PyPI and OSV advisories) | No known vulnerabilities in the resolved environment | — |

## 4. Privacy audit

Scope: every branch (71), every pull-request head (69), all tags (none), 376 commits and 528 unique file versions (515 text, 13 images). Plus 177 GitHub texts read through the API: 71 issue and PR bodies, 76 conversation comments, 22 review comments, 8 review bodies, 0 commit comments. The wiki is enabled but has no readable repository; there are no forks.

Method: `scripts/privacy_scan.py --all-refs` (added in #73), which checks for credentials, SSN, ITIN and EIN shapes, identifier keywords followed by nine digits, Luhn-valid card numbers and private file types (PDF, key and spreadsheet files, `.env`, archives, manifests, `FROM_Account`/`TO_Account`). The same rules ran on the GitHub texts. The 13 images were checked by eye.

Result: **0 findings, 0 private file paths; the images show only synthetic demo content.** Reports carry rule, path, line and a hash, never a value.

Limits: a pattern scan cannot recognise names or amounts copied from a private sample. The earlier owner-only comparison of historical test values against the private package (see `ACCEPTANCE_CHECKLIST.md`, 2026-12-14) is still pending. CI logs and artifacts were not scanned; GitHub caches outside the repository cannot be inspected from here. A third-party scanner (gitleaks) could not be used in this environment, so the repository's own scanner was written and tested instead.

## 5. Tax calculation boundaries

- **Supported scope:** Form 1040 lines 1a–24 and selected payment lines 25a–26 and 32–33 have varying support for 2024/2025 MFJ synthetic cases; see `SUPPORTED_SCOPE_FORM1040.md` for each line's status. Line 16 is a narrow worksheet implementation. Lines 17, 19, 20 and 23 are schedule evidence totals; lines 18, 21, 22 and 24 are deterministic aggregations. The underlying schedules are not executed.
- **Per calculation:** `CALCULATION_BOUNDARIES.md` lists tax year, IRS source, formula, evidence and computed inputs, status, limitations and referencing tests for the current catalogue (58 calculation versions). Missing evidence blocks downstream lines and names the root cause; it is never treated as zero.
- **Citations:** the audit found wrong-year and moving citations; #75 pins each dated rule to its own year's `irs-prior` document. No formula, parameter or status was changed.
- **Parameters rechecked against primary sources:**
  - Standard deduction (MFJ): $29,200 for 2024; $31,500 for 2025.
  - SALT limit for 2025 (26 U.S.C. 164(b)(7) and the 2025 Schedule A instructions): $40,000, reduced by 30% of modified AGI over $500,000, not below $10,000.
- **Known simplifications:**
  - AGI stands in for SALT modified AGI, and the married-filing-separately halves are not modelled.
  - Several lines arrive as single evidence totals: Schedule 1, Schedule D, Form 8995 and Schedule 1-A.
  - A net capital loss cannot be entered through the evidence API.
- **No qualified tax-professional review has taken place.** The Form 8949 transaction-date discrepancy (issue #5) remains an owner-only, private review item; no private values were requested, used or published.

## 6. Foundry and UI acceptance

- **Foundry:** specification and export only; no tenant, upload or deployment.
  - With #72, the export is byte-reproducible and the fail-closed preflight checks typed columns and link direction.
  - The checklist for a future tenant is `FOUNDRY_DEPLOYMENT_ACCEPTANCE.md`.
- **UI:** automated browser acceptance passes 37 of 37 checks on desktop and mobile, locally and in CI (#76).
  - Covered: keyboard navigation, year comparison, as-of errors, loading, error and missing-evidence states.
  - **Hosted acceptance has not been performed**, because the hosted demo runs an older branch. The manual procedure is `HOSTED_UI_ACCEPTANCE_PROCEDURE.md`.

## 7. Licensing questions (owner and legal decisions)

1. **Repository licence.** The repository is public with no licence file, so others have no grant to use the code. Decide whether to add a licence.
2. **PyMuPDF** (AGPL-3.0 or Artifex commercial).
   - Only the local private PDF locator uses it. After #74 it is an optional extra and is not in the API image.
   - Options for local, client or distributed use: accept AGPL obligations for that tool, buy a commercial licence, or replace the locator with `pypdf` (BSD), which the inventory CLI already uses.
   - No legal approval is implied by this report.

## 8. Production-readiness engineering

`PRODUCTION_READINESS_DESIGN.md` records the target design. Its sections cover identity, roles and separation of duties, tenant isolation, encrypted evidence storage, audit trail, secrets, retention and deletion, error handling and observability, backup and restore, rate limiting, incident response, and deployment and rollback.

**None of it is implemented.** Building it is speculative until the owner chooses the hosting platform, identity provider and data categories. The design starts with a table of what exists today.

## 9. Why the verdict is "not production-ready"

- No identity, authorization, tenant isolation or encrypted persistence.
- No qualified tax review.
- Narrow calculation scope.
- No hosted acceptance.
- No Foundry deployment.
- Open licensing decisions.
- An unprotected `main` branch.
- An unresolved private Form 8949 review.

Each item needs an owner decision, outside access or professional review. None can be completed safely from this environment.

## 10. Owner actions and responsible parties

| # | Action | Responsible |
|---|---|---|
| 1 | PRs #72–#76 and #85–#86 are merged. Keep branch protection enabled and require the current `test`, `dependency-audit`, `container` and `ui` checks before future merges. | Repository administrator |
| 2 | Enable branch protection on `main`; require `test`, `dependency-audit`, `container` and (after #76) `ui`. | Repository administrator |
| 3 | Decide the PyMuPDF licence path and whether to add a repository licence. | Owner with legal counsel |
| 4 | Record a risk decision on the 47 HIGH image findings without a fix (accept with re-scan cadence, or trial another base image). | Owner |
| 5 | Redeploy the hosted demo from an approved `main` commit, confirm `/health` `build.commit`, and run `HOSTED_UI_ACCEPTANCE_PROCEDURE.md`. | Owner (Render account) and a tester |
| 6 | Complete the private Form 8949 date review against the broker records; record the decision locally and note in issue #5 that a decision exists, without private values. | Owner / private reviewer |
| 7 | Compare historical test fixture values against the private package and decide whether history remediation is needed. | Owner |
| 8 | Engage a qualified tax professional to review `CALCULATION_BOUNDARIES.md` and the supported scope. | Owner |
| 9 | If Foundry is pursued: obtain written approval and a tenant, then follow `FOUNDRY_DEPLOYMENT_ACCEPTANCE.md`. | Owner and Foundry administrator |
| 10 | Approve or amend `PRODUCTION_READINESS_DESIGN.md` before any real taxpayer data; budget any paid services. | Owner and security reviewer |
| 11 | If Cloud Run is used: add `--set-env-vars DRAGDATA_BUILD_COMMIT=$GITHUB_SHA` and decide authentication before dispatching the workflow. | Owner |

No paid resource, cloud deployment, Foundry upload, private-data processing, repository-setting change or history rewrite was performed. PRs #85 and #86 were merged; their post-merge CI passed.
