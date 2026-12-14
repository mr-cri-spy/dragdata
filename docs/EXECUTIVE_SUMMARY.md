# DragData — Technical Evaluation Brief

**Status date:** 14 December 2026 (updated after the engineering verification run)  
**Repository:** https://github.com/mr-cri-spy/dragdata  
**Evaluated baseline:** `main` at `19894738e069849200676f7af6aa43e2809d2ef0`  
**Full evidence:** [Reviewer package — 14 December 2026](REVIEWER_PACKAGE_2026-12-14.md)

## Executive summary

DragData is an engineering demonstrator for a time-aware tax knowledge graph. Its central question is whether a reviewer can trace a tax-return field back through source evidence, tax concepts, year-specific IRS authority, calculation dependencies and the exact output field—without losing the historical state of the rules or relationships.

The project has a working Python/FastAPI demonstrator, a bitemporal graph model, deterministic calculation and lineage paths, a portable OKF metadata bundle, RDF/SHACL validation, and a synthetic Palantir Foundry export/preflight. A synthetic-only public demo runs on Render. It is not a production tax-preparation platform and has not been deployed to Foundry or Microsoft Fabric.

## What is implemented

- **Bitemporal graph:** immutable node and relationship versions carry valid time and system-recorded time. Historical snapshots and year comparisons are implemented.
- **Lineage:** source fields can be traced through calculation dependencies, rule versions and output fields, and an output can be traced back to the synthetic documents that support it. Relationships are versioned records, not unqualified edges.
- **Deterministic calculation:** a narrow, synthetic calculation slice selects versioned rules and records reproducibility metadata. Missing evidence blocks dependent calculations instead of silently becoming zero.
- **Interoperability:** OKF v0.3 exports metadata-only graph bundles with a JSON Schema contract and integrity digest. RDF exports reify temporal arcs and preserve runtime provenance; SHACL validates structural constraints.
- **Foundry preparation:** a local ontology/export specification, synthetic CSV datasets and preflight checks exist. These are artifacts for a future authorized tenant, not a deployed ontology or Workshop application.
- **Demonstrator:** a browser UI, an API and a scripted reviewer walkthrough on synthetic data, available locally and at https://dragdata-demo-5b2y.onrender.com.

## Verification evidence (14 December 2026)

