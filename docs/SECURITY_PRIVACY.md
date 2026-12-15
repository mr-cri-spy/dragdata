# Security and privacy

## Current implementation and release posture — 2026-12-15

This section describes the current merged repository state. The dated review notes below are historical snapshots; statements in those snapshots such as “no authentication or rate limiting” or “container not scanned” describe their original dates, not the current merged code.

- Merged HTTP hardening includes request-size limits, security headers, query-string access-log redaction, per-process token-bucket rate limiting, an optional shared API-key digest gate, and a pinned D3 Subresource Integrity hash. The API-key gate is disabled by default and is not identity-based authentication, role authorization, or tenant isolation.
- The container runs as a non-root user and has a health check. CI builds and smoke-tests the container and runs dependency and Trivy image scans. A passing scan is evidence for that image and commit only; it is not a penetration test or production security approval.
- `main` remains unprotected with no required status checks. Repository branch protection requires administrator action.
- Production identity and role-based authorization, tenant isolation, encrypted durable evidence storage, managed secrets and key rotation, audit trails, retention/deletion controls, secure observability, backup/restore, incident response, threat modelling, independent security testing and legal/privacy approval remain outstanding.
- The active Cloud Run workflow is manual-dispatch only and requires its `confirm_public_demo` input to be true. It deploys with `--allow-unauthenticated`; treat it strictly as a public synthetic demo. Do not trigger it or incur cloud usage without explicit owner approval. Workflow configuration is not evidence that a deployment has occurred.
- PyMuPDF (AGPL-3.0 or commercial) is an optional `pdf` extra. Only the local PDF locator (`pdf_locator.py`, used by `reconcile_package.py`) imports it; the API does not, the container image installs the core package without it, and CI fails if the image contains it. The licensing decision for local, client or distributed use remains with the owner. No live Foundry tenant or production deployment is authorized by this documentation.
- Public repository, CI and demo data must remain synthetic/public. Private taxpayer documents, values, identifiers, manifests and credentials must stay in an approved private environment.


## Public repository policy

This repository is public. Only synthetic examples, generic schemas, source links and non-sensitive engineering documentation belong here.

Never commit taxpayer names, addresses, Social Security or tax identification numbers, account or routing numbers, source PDFs, completed returns, tax receipts, credentials, tokens, private keys or production connection strings.

The repository ignores PDF files and common local secret files as a guardrail. This is not a substitute for reviewing every change before publishing.

## Private validation data

The supplied FROM_Account and TO_Account documents are private project inputs. Keep them in an access-controlled local or approved private storage location. Do not copy them into public GitHub or a broadly shared Confluence page.

When documenting findings, use generic field identifiers and synthetic values. A screenshot must be checked for visible personal information before sharing.

## Local PDF inventory

The local CLI extracts PDF text in memory for coarse form-type classification. It writes only document hashes, page counts, candidate form types and extraction status to a manifest; it does not write extracted text or taxpayer values. The manifest itself should remain private because hashes can still identify source files. Scanned documents are flagged for OCR; OCR and image extraction are not yet implemented.

## Production requirements not yet implemented

A real deployment will require encryption in transit and at rest; tenant isolation and least-privilege access; secure document storage and retention/deletion policy; secrets management; audit logging with access controls; redaction and safe observability; threat modelling and security testing; incident response and backup/restore procedures; and legal/privacy review for the relevant jurisdiction.

## Human review

A generated return must not be treated as ready to file until the required tax professional or authorised reviewer has approved the calculations, exceptions and supporting evidence.

## Review of 2026-12-13

**Done**

- Pattern scan of all fetched branches and pull-request refs (124 commits) for cloud/API keys, private keys, SSN and EIN shapes: no matches. No PDF, `.env`, key, spreadsheet or archive path ever committed. E-mail addresses found are commit identities.
- `pip-audit` on the development environment: one finding (pytest 8.4.2, PYSEC-2026-1845), fixed by requiring `pytest>=9.0.3`.
- Invalid-input handling tightened; validation errors no longer echo submitted values.
- Container now runs as a non-root user (**image not built or tested**: no Docker daemon was available).

**Not covered**

- A pattern scan cannot detect names or amounts derived from a private sample. That needs the owner to compare history against the private values locally.
- No container image scan, penetration test or threat model. Forks and GitHub caches were not inspected.
- No authentication or rate limiting. `deploy-cloudrun.yml` deploys with `--allow-unauthenticated`; do not run it without accepting that. Its actions are pinned to major tags, not commit SHAs.
- The browser page loads D3 from a CDN without an integrity hash.
- The server writes standard access logs (paths and query strings, not request bodies).

**Licensing (owner decision)**

- The repository is public with no license file.
- `pymupdf` is AGPL-3.0 or commercial. It is used by the local PDF locator. Decide before any client or hosted use: buy a license, accept AGPL, or replace it. *(2026-12-15: it is now an optional `pdf` extra and is no longer installed in the API or container image; the decision is still open for local and client use.)*


## Provenance separation — 2026-12-13

A read-only audit found that the 2025 W-2 wages and withholding calculation catalogue entries used the status `private_reconciled`, which is defined as checked against a supplied return. That status propagated into the public synthetic Foundry graph and synthetic calculation-run rows. This was a provenance-labeling defect; it did not establish that private taxpayer values or documents were exported.

The correction separates three claims:

- **IRS source/rule provenance:** the W-2-to-Form-1040 mapping is labelled `verified_irs_instructions` because its rule source is the official 2025 Form 1040 instructions.
- **Synthetic execution provenance:** rows in `calculation_runs_synthetic.csv` are labelled `illustrative_synthetic`; their synthetic inputs and outputs are not private-return evidence.
- **Private sample reconciliation:** any result from the supplied private sample remains a separate, access-controlled validation record. It must not be inferred from IRS citations or copied into public synthetic datasets.

