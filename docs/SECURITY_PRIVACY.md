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
