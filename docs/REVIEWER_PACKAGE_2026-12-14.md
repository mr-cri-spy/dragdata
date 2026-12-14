# DragData reviewer package — 14 December 2026

**Audience:** technical reviewer and company leadership.
**Baseline evaluated:** `main` at `19894738e069849200676f7af6aa43e2809d2ef0` (merge of PR #31).
**Data boundary:** every check below used synthetic or IRS-public data. No private taxpayer document or value was used, uploaded or published.

## 1. Bottom line

DragData is a working, test-backed temporal tax knowledge-graph demonstrator. Its documented reviewer journey reproduces from a fresh clone and on the live synthetic demo. It is **not** production-ready: tax-domain review, Foundry deployment, production security controls, decisions on base-image vulnerabilities that have no published fix, and an owner decision on one privacy item in Git history are still open.

This evaluation found five engineering defects or gaps. Each is fixed in its own open pull request with green CI. None of these PRs has been merged or deployed, so the live demo still runs the baseline code.

## 2. What to open

| Item | Link |
|---|---|
| Live synthetic demo (unauthenticated, synthetic data only) | https://dragdata-demo-5b2y.onrender.com — API docs at `/docs` |
| Scripted walkthrough against the live demo | `python scripts/reviewer_demo.py --base https://dragdata-demo-5b2y.onrender.com` (15 steps after PR #36; 11 on `main`) |
| Release-readiness audit | [PR #32](https://github.com/mr-cri-spy/dragdata/pull/32) |
| Fixes from this evaluation | [#33](https://github.com/mr-cri-spy/dragdata/pull/33), [#34](https://github.com/mr-cri-spy/dragdata/pull/34), [#35](https://github.com/mr-cri-spy/dragdata/pull/35), [#36](https://github.com/mr-cri-spy/dragdata/pull/36) |

A free Render instance sleeps after 15 minutes without traffic; the first request can take about a minute.

## 3. Exact versions

| What | Value |
|---|---|
| `main` baseline | `19894738e069849200676f7af6aa43e2809d2ef0`, tree `73a61f40e94352268d095feb78c151b8b6e5c5a6` |
| Baseline CI | [run 49293712546](https://github.com/mr-cri-spy/dragdata/actions/runs/49293712546): 161 passed, Foundry preflight `READY_FOR_REVIEW`, Ruff passed |
| Live demo build | Render service `dragdata-demo-5b2y` (separate free "DragData Demo" workspace, Singapore). Deploy `dep-dcfuuregekts73eg7f9g` of commit `0b38fa95ef29da7417fdf67f07ed2e5f52f82449` on `deploy/render-free-demo`, whose tree is **identical** to the `main` baseline (`73a61f40…`). |
| Live demo base image | `python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34` |
| PR heads at the time of writing | #33 `26e69470`, #34 `9497007e`, #35 `a7e964ea`, #36 `4547d2a4`, #32 `451d6081` |

## 4. Results

Legend: **PASS** verified with evidence · **FAIL** verified defect · **BLOCKED** cannot be done with available access · **NOT TESTED** not run in this evaluation.

### 4.1 Fresh-checkout reproduction (Python 3.11.18, new virtual environment)

| Step | Result | Evidence |
|---|---|---|
| `git clone`, `pip install -e ".[dev]"` | PASS | Resolved fastapi 0.168.0, starlette 1.10.0, uvicorn 0.57.0, pydantic 2.14.4, pymupdf 2.2 |
| `pytest -q` | PASS | 161 passed, 2 warnings — same count as baseline CI |
| Ruff, CI rule selection | PASS | `ruff check --select E4,E7,E9,F src tests`: all checks passed |
| Synthetic Foundry export + preflight | PASS | `READY_FOR_REVIEW`; 16 of 16 object datasets; 470 object rows, 257 link rows; 0 errors, 0 warnings |
| `uvicorn` + `scripts/reviewer_demo.py` | PASS | 11 of 11 checks, including both negative cases |
| Recorded transcript matches a fresh run | FAIL → fixed in #36 | Reproducibility hashes in `DEMO_TRANSCRIPT.md` were stale; all other content matched |
| Reproducibility hash is deterministic | PASS | Identical across `PYTHONHASHSEED` 0, 1, 12345 and random, and between local and live runs |

Informational, not CI gates: the default Ruff rule set reports 81 style findings and `ruff format --check` would reformat 39 files.

### 4.2 Live synthetic demo (checked 14 Dec 2026, ~14:00–14:48 UTC)

| Check | Result | Observed |
|---|---|---|
| `/health` | PASS | 200, `{"status":"ok","project":"dragdata","mode":"synthetic_demo"}` — [screenshot](evidence/2026-12-14/render-01-health.png) |
| API docs `/docs` | PASS | Swagger UI "DragData Tax Knowledge Graph" 0.1.0 — [screenshot](evidence/2026-12-14/render-02-swagger-docs.png) |
| Year catalogue `/v2/years` | PASS | Years 2024, 2025, 2026; 134 node versions, 257 arc versions — [screenshot](evidence/2026-12-14/render-03-years.png) |
| Synthetic calculation 2025 | PASS | Case `SYNTHETIC-MFJ-2025`; wages 200000 on line 1a with rule `wages@2025` and an irs.gov source |
| Missing-evidence blocking | PASS | With SALT evidence dropped: SALT, itemized total, deduction, total deductions and taxable income are `BLOCKED` with `null` values; unrelated wages still compute — [screenshot](evidence/2026-12-14/render-04-missing-evidence-blocked.png) |
| Year comparison 2024 vs 2025 | PASS | 14 changes: 4 unchanged, 4 rule changed, 2 layout changed, 4 property changed |
| Correction replay | PASS | Deduction 30000 → 31500, taxable income 178200 → 176700; hashes differ; record times labelled simulated; hash equals the local run — [screenshot](evidence/2026-12-14/render-05-correction-replay.png) |
| Lineage from W-2 box 1 | PASS | 3 downstream paths |
| Printed-line resolution | PASS | Form 1040 line 13a (2025) → `out:1040:qbi-deduction` |
| Evidence trace, documented output | PASS | `SUPPORTED`, value 200000, documents `SYNTHETIC-W2-A` and `-B`; knowledge fingerprint equals the local run — [screenshot](evidence/2026-12-14/render-07-trace-wages-supported.jpg) |
| Evidence trace, missing evidence | PASS | Taxable income `BLOCKED`, value `null` — [screenshot](evidence/2026-12-14/render-08-trace-taxable-income-blocked.png) |
| Negative cases | PASS | Mistyped `drop` id → 422; `as_of` before any knowledge → 422 |
| Browser UI | PASS | 2025 package map renders — [screenshot](evidence/2026-12-14/render-00-browser-ui.jpg) |
| History of W-2 box 1 | PASS | One version valid 2024–2025, recorded 2026-12-11T12:00Z, `verified_irs_form`, irs.gov source |
| Foundry ontology endpoint | PASS | Status "SPECIFICATION — not deployed. No Foundry tenant is available to this project." |
| Evidence trace, unknown output | PASS | 404, `'out:1040:not-a-field' is not an output of this run` — [screenshot](evidence/2026-12-14/render-09-trace-unknown-output-404.png). OpenAPI does not declare the 404 response (minor documentation gap) |
| Foundry export and preflight | PASS (CI and local) | Not served by the API; regenerated and preflighted in every CI run and locally |

### 4.3 Quality and security gates

| Gate | Result | Evidence |
|---|---|---|
| Unit and integration tests | PASS | Baseline 161; with #33–#36 merged together locally: 201 passed |
| Static checks (CI selection) | PASS | Baseline and every PR |
| Dependency audit, Python | PASS | `pip-audit`, PyPI advisories, 55 pinned packages: no known vulnerabilities. In CI (#35) the PyPI and OSV services both report none |
| Docker build | PASS | Built on Render for the live demo. Built and smoke-tested in #35 CI ([run 49314964872](https://github.com/mr-cri-spy/dragdata/actions/runs/49314964872)): non-root UID 10001, read-only filesystem, all capabilities dropped, `HEALTHCHECK` healthy, pip absent from the runtime image |
| Image vulnerability scan, Python packages | FAIL → fixed in #35 | First run ([49308534540](https://github.com/mr-cri-spy/dragdata/actions/runs/49308534540)) found 15 advisories in the base image's bundled pip 24.0 and setuptools 79.0.1. After the Dockerfile upgrade: no known vulnerabilities |
| Image vulnerability scan, OS and bundled packages | FAIL → fixed in #35 | Trivy v0.77.0, owner-approved and checksum-verified, in CI. The first scan ([49313160394](https://github.com/mr-cri-spy/dragdata/actions/runs/49313160394)) found 10 fixable HIGH findings: 9 in Debian glibc, OpenSSL and zstd, and 1 for setuptools 70.3.0 declared in pip's bundled SBOM. Fixed by applying Debian security updates and removing pip from the runtime image, with no suppression. Final scan ([49314964872](https://github.com/mr-cri-spy/dragdata/actions/runs/49314964872)): **0 CRITICAL; 0 findings with a fix at any severity** |
| Unfixed base-image findings | Owner decision | 47 HIGH, 59 MEDIUM, 68 LOW and 16 UNKNOWN Debian findings have no published fix. Full Trivy JSON is in the #35 `dragdata-image-inventory` artifact |
| Request-size abuse | FAIL → fixed in #33 | A 200 MB JSON body was accepted (HTTP 200) and raised server memory from ~75 MB to ~690 MB, above the 512 MB free instance. After the fix: 413 in ~10 ms, no memory growth |
| Rate limiting, headers, log redaction | Not on `main` → added in #34 | Live uvicorn check: 60 × 200 then 429s; `/health` still 200; no query strings in access logs |
| Penetration test, threat model | NOT TESTED | Requires an independent assessor |

## 5. Security review

| Area | Baseline `main` | Proposed (open PRs) | Still required before real taxpayer data |
|---|---|---|---|
| Authentication | None | Optional shared-key gate, off by default (#34) | Identity-provider sign-in, user identities |
| Authorization | None | — | Roles, reviewer separation of duties |
| Rate limiting and abuse | None; unbounded request bodies | Per-client rate limit (#34); 64 KiB body cap (#33) | Distributed limits; correct client attribution behind the proxy; monitoring and alerting |
| Logging | Access logs include query strings | Query strings removed (#34) | Audit trail for access, evidence changes, approvals, exports; log retention policy |
| Tenant isolation | Not applicable: stateless, no stored data | — | Tenant-isolated design before any stored evidence |
| Persistence, retention, deletion | Application stores nothing; Render keeps platform request logs | — | Encrypted durable store, retention schedule, verified deletion, subject-rights workflow |
| Secret management | No application secrets; GCP workflow uses OIDC federation | Key digests only, no plaintext keys (#34) | Managed secret store and rotation |
| Browser, CI and image supply chain | D3 from a floating tag without integrity; actions on major tags; image not scanned | D3 pinned with SRI; actions pinned to SHAs; read-only CI token; Trivy gate; Debian security updates and no pip in the runtime image (#34, #35) | Content-Security-Policy for HTML pages; branch protection with required checks |

## 6. Git history privacy review

Scope: all 62 reachable refs (31 branches, 30 pull-request head refs, 1 pull-request merge ref; there are no tags, releases or wiki), all 257 commits and all 379 distinct file versions.

- No credentials, private keys, tokens, connection strings, SSN/EIN/ITIN-shaped values, card or account numbers, e-mail addresses, phone numbers or street addresses were found. All 305 long-digit matches were GitHub Actions run/job IDs or URL IDs.
- No PDF, image, spreadsheet, archive, manifest, key or `.env` file was ever committed.
- Push events since the repository was created show no force-pushes, and every pushed commit is still reachable, so no orphaned commits exist.
- Issue and pull-request text (84 bodies and comments) contained no matches.
- **Open item for the owner:** early test fixtures contained numeric values that later commits replaced with values described as synthetic. The earlier values remain in public history, and related values are still in the current test suite. Whether any of them derive from the private sample can only be decided by comparing them locally against the private package. The affected object IDs were given to the owner privately and are deliberately not listed here. No history was rewritten.

If the owner confirms sample-derived values, the remediation plan is:

1. Freeze merges and record the current SHA of every ref.
2. Replace any affected values still on `main` with clearly synthetic values through a normal pull request.
3. Take an encrypted private mirror backup, then rewrite every branch with `git filter-repo --replace-text` and force-push all branches.
4. Ask GitHub Support to purge pull-request refs and cached views, because `refs/pull/*` cannot be rewritten by users.
5. Verify with a fresh mirror clone that no affected value remains in any ref.
6. Update documentation that cites commit SHAs, and notify collaborators to re-clone.

This plan needs the owner's written approval before it starts.

## 7. Open blockers and the evidence that closes them

| # | Blocker | Owner | Evidence required |
|---|---|---|---|
| 1 | Possible sample-derived values in test history | Repository owner | A private, dated record of the local comparison; if positive, approval and verification of the plan above |
| 2 | Base-image vulnerabilities with no published fix (47 HIGH, 59 MEDIUM, 68 LOW, 16 UNKNOWN) | Owner | Recorded accepted exceptions with owners and review dates, or a move to a smaller base image; re-scan of the release image digest |
| 3 | Merge and redeploy | Owner | Merged commit SHA, green CI on it, and the live demo redeployed from it (today it runs the baseline, without #33–#36) |
| 4 | Branch protection and required checks | Repository admin | Protected `main` requiring the `test`, `dependency-audit` and `container` checks |
| 5 | Form 8949 date discrepancy ([issue #5](https://github.com/mr-cri-spy/dragdata/issues/5)) | Owner with private sources | Private source-level decision; unchanged by this work |
| 6 | Tax correctness | Qualified tax professional | Written review of each supported calculation |
| 7 | Foundry deployment | Platform owner | Authorized tenant, deployment IDs and a reviewer-run acceptance journey |
| 8 | Production security | Owner and independent assessor | Threat model, penetration test, identity-based access control, tenant isolation, encrypted storage, backup/restore and incident-response evidence |
| 9 | PyMuPDF AGPL-3.0/commercial licence | Owner or legal | Recorded decision. The hosted image installs PyMuPDF even though the API never imports it |

## 8. What this package does not claim

No tax-professional approval, no Foundry or Fabric deployment, no penetration test or security certification, no production readiness and no validation against private taxpayer data. Passing CI shows that the configured checks passed; it does not establish tax correctness.
