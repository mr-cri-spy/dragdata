# Project status

Last updated: 2026-12-11

## Implemented in the public repository

- Public project overview and shareable documentation.
- Python package and FastAPI demonstrator.
- Interactive browser graph explorer with 2024/2025 selector, node inspection and upstream lineage.
- In-memory directed graph with separate source, rule, formula, calculation-run, concept and output nodes.
- Valid-time and system-recorded-time metadata with an as-of rule selector.
- Starter RDF/OWL vocabulary and SHACL shapes.
- Synthetic wage aggregation example for 2024 and 2025 only.
- Local metadata-only PDF inventory CLI with coarse form classification; no extracted text or taxpayer values are written to the manifest.
- Dockerfile and local Docker Compose setup.
- Manual Google Cloud Run deployment workflow prepared; it has not been triggered and no cloud resources have been created.
- Unit/API tests and GitHub Actions quality workflow.
- Architecture, ontology, temporal model, research, rule governance, privacy, development and demo documentation.
- Sanitised inventory of the supplied 2025 document package and an initial 2025 dependency-map research note.

## Verification

A CI run on the current code before the latest documentation-only status update passed the test suite and focused static checks. The latest main-branch workflow should be checked before describing the exact current commit as fully green.

## Not yet implemented

- OCR and field-level source coordinates.
- Complete mapping of all 17 input documents and 18 output documents.
- Complete dependency graph for every output field.
- Tax-reviewed IRS rule inventory and executable formulas.
- Full bitemporal persistence and historical correction workflow.
- Durable graph database storage.
- Reconciliation against the private expected return package.
- Production authentication, tenant isolation, encrypted document storage and cloud deployment.

## Important distinction

The current synthetic wage aggregation is an engineering demonstration only. It is not an IRS-approved rule and must not be used to prepare a tax return.
