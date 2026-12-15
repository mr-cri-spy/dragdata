# Project status

Last updated: 2026-12-15 (post-merge verification)

## Current repository state

This is the canonical current-state summary. The detailed six-workstream evidence and historical findings are in [AUDIT_2026-12-15_SIX_WORKSTREAMS.md](AUDIT_2026-12-15_SIX_WORKSTREAMS.md).

- **`main`:** `4b7ac328ad94f91f132adf25eb866f65e85587dc` (merge of PR #92).
- **Post-merge CI:** [run #340](https://github.com/mr-cri-spy/dragdata/actions/runs/49491869068) completed successfully; all four jobs passed: container, UI, tests and dependency audit.
- **Merged audit/fix PRs:** #88 (Form 1040 lines 27–38 and evidence gates), #89 (Foundry ontology properties, typed actions and roles), #90 (hash-based CSP), #91 (six-workstream audit and private evidence procedure), and #92 (knowledge-graph usability/mobile layout).
- **PR #92 CI:** [run #338](https://github.com/mr-cri-spy/dragdata/actions/runs/49490548817) passed.
- **Open PRs:** none at the time of this update. The superseded documentation PR #93 was closed without merging; its content is replaced by this post-graph-merge update.
- **Open issues:** [#5](https://github.com/mr-cri-spy/dragdata/issues/5) — two 1099-B/Form 8949 transaction-date discrepancies remain unresolved and require authorized local source-document review.
- **Graph UI:** merged controls include node-type filtering, visible-node/relationship counts, focus/hover labels by default, all-labels option, node metadata/relationship inspector, adjacent-edge highlighting, keyboard activation and responsive stacked mobile layout. Automated CI is green; independent hosted desktop/mobile acceptance remains outstanding.
- **Hosted demo:** not accepted. The previously reported Render service was running a stale branch. A fresh direct check of the Render URL was not possible from this review environment; no new deployment or hosted acceptance is claimed.
- **Foundry:** export and preflight are ready for review; no authorized tenant deployment or Workshop acceptance is evidenced.
- **Security:** demo hardening is in the merged code, but `main` is documented as unprotected. Production identity, RBAC, tenant isolation, encrypted durable storage, managed secrets, audit/retention, backup/restore, threat model and independent security approval remain outstanding.
- **Risk decisions:** 47 HIGH container findings without a published fix still need owner acceptance or mitigation; the PyMuPDF/AGPL licensing path needs an owner/legal decision before relevant distribution or use. The public package-map structure disclosure also needs an explicit owner/consent decision.
- **Verdict:** synthetic engineering demonstrator only. Not production-ready, not filing-ready and not approved for real taxpayer data.

## Release gates still requiring human authority

1. A repository administrator must enable branch protection and require the intended CI checks.
2. An authorized reviewer must inspect the private broker records/trade confirmations locally, decide the two transaction dates and holding-period impact, and retain the decision privately.
3. The owner must approve the Render service/branch change and redeployment; then hosted acceptance must verify the exact deployed commit, security headers, request limits, error handling, graph controls and desktop/mobile behavior.
4. A qualified tax professional must review the supported formulas and explicitly accept the documented scope limitations.
5. An authorized Foundry tenant and owner approval are required before any upload; then the deployment and Workshop acceptance checklist must be executed.
6. Production security controls, independent review, legal/privacy approval, base-image risk disposition and licensing decision must be completed before any real taxpayer-data use.

## Safety boundary

Do not upload private taxpayer PDFs, values, names, account identifiers, source manifests or credentials to public GitHub, public CI artifacts, this chat or a public Foundry tenant. Do not trigger paid cloud resources or tenant deployments without explicit approval. Passing CI does not substitute for evidence review, hosted acceptance, tax-professional approval or production security approval.
