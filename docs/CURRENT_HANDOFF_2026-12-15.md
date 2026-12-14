# DragData — current engineering handoff (15 December 2026)

**Repository:** https://github.com/mr-cri-spy/dragdata  
**Verified main commit:** `c040d2632cc957cc82574568d668ad7952dfefa5` (merge of PR #44, IRS-wide ontology and cross-LLM architecture baseline)  
**Verification:** GitHub Actions quality run [#49363504480](https://github.com/mr-cri-spy/dragdata/actions/runs/49363504480), run 206, completed successfully on this exact commit.  
**Data boundary:** public repository, CI, model evaluations and demo use synthetic/public information only. No taxpayer documents or values were sent to an LLM or added by this handoff.

This document supersedes the older 14 December handoff and status snapshots where they conflict with the verified state below.

## 1. Current verified engineering state

- PRs **#44–#49 are merged**. PR #50 is this documentation handoff.
- The quality workflow on commit `c040d26` passed all three jobs: `test`, `dependency-audit` and `container`.
- Test job: **241 passed, 2 warnings**.
- Synthetic Foundry export/preflight: **READY_FOR_REVIEW**, 16/16 declared object datasets present, 566 object rows, 317 link rows, zero errors and zero preflight warnings.
- Ruff CI selection passed.
- Dependency audit reported no known vulnerabilities in the resolved Python dependencies.
- Container build, hardened-container smoke test, health check, package inventory and Trivy scan completed successfully. Trivy reported 47 HIGH, 59 MEDIUM, 68 LOW and 16 UNKNOWN Debian findings, all with **no published fix** at scan time. The CI gate rejects HIGH/CRITICAL findings when a fix is available; these remaining no-fix findings still require an owner risk decision. The successful job is not a statement that the image has zero findings.

## 2. Work merged since the earlier handoff

| PR | Merged change | Verified boundary |
|---|---|---|
| #44 | IRS-wide ontology and cross-LLM architecture baseline | Research baseline only; not a complete IRS corpus, tax/legal opinion or approved production design. |
| #45 | Form 1040 total-income and AGI logic corrected against 2024/2025 official forms; added a supported-scope matrix and catalogue generator | Lines 1a–15 and 25a have documented supported paths. Lines 16–37 are not implemented. Schedule 1 lines 10 and 26 are evidence totals, not computed schedules. No tax-professional review is claimed. |
| #46 | Fixed selected-line lineage rendering, printed-line ordering, option accessibility semantics and narrow-screen toolbar layout | The branch's desktop/mobile Playwright acceptance passed. Hosted acceptance remains unverified: the Render service was last reported on the older `deploy/render-free-demo` build, 33 commits behind main. Redeployment requires owner approval. |
| #47 | Added a private, 10-step review checklist for issue #5 | The checklist correctly requires broker-source evidence and a human reviewer; it does not decide which date is correct. |
| #48 | Added runtime graph/engine integrity checks | Calculations now fail closed if calculation definitions, required inputs/outputs or graph arcs do not match; cycles and missing outputs become validation errors rather than silent COMPUTED results or raw 500s. |
| #49 | Added cross-LLM IRS ontology Stage A evidence, primary-source checks and consolidated architecture recommendation | Stage A is recorded for Copilot, Gemini and Claude. Stage B is only partly complete (see §4). |

## 3. Important correction: issue #5 is closed but not resolved

GitHub issue [#5](https://github.com/mr-cri-spy/dragdata/issues/5) currently has state **closed / completed** (closed 14 December 2026 at 18:44 UTC). Its body still lists the broker-statement and trade-confirmation review as unchecked. The only public comment cites the Form 8949 instructions and explicitly says it does not determine which date in the private package is correct.

Therefore, the Form 8949 exception remains **unresolved in substance**, regardless of the GitHub issue state. Do not treat the issue closure as a reviewer decision or tax-data correction.

The required work must happen locally against the private broker records and trade confirmations. Keep dates, amounts, account identifiers, CUSIPs, names, file names, page images and source PDFs off GitHub, Confluence, public demo services and AI services. Record the reviewer decision and source-page evidence only in the private case record. A value-free public outcome may be posted after that review.

## 4. Cross-LLM research status

The merged [cross-LLM results](IRS_ONTOLOGY_CROSS_LLM_RESULTS_2026-12-14.md) preserve prompts, hashes, raw Stage A answers and primary-source checks.

- **Stage A:** Copilot, Gemini and Claude baselines captured. Claude's answer was personalized by account instructions and did not perform live retrieval; it must not be treated as a neutral or source-verified baseline.
- **Stage B:** Copilot review completed; Gemini review submitted but its final result was still pending when last recorded; Claude review was not run because of the owner's usage limit.
- Verified correction: Microsoft's Fabric IQ ontology documentation describes named versions, so Gemini's claim that it has no built-in item versioning was contradicted. The Decimal-in-Graph claim remains unverified.
- IRS source review confirms that authority tier and reliance treatment must be modelled separately; FAQ/informal guidance can matter for specified penalty-relief contexts even though it is not equivalent to precedential authority.
- No model agreement is legal validation. Stage B must be completed and independently checked before the research is presented as a multi-model consensus.

The architecture recommendation remains a modular, vendor-neutral system: public source/authority knowledge, private taxpayer case/evidence, and agent execution/telemetry as separate planes; bitemporal and year-versioned forms/rules; hybrid relational, object, graph/RDF and retrieval stores; deterministic calculation; LLMs limited to assistance; and explicit human approval gates. Do not attempt an undifferentiated crawl of all IRS.gov content or let retrieval rank override legal authority.

## 5. Product and release boundaries

DragData remains an engineering demonstrator, not production tax-preparation software.

- It is not a complete Form 1040 calculator. Lines 16–37, tax, credits, total payments, refund and amount owed are not implemented.
- Schedule 1 line 10 and line 26 are evidence totals; the schedules are not calculated.
- The bitemporal `TemporalKnowledgeGraph` and the separate `TaxKnowledgeGraph` package/category map are not yet one unified temporal source-to-output model.
- The private 39-check reconciliation compares selected extracted source-form values with completed-return values. It does not execute the temporal graph or independently validate the calculation engine.
- The Foundry export and preflight are structural preparation only. No authorized Foundry tenant, ontology deployment or Workshop acceptance is evidenced. No Fabric IQ adapter or controlled Foundry/Fabric benchmark is evidenced.
- The reviewer-first UI is merged and locally tested, but the currently hosted Render build has not passed desktop/mobile acceptance for the latest main.
- No qualified tax-professional sign-off, independent penetration test, threat-model approval, production identity/authorization, tenant isolation, encrypted durable evidence store, retention/deletion workflow, backup/restore or incident-response approval is evidenced.
- Main-branch protection and required status checks remain an owner/admin settings task.
- PyMuPDF is AGPL-3.0 or commercial; the owner must record a licensing decision and repository license decision before hosted/client use.

## 6. Next work, in order

1. **Correct the issue #5 status through evidence, not assumption.** Complete the private broker-source review and reviewer decision. Do not change the underlying dates or graph until the evidence supports a decision.
2. **Finish the cross-LLM protocol.** Capture Gemini's final Stage B result if available; run Claude Stage B when the owner can; retain exact prompts, outputs, hashes and primary-source checks. Clearly label anything not completed.
3. **Obtain approval for hosted UI verification.** Only after owner approval, redeploy the latest main commit to the intended Render service, verify the deployment commit, and run the desktop/mobile acceptance journey (line selection, selected-line trace, year/as-known-on redraw, comparison, keyboard access and responsive layout).
4. **Continue calculation work only from an explicit supported-scope plan.** Preserve fail-closed graph/engine parity. Add one tax-year-specific calculation slice at a time, with official IRS sources, synthetic positive/negative/boundary/missing-evidence tests and qualified review. Do not claim lines 16–37 or amount owed until implemented and reviewed.
5. **Close production gates separately.** Obtain tax, legal/licensing, security, repository-governance and Foundry-owner decisions. No paid infrastructure, cloud resources, Render service changes or Foundry deployment without explicit approval.

## 7. Safe external description

> DragData is a test-backed temporal tax knowledge-graph demonstrator with bitemporal history, synthetic evidence-aware calculations, source-to-output tracing, RDF/OWL and OKF interoperability, a reviewer-first return-line interface, and a prepared synthetic Foundry export. Its current main-branch quality workflow passes (241 tests; synthetic Foundry preflight READY_FOR_REVIEW). It is not a complete tax-preparation product, has not been deployed to a Foundry tenant, and is not approved for production taxpayer data. Private evidence resolution, hosted UI acceptance, qualified tax review, full calculation coverage, production security and platform acceptance remain open gates.
