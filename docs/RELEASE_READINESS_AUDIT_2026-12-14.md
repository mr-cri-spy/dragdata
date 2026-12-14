# DragData release-readiness audit — 2026-12-14

**Current main:** `7742872735c060af45fc3f6ba88456baf001cdfe` (PR #40 merge; verified from GitHub branch metadata).
**Quality workflow:** push run [#49323186711](https://github.com/mr-cri-spy/dragdata/actions/runs/49323186711), run #186, completed successfully on this exact main SHA.
**Purpose:** distinguish implemented engineering from evidence still required for real-tax workflow, Foundry deployment, hosted UI acceptance, and production security.
**Data boundary:** synthetic/public IRS data only in public services and CI. Private taxpayer PDFs, values, manifests, and identifiers must remain in an approved private environment.

## Executive finding

DragData is a working, test-backed temporal tax knowledge-graph demonstrator. Main now includes the reviewer-first return-line UI, API hardening, container and supply-chain checks, and a scripted synthetic reviewer walkthrough. It is not a complete tax-preparation workflow, has not been deployed to a Palantir Foundry tenant, and is not approved for production taxpayer data.

The GitHub Actions quality workflow passed on current main. This is CI evidence, not proof of hosted browser rendering, tax-law correctness, a private case reconciliation, production security approval, or Foundry deployment.

## Current merged engineering

The following PRs are merged into main:

| PR | Merged change | Evidence / boundary |
|---|---|---|
| #32 | Release-readiness audit documentation | Historical audit; this document supersedes its stale merge-state summary. |
| #33 | Request-body size limit | Default 64 KiB ASGI request cap with 413 handling and regression coverage; does not replace upstream proxy limits or a full DoS review. |
| #34 | HTTP hardening | Security headers, query-string access-log redaction, per-process token-bucket rate limiting, optional shared API-key digest gate, and D3 7.9.2 SRI pin. The key gate is off by default and is not identity/role authentication; no tenant isolation or distributed rate-limit store. |
| #35 | CI, dependency and container hardening | Least-privilege workflow permissions, SHA-pinned actions, dependency audit, hardened container smoke test, Trivy image scan and inventory artifact. On the reviewed head: 0 CRITICAL and no findings with an available fix; 47 HIGH, 59 MEDIUM, 68 LOW and 16 UNKNOWN Debian findings had no published fix and remain an owner risk decision. |
| #36 | Reproducible reviewer walkthrough | 15 scripted checks, including SUPPORTED and BLOCKED evidence traces, unknown-output 404, and Foundry specification explicitly distinguished from deployment. |
| #37 | Reviewer/leadership documentation package | Reviewer package, status and acceptance documents. Some statements in the original package were accurate only for its earlier baseline and should not be read as current merge status. |
| #39 | Reviewer-first return-line UI | Searchable synthetic Form 1040 line list, selected-line lineage, explanation and rule/source context, raw payload under Technical details, tax-year/as-known-on controls, comparison, secondary full graph, responsive and keyboard-oriented UI. UI has not yet passed independent hosted desktop/mobile browser acceptance. |
| #40 | Homepage smoke-test correction | Replaced the obsolete graph-first heading assertion with checks for the reviewer-first UI. |

PR #38 was superseded and closed; it is not part of the merged release history.

## Current verification

- GitHub reports `main` at `7742872735c060af45fc3f6ba88456baf001cdfe`.
- The post-merge `push` quality workflow for that exact SHA completed with conclusion `success` (run #49323186711).
- PR #40's PR checks were reported green before merge; the post-merge push run is independently confirmed.
- PR #39's UI code is merged, but the owner/reviewer must still inspect the hosted interface at desktop and mobile widths and exercise line selection, trace, year comparison, as-known-on redraw, keyboard navigation and narrow-screen layout.
- A stale Render browser tab previously showed the Swagger interface rather than the reviewer-first screen. Do not treat that tab as evidence of a successful UI deployment. Confirm the current hosted build and browser experience before calling the UI acceptance gate complete.
- The PR #36 scripted local walkthrough and PR #37's earlier hosted synthetic checks are useful evidence, but do not substitute for a fresh run against the exact current main build.

## Requirement-by-requirement status

| Requirement | Current evidence | Status |
|---|---|---|
| Bitemporal graph and historical queries | Temporal node/arc model, snapshots, history and comparison APIs | Implemented in demonstrator |
| Synthetic deterministic calculations | Narrow, year-specific calculation catalogue and regression tests | Implemented for documented scope only |
| Missing-evidence blocking | Calculation and evidence endpoints preserve missing/blocked states | Implemented in demonstrator |
| Output-to-source trace | `POST /v2/trace/evidence` traces synthetic output fields through calculation/rule versions to submitted synthetic documents | Implemented; request-scoped |
| Reviewer-first line UI | PR #39 merged; UI tests included in current quality workflow | Merged; hosted desktop/mobile acceptance pending |
| Real-package reconciliation | Issue #5 records a private 39-check result (8 source-to-output, 16 cross-form, 15 arithmetic) | Previously reported; not independently rerun in this audit |
| Form 8949 date exception | [Issue #5](https://github.com/mr-cri-spy/dragdata/issues/5) remains open; two private 1099-B/Form 8949 transaction-date differences need broker-source review | Not resolved |
| Complete private document coverage | OCR/page-region provenance and complete field-level mapping remain open | Not achieved |
| Tax-law correctness | Ruleset is narrow; no qualified tax-domain approval documented | Not achieved |
| Complete Form 1040 / amount owed | Schedule 1 income and adjustments and full final amount-owed calculation are not supported | Not achieved |
| Foundry export and preflight | Synthetic datasets, ontology specification and structural preflight exist | Prepared; not deployed |
| Live Foundry ontology/Workshop | No authorized tenant or deployment evidence | Not achieved |
| Production authentication/tenant isolation | Optional shared-key gate is off by default; it has no identities/roles and no tenant isolation | Not achieved |
| Production security approval | No independent threat-model review, penetration test, complete image-risk disposition, incident/backup controls or legal/privacy approval evidenced | Not achieved |
| Repository governance | GitHub branch metadata reports `main` protected=false and required checks disabled | Not achieved |
| Public synthetic demo | Render deployment was previously reported; current hosted UI acceptance/build freshness needs verification | Not independently accepted for current UI |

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
5. Scan dependencies and the built container image; disposition all unresolved image findings; conduct application security testing and an independent penetration test.
6. Resolve PyMuPDF AGPL-3.0/commercial licensing and add an explicit repository license decision before hosted/client use.
7. Enable protected-branch rules and require successful CI checks before merge. Current main is not protected.
8. Obtain written security, privacy/legal, operational, and tax-domain approvals for the precisely documented release scope.

**Exit evidence:** completed test reports, policy decisions, control owners, approved residual-risk register, recovery exercise, and written approvals. Code presence alone is not approval.

## Safe immediate operating mode

Until all applicable gates are closed:

- Keep the public Render service synthetic-only; never submit private taxpayer documents or values.
- Do not use the public service for real tax preparation, customer onboarding, filing, or storage.
- Keep GCP and other paid infrastructure untouched unless the owner explicitly approves the cost and scope.
- Do not claim a live Foundry/Fabric deployment or production security approval.
- Preserve issue #5 as unresolved until the private source evidence is reviewed.
- Do not claim the reviewer-first UI is live/accepted until the hosted build and desktop/mobile browser journey are verified.

## Reviewer handoff checklist

- [ ] Fresh-clone reviewer reproduces the documented demo on the exact current main commit.
- [ ] Hosted Render build is confirmed to include the reviewer-first UI.
- [ ] Desktop and mobile browser acceptance completed for line selection, trace, year comparison, as-known-on redraw, keyboard access and responsive layout.
- [ ] Live synthetic demo checks health, API docs, year catalogue, synthetic calculation, missing-evidence blocking, year comparison, correction replay, evidence trace, and export/preflight artifacts.
- [ ] Container build and image vulnerability scan reviewed; unresolved Debian findings receive an explicit owner disposition.
- [ ] All-ref privacy/history review complete, including forks/caches where accessible.
- [ ] Private package coverage and Form 8949 discrepancy reviewed locally.
- [ ] Qualified tax reviewer signs off the supported calculation scope.
- [ ] Foundry tenant deployment and Workshop acceptance journey completed.
- [ ] Threat model, security tests, tenant isolation, backup/restore, retention/deletion and incident response approved.
- [ ] Dependency licensing decision recorded.
- [ ] Protected-branch rules and required CI checks enabled.
- [ ] Final reviewer and owner approvals recorded.

## Accurate external description

> DragData is a working, test-backed temporal tax knowledge-graph demonstrator with versioned historical relationships, synthetic evidence-aware calculations, source-to-output tracing, RDF/OWL interoperability, a reviewer-first return-line interface, and a prepared synthetic Foundry export. The current main branch passes its GitHub quality workflow. The project is not a complete tax-preparation product, has not been deployed to a Foundry tenant, and is not approved for production taxpayer data. Hosted UI acceptance, real-case evidence coverage, qualified tax review, production security, and platform acceptance remain release gates.