- **Baseline CI:** [run 49293712546](https://github.com/mr-cri-spy/dragdata/actions/runs/49293712546) on `19894738` passed: 161 tests, synthetic Foundry preflight `READY_FOR_REVIEW` with zero errors and warnings, Ruff passed.
- **Fresh-checkout reproduction:** a new clone and virtual environment (Python 3.11.18) reproduced the same results. The scripted reviewer walkthrough passed 11 of 11 checks against a local server.
- **Live demo:** the Render service runs commit `0b38fa95`, whose tree is identical to the `main` baseline. Health, API docs, year catalogue, synthetic calculation, missing-evidence blocking, year comparison, correction replay, lineage, printed-line resolution, SUPPORTED and BLOCKED evidence traces and the negative cases all behaved as documented. Reproducibility hashes and knowledge fingerprints matched the local run exactly.
- **Dependencies:** `pip-audit` found no known vulnerabilities in the resolved Python dependencies (PyPI advisories locally; PyPI and OSV in CI).
- **Container:** the image builds and runs as a non-root user with a healthy `HEALTHCHECK`. Scans in PR #35 found 15 advisories in the base image's pip and setuptools and 10 fixable HIGH Trivy findings (Debian glibc, OpenSSL and zstd, plus a setuptools entry in pip's bundled SBOM). With PR #35's image changes, Trivy reports 0 CRITICAL and nothing fixable. Debian findings with no published fix remain (47 HIGH, 59 MEDIUM, 68 LOW, 16 UNKNOWN).
- **Repository history:** all 62 refs and 257 commits were scanned. No credentials, identifiers, contact details, source documents or private manifests were found. One item needs an owner decision (see limitation 4).

## Defects found and fixed in this evaluation (open pull requests, CI green, not merged)

| PR | Defect or gap | Fix |
|---|---|---|
| [#33](https://github.com/mr-cri-spy/dragdata/pull/33) | A 200 MB request body was accepted and raised server memory from ~75 MB to ~690 MB, enough to exhaust the 512 MB demo instance | 64 KiB request-body cap with 413 responses, including chunked uploads |
| [#34](https://github.com/mr-cri-spy/dragdata/pull/34) | No rate limiting or security headers; query strings in access logs; D3 loaded from a floating CDN tag without integrity | Security headers, per-client rate limit, optional API-key gate (off by default), log redaction, D3 pinned with Subresource Integrity |
| [#35](https://github.com/mr-cri-spy/dragdata/pull/35) | No dependency or container checks in CI; actions not pinned; fixable vulnerabilities in the image | Read-only CI token, SHA-pinned actions, `pip-audit` job, container build/smoke/audit job with a Trivy gate, Debian security updates, upgraded setuptools, pip removed from the runtime image |
| [#36](https://github.com/mr-cri-spy/dragdata/pull/36) | Stale hashes in the demo transcript; scripted walkthrough skipped the evidence trace | 15-step walkthrough with SUPPORTED/BLOCKED traces and Foundry status, run in CI; transcript regenerated |

The live demo still runs the baseline. These fixes reach it only after the owner merges them and redeploys.

## Known limitations and unresolved gates

1. **Tax scope:** the executable ruleset is narrow and is not a complete IRS rules engine. Candidate and conditional calculations require independent, qualified tax review before use in a real return.
2. **Evidence coverage:** OCR and page-region coordinates for scanned/flattened documents, complete source-document mapping and full field-level lineage are not complete.
3. **Unresolved source discrepancy:** GitHub issue [#5](https://github.com/mr-cri-spy/dragdata/issues/5) is open. A one-day source 1099-B/Form 8949 transaction-date discrepancy remains unresolved pending private source-level review. The public issue contains no taxpayer values or source documents.
4. **Repository history:** early test fixtures contained values that later commits replaced with values described as synthetic. Whether those historical values, or related values still in the test suite, derive from the private sample can only be decided by the owner comparing them locally. The details were reported privately, and a history-remediation plan awaits approval. No history was rewritten.
5. **Production security:** no identity-based authentication, authorization, tenant isolation, encrypted evidence store, durable persistence, retention/deletion controls, threat model, penetration test or incident-response process is implemented. PRs #33–#35 add abuse controls and supply-chain checks only.
6. **Base-image vulnerabilities without a fix:** after PR #35, Trivy reports no CRITICAL and nothing fixable. 47 HIGH, 59 MEDIUM, 68 LOW and 16 UNKNOWN Debian findings have no published fix and need recorded exceptions or a smaller base image.
7. **Platform:** no live Foundry tenant or deployment exists. No Fabric IQ adapter or same-workload benchmark exists.
8. **Governance:** `main` has no branch protection or required status checks.
9. **Model validation:** Claude, Copilot and Gemini baseline reports and adversarial peer reviews have not yet been collected. No multi-model consensus is claimed.
10. **Licensing:** PyMuPDF is AGPL-3.0 or commercial. It is installed in the hosted image although the API never imports it. The owner must decide before hosted or client use.
11. **Public demo exposure:** the Render demo is public and unauthenticated by design. It must only ever receive synthetic data.

## Recommended next gates

1. Review and merge PRs #32–#36 (and this documentation PR) only after their exact-head CI is green, then redeploy the demo from the merged commit and repeat the live checks.
2. Compare the flagged historical test values against the private package locally, record the result privately, and approve or close the history-remediation plan.
3. Enable branch protection on `main` with the `test`, `dependency-audit` and `container` checks required.
4. Record accepted exceptions, with owners and review dates, for the base-image findings that have no fix, or move to a smaller base image; re-scan the release image.
5. Resolve issue #5 using the private source documents and retain the evidence decision privately.
6. Obtain qualified tax-domain review for every calculation intended to be relied upon.
7. Design and test durable storage, tenant isolation, identity-based authentication, audit, retention and deletion before processing real taxpayer evidence; then commission a threat model and penetration test.
8. Obtain authorized platform access and benchmark Foundry, Fabric and an open-source deployment against the same synthetic workload.
9. Resolve PyMuPDF licensing.

## Correct description

DragData is a **working, test-backed temporal tax knowledge graph demonstrator prepared for technical evaluation**. It is not a complete tax-preparation product, a filing service, an IRS-endorsed ontology, a production-secure taxpayer-data platform or a deployed Palantir/Fabric solution. Passing CI demonstrates the configured software checks; it does not establish tax correctness, professional approval or production readiness.
