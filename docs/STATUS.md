# Project status

Last updated: 2026-12-15 (after PR #108 merge and main CI #361; this file is updated by PR #109)

## Current repository state

The detailed evidence and workstream history are in [AUDIT_2026-12-15_SIX_WORKSTREAMS.md](AUDIT_2026-12-15_SIX_WORKSTREAMS.md).

- **Current `main`:** PR #108 (status update) merged as `5205d3e25d03b6919b82939df6b07bc9ec696dbe`, on top of the #107 merge `c6f5346309bdeb1523bc5542fb2b30557170e218`.
- **Latest main CI:** [run #361](https://github.com/mr-cri-spy/dragdata/actions/runs/49530868873) passed all four jobs (`test`, `dependency-audit`, `container`, `ui`) on `5205d3e`. [Run #359](https://github.com/mr-cri-spy/dragdata/actions/runs/49529405832) on `c6f5346` ran 553 tests and the hosted acceptance checks against the container built from that commit (its `/health` reported `c6f5346`).
- **Merged PRs:** #88 (Form 1040 lines 27–38 and evidence gates), #89 (Foundry ontology properties, typed actions and roles), #90 (hash-based CSP), #91 (six-workstream audit and private evidence procedure), #92 (knowledge-graph usability/mobile layout), #94 (post-merge release status reconciliation), #95 (final state reconciliation), #96 (release-state documentation reconciliation), #97 (Render blueprint targets `main`), through #107, #98–#106, and #108 (status update). #107 combined #98–#106 with their conflicts resolved. GitHub marked #98–#103, #105 and #106 merged; #104 was closed, and its change arrived through #107. PR #93 was superseded and closed without merging.
- **Open issue:** [#5](https://github.com/mr-cri-spy/dragdata/issues/5) — two 1099-B/Form 8949 transaction-date discrepancies remain unresolved and require authorized local source-document review.
- **Tax engine (Form 1040, MFJ, 2024/2025, synthetic data):** Schedule 8812 Part I (lines 3–14) is now calculated from each year's form, and Form 1040 line 19 comes from it (#101). Line 13 (Credit Limit Worksheet A) stays evidence. Line 28 blocks Schedule 8812 line 27 evidence above the form's line 17 limit. No formula has had qualified tax-professional review.
- **Line 16 below $100,000:** the IRS Tax Table for 2024 and 2025 is extracted from the official instructions (`src/dragdata/irs_tables/`). Every row of all four columns is checked against that year's rate schedules, and the engine uses the MFJ column for worksheet lines 22 and 24 (#103). Line 16 now chooses its method as the instructions do: the worksheet when there are qualified dividends or Schedule D gains, otherwise the Tax Table or Tax Computation Worksheet on line 15 (#104, through #107).
- **Graph UI:** merged controls include node-type filtering, visible-node/relationship counts, focus/hover labels by default, all-labels option, node metadata/relationship inspector, adjacent-edge highlighting, keyboard activation and responsive stacked mobile layout. Local automated UI acceptance reports 37/37 checks passed, but the D3 CDN was blocked and the full graph view was not covered. This is not hosted acceptance.
- **Hosted demo:** not accepted, and not redeployed. A live check at about 11:40 UTC on 2026-12-15 found `/health` still without a build commit, so the #107 and #108 merges did not deploy. The fuller check at 08:42 UTC found no security headers and a 404 for `/review-workspace`. `render.yaml` on `main` targets `main` with `autoDeployTrigger: "off"` (#98), so merges do not deploy.
- **Foundry:** export/preflight specification is ready for authorized review; no tenant deployment or Workshop acceptance is evidenced.
- **Hosted acceptance checks:** `scripts/hosted_acceptance.py` makes 12 read-only HTTP checks against a deployment, plus a rate-limit check when asked. They cover the build commit, security headers, page CSP, the body limit, blocking on missing evidence, synthetic-only input, the as-of boundary and year comparison. CI runs it against the container built from each commit (#99). It has not been run against the hosted demo: this workspace cannot reach onrender.com, and the demo still serves an old build that would fail the build, header and page checks. The owner can run it after an approved deployment; see `HOSTED_UI_ACCEPTANCE_PROCEDURE.md` section 2.
- **Taxable interest (Schedule B line 2):** 1099-INT box 3, other line 1 interest and line 1 subtractions are now evidence gates, so they cannot be silently zero (audit D-14; #106). DragData does not decide which part of box 3 is taxable (Pub. 550).
- **Security:** application hardening is merged, but branch protection remains unverified and is documented as disabled. The GitHub integration cannot access the administrator-only branch-protection endpoint. Production identity/RBAC, tenant isolation, encrypted durable storage, managed secrets, audit/retention, backup/restore, threat model and independent security approval remain outstanding.
- **Risk decisions:** 47 HIGH container findings without a published fix still need owner acceptance or mitigation; the PyMuPDF/AGPL licensing path needs an owner/legal decision before relevant distribution or use. The public package-map structure disclosure also needs an explicit owner/consent decision.
- **"As known on" queries (#109):** the catalogue is recorded at `2026-12-15T11:27:28Z` (`RECORDED`, the #107 merge that produced its content). Before #109 every version was stamped 2026-12-11, so a question about 2026-12-12 returned knowledge recorded on 2026-12-15 (CodeRabbit finding on #105). Earlier catalogue states are not retained; questions about earlier instants are refused with that reason. A pinned content digest (`CATALOGUE_CONTENT_SHA256`) makes every later catalogue change record its own instant. A dated ledger of earlier states was not built; see #109 for the trade-off.
- **Verdict:** synthetic engineering demonstrator only. Not production-ready, not filing-ready and not approved for real taxpayer data.

## Work items

| Item | Status | Next exact action |
|---|---|---|
| Tax engine, hosted acceptance runner, source checks, security guard (#98–#107) | DONE | — |
| "As known on" correctness: catalogue recorded at its real instant, earlier instants refused (#109) | DONE (#109) | Later catalogue changes: set `RECORDED` and `CATALOGUE_CONTENT_SHA256` together (the test says how) |
| Hosted acceptance | BLOCKED (owner) | Owner approves a Render Blueprint sync for `c6f5346` (a deployment); then `python scripts/hosted_acceptance.py --base https://dragdata-demo-5b2y.onrender.com --expect-commit c6f5346`, and the browser steps in `HOSTED_UI_ACCEPTANCE_PROCEDURE.md` |
| Branch protection | BLOCKED (administrator) | Enable it and require the `quality` checks |
| Issue #5 private review | BLOCKED (authorized reviewer) | Local review of the broker records; the decision is kept private |
| 47 HIGH container findings with no published fix; PyMuPDF/AGPL path | BLOCKED (owner) | Risk and licensing decisions |
| Tax-professional review; Foundry tenant; production security | BLOCKED (owner and external) | See the release gates below |

## Release gates requiring external authority or private evidence

1. A repository administrator must enable branch protection and require the intended CI checks.
2. An authorized reviewer must inspect the private broker records/trade confirmations locally, decide the two transaction dates and holding-period impact, and retain the decision privately.
3. The owner decides whether to sync the Render Blueprint. **Syncing is itself a deployment.** Render documents that updating a Blueprint redeploys the affected services, so a sync rebuilds the demo from `main`; approve it for a named commit. Afterwards, `autoDeployTrigger: "off"` keeps later merges from deploying. Hosted acceptance must then verify the exact deployed commit (`/health` → `build.commit`), security headers, request limits, error handling, graph controls and desktop/mobile behaviour, following `HOSTED_UI_ACCEPTANCE_PROCEDURE.md`.
4. A qualified tax professional must review the supported formulas and explicitly accept the documented scope limitations.
5. An authorized Foundry tenant and owner approval are required before any upload; then deployment and Workshop acceptance must be executed.
6. Production security controls, independent review, legal/privacy approval, base-image risk disposition and licensing decision must be completed before any real taxpayer-data use.

## Safety boundary

Do not upload private taxpayer PDFs, values, names, account identifiers, source manifests or credentials to public GitHub, public CI artifacts, this chat or a public Foundry tenant. Do not trigger paid cloud resources or tenant deployments without explicit approval. Passing CI does not substitute for evidence review, hosted acceptance, tax-professional approval or production security approval.
