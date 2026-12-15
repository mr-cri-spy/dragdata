# Project status

Last updated: 2026-12-15 (after PR #95 merge and main CI #344)

## Current repository state

The detailed evidence and workstream history are in [AUDIT_2026-12-15_SIX_WORKSTREAMS.md](AUDIT_2026-12-15_SIX_WORKSTREAMS.md).

- **Current `main`:** `80f3ac3d54e02ba01f3b8224d9e7f945341a2c3a` (PR #95 release-state reconciliation).
- **Latest main CI:** [run #344](https://github.com/mr-cri-spy/dragdata/actions/runs/49495463854) completed successfully.
- **Merged PRs:** #88 (Form 1040 lines 27–38 and evidence gates), #89 (Foundry ontology properties, typed actions and roles), #90 (hash-based CSP), #91 (six-workstream audit and private evidence procedure), #92 (knowledge-graph usability/mobile layout), #94 (post-merge release status reconciliation), and #95 (final state reconciliation). PR #93 was superseded and closed without merging.
- **Open PRs:** none at the time of this update; this documentation reconciliation is being proposed separately.
- **Open issue:** [#5](https://github.com/mr-cri-spy/dragdata/issues/5) — two 1099-B/Form 8949 transaction-date discrepancies remain unresolved and require authorized local source-document review.
- **Graph UI:** merged controls include node-type filtering, visible-node/relationship counts, focus/hover labels by default, all-labels option, node metadata/relationship inspector, adjacent-edge highlighting, keyboard activation and responsive stacked mobile layout. Local automated UI acceptance reports 37/37 checks passed, but the D3 CDN was blocked and the full graph view was not covered. This is not hosted acceptance.
- **Hosted demo:** not accepted. The committed [Render blueprint](../render.yaml) still selects `deploy/render-free-demo`, not `main`. No Render redeployment or hosted acceptance is claimed. The Render branch/service must be deliberately changed by an authorized owner, then the deployed `/health` build SHA and hosted behavior must be verified against the intended commit.
- **Foundry:** export/preflight specification is ready for authorized review; no tenant deployment or Workshop acceptance is evidenced.
- **Security:** application hardening is merged, but branch protection remains unverified and is documented as disabled. The GitHub integration cannot access the administrator-only branch-protection endpoint. Production identity/RBAC, tenant isolation, encrypted durable storage, managed secrets, audit/retention, backup/restore, threat model and independent security approval remain outstanding.
- **Risk decisions:** 47 HIGH container findings without a published fix still need owner acceptance or mitigation; the PyMuPDF/AGPL licensing path needs an owner/legal decision before relevant distribution or use. The public package-map structure disclosure also needs an explicit owner/consent decision.
- **Verdict:** synthetic engineering demonstrator only. Not production-ready, not filing-ready and not approved for real taxpayer data.

## Release gates requiring external authority or private evidence

1. A repository administrator must enable branch protection and require the intended CI checks.
2. An authorized reviewer must inspect the private broker records/trade confirmations locally, decide the two transaction dates and holding-period impact, and retain the decision privately.
3. The owner must approve changing the Render service from `deploy/render-free-demo` to the intended reviewed commit/branch and redeployment. Hosted acceptance must then verify the exact deployed commit, security headers, request limits, error handling, graph controls and desktop/mobile behavior.
4. A qualified tax professional must review the supported formulas and explicitly accept the documented scope limitations.
5. An authorized Foundry tenant and owner approval are required before any upload; then deployment and Workshop acceptance must be executed.
6. Production security controls, independent review, legal/privacy approval, base-image risk disposition and licensing decision must be completed before any real taxpayer-data use.

## Safety boundary

Do not upload private taxpayer PDFs, values, names, account identifiers, source manifests or credentials to public GitHub, public CI artifacts, this chat or a public Foundry tenant. Do not trigger paid cloud resources or tenant deployments without explicit approval. Passing CI does not substitute for evidence review, hosted acceptance, tax-professional approval or production security approval.