The public Foundry export must contain no `private_reconciled` status. Keep private taxpayer values, identifiers, PDFs and manifests outside this repository and broadly shared documentation.

## HTTP controls — 2026-12-14

Implemented in `src/dragdata/http_security.py` and switched on in `api.py`. They harden the stateless synthetic demo; they do not make it a production service.

| Control | Default | Setting |
|---|---|---|
| Security headers: `nosniff`, `no-referrer`, `X-Frame-Options: DENY`, COOP, Permissions-Policy; deny-all CSP on JSON; `Cache-Control: no-store` on POST results | On | — |
| Content-Security-Policy on the app's own pages (`/`, `/review-workspace`): inline scripts allowed only by SHA-256 hash, the D3 script only at its exact URL, same-origin requests only, no framing, no `<base>` or plugins | On | — |
| Rate limit per client address (token bucket, 429 with `Retry-After`; `/health` exempt) | 120/min sustained, burst 60 | `DRAGDATA_RATE_LIMIT_PER_MINUTE` (`0` = off), `DRAGDATA_RATE_LIMIT_BURST` |
| Shared-secret API-key gate (`Authorization: Bearer` or `X-API-Key`; `/health` exempt) | Off | `DRAGDATA_API_KEY_SHA256` = comma-separated SHA-256 digests of accepted keys |
| Query strings removed from uvicorn access-log lines | On | — |
| D3 pinned to 7.9.2 with a Subresource Integrity hash | On | — |

Invalid settings stop the server at startup instead of silently disabling a control.

**Limits of these controls**

- Behind a reverse proxy (Render, Cloud Run) the rate limit keys on the proxy's address, so it acts as one shared limit for all visitors (audit D-13). State is per process.
  - uvicorn's `FORWARDED_ALLOW_IPS` (or `--forwarded-allow-ips`) makes it use `X-Forwarded-For` from the listed peers. Each proxy appends to that header, and uvicorn takes the right-most entry that is not a trusted proxy.
  - **Never set it to `*` or a `/0` network.** uvicorn then takes the left-most entry, which the client writes itself, so a client could choose its own rate-limit key, and the access log would record an address of its choosing. Community reports say Render appends to an incoming `X-Forwarded-For` rather than replacing it. The app refuses to start with such a setting while the rate limit is on.
  - To key on real client addresses, the owner must first confirm the proxy chain in front of the service: which addresses connect to the app, and how many entries the platform appends. Then list exactly those proxy addresses. Render does not document this, so it is not configured here.
- The API-key gate is an interim gate for a non-public deployment. It has no user identities, roles, tenant isolation, key expiry or audit trail. Store keys in the platform's secret manager, configure only their digests, and rotate by replacing the digest list. The browser UI cannot send a key, so a gated deployment is API-only.
- FastAPI's own pages (`/docs`, `/redoc`) get frame protection but no Content-Security-Policy, because they load Swagger UI from `cdn.jsdelivr.net` without integrity hashes. The app's own pages have a hash-based policy; `scripts/ui_acceptance.py` checks in Chromium that both render with no policy violation and that an injected inline script does not run. Styles still allow `'unsafe-inline'` for style attributes.
- Persistence, retention and deletion: the application stores nothing; evidence registration lasts for one request. The hosting platform still keeps its own request logs (paths and client addresses) under its retention policy.
- Still missing for production: identity-provider authentication, authorization and reviewer separation of duties, tenant-isolated encrypted storage, audit logging, secret rotation, threat model, penetration test, backup/restore and incident response.

## Repository privacy and security audit — 2026-12-15

**Privacy (all refs).**
- Scope: `scripts/privacy_scan.py --all-refs` (PR #73) scanned every blob reachable from 71 branches and 69 pull-request heads (no tags): 376 commits, 528 file versions.
- Rules: credentials and tokens, SSN, ITIN and EIN shapes, identifier keywords followed by nine digits, Luhn-valid card numbers, and private file types or folders.
- Result: **0 findings.** The 177 GitHub issue and PR bodies, comments and reviews also had 0 findings. The 13 committed images show only synthetic demo content.
- The scan reports rule, path, line and a hash, never a value.
- Not covered: names or amounts copied from a private sample, which needs the owner's local comparison; CI logs; caches outside the repository.

**Gates added (PR #73):** CI runs the privacy scan on the tracked tree, `mypy` on `src/dragdata`, and ruff on `scripts/`.

**Container image (CI Trivy, Debian 13.8 base):**
- 0 CRITICAL. 47 HIGH, 61 MEDIUM, 68 LOW and 14 UNKNOWN, none with a published fix.
- HIGH by package: util-linux family 36 (9 packages × 4), libsqlite3-0 3, ncurses packages 4, systemd libraries 2, libacl1 1, perl-base 1 (`fix_deferred`).
- The gate still fails on any fixable HIGH or CRITICAL finding.
- An owner risk decision on the unfixed findings is pending.

**Runtime image (PR #74):** PyMuPDF is no longer installed in the image, and CI fails if it is. `/health` reports the build commit, so a hosted deployment can be identified.

**Open findings:**
- no identity-based authentication, authorization or tenant isolation (design in `PRODUCTION_READINESS_DESIGN.md`);
- a public unauthenticated synthetic demo;
- a per-process rate limit;
- no CSP on FastAPI's `/docs` and `/redoc` pages (the app's own pages have one);
- the hosted demo runs a build that predates these controls (see the 2026-12-15 audit report);
- unprotected `main`.

See `FINAL_RELEASE_READINESS_REPORT.md` section 3 for owners and actions.
