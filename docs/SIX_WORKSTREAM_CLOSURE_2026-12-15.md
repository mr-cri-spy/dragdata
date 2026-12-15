# Six-workstream release closeout — 2026-12-15

**Release commit:** `6d68431b3182881d80ed85ea2881d99289635173`  
**Scope:** synthetic demonstrator only. This report does not approve production, tax filing, or real taxpayer-data use.

## Verified release baseline

- PR #109 is merged to `main` at the release commit above.
- GitHub Actions quality run [#364](https://github.com/mr-cri-spy/dragdata/actions/runs/49534525710) completed successfully. Its four jobs passed: 559 tests (2 warnings), dependency audit, hardened container and browser UI.
- The test job regenerated the synthetic Foundry export and reported `READY_FOR_REVIEW`; Ruff, mypy and the tracked-tree privacy scan passed.
- The container job ran `scripts/hosted_acceptance.py` against the exact image built from this commit. It reported **HOSTED ACCEPTANCE: ALL CHECKS PASSED**, including the optional rate-limit burst against the isolated CI container. This is not a test of the public Render host.
- The UI job ran Playwright against a local server built from the same commit and passed. It covers the line explorer, responsive desktop/mobile layouts, keyboard navigation and simulated error/loading/missing-evidence states. The full D3 graph is not covered by this automated script.
- Render Blueprint `exs-dcfuuoqvcj2c73ei1hm0` now tracks `main`. Existing service `dragdata-demo-5b2y` deployed commit `6d68431b3182881d80ed85ea2881d99289635173`; Render recorded a successful build and deployment. Service logs show `GET /health` and `GET /` returning HTTP 200. The service remains on the Free plan in Singapore, and automatic service deploys are off.
- Public-host acceptance [workflow run #1](https://github.com/mr-cri-spy/dragdata/actions/runs/49539731713) completed successfully against `https://dragdata-demo-5b2y.onrender.com`, verifying the exact deployed app commit `6d68431b3182881d80ed85ea2881d99289635173`. The 12 HTTP assertions passed (health/build identity, security headers, CSP, body-size enforcement, JSON errors, synthetic-only enforcement, missing-evidence blocking, as-of boundary and year comparison). The Chromium UI suite passed for desktop/mobile layout, keyboard navigation, loading/error/missing-evidence states and CSP. The quality workflow [#369](https://github.com/mr-cri-spy/dragdata/actions/runs/49539731714) also passed all four jobs. These automated checks do not replace manual full-graph, cross-browser/device, screen-reader, 200% zoom and slow-network checks.

## Six workstreams

| # | Workstream | Current status | Evidence / completion condition |
|---|---|---|---|
| 1 | Private broker evidence review — Issue #5 | **BLOCKED — authorized local reviewer** | Two 1099-B/Form 8949 date discrepancies remain unresolved. The exact broker statements, corrected statements, trade confirmations and completed Form 8949 must be compared locally. Do not put source PDFs, dates, amounts, names, account identifiers or manifests in this repository, public CI, chat or Foundry. Close Issue #5 only after both private D1/D2 decision records exist and a values-free status is posted. |
| 2 | Independent tax-professional review | **BLOCKED — qualified reviewer** | No qualified tax professional has reviewed the formulas. Review `SUPPORTED_SCOPE_FORM1040.md`, `CALCULATION_BOUNDARIES.md`, `CALCULATION_CATALOGUE.md` and `SOURCE_VERIFICATION_2026-12-15.md`. The supported scope is 2024/2025 MFJ synthetic data, with several supporting schedules and eligibility determinations supplied as evidence rather than computed. Completion requires written, scoped professional review and documented limitations—not a passing test suite. |
| 3 | Production security, identity, tenancy, storage and backup | **BLOCKED — owner + independent security reviewer** | Current controls harden a public synthetic demo; they are not a production identity or multi-tenant system. OIDC/MFA, server-enforced roles and separation of duties, tenant isolation, encrypted durable evidence storage, managed keys/secrets, append-only audit, retention/deletion, backup/restore, incident response, threat model and independent testing remain unimplemented. The current image scan found 0 CRITICAL and 47 HIGH findings with no published fixes (plus 61 MEDIUM, 68 LOW and 16 UNKNOWN); the CI gate only fails on fixable HIGH/CRITICAL. The owner must decide mitigation or formally accept residual risk. `main` also remains unprotected and needs a repository administrator to require checks. |
| 4 | Authorized Palantir Foundry tenant deployment and Workshop acceptance | **BLOCKED — tenant + written approval** | Local synthetic export/preflight is `READY_FOR_REVIEW` with no reported errors or warnings in the merged release. No Foundry tenant is available to this project; no subscription, upload, ontology deployment, action execution or Workshop acceptance has happened. Obtain a named tenant, written approval, correct permissions and a synthetic-only confirmation before following `FOUNDRY_DEPLOYMENT_ACCEPTANCE.md`. Do not upload private tax evidence. |
| 5 | PyMuPDF licensing decision | **BLOCKED — owner + legal review** | PyMuPDF is an optional `pdf` extra used by the local private PDF locator/reconciliation path. It is not installed in the API runtime image; CI explicitly verifies it is absent from that image. The repository's Apache-2.0 licence does not relicense this dependency. PyMuPDF is offered under AGPLv3 or a commercial licence. Keep it isolated from hosted/client distribution until the owner/legal reviewer records the chosen licence path or approves a replacement. |
| 6 | Full live-site browser and hosted acceptance | **PARTIAL — automated public-host acceptance passed; manual checks remain** | Hosted acceptance [run #1](https://github.com/mr-cri-spy/dragdata/actions/runs/49539731713) passed against the public Render host and exact deployed app commit `6d68431b3182881d80ed85ea2881d99289635173`. Its HTTP/security/synthetic-only/temporal checks passed, as did Chromium desktop/mobile, keyboard, loading/error/missing-evidence and CSP checks. Manual full-graph interaction, other browsers, real iOS/Android, screen-reader, 200% zoom and slow-network checks remain. |

## Workstream-specific completion records

### 1. Private evidence — required local decision

Use [Issue #5](https://github.com/mr-cri-spy/dragdata/issues/5) and `PRIVATE_EVIDENCE_RECONCILIATION_PROCEDURE.md`. The procedure requires the reviewer to label the two records D1 and D2, compare broker 1099-B box 1b/1c entries (including corrected statements), trade confirmations and the Form 8949 entries, then record the reportable dates, cause and holding-period impact in a private record. The public issue may contain only the reviewer role/date, cause category and whether a tax professional referral was needed. No date or amount belongs in public.

### 2. Tax review — required review pack

The reviewer must inspect the formula catalogue and boundaries for every supported calculation, confirm tax-year/source citations, inputs/evidence gates, unsupported cases and rounding behaviour, and assess whether the scope statement is accurate. In particular, Form 1040 totals that depend on Schedule 1, 2, 3, EIC, education credits, adoption credits or other supporting schedules are not all independently calculated by this engine. Review must distinguish computed arithmetic from evidence supplied by those schedules. No filing or taxpayer reliance is approved by this closeout.

### 3. Security — required independent assessment

Use `PRODUCTION_READINESS_DESIGN.md` as a target design, not as implemented functionality, and `SECURITY_PRIVACY.md` for actual demo controls. Before production, complete a threat model, implement and test the target identity/authorization/tenant/data controls, prove backup restoration and deletion, review observability and incident response, resolve branch protection, and obtain independent security and legal/privacy approval. The Trivy result is a dated scan of the image from this commit—not a blanket security certification.

### 4. Foundry — required tenant evidence

Follow the sequence in `FOUNDRY_DEPLOYMENT_ACCEPTANCE.md`: approvals/access, clean reproducible datasets, raw/clean layer checks, ontology and relationships, role/action separation of duties, Workshop views, synthetic end-to-end parity, screenshots reviewed for privacy, and rollback rehearsal. Record tenant resource IDs and reviewer sign-off only in the approved tenant record. Local preflight does not equal deployment acceptance.

### 5. Licensing — conservative interim position

Until an owner/legal decision exists, the safe engineering boundary is: keep PyMuPDF optional and local-only, do not add it to the hosted image, do not distribute a client product containing it, and do not infer that Apache-2.0 covers it. Decide between compliant AGPL use, an Artifex commercial licence, or a technically validated replacement. See the [PyMuPDF licensing terms](https://pymupdf.io/licensing).

### 6. Public-host acceptance — available command and workflow

The [Hosted acceptance workflow](../.github/workflows/hosted-acceptance.yml) has now run successfully on the public Render hostname. It ran `scripts/hosted_acceptance.py` with the expected deployed commit, followed by Chromium `scripts/ui_acceptance.py`. It deliberately did not run a rate-limit burst against the public demo.

The manual UI procedure still includes full graph-view, other browser/device, screen-reader, 200% zoom and real mobile checks. A passing workflow does not cover those manual-only items.

## Final verdict

**The synthetic demo is deployed and automated public-host acceptance is passed; the six external/acceptance gates are not all closed.** Do not describe DragData as production-ready, tax-professionally approved, filing-ready, suitable for real taxpayer data, or Foundry-deployed until the corresponding evidence and sign-offs exist. Keep Issue #5 open and the demo synthetic-only.
