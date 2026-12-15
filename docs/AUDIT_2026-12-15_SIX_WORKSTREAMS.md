# DragData — six-workstream engineering audit (2026-12-15)

**Release recommendation: not a release candidate yet.** No real taxpayer data, production use or filing reliance. A synthetic-demonstrator release candidate is reachable once the owner merges the open PRs in order, protects `main`, redeploys the hosted demo from that commit and re-runs hosted acceptance (section 10).

Audited commit: `main` at `755fae141f79a1f774e2fba9d750a202e72884f1` (merge of PR #87). The request named `2df70be`; `main` moved one merge later, and `2df70be` is its first parent. Every statement below was checked on 2026-12-15 (UTC) against the code, CI logs, official IRS documents or the live hosted service.

Status words:
- **VERIFIED:** checked in this audit against code, a CI run, an IRS source or the live service.
- **IMPLEMENTED:** in an open PR with CI passing, not merged.
- **BLOCKED:** needs an owner decision, access or approval.
- **NOT VERIFIED:** not checked, or not checkable here.

## 1. Six-workstream status matrix

| # | Workstream | Status | Evidence | What remains |
|---|---|---|---|---|
| 1 | Release documentation | VERIFIED drift found; fixes IMPLEMENTED | Stale claims listed in section 2 (D-12): licence, PR states, row counts, lineage terminals, preflight warnings | Merge #88–#90 and this PR |
| 2 | Private evidence (issue #5) | BLOCKED | Issue closed "completed" while its checklist is open; procedure written in [PRIVATE_EVIDENCE_RECONCILIATION_PROCEDURE.md](PRIVATE_EVIDENCE_RECONCILIATION_PROCEDURE.md) | Owner reopens #5 and runs the local review |
| 3 | Hosted acceptance | VERIFIED **not accepted** | Live service runs a pre-hardening build; section 5 | Owner redeploys from an approved commit; re-run the procedure |
| 4 | Tax calculation engine | Lines 1–24: VERIFIED as merged. Lines 27–38 and three evidence gates: IMPLEMENTED (#88) | Section 6; 23 new tests | Qualified tax review; Schedules 1/2/3/8812, Tax Table and other filing statuses not computed |
| 5 | Palantir Foundry | Export: VERIFIED. Spec fixes: IMPLEMENTED (#89). Tenant: BLOCKED | Preflight 0 errors and 0 warnings on #89; section 7 | Tenant, approval and acceptance run |
| 6 | Production security | Demo hardening: VERIFIED in code. CSP: IMPLEMENTED (#90). Production controls: not built | Section 8 | Identity, RBAC, tenancy, storage, keys, audit, retention, DR |

## 2. Defects (critical and high first)

There are no critical defects in the synthetic demonstrator. **Using real data or running in production is blocked** until the section 8 controls are built.

| ID | Sev. | Defect | Evidence | Status |
|---|---|---|---|---|
| D-1 | High | The public demo serves a build **168 commits behind `main`**. It lacks every HTTP hardening control: no security headers, no body-size limit (a 200,000-byte POST was parsed), no build identity in `/health`, no `/review-workspace`. | Section 5 | BLOCKED — owner redeploy |
| D-2 | High | **Issue #5 is closed "completed"** while two transaction-date discrepancies are unresolved and its checklist is open. | Issue events: closed 2026-12-14T18:44Z | BLOCKED — owner reopens; procedure written |
| D-3 | High | **`main` is unprotected.** Seven commits reached it without a pull request: `0712004`, `4da0ba1`, `903bd5b`, `bd34937`, `db40f20`, `2df70be`, `2bd5978`. Two pairs added, then removed, a workflow with `contents: write` that committed to a branch. | GitHub API: commits with no associated PR; `branches/main` `protected=false` | BLOCKED — owner setting |
| D-4 | High | **Silent zeros in tax inputs.** Schedule B line 3 (Form 8815) was "assumed zero". The 2025 SALT limit used AGI instead of worksheet line 4 (line 11b plus excluded income, line 3e). | 2025 Schedule A instructions, line 5e worksheet; catalogue condition text | IMPLEMENTED #88 — now evidence gates |
| D-5 | High | **Form 1040 lines 27–38 were missing**, so there was no refund or amount owed, the requested priority. | `SUPPORTED_SCOPE_FORM1040.md` said "Not implemented" | IMPLEMENTED #88 |
| D-6 | High | **The Foundry ontology declares three properties the export never wrote**: `RuleVersion.formula`, `Dependency.properties_json` and `CalculationRun.properties_json`. Object types could not bind them. | Preflight `declared_property_not_in_dataset` ×3 on `755fae1` | IMPLEMENTED #89 — 0 warnings |
| D-7 | High | **Foundry actions could not be built from the spec.** Four of five had no parameters; none had a role or permission model; there was no separation of duties. `markEvidenceMissing` changed a status no object type declares. | `ontology.json` on `755fae1` | IMPLEMENTED #89 — spec only, tenant NOT VERIFIED |
| D-8 | High (privacy) | **The public package map shows the private 2025 package's structure**: which document and form types it contains (for example two W-2s, a partnership K-1, HSA, dependants, preparer forms). There are no values or identifiers. | `/graph/package-map`; `graph.build_2025_package_map` | BLOCKED — owner decides if this is consented, or replaces it with synthetic structure |
| D-9 | Medium | A negative Schedule D line 16 passed through to Form 1040 line 7 without the Schedule D line 21 loss limit (engine; the API rejects negatives). | `calc_engine` | IMPLEMENTED #88 — blocks |
| D-10 | Medium | `/v2/calculate/evidence` accepted at most 20 `not_applicable` declarations, but a full return has 27 (2024) or 30 (2025) evidence gates. | API model | IMPLEMENTED #88 — limit 64 |
| D-11 | Medium | The app's pages render rows with `innerHTML` and had **no Content-Security-Policy**. | `http_security.py` exempted HTML | IMPLEMENTED #90 — hash-based CSP, browser-checked |
| D-12 | Medium | **Documentation contradicted the code**: <ul><li>"licence: none" (Apache-2.0 since #78);</li><li>STATUS listed merged PRs as awaiting review;</li><li>the Foundry checklist's row counts, "three expected warnings" and lineage endpoint (`taxable-income`, actually lines 34–37) were wrong;</li><li>the formula text for line 26 read "Schedule3? no; …".</li></ul> | This audit | IMPLEMENTED #88, #89 and this PR |
| D-13 | Medium | **The rate limiter keys on the ASGI client address.** Behind Render and Cloudflare, that is the proxy, so once the hardened build is deployed all visitors share one bucket. | `RateLimitMiddleware`; hosted `server: cloudflare` | OPEN — section 3 |
| D-14 | Medium | **Schedule B line 2 counts only 1099-INT box 1**; box 3 interest and other Schedule B line 1 interest are not modelled. | Catalogue, now documented in the boundary notes | IMPLEMENTED after this audit (branch `feat/schedule-b-line1-interest`): box 3, other line 1 interest and line 1 subtractions are evidence gates; read from the 2024/2025 Schedule B instructions and Form 1099-INT box text |
| D-15 | Medium | **47 HIGH OS findings with no published fix** in `python:3.11-slim`; 0 fixable HIGH/CRITICAL. | Trivy in CI run 49480978487 | BLOCKED — owner risk decision |
| D-16 | Low | **`generate_calculation_catalogue.py` ignores its arguments**: `--help` rewrites the file. | Observed in this audit | IMPLEMENTED after this audit (branch `fix/catalogue-generator-cli`): `argparse`, `--check`; tests in `tests/test_calculation_catalogue_cli.py` |
| D-17 | Low | **Some source dates and printed lines are not re-verified**: Schedule 2 and 3 publication dates; 2024 Schedule A and B printed lines are `candidate`. | Catalogue `SRC` | IMPLEMENTED after this audit (branch `docs/verify-schedule-sources`): the PDFs were read; Schedule A/B lines are now `verified_irs_form`; `is2_2024` corrected to the file's date. See `SOURCE_VERIFICATION_2026-12-15.md` |
| D-18 | Low (UI, hosted build only) | **A network failure leaves stale counts on the hosted page**, with an uncaught `TypeError` in `loadGraph`. | Section 5 | Fixed on `main` by #76; needs redeploy |

## 3. Code changes: done and recommended

**Done in open PRs:**

- **#88** `feat/form1040-lines27-38-evidence-gates`:
  - Files changed: `src/dragdata/tax_catalog.py`, `src/dragdata/calc_engine.py` (`UnsupportedCase`, lines 27–38, gates) and `src/dragdata/api.py` (`not_applicable` ≤ 64).
  - Test files added or updated: `tests/test_form1040_refund_amount_owed.py` (new) and test updates.
  - Regenerated docs and Foundry datasets.
- **#89** `fix/foundry-declared-properties-and-action-specs`, stacked on #88:
  - Files changed: `src/dragdata/foundry/ontology.json`, `src/dragdata/foundry_export.py`, `src/dragdata/foundry_preflight.py` (`_action_errors`), `tax_catalog.py` (RuleVersion formula) and `docs/FOUNDRY_*`.
  - Tests added: `tests/test_foundry_actions_spec.py` and `tests/test_foundry_docs_current.py`.
- **#90** `security/html-content-security-policy`:
  - Files changed: `src/dragdata/http_security.py` (`html_page_csp`), `src/dragdata/api.py`, `scripts/ui_acceptance.py` (new `csp` checks) and `tests/test_http_security.py`.

**Recommended next:**

- **D-13 rate limiter:** *(Partly addressed after this audit on branch `security/forwarded-allow-ips-guard`: the app refuses `FORWARDED_ALLOW_IPS=*` or a `/0` network while the rate limit is on, and `SECURITY_PRIVACY.md` documents the safe set-up. Keying on real client addresses still needs the owner to confirm Render's proxy chain.)* In `src/dragdata/http_security.py`, add `DRAGDATA_CLIENT_IP_HEADER` (for example `CF-Connecting-IP`), honoured only when set. Use it as the bucket key, fall back to the ASGI client and test both. First, the owner should confirm that Render's edge always overwrites that header, otherwise clients can spoof their bucket.
- **D-14 Schedule B:**
  - Add `src:1099int:box3` and Schedule B line 1 "other interest" evidence in `tax_catalog.py`. The formula becomes line 2 = box 1 + box 3 + other.
  - Read the 2024 and 2025 Schedule B instructions first.
- **D-16 catalogue generator:** Give `scripts/generate_calculation_catalogue.py` an `argparse` interface with `--check`, as `generate_tax_docs.py` has. CI's tests already compare the catalogue.
- **Line 16 below $100,000:** Implement the IRS Tax Table rule. It currently blocks. *(Implemented after this audit on branch `feat/irs-tax-table-line16`. The tables are extracted from the 2024 and 2025 instructions, and every row is checked against the rate schedules.)*
- **Schedule 8812 Part I:** *(Implemented after this audit on branch `feat/schedule-8812-part-i`. Both forms were re-read from the original IRS PDFs, including the 2024 line 10 rounding rule.)* The 2024 and 2025 forms were read for this audit. Lines 1–12 are fully form-defined:
  - $2,000 per child (2024) or $2,200 (2025);
  - $500 per other dependant;
  - a $400,000 MFJ threshold;
  - an excess rounded up to the next $1,000, times 5%.

  The 2025 form states the rounding rule; the 2024 text extraction was incomplete there, so re-read the 2024 form before coding it. Line 13 (Credit Limit Worksheet A) would stay evidence until its instructions are read.
- **Filing statuses other than MFJ:** Add parameters per status. The engine refuses them today.

## 4. Test and CI evidence

| What | Result |
|---|---|
| `main` `755fae1`, [CI run 49480978487](https://github.com/mr-cri-spy/dragdata/actions/runs/49480978487) | Every job passed: <ul><li>`test`: 378 passed, ruff and mypy clean, privacy scan PASS, Foundry preflight READY_FOR_REVIEW.</li><li>`dependency-audit`: no known vulnerabilities.</li><li>`container`: hardened run and health check passed. Trivy: 0 fixable HIGH/CRITICAL; with no fix published, 47 HIGH, 61 MEDIUM, 68 LOW, 16 UNKNOWN.</li><li>`ui`: passed.</li></ul> |
| `main` `2df70be` (named in the request), [run 49476458421](https://github.com/mr-cri-spy/dragdata/actions/runs/49476458421) | All four jobs passed |
| Privacy, all refs (`scripts/privacy_scan.py --all-refs`, run in this audit) | 765 text blobs across every branch and PR head; 17 binary blobs skipped (images checked in an earlier audit); 0 findings, PASS |
| Local on `755fae1` | <ul><li>378 passed; ruff, mypy and the privacy scan clean.</li><li>`generate_tax_docs.py --check` current; catalogue regeneration produced no diff.</li><li>Fresh Foundry export byte-identical to the committed one.</li><li>Preflight READY_FOR_REVIEW with 3 warnings (D-6).</li></ul> |
| #88 (`759e17b`) | Local: <ul><li>401 passed (23 new); ruff, mypy and privacy clean.</li><li>Docs current; export reproducible.</li><li>Synthetic runs: 2024 has 46, all computed, owing $1,145; 2025 has 49, all computed, refund $1,993.</li><li>Reviewer demo and UI acceptance pass.</li></ul> CI on `759e17b` [49486450158](https://github.com/mr-cri-spy/dragdata/actions/runs/49486450158) passed all four jobs (401 tests). |
| #89 (`fe8efe5`) | Local: 418 passed; preflight READY_FOR_REVIEW, 0 errors, 0 warnings. CI [49486633001](https://github.com/mr-cri-spy/dragdata/actions/runs/49486633001) passed all four jobs (418 tests; preflight `warnings: []`). Synced with #88. |
| #90 (`8a190a1`) | Local: 381 passed. UI acceptance includes 6 CSP checks in Chromium: both pages render with no violation, and an injected inline script is blocked. CI [49485937319](https://github.com/mr-cri-spy/dragdata/actions/runs/49485937319) passed all four jobs (381 tests); its `ui` job ran the 6 CSP checks in CI's Chromium. |

## 5. Hosted acceptance report — https://dragdata-demo-5b2y.onrender.com

Tested on 2026-12-15 between 06:44 and 06:48 UTC, in the owner's own Chrome. The service was asleep (Render free tier) and woke in about 30 s. Desktop viewport 896×585; mobile viewport 306×844. Error and loading states were simulated by overriding `fetch` inside the hosted page.

**Verdict: not accepted.** The deployed build is not `main`.

| Check | Expected from `main` | Hosted result | Status |
|---|---|---|---|
| `/health` | 200 with `build.version` and `build.commit` | 200 `{"status":"ok","project":"dragdata","mode":"synthetic_demo"}`, no `build` | FAIL — identity not verifiable |
| Deployed commit | `main` | `/review-workspace` gives 404. `/` last modified 2026-12-14 13:31:16 GMT. `render.yaml` deploys `deploy/render-free-demo`, whose head `0b38fa9` (committed 13:07 UTC that day) is 168 commits behind `main`. The Render dashboard was not read. | FAIL (stale) |
| Security headers on `/health` and `/` | `nosniff`, `DENY`, `no-referrer`, Permissions-Policy, CSP on JSON | None present | FAIL |
| Body-size limit | 413 above 64 KiB | A 200,000-byte POST was parsed: 422 after 9.9 s | FAIL |
| API: years, lineage, compare, Foundry ontology | 200 | 200 for each. Unknown node gives 404 with JSON `detail`. | PASS |
| Synthetic calculation 2025 | All computed | 21 runs, all computed (`main` produces 39 runs; #88 produces 49) | PASS (old scope) |
| Missing evidence (drop `state-local-taxes`) | BLOCKED with root cause, never 0 | 5 BLOCKED with that root cause; 16 computed | PASS |
| As-of before any knowledge, and naive as-of | 422 | 422 with clear messages for both | PASS |
| UI desktop | Reviewer line list | Old "Knowledge Graph" UI: 130 nodes and 259 relationships; node explanation and v2 lineage panels work | Old UI only |
| UI mobile | No horizontal overflow | No overflow; controls stack; graph labels crowded | PASS |
| UI error state (simulated failure) | Readable error; old figures cleared | No message; stale 130/259 counts remain; uncaught `TypeError` in `loadGraph` | FAIL (D-18) |
| UI loading state | `aria-busy` while loading | "Loading" text shown; no `aria-busy` | PARTIAL |
| Rate limiting | 429 after the burst | Not tested: it would mean flooding the public service | NOT VERIFIED |

Screenshots of the hosted pages were sent to the owner privately. They are not committed because they show the package map (D-8). To re-run after a redeploy, follow [HOSTED_UI_ACCEPTANCE_PROCEDURE.md](HOSTED_UI_ACCEPTANCE_PROCEDURE.md). With #90 merged, also confirm that the page sends its Content-Security-Policy header.

## 6. Tax calculation coverage matrix (Form 1040, MFJ synthetic scope, with #88)

Sources read for this audit:
- 2024 and 2025 Form 1040, page 2;
- 2024 and 2025 Schedule 8812;
- the 2024 and 2025 Instructions for Form 1040 (line 38 passage);
- the 2025 Instructions for Schedule A (line 5e worksheet).

The line 16 worksheet thresholds and Tax Computation Worksheet amounts were recomputed from the published brackets and match:
- 2024: 0% ceiling $94,050, 15% ceiling $583,750; band subtractions $9,894, $13,915, $44,627, $59,250.50 and $73,874.50.
- 2025: 0% ceiling $96,700, 15% ceiling $600,050; band subtractions $10,172, $14,306, $45,874, $60,905.50 and $75,937.50.

"Evidence" means an amount supplied from its own form or schedule, which is not calculated. A missing amount blocks; it is never treated as 0.

| 2024 | 2025 | Line | Status |
|---|---|---|---|
| 1a | 1a | W-2 wages | Sum of W-2 box 1 |
| 1b–1h | 1b–1h | Other wage income | One evidence total for lines 1b–1h |
| 1z | 1z | Total | Calculated |
| 1i, 2a, 4a, 5a, 6a, 6c | same | Informational and election lines (combat pay, tax-exempt interest, gross amounts, lump-sum election) | Not modelled |
| 2b | 2b | Taxable interest | Schedule B line 4 = line 2 − line 3 (`candidate`; D-14) |
| 3a / 3b | 3a / 3b | Qualified / ordinary dividends | Sums of 1099-DIV boxes 1b / 1a (`candidate`) |
| 4b, 5b, 6b | 4b, 5b, 6b | Taxable IRA, pensions, social security | Evidence |
| 7 | 7a | Capital gain | Evidence of Schedule D line 16; a loss blocks |
| 8 / 10 | 8 / 10 | Schedule 1 lines 10 / 26 | Evidence (Schedule 1 not calculated) |
| 9, 11 | 9, 11a, 11b | Total income, AGI | Calculated |
| 12 | 12e | Deduction | Larger of MFJ standard deduction and Schedule A (medical, SALT, mortgage interest, charity) |
| 13 | 13a / 13b | QBI / Schedule 1-A | Evidence |
| 14, 15 | 14, 15 | Total deductions, taxable income | Calculated |
| 16 | 16 | Tax | Qualified Dividends and Capital Gain Tax Worksheet, MFJ, both taxable and ordinary income ≥ $100,000; other cases block |
| 17, 23 | 17, 23 | Schedule 2 lines 3 / 21 | Evidence (Schedule 2 not calculated) |
| 19 | 19 | Child and other-dependant credit | Evidence of Schedule 8812 line 14 (not calculated) |
| 20 | 20 | Schedule 3 line 8 | Evidence |
| 18, 21, 22, 24 | 18, 21, 22, 24 | Tax arithmetic | Calculated |
| 25a–25d, 26 | 25a–25d, 26 | Withholding and estimated payments | 25a from W-2 box 2; 25b, 25c and 26 evidence; 25d calculated |
| 27 | 27a | EIC | Evidence (#88) |
| 28 | 28 | ACTC | Evidence of Schedule 8812 line 27 (#88) |
| 29 | 29 | AOTC | Evidence of Form 8863 line 8 (#88) |
| 30 (reserved) | 30 | Refundable adoption credit | 2025 evidence of Form 8839 line 13 (#88) |
| 31 | 31 | Schedule 3 line 15 | Evidence (#88) |
| 32, 33 | 32, 33 | Other and total payments | Calculated per each year's form (#88) |
| 34, 35a, 37 | 34, 35a, 37 | Overpaid, refund, amount owed | Calculated; the line 38 penalty is applied as the instructions say; edge cases block (#88) |
| 36, 38 | 36, 38 | Applied to next year; penalty | Evidence; line 36 above line 34 blocks (#88) |
| 35b–35d | 35b–35d | Direct deposit | Out of scope by design (bank details) |

**Not supported, so these block or are refused:**
- filing statuses other than MFJ;
- Tax Table cases (line 16 below $100,000);
- the Schedule D Tax Worksheet, Form 8615, Form 2555, Schedule J, and Forms 8814 and 4972 amounts;
- capital losses;
- computing Schedules 1, 2, 3, 8812, EIC, 8863, 2210 and 8839;
- a line 38 penalty larger than the overpayment.

No qualified tax professional has reviewed any formula.

## 7. Foundry deployment acceptance

The checklist is [FOUNDRY_DEPLOYMENT_ACCEPTANCE.md](FOUNDRY_DEPLOYMENT_ACCEPTANCE.md). #89 updates it with:
- role tests;
- an ordered rollback with a rehearsal;
- the corrected lineage journey;
- current row counts, guarded by a test.

| Item | Status |
|---|---|
| 16 object types, 10 link types; temporal columns; stable `version_id` keys; byte-reproducible export | VERIFIED (tests and fresh export) |
| Every declared property backed by a column; typed values; link direction; dates complete | VERIFIED on #89 (preflight 0 errors and 0 warnings) |
| Actions typed with roles and separation of duties; `runCase` function declared | IMPLEMENTED (#89) — specification only |
| Workshop views | Names only (12); no widget bindings specified — NOT VERIFIED |
| Tenant upload, ontology build, actions, Workshop, reviewer permissions, rollback rehearsal | BLOCKED: no tenant, no approval. Nothing uploaded. |

## 8. Production security threat assessment

Two scopes:
- **Demo:** the public synthetic demonstrator. These controls are built.
- **Real data:** what production with taxpayer data would need. None of it is built. [PRODUCTION_READINESS_DESIGN.md](PRODUCTION_READINESS_DESIGN.md) is the design.

| Area | Threat | Demo today (VERIFIED in code) | Needed for real data |
|---|---|---|---|
| Authentication | Anyone calls the API | Optional shared API-key digest gate, off by default; demo is public by design | OIDC/SSO with MFA; short-lived sessions |
| Authorisation | Any user reads or changes any case | None (stateless, synthetic) | RBAC per case and role; Foundry roles per #89; separation of duties |
| Tenant isolation | Cross-client data exposure | N/A (no stored data) | Tenant ID on every record, row-level enforcement, per-tenant keys |
| Database and object storage | Leakage or tampering of documents | None stored; requests not persisted or logged | Encrypted object store for documents; append-only version store |
| Encryption and keys | Plain-text data at rest or in transit | TLS at Render's edge; nothing at rest | KMS-managed keys, rotation, envelope encryption, TLS end to end |
| Audit logging | Untraceable access or changes | Access log with query strings redacted; no audit trail | Immutable audit log of who read or changed what, without values |
| Retention and deletion | Data kept too long | Nothing retained | Retention schedule; verified deletion, including backups |
| Backup and DR | Loss of the version history | Repository is the source of truth; Render free tier sleeps | Backups, restore drills, RPO/RTO |
| Rate limiting and abuse | Floods and large bodies | Token bucket, 64 KiB body cap, bounded lists — **not on the hosted build** (D-1); shared bucket behind a proxy (D-13) | Edge rate limits and a WAF |
| Browser | XSS through rendered values | Escaped rendering; SRI on D3; CSP in #90 | Same, plus a CSP report endpoint |
| Dependencies and container | Known vulnerabilities | pip-audit clean; Trivy gate on fixable HIGH/CRITICAL; 47 HIGH with no fix | Patch cadence; slimmer base image; signed images |
| Supply chain and CI | Unreviewed code or workflows on `main` | Actions pinned by SHA; **no branch protection** (D-3) | Protected `main`, required checks, CODEOWNERS for `.github/` |
| Privacy | Taxpayer data in public places | Privacy scan in CI; all-refs scan in this audit: 765 text blobs across every branch and PR head, 0 findings; synthetic-only rules; **package map structure** (D-8) | DPIA; data classification; consent records |
| Licensing | Licence conflict | Repository Apache-2.0 (#78). AGPL PyMuPDF is an optional `.[pdf]` extra, excluded from the image (CI asserts this) | Decide before distributing or hosting PDF parsing (AGPL obligations); not legal advice |

## 9. Open owner decisions and access dependencies

1. **Merge in order:** #88, then #89 (stacked; rebased on #88 by merge), then #90, then this PR. Each needs CI passing on its head.
2. **Protect `main`:**
   - Require pull requests, and the `test`, `dependency-audit`, `container` and `ui` checks.
   - Block force-pushes.
   - Add CODEOWNERS for `.github/workflows/`.

   This is an admin setting (D-3).
3. **Redeploy the hosted demo** from the merged commit:
   - point Render at `main` or a release tag instead of `deploy/render-free-demo`;
   - confirm `/health` shows that commit;
   - re-run section 5;
   - check whether Render's edge guarantees a client-IP header (D-13).

   The free plan has no cost; no paid resources are needed.
4. **Reopen issue #5** and run the private procedure (D-2).
5. **Package map (D-8):** confirm that the package supplier agreed to publishing its structure, or replace it with a synthetic structure.
6. **Container risk:** accept or mitigate the 47 HIGH findings with no fix (D-15).
7. **PyMuPDF/AGPL path** for any distributed or hosted PDF parsing.
8. **Qualified tax-professional review** of every supported formula, starting with lines 16 and 34–37.
9. **Foundry:** an approved tenant, the roles from #89 as groups, and the acceptance checklist.
10. **Production data:** approval of the production design before any real taxpayer data. Building it is a separate project.

## 10. Final release recommendation

- **Now:** do not release. The hosted demo is a stale build, `main` is unprotected, and issue #5 is mislabelled.
- **Synthetic-demonstrator RC:** after items 1–3 of section 9, tag the merged commit (for example `v0.4.0-rc1`) and record the CI run and the hosted acceptance results against that commit. The RC would be fit for synthetic reviewer demonstrations only.
- **Filing, real data or production:** not before the qualified tax review, the issue #5 decision and the section 8 controls, each independently reviewed.

## Cross-model comparison

The independent review available in the repository is [CURRENT_RELEASE_STATUS_2026-12-15.md](CURRENT_RELEASE_STATUS_2026-12-15.md) (PR #87). No separate ChatGPT transcript was available to this audit; if there is one, attach it and it will be reconciled against the same evidence.

| Topic | That review | This audit | Resolution, by evidence |
|---|---|---|---|
| Main commit | `2df70be` | `755fae1` (one merge later) | GitHub branch API |
| Issue #5 | Closed is not resolved | Same; adds a procedure and a reopen action | Issue body and events |
| Hosted | Not verified | Tested: **not accepted** (stale build, no hardening) | Live service, section 5 |
| Tax | Lines 17–24 are evidence totals; scope must not be overstated | Agrees. Found two silent zeros and the capital-loss pass-through. Lines 27–38 added | IRS forms and instructions; tests |
| Foundry | Prepared, not deployed | Agrees. Found three unbacked properties and unspecified actions and roles | Preflight; ontology |
| Security | Partially hardened | Agrees for code. The hosted build has none of it; CSP gap; rate-limit keying; unprotected `main` | Headers; API; `RateLimitMiddleware` |

No disagreement was resolved by consensus. Each row cites the evidence used.



## Post-graph-merge verification — 2026-12-15 (latest snapshot)

This section supersedes the earlier open-PR and pre-merge status statements above. Historical audit findings remain in place unless explicitly marked resolved below.

- **Current `main`:** `4b7ac328ad94f91f132adf25eb866f65e85587dc`, merge commit for [PR #92](https://github.com/mr-cri-spy/dragdata/pull/92).
- **PRs #88–#92:** all merged. PR #92 adds graph node-type filtering, node/relationship counts, focus-first labels with an all-labels option, a selected-node inspector, adjacent-edge highlighting, keyboard activation and a responsive stacked mobile layout.
- **CI:** [PR #92 run #338](https://github.com/mr-cri-spy/dragdata/actions/runs/49490548817) passed. **Post-merge main run #340** ([49491869068](https://github.com/mr-cri-spy/dragdata/actions/runs/49491869068)) completed successfully; container, UI, test and dependency-audit jobs all passed.
- **Issue #5:** reopened and remains open. Its two transaction-date differences are still unresolved. The issue body records that the 39 package checks do not test date equivalence; an authorized reviewer must inspect the exact broker statement fields and trade confirmations locally and preserve the decision in the private case record.
- **Open pull requests:** none after closing superseded documentation PR #93 without merging it. The canonical status is refreshed in [STATUS.md](STATUS.md).

### Updated readiness boundaries

| Workstream | Latest status | Evidence / remaining gate |
|---|---|---|
| Graph/UI engineering | IMPLEMENTED in #92; CI PASS | Browser acceptance of the new graph interactions on desktop and narrow mobile has not been independently run in this audit. Local UI acceptance in the earlier report does not cover the D3 graph because the CDN was blocked. |
| Hosted Render acceptance | NOT ACCEPTED / NOT VERIFIED | Prior audit found a stale Render branch/build without merged hardening. A fresh direct fetch of the Render root and `/health` was inaccessible from this review environment. No deployment, build-identity confirmation or hosted acceptance is claimed. |
| Private evidence | BLOCKED | Issue #5 is open; source records must be reviewed locally. No private documents or values were accessed in this update. |
| Tax correctness | ENGINEERING IMPLEMENTATION, NOT PROFESSIONALLY APPROVED | #88's Form 1040 lines 27–38 are merged with fail-closed evidence requirements and documented unsupported cases. Supporting schedules and eligibility determinations remain outside scope. No qualified tax professional review is recorded. |
| Foundry | EXPORT/SPECIFICATION READY FOR REVIEW; TENANT NOT DEPLOYED | #89's property/action/role specification fixes are merged; preflight is not tenant deployment. No tenant upload or Workshop acceptance is evidenced. |
| Production security | NOT PRODUCTION-READY | #90's CSP is merged and CI passed. Branch protection, production identity/RBAC, tenant isolation, durable encrypted storage, managed secrets, audit/retention, backups/restore, threat model and independent review remain outstanding. |

### Remaining owner decisions and independent gates

1. Enable branch protection on `main` and require the intended checks. The repository security document states branch protection is currently off; the GitHub connector used for this audit could not read the administrator-only branch-protection endpoint.
2. Re-run hosted acceptance after the owner authorizes and performs the Render branch/build update. Verify `/health` commit identity before testing the UI/API.
3. Complete the private issue #5 review without exposing source PDFs or transaction values publicly.
4. Decide whether publishing the real package's document/form structure is consented; otherwise replace it with a synthetic package map.
5. Accept or mitigate the 47 HIGH container findings with no published fix; complete the PyMuPDF/AGPL licensing decision before relevant distribution or use.
6. Obtain qualified tax-professional review of every supported formula and its year-specific IRS source.
7. Obtain explicit tenant authorization and execute the Foundry acceptance checklist before any upload.
8. Complete production security controls and independent legal/privacy/security approvals before any real taxpayer-data use.

**Release decision remains unchanged:** DragData is a synthetic engineering demonstrator, not filing-ready or production-ready. Green CI proves the configured repository checks for the tested commit; it does not prove hosted acceptance, private evidence correctness, tax-professional approval, Foundry deployment or production security.



## Final state reconciliation — 2026-12-15 (after PR #94)

This is the latest repository snapshot and supersedes the prior post-graph-merge snapshot above.

- **Current `main`:** `75c1c35ae0c8f0aea61cd0405235fc69e3110a65`; PR #94 was merged at this commit.
- **Latest main CI:** [run #342](https://github.com/mr-cri-spy/dragdata/actions/runs/49493330057) completed successfully.
- **Documentation reconciliation:** [PR #94](https://github.com/mr-cri-spy/dragdata/pull/94) merged. It refreshes `docs/STATUS.md` and appends this current-state update. PR #93 remains closed without merging.
- **Open PRs:** none at this snapshot. **Open issue:** #5 only.
- **Issue #5:** still open; the issue explicitly says the two transaction-date discrepancies are unresolved pending authorized local inspection of broker statement fields and trade confirmations. No private evidence was accessed in this final status pass.
- **Hosted service:** the Render `/health` URL could not be fetched by the available review environment. Therefore current deployed commit, headers, request limits, error-state behavior and graph UI remain NOT VERIFIED here. Do not infer hosted acceptance from green CI.
- **Branch protection:** repository security docs state it is off. The GitHub integration received HTTP 403 on the branch-protection endpoint, so no settings change or independent confirmation could be made.
- **Graph/UI:** PR #92 and its CI are merged/passing; actual post-merge desktop/mobile browser acceptance remains outstanding.
- **Foundry:** no authorized tenant deployment or Workshop acceptance is evidenced.
- **Security and compliance:** 47 HIGH image findings without published fixes, PyMuPDF/AGPL licensing, production identity and tenant isolation, encrypted durable storage, managed secrets, audit/retention, backups/restore, threat model, independent review and legal/privacy approval remain open owner gates.
- **Release decision:** unchanged — synthetic engineering demonstrator only; not production-ready, not filing-ready and not approved for real taxpayer data.

### What this review did and did not do

Completed: reconciled the repository state after PR #94, verified the main CI result, confirmed PR #94 merge, and confirmed issue #5 remains open.

Not performed: private source-document review, branch-protection mutation, Render deployment, hosted browser acceptance, Foundry tenant upload, qualified tax review, licensing/legal approval or production security sign-off. These require private evidence, owner credentials/authorization, a tenant, or independent professional authority.
