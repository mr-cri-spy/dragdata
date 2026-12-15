# DragData — final engineering handoff (14 December 2026)

> **Superseded on 2026-12-15** by [FINAL_RELEASE_READINESS_REPORT.md](FINAL_RELEASE_READINESS_REPORT.md), which records the verified state after PR #71, the changes in PRs #72–#76, the security and privacy audit, and the owner actions still open. This handoff is kept for traceability.

**Purpose:** This is the current, concise handoff record for technical evaluation. It supersedes older status snapshots and any conflicting PR/commit references in historical notes. Historical documents are retained for traceability.

## Verified repository state

- Repository: https://github.com/mr-cri-spy/dragdata
- Main at handoff preparation: `7416e6cc598db3406f474ca0931d844941370463` (merge of PR #42).
- PR #42, “docs: correct current status and reconciliation claims”, is merged.
- PR #42 pull-request quality workflow completed successfully (run #49331600798).
- Post-merge push quality workflow completed successfully on the merge commit (run #49331956884, run number 190).
- No open pull requests were returned by the repository's open-PR search at this check.
- GitHub issue #5 remains open: two private 1099-B/Form 8949 transaction-date discrepancies still need source-level review.

A passing CI workflow proves the checks in that workflow passed for that commit. It does not prove tax-law correctness, hosted UI acceptance, Foundry deployment, privacy/security approval, or production readiness.

## What is implemented

- FastAPI-based temporal tax knowledge-graph demonstrator.
- Bitemporal node and relationship history using valid time and recorded time.
- Historical snapshots, comparisons, correction replay and lineage traversal.
- Synthetic evidence-aware calculations that can block on missing evidence.
- Source-to-output trace API and reviewer-first return-line UI.
- RDF/OWL projection, SHACL validation, OKF v0.3 interchange bundle and JSON Schema contract.
- Synthetic Foundry dataset/ontology export and structural preflight.
- Docker and CI quality workflow, dependency/container scanning, request-size controls and HTTP hardening.
- Reviewer walkthrough and technical documentation.

## Known functional boundaries — do not overclaim

1. The calculation engine is a limited demonstrator, not a complete Form 1040 calculator.
2. Executable total income omits Schedule 1 line 8; executable AGI currently returns total income without subtracting adjustments. The catalogue formula and executable implementation are not equivalent for this case.
3. Complete downstream tax, credit, limitation and amount-owed calculations through Form 1040 line 37 are not implemented.
4. The bitemporal `TemporalKnowledgeGraph` and the separate `TaxKnowledgeGraph` package/category map are not yet a unified temporal source-to-output model.
5. The private 39-check reconciliation compares extracted source-form and completed-return values, including arithmetic/cross-form consistency. It does not execute the temporal graph or independently validate the calculation engine, and it does not resolve issue #5.
6. The Foundry export/preflight is a specification and structural check, not a live Foundry ontology or Workshop deployment.
7. The reviewer-first UI is merged and covered by automated tests, but hosted desktop/mobile browser acceptance has not been independently verified.

## Release gates still open

| Gate | Evidence still required |
|---|---|
| Private evidence exception | Resolve issue #5 locally against broker statements/trade confirmations; preserve original assertions and reviewer audit trail. Never publish private values or source PDFs. |
| Tax correctness | Qualified tax reviewer must validate each supported tax-year formula, limitation, boundary and exception. Expand calculations only from authoritative year-specific sources and synthetic regression fixtures. |
| Calculation completeness | Implement and test Schedule 1 income and adjustments, supported downstream schedules/credits and amount owed before claiming full-return coverage. Unsupported paths must remain blocked. |
| Graph execution | Make graph dependencies drive calculation and add graph-execution/reconciliation tests, including deliberately broken-rule negative tests. |
| UI acceptance | Verify the deployed build on desktop and mobile: line selection, selected-line trace, tax-year/as-known-on redraw, comparison, keyboard access and responsive layout. |
| Foundry | Obtain an authorized tenant and permissions; deploy datasets/ontology/Workshop, run parity and reviewer acceptance tests, record deployment evidence. |
| Production security/privacy | Identity-based auth, authorization, tenant isolation, durable encrypted storage, retention/deletion, secrets, backup/restore, monitoring, threat model, independent security testing and written approvals. |
| Supply chain/licensing | Owner disposition for unresolved container findings; resolve PyMuPDF AGPL/commercial licensing and record repository license decision. |
| Repository governance | Enable protected main branch and required successful CI checks; this is a repository-owner settings action and has not been changed here. |

## Safe operating mode

- Public repository, CI and demo use synthetic/public data only.
- Do not upload taxpayer PDFs, values, identifiers, manifests or private reconciliation artifacts to the public repo, public demo or unapproved cloud.
- Do not use the current public service for real tax preparation, filing, customer onboarding or private document storage.
- No paid infrastructure, GCP resources, or unrelated Render workspace/services were changed as part of this handoff.
- No live Foundry deployment, production approval, tax-professional sign-off or legal/privacy approval is claimed.

## Recommended reviewer demonstration

Use only the synthetic walkthrough in `docs/DEMO_GUIDE.md` and the reviewer steps in `docs/ACCEPTANCE_CHECKLIST.md`. Demonstrate selected return-line lineage, source/rule context, missing-evidence blocking, tax-year comparison, historical correction replay, and the synthetic Foundry export/preflight. Explicitly state that the interface and engine demonstrate the architecture within their supported scope, not a filing-ready return.

## Accurate external description

> DragData is a test-backed temporal tax knowledge-graph demonstrator with versioned historical relationships, synthetic evidence-aware calculations, source-to-output tracing, RDF/OWL interoperability, a reviewer-first return-line interface, and a prepared synthetic Foundry export. Its current main-branch quality workflow passes. It is not a complete tax-preparation product, has not been deployed to a Foundry tenant, and is not approved for production taxpayer data. Tax review, complete calculation coverage, hosted UI acceptance, private evidence resolution, production security and platform acceptance remain release gates.
