# DragData release-readiness audit — 2026-12-14

**Baseline:** `main` at `19894738e069849200676f7af6aa43e2809d2ef0` (merge of PR #31).
**Purpose:** distinguish implemented engineering from evidence still required for real-tax workflow, Foundry deployment, and production security.
**Data boundary:** synthetic/public IRS data only in public services and CI. Private taxpayer PDFs, values, manifests, and identifiers must remain in an approved private environment.

## Executive finding

DragData is a working, test-backed temporal tax knowledge-graph demonstrator. It is not a complete tax-preparation workflow, has not been deployed to a Palantir Foundry tenant, and is not approved for production taxpayer data.

This audit is a documentation and source review. It does not claim to have run the private source package, performed a penetration test, obtained tax-professional approval, or accessed a Foundry tenant.

## Baseline evidence

- `main` points to merge commit `19894738e069849200676f7af6aa43e2809d2ef0`, which merges PR #31 (Render free-demo blueprint).
- PR #30 (output-to-evidence trace) and PR #31 are merged.
- The repository quality workflow includes pytest, regeneration and preflight of the synthetic Foundry export, and Ruff static checks.
- At this baseline, the public API documentation states that the API has no authentication and evidence registration is stateless.
- At this baseline, the public security documentation records no authentication or rate limiting, no container image scan, no penetration test, no threat model, and unresolved PyMuPDF AGPL/commercial licensing.
- The public acceptance checklist still requires private evidence mapping, tax review, live Foundry acceptance, and production controls.
- GitHub branch metadata reports that `main` is not protected and has no required status checks configured.
- Issue #5 remains open: two source 1099-B/Form 8949 transaction-date differences require private source-level review.

## Subsequent engineering work under review (not merged into the audited baseline)

The following PRs were opened after the baseline above. Their GitHub `quality` workflow runs were observed as completed successfully at the time of this update. They remain **proposed changes**, not capabilities of `main`, until reviewed and merged:

| PR | Change | What the evidence supports | Remaining limitation |
|---|---|---|---|
| [#33](https://github.com/mr-cri-spy/dragdata/pull/33) | Request-body size limit | Adds a default 64 KiB ASGI request cap, rejects oversized declared and streamed bodies with 413, and adds regression tests. | Does not replace upstream proxy/server limits or a broader DoS review. |
| [#34](https://github.com/mr-cri-spy/dragdata/pull/34) | HTTP hardening | Adds defensive response headers, query-string access-log redaction, a per-process token-bucket limiter, and an optional shared API-key digest gate. | API-key gate is off by default and is not identity/role authentication; no tenant isolation, durable audit, or distributed rate-limit store. Proxy deployments may share one client bucket. |
| [#35](https://github.com/mr-cri-spy/dragdata/pull/35) | CI and supply-chain checks | Adds read-only workflow token permissions, SHA-pinned actions, dependency audits, hardened container smoke checks, and package inventory artifacts. | The PR explicitly does not add an OS-level image vulnerability scan; no independent penetration test is evidenced. |
| [#36](https://github.com/mr-cri-spy/dragdata/pull/36) | Reviewer demo reproducibility | Expands the scripted walkthrough to 15 checked steps, including SUPPORTED/BLOCKED evidence traces and explicit Foundry specification status; adds CI test coverage and refreshes transcript. | CI/in-process test and a reported hosted walkthrough are not an independent reviewer sign-off or tax validation. |

Do not describe these PRs as merged, deployed, or production approval. Re-check their merge status and CI before release. PR #32 is itself the audit-documentation change and also remains open at this snapshot.

## Requirement-by-requirement status

| Requirement | Evidence in repository | Status |
|---|---|---|
| Bitemporal graph and historical queries | Temporal node/arc model, snapshots, history and comparison APIs | Implemented in demonstrator |
| Synthetic deterministic calculations | Narrow, year-specific calculation catalogue and regression tests | Implemented for documented scope only |
| Missing-evidence blocking | Calculation and evidence endpoints preserve missing/blocked states | Implemented in demonstrator |
| Output-to-source trace | `POST /v2/trace/evidence` traces synthetic output fields through calculation/rule versions to submitted synthetic documents | Implemented; request-scoped |
| Real-package reconciliation | Historical 39-check result and narrow W-2/Form 1040 checks are documented | Previously reported; not independently rerun in this audit |
| Complete private document coverage | OCR/page-region provenance and complete field-level mapping remain open | Not achieved |
| Tax-law correctness | Ruleset is narrow; no qualified tax-domain approval documented | Not achieved |
| Form 8949 date exception | Issue #5 has unresolved private source checks | Not achieved |
| Foundry export and preflight | Synthetic datasets, ontology specification and structural preflight exist | Prepared; not deployed |
| Live Foundry ontology/Workshop | No authorized tenant or deployment evidence | Not achieved |
| Production authentication/tenant isolation | No identity-based authentication, authorization or durable tenant-isolated evidence store at baseline; PR #34 proposes an optional shared-key gate | Not achieved |
| Production security approval | No independent threat-model review, penetration test, OS image scan, incident/backup controls or legal/privacy approval evidenced | Not achieved |
| Repository governance | `main` currently has branch protection disabled and no required checks | Not achieved |
| Public synthetic demo | Render blueprint merged; deployment reported by operator separately | Deployment reported; live checks need independent reproduction |

## Mandatory gates before real taxpayer use

### A. Real-case evidence and calculation

1. Obtain owner-authorized access to the private source package in a private, access-controlled environment. Do not upload it to this public repository, public demo, or an unapproved cloud.
2. Inventory every input/output document locally. Record hashes, page counts, extraction status and document classification without publishing the manifest.
3. Complete page/region-level field provenance and OCR only where needed; manually review ambiguous and low-confidence fields.
4. Map every supported output field to source evidence, calculation dependencies, exact rule version, authority citation, and calculation run.
5. Resolve issue #5 against the original broker statement and trade confirmations. Determine whether either date affects holding-period classification; record the reviewer decision privately and preserve the original assertion.
6. Rerun all reconciliation checks after mapping changes. A consistency check against a completed return is not independent proof that the return or tax treatment is correct.
7. Obtain qualified tax-domain review for each supported formula, boundary condition, limitation, carryover, and exception. Keep unsupported calculations blocked and visibly labelled.

**Exit evidence:** private reviewer sign-off, a sanitized coverage matrix, reproducible test results, and no unresolved material evidence exception. Do not publish private source values or the sign-off package.

### B. Foundry deployment

1. Obtain an authorized Foundry tenant, project, and required permissions from the platform owner.
2. Confirm approval to upload synthetic/public IRS data only.
3. Regenerate the export from the reviewed release commit and retain its hash and preflight report.
4. Import datasets and instantiate the ontology in the authorized tenant.
5. Validate object keys, temporal fields, link endpoint resolution, all object/link types, and dataset parity.
6. Build and permission the Workshop reviewer journey; test source → evidence → calculation → rule version → output and historical replay.
7. Record deployment IDs, ontology/dataset versions, access policy, test evidence, and rollback procedure.

**Exit evidence:** actual tenant deployment IDs and a reviewer-reproduced acceptance journey. A local export or `READY_FOR_REVIEW` preflight is not a deployment.

### C. Production security and governance

1. Define the data classification, threat model, privacy/legal basis, jurisdiction, retention, deletion, and incident obligations.
2. Implement identity-based authentication, authorization, tenant isolation, least privilege, reviewer separation of duties, and auditable access/change events.
3. Implement encrypted durable storage, managed secrets, key rotation, backup/restore, and deletion verification.
4. Redact sensitive values from logs, metrics, traces, errors, and support artifacts. Add rate limits, request-size limits, abuse controls, monitoring, and alerting.
5. Scan dependencies and the built container image; conduct application security testing and an independent penetration test.
6. Resolve PyMuPDF AGPL-3.0/commercial licensing and add an explicit repository license decision before hosted/client use.
7. Enable protected-branch rules and require successful CI checks before merge. The baseline currently has branch protection disabled.
8. Obtain written security, privacy/legal, operational, and tax-domain approvals for the precisely documented release scope.

**Exit evidence:** completed test reports, policy decisions, control owners, approved residual-risk register, recovery exercise, and written approvals. Code presence alone is not approval.

## Safe immediate operating mode

Until all applicable gates are closed:

- Keep the public Render service synthetic-only and unauthenticated only as a clearly labelled demo; never submit private taxpayer documents or values.
- Do not use the public service for real tax preparation, customer onboarding, filing, or storage.
- Keep GCP and other paid infrastructure untouched unless the owner explicitly approves the cost and scope.
- Do not claim a live Foundry/Fabric deployment or production security approval.
- Preserve issue #5 as unresolved until the private source evidence is reviewed.

## Reviewer handoff checklist

- [ ] Fresh-clone reviewer reproduces the documented demo on the exact release commit.
- [ ] Live Render reviewer checks health, API docs, year catalogue, synthetic calculation, missing-evidence blocking, year comparison, correction replay, evidence trace, and export/preflight artifacts.
- [ ] Container build and image vulnerability scan complete.
- [ ] All-ref privacy/history review complete, including forks/caches where accessible.
- [ ] Private package coverage and Form 8949 discrepancy reviewed locally.
- [ ] Qualified tax reviewer signs off the supported calculation scope.
- [ ] Foundry tenant deployment and Workshop acceptance journey completed.
- [ ] Threat model, security tests, tenant isolation, backup/restore, retention/deletion and incident response approved.
- [ ] Dependency licensing decision recorded.
- [ ] Protected-branch rules and required CI checks enabled.
- [ ] Final reviewer and owner approvals recorded.

## Accurate external description

> DragData is a working, test-backed temporal tax knowledge-graph demonstrator with versioned historical relationships, synthetic evidence-aware calculations, source-to-output tracing, RDF/OWL interoperability, and a prepared synthetic Foundry export. The project is not a complete tax-preparation product, has not been deployed to a Foundry tenant, and is not approved for production taxpayer data. Real-case evidence coverage, qualified tax review, production security, and platform acceptance remain release gates.
