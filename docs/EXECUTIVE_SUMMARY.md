# DragData — Technical Evaluation Brief

**Status date:** 14 December 2026  
**Repository:** https://github.com/mr-cri-spy/dragdata

## Executive summary

DragData is an engineering demonstrator for a time-aware tax knowledge graph. Its central question is whether a reviewer can trace a tax-return field back through source evidence, tax concepts, year-specific IRS authority, calculation dependencies and the exact output field—without losing the historical state of the rules or relationships.

The project has a working Python/FastAPI demonstrator, a bitemporal graph model, deterministic calculation and lineage paths, a portable OKF metadata bundle, RDF/SHACL validation, and a synthetic Palantir Foundry export/preflight. It is not a production tax-preparation platform and has not been deployed to Foundry or Microsoft Fabric.

## What is implemented

- **Bitemporal graph:** immutable node and relationship versions carry valid time and system-recorded time. Historical snapshots and year comparisons are implemented.
- **Lineage:** source fields can be traced through calculation dependencies, rule versions and output fields. Relationships are versioned records, not unqualified edges.
- **Deterministic calculation:** a narrow, synthetic calculation slice selects versioned rules and records reproducibility metadata. Missing evidence can block dependent calculations rather than silently becoming zero.
- **Interoperability:** OKF v0.3 exports metadata-only graph bundles with a JSON Schema contract and integrity digest. RDF exports reify temporal arcs and preserve runtime provenance; SHACL validates structural constraints.
- **Foundry preparation:** a local ontology/export specification, synthetic CSV datasets and preflight checks exist. These are artifacts for a future authorized tenant, not a deployed ontology or Workshop application.
- **Demonstrator:** the browser UI presents a sanitized 2025 package map and synthetic year-aware calculation/lineage examples.

## Verification evidence

- Main CI run [#49284021654](https://github.com/mr-cri-spy/dragdata/actions/runs/49284021654) passed on main commit `86de6995d0c60e4de9ef5455be9d98fc70f67a86`: **136 tests passed, 2 warnings**; synthetic Foundry preflight returned `READY_FOR_REVIEW` with zero errors and zero preflight warnings; Ruff passed.
- The local private-package reconciliation recorded 39 consistency checks passing (8 source-to-output, 16 cross-form and 15 arithmetic). This is evidence about one supplied, already-prepared package and the modeled relationships; it is not proof of complete tax-law correctness.
- PR #24's SHACL hardening workflow passed: **137 tests**, synthetic preflight clean, Ruff passed. The change requires a source reference on every node and arc and tests rejection of a node missing that reference.
- PR #25 extends explicit OWL class projection for the seven actual runtime node kinds and aligns the Foundry export map and crosswalk with the live catalogue. Its earlier CI attempts exposed stale kind names in the crosswalk; the corrected latest workflow [#49284353924](https://github.com/mr-cri-spy/dragdata/actions/runs/49284353924) passed: **140 tests passed, 2 warnings**, synthetic Foundry preflight clean, and Ruff passed. PR #25 remains open and unmerged.
- PR #26 corrects the interview script's claims about comparative systems and Foundry deployment, refreshes the repository status and adds this executive brief. Its latest workflow [#49284696858](https://github.com/mr-cri-spy/dragdata/actions/runs/49284696858) passed: **136 tests passed, 2 warnings**, synthetic Foundry preflight clean, and Ruff passed. PR #26 remains open and unmerged.

## Known limitations and unresolved gates

1. **Tax scope:** the executable ruleset is narrow and is not a complete IRS rules engine. Candidate and conditional calculations require independent, qualified tax review before use in a real return.
2. **Evidence coverage:** OCR and page-region coordinates for scanned/flattened documents, complete source-document mapping and full field-level lineage are not complete.
3. **Unresolved source discrepancy:** GitHub issue [#5](https://github.com/mr-cri-spy/dragdata/issues/5) is open. A one-day source 1099-B/Form 8949 transaction-date discrepancy remains unresolved pending private source-level review. The public issue contains no taxpayer values or source documents.
4. **Production security:** no production authentication, tenant isolation, encrypted evidence store, durable database persistence, retention/deletion controls, threat model, penetration test or incident-response process is implemented.
5. **Platform:** no live Foundry tenant or deployment exists. No Fabric IQ adapter or same-workload benchmark exists.
6. **Model validation:** Claude, Copilot and Gemini baseline reports and adversarial peer reviews have not yet been collected. No multi-model consensus is claimed.
7. **Licensing:** PyMuPDF's AGPL/commercial licensing implications require an explicit owner decision before hosted or client use.
8. **Public demo exposure:** the prepared Cloud Run workflow would create an unauthenticated public synthetic demo. It has not been triggered and requires explicit approval and a cost/security review.

## Recommended next gates

1. Review and approve the open engineering PRs only after their exact-head CI results are green.
2. Resolve issue #5 using the private source documents and retain the evidence decision privately.
3. Complete the independent Claude/Copilot/Gemini baseline and adversarial review protocol; publish disagreements, not just consensus.
4. Obtain qualified tax-domain review for every calculation intended to be relied upon.
5. Design and test durable storage, tenant isolation, authentication, audit, retention and deletion before processing real taxpayer evidence.
6. Obtain authorized platform access and benchmark Foundry, Fabric and an open-source deployment against the same synthetic workload.
7. Resolve PyMuPDF licensing and complete dependency/container security review before any hosted or commercial use.

## Correct description

DragData is a **working, test-backed temporal tax knowledge graph demonstrator prepared for technical evaluation**. It is not a complete tax-preparation product, a filing service, an IRS-endorsed ontology, a production-secure taxpayer-data platform or a deployed Palantir/Fabric solution. Passing CI demonstrates the configured software checks; it does not establish tax correctness, professional approval or production readiness.
