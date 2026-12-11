# Project status

Last updated: 2026-12-11

## Implemented in the public repository

- Public project overview and shareable documentation.
- Python package and FastAPI demonstrator.
- Interactive browser graph explorer with 2025 package map and 2024/2025 synthetic calculation view.
- Sanitised 2025 package map representing 17 input-document categories, 18 output forms, selected field versions, conditional branches and missing-evidence nodes.
- Field-level lineage examples for Form 1040 line 7a, HSA reporting, QBI deduction and Additional Medicare Tax/withholding.
- In-memory directed graph with separate source, rule, formula, calculation-run, concept, output-form and field-version nodes.
- Valid-time and system-recorded-time metadata with an as-of rule selector.
- Bitemporal graph snapshot query that independently filters nodes and relationships by valid date and system-recorded timestamp; tests added, CI verification pending.
- Deterministic capital-gains calculation component for normalized 1099-B transactions: holding-period classification, Form 8949 A/B/D/E routing, category totals, Schedule D lines and Form 1040 line 7a. Synthetic unit tests added.
- Starter RDF/OWL vocabulary and SHACL shapes.
- Local metadata-only PDF inventory CLI with AcroForm structure counts; no extracted text or taxpayer values are written to the manifest.
- Template-specific 2025 W-2 and Form 1040 AcroForm mappings.
- Private reconciliation tool for W-2 box 1 -> Form 1040 line 1a and W-2 box 2 -> Form 1040 line 25a. Both checks reconciled against the supplied sample; no values are published.
- Dockerfile and local Docker Compose setup.
- Manual Google Cloud Run deployment workflow prepared; it has not been triggered and no cloud resources have been created.
- Unit/API tests and GitHub Actions quality workflow.
- Architecture, ontology, temporal model, research, rule governance, privacy, development, demo, field map and reconciliation documentation.

## Verification

GitHub Actions run #23 for the private W-2 reconciliation implementation passed the full test suite and focused static checks. The public main branch is green at that code revision.

## Not yet implemented

- OCR and field-level source coordinates for scanned or flattened documents.
- Complete mapping of all 17 input documents and 18 output documents.
- Complete dependency graph and field-version inventory for every output field.
- Tax-reviewed IRS rule inventory and executable formulas beyond the narrow demonstration. The capital-gains component is a limited calculation slice, not a complete tax-reviewed ruleset.
- Full bitemporal persistence and historical correction workflow.
- Durable graph database storage.
- Reconciliation of all supported schedules and forms against the private expected return package.
- OCR/page-region extraction for scanned or flattened source documents.
- Resolution of the date mismatch between one 1099-B statement and its Form 8949 transcription.
- OCR/page-region extraction for 12 source PDFs without AcroForm fields; five source PDFs have AcroForm fields. Seventeen output PDFs have AcroForm fields; Form 1040-V does not.
- Production authentication, tenant isolation, encrypted document storage and cloud deployment.

## Important distinction

The current synthetic wage aggregation is an engineering demonstration only. The two W-2 reconciliation checks are narrow arithmetic validations, not proof that the full return is correct. No tax return should be treated as ready to file without qualified tax-domain review.


## K-1 milestone — 2026-12-11

- Added src/dragdata/k1.py: typed K-1 item kinds, activity identity, evidence-state model and conservative candidate routing/review gates.
- Added synthetic tests in tests/test_k1.py for rental loss limitations, guaranteed payment/self-employment separation, QBI statement requirements and input validation.
- Reviewed the two private K-1 documents against the supplied Schedule E and Form 8582. The sample includes distinct operating-business and rental-real-estate paths; no private values or identifiers are retained in this repository.
- Supporting activity statements referenced by the K-1 PDFs were not present in the supplied archive. Outside basis, at-risk details, activity allocations, and QBI supporting detail remain evidence gaps.
- The completed Form 8582 activity row lacks a visible activity name; retain as a review exception.
- No K-1 tax calculation or tax approval is claimed.
- GitHub returned no push-triggered workflow run for the latest K-1 test commit; CI remains unverified.
