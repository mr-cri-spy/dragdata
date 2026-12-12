# Security and privacy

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
- `pymupdf` is AGPL-3.0 or commercial. It is used by the local PDF locator. Decide before any client or hosted use: buy a license, accept AGPL, or replace it.


## Provenance separation — 2026-12-13

A read-only audit found that the 2025 W-2 wages and withholding calculation catalogue entries used the status `private_reconciled`, which is defined as checked against a supplied return. That status propagated into the public synthetic Foundry graph and synthetic calculation-run rows. This was a provenance-labeling defect; it did not establish that private taxpayer values or documents were exported.

The correction separates three claims:

- **IRS source/rule provenance:** the W-2-to-Form-1040 mapping is labelled `verified_irs_instructions` because its rule source is the official 2025 Form 1040 instructions.
- **Synthetic execution provenance:** rows in `calculation_runs_synthetic.csv` are labelled `illustrative_synthetic`; their synthetic inputs and outputs are not private-return evidence.
- **Private sample reconciliation:** any result from the supplied private sample remains a separate, access-controlled validation record. It must not be inferred from IRS citations or copied into public synthetic datasets.

The public Foundry export must contain no `private_reconciled` status. Keep private taxpayer values, identifiers, PDFs and manifests outside this repository and broadly shared documentation.
