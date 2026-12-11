# Project status

Last updated: 2026-12-11

## Implemented in the public repository

- Public project overview and clear scope boundaries.
- Python package and FastAPI demonstrator.
- In-memory directed graph with upstream explanation traversal.
- Separate RuleVersion, Calculation, CalculationRun, TaxConcept, SourceField and OutputField nodes.
- Bitemporal metadata for valid time and system-recorded time, plus an as-of rule selector.
- Starter RDF/OWL ontology and SHACL shapes.
- Synthetic wage aggregation example for 2024 and 2025 only.
- Unit and API tests.
- GitHub Actions quality workflow.
- Architecture, ontology, temporal model, research, rule governance, privacy, development and demo documentation.
- Sanitised inventory of the supplied 2025 document package.
- Initial 2025 dependency-map research, with conditional paths and official IRS sources.

## Verification

The first CI run executed 10 tests successfully. Its separate Ruff style step failed on import-order and style-only findings. The workflow was then adjusted to retain tests and focused correctness lint checks. The latest workflow run should be checked before describing the branch as fully green.

## Not yet implemented

- PDF/OCR extraction and field-level source coordinates.
- Complete mapping of all 17 input documents.
- Complete dependency graph for all 18 output documents.
- Tax-reviewed IRS rule inventory and executable formulas.
- Full bitemporal persistence and historical correction workflow.
- Graph database persistence.
- UI for visual graph traversal and tax-year comparison.
- Reconciliation against the private expected return package.
- Authentication, tenant isolation, encrypted document storage and production deployment.

## Important distinction

The current synthetic wage aggregation is an engineering demonstration only. It is not an IRS-approved rule and must not be used to prepare a tax return.
