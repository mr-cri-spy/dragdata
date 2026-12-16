# Project status

Last updated: 2026-12-16 after Foundry PRs #113, #114, #116 and #117 were merged. PR #114 passed all four jobs in quality run #410; governance contracts in PR #116 passed all four jobs in quality run #418; side-link naming fix in PR #117 passed all four jobs in quality run #420.

## Current release state

- **Release commit:** `6d68431b3182881d80ed85ea2881d99289635173` (PR #109 merge).
- **Main CI:** [run #364](https://github.com/mr-cri-spy/dragdata/actions/runs/49534525710) passed all four jobs. The test job reports 559 tests passed (2 warnings), Ruff/mypy/privacy checks clean, and a fresh Foundry export preflight `READY_FOR_REVIEW`. The container job reports `HOSTED ACCEPTANCE: ALL CHECKS PASSED` against the exact commit-built CI container, and the UI Playwright job passed against a local server from that commit.
- **Render demo:** [live demo](https://dragdata-demo-5b2y.onrender.com) deployed from `main` at the exact release commit above. Render deploy `dep-dcgiro8473hc73agetp0` succeeded. Render instance logs show `GET /health` and `GET /` returning HTTP 200. Existing service remains Free/Singapore. Its branch is `main`; automatic service deploys are off.
- **Public hosted acceptance:** automated live-host checks passed in [workflow run #1](https://github.com/mr-cri-spy/dragdata/actions/runs/49539731713) against `https://dragdata-demo-5b2y.onrender.com`, confirming the exact deployed app commit `6d68431b3182881d80ed85ea2881d99289635173`. HTTP security/header, CSP, body-size, synthetic-only, missing-evidence, temporal-boundary and 2024/2025 comparison checks passed. Chromium desktop/mobile, keyboard, loading/error/missing-evidence and CSP checks passed. Manual full-graph interaction, other browsers, real iOS/Android, screen-reader, 200% zoom and slow-network checks remain; see `HOSTED_UI_ACCEPTANCE_PROCEDURE.md`.
- **Open private evidence issue:** [#5](https://github.com/mr-cri-spy/dragdata/issues/5) remains open. Two 1099-B/Form 8949 transaction-date discrepancies still require authorized local broker-record review; no dates or private values belong in public records.
- **Tax engine:** synthetic-only, 2024/2025 MFJ scope as documented in `SUPPORTED_SCOPE_FORM1040.md`. Supporting Schedules 1/2/3 and several credit/eligibility determinations remain evidence totals, not full schedule calculations. No qualified tax-professional review has taken place.
- **Foundry:** the offline adapter and readiness contracts are merged (PRs [#113](https://github.com/mr-cri-spy/dragdata/pull/113), [#114](https://github.com/mr-cri-spy/dragdata/pull/114), [#116](https://github.com/mr-cri-spy/dragdata/pull/116) and [#117](https://github.com/mr-cri-spy/dragdata/pull/117)). The exporter emits 17 object datasets including 835 `DependencyBinding` rows, 34 concrete endpoint-type pair definitions, 24 typed endpoint FK properties and 34 pair-specific validation projections. The offline plan uses conventional lower-camel API identifiers for 16 source-side and 8 target-side intermediary links. PR #114 passed all four CI jobs in [quality run #410](https://github.com/mr-cri-spy/dragdata/actions/runs/49795888330), PR #116 passed all four jobs in [run #418](https://github.com/mr-cri-spy/dragdata/actions/runs/49836258939), and PR #117 passed all four jobs in [run #420](https://github.com/mr-cri-spy/dragdata/actions/runs/49837098530). The merged offline package includes action governance, least-privilege OSDK application, 12-view Workshop acceptance, SuperRepo bootstrap and deployment/rollback evidence contracts. No Foundry tenant, upload, native Ontology deployment, native side-link configuration, generated OSDK, configured action permissions or Workshop module exists. See [the 16 Dec native integration readiness plan](FOUNDRY_NATIVE_READINESS_2026-12-16.md) and the Foundry-specific contracts linked there.
- **Security:** public synthetic-demo hardening is implemented, but production identity/RBAC, tenant isolation, encrypted durable evidence storage, managed secrets/rotation, audit/retention/deletion, backup/restore, incident response, threat model, independent testing and legal/privacy approval remain outstanding. The release image scan reported 47 HIGH findings with no published fixes, 61 MEDIUM, 68 LOW, 16 UNKNOWN and 0 CRITICAL. The CI gate fails on fixable HIGH/CRITICAL findings; owner disposition of unfixed findings is still required. `main` remains unprotected pending repository administrator action.
- **PyMuPDF:** optional `pdf` extra for local private PDF reconciliation only; absent from the API runtime image (CI checks this). Its AGPLv3/commercial licensing path remains an owner/legal decision. Apache-2.0 for this repository does not relicense PyMuPDF.

The six-gate closure report is [SIX_WORKSTREAM_CLOSURE_2026-12-15.md](SIX_WORKSTREAM_CLOSURE_2026-12-15.md).


## Nagesh's multi-LLM research request

- **Stage A complete (14 December 2026):** identical baseline prompt run in Claude (Haiku 5.5, incognito), Microsoft Copilot (Auto) and Gemini (Neon). Verbatim outputs, prompt hashes, caveats and source checks are preserved in [the evidence folder](evidence/cross-llm-2026-12-14/); consolidated findings are in [the results report](IRS_ONTOLOGY_CROSS_LLM_RESULTS_2026-12-14.md).
- **Stage B partial:** Copilot's review of the anonymised outputs is complete; Gemini's review was submitted but completion is not verified; Claude's review was not run due to the owner's usage limit. Claude's Stage A output was personalised by account instructions and did not use live retrieval. A single peer review is not consensus or ground truth. No tax/legal approval is implied.
- See [the protocol and tracker](IRS_ONTOLOGY_MULTI_LLM_EVALUATION.md) and [merged PR #49](https://github.com/mr-cri-spy/dragdata/pull/49).

## Work items

| # | Workstream | Status | Next required evidence |
|---|---|---|---|
| 1 | Private broker evidence / Issue #5 | BLOCKED — authorized local reviewer | D1/D2 source comparison, private decision records and values-free public status |
| 2 | Tax-professional review | BLOCKED — qualified professional | Written scoped review of formulas, sources, unsupported cases and limitations |
| 3 | Production security | BLOCKED — owner + independent reviewer | Implement controls in `PRODUCTION_READINESS_DESIGN.md`, complete independent review, resolve Trivy risk and branch protection |
| 4 | Palantir Foundry | OFFLINE ADAPTER IMPLEMENTED; TENANT VALIDATION BLOCKED | Authorized tenant, synthetic-only upload, native Ontology and object-backed side-link configuration, actions/OSDK/Workshop acceptance and rollback rehearsal |
| 5 | PyMuPDF licence | BLOCKED — owner + legal | Record AGPL-compliant use, commercial licence or validated replacement decision |
| 6 | Public hosted acceptance | PARTIAL — automated hosted checks passed | Complete manual full-graph, cross-browser/device, screen-reader, 200% zoom and slow-network acceptance |

## Safety boundary

The public demo and CI fixtures must remain synthetic. Do not upload private taxpayer PDFs, values, names, account identifiers, source manifests or credentials to public GitHub, CI artifacts, chat or Foundry. Do not incur paid cloud resources or deploy to a Foundry tenant without explicit approval. Do not call the project production-ready or filing-ready based on CI or a successful demo deployment.
