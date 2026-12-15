# Project status

Last updated: 2026-12-15 after PR #109, main CI #364 and the Render deployment.

## Current release state

- **Release commit:** `6d68431b3182881d80ed85ea2881d99289635173` (PR #109 merge).
- **Main CI:** [run #364](https://github.com/mr-cri-spy/dragdata/actions/runs/49534525710) passed all four jobs. The test job reports 559 tests passed (2 warnings), Ruff/mypy/privacy checks clean, and a fresh Foundry export preflight `READY_FOR_REVIEW`. The container job reports `HOSTED ACCEPTANCE: ALL CHECKS PASSED` against the exact commit-built CI container, and the UI Playwright job passed against a local server from that commit.
- **Render demo:** [live demo](https://dragdata-demo-5b2y.onrender.com) deployed from `main` at the exact release commit above. Render deploy `dep-dcgiro8473hc73agetp0` succeeded. Render instance logs show `GET /health` and `GET /` returning HTTP 200. Existing service remains Free/Singapore. Its branch is `main`; automatic service deploys are off.
- **Public hosted acceptance:** still pending. Render logs verify successful requests, but do not expose response bodies or headers. The 12-check HTTP script and Chromium UI suite have not yet been run against the public hostname. Use the manual workflow `.github/workflows/hosted-acceptance.yml`, then finish manual browser/device checks in `HOSTED_UI_ACCEPTANCE_PROCEDURE.md`.
- **Open private evidence issue:** [#5](https://github.com/mr-cri-spy/dragdata/issues/5) remains open. Two 1099-B/Form 8949 transaction-date discrepancies still require authorized local broker-record review; no dates or private values belong in public records.
- **Tax engine:** synthetic-only, 2024/2025 MFJ scope as documented in `SUPPORTED_SCOPE_FORM1040.md`. Supporting Schedules 1/2/3 and several credit/eligibility determinations remain evidence totals, not full schedule calculations. No qualified tax-professional review has taken place.
- **Foundry:** synthetic export and preflight ready for review; no Foundry tenant, upload, ontology deployment or Workshop acceptance exists.
- **Security:** public synthetic-demo hardening is implemented, but production identity/RBAC, tenant isolation, encrypted durable evidence storage, managed secrets/rotation, audit/retention/deletion, backup/restore, incident response, threat model, independent testing and legal/privacy approval remain outstanding. The release image scan reported 47 HIGH findings with no published fixes, 61 MEDIUM, 68 LOW, 16 UNKNOWN and 0 CRITICAL. The CI gate fails on fixable HIGH/CRITICAL findings; owner disposition of unfixed findings is still required. `main` remains unprotected pending repository administrator action.
- **PyMuPDF:** optional `pdf` extra for local private PDF reconciliation only; absent from the API runtime image (CI checks this). Its AGPLv3/commercial licensing path remains an owner/legal decision. Apache-2.0 for this repository does not relicense PyMuPDF.

The six-gate closure report is [SIX_WORKSTREAM_CLOSURE_2026-12-15.md](SIX_WORKSTREAM_CLOSURE_2026-12-15.md).

## Work items

| # | Workstream | Status | Next required evidence |
|---|---|---|---|
| 1 | Private broker evidence / Issue #5 | BLOCKED — authorized local reviewer | D1/D2 source comparison, private decision records and values-free public status |
| 2 | Tax-professional review | BLOCKED — qualified professional | Written scoped review of formulas, sources, unsupported cases and limitations |
| 3 | Production security | BLOCKED — owner + independent reviewer | Implement controls in `PRODUCTION_READINESS_DESIGN.md`, complete independent review, resolve Trivy risk and branch protection |
| 4 | Palantir Foundry | BLOCKED — tenant + written approval | Authorized tenant, synthetic-only upload, ontology/actions/Workshop acceptance and rollback rehearsal |
| 5 | PyMuPDF licence | BLOCKED — owner + legal | Record AGPL-compliant use, commercial licence or validated replacement decision |
| 6 | Public hosted acceptance | PARTIAL — run pending | Manually run `Hosted acceptance` workflow for the deployed SHA, then complete the manual UI procedure |

## Safety boundary

The public demo and CI fixtures must remain synthetic. Do not upload private taxpayer PDFs, values, names, account identifiers, source manifests or credentials to public GitHub, CI artifacts, chat or Foundry. Do not incur paid cloud resources or deploy to a Foundry tenant without explicit approval. Do not call the project production-ready or filing-ready based on CI or a successful demo deployment.
