# DragData — A time-aware tax knowledge graph

DragData explores a practical question: **can we explain every value on a tax return by tracing it back to the source document and the IRS rule that produced it for that tax year?**

The project models tax information as a versioned knowledge graph. It keeps tax concepts separate from the fields printed on a particular year's forms, and treats calculation rules as versioned, effective-dated knowledge rather than hard-coded assumptions.

## What we're building

- A tax ontology for people, documents, tax concepts, form versions, field versions, IRS rule versions and calculation runs.
- A temporal model that preserves when a rule applies and when the system learned or recorded it.
- Source-to-output lineage: every computed value should be explainable from its inputs and rule.
- A deterministic calculation layer. An LLM may help read documents or suggest mappings, but it does not invent or silently execute tax law.
- Validation, reconciliation and a human review path before any return is treated as ready.

## Current scope

The first worked example is a 2025 Married Filing Jointly document package supplied for this project. The source PDFs contain private taxpayer information and are **not included in this public repository**. Public examples and automated tests use synthetic data only.

The initial implementation is an engineering demonstrator, not tax-preparation software and not a substitute for a qualified tax professional. It does not file returns, transmit taxpayer data to the IRS, or claim that all IRS rules have been implemented.

## Design principles

1. **Meaning is not a form label.** A tax concept can appear on different forms and in different years.
2. **A field is versioned.** Identify a field by form, tax year, revision and line/box—not by its printed label alone.
3. **Rules are first-class, versioned objects.** Keep source, effective dates, conditions, formula, dependencies and review status.
4. **Calculations are auditable events.** Record inputs, selected rule version, output, execution time and validation results.
5. **Unknown is not zero.** Missing, conflicting, estimated and verified values remain distinct.
6. **LLMs assist; deterministic rules decide.** Any tax computation must be reproducible and reviewable.
7. **Privacy is part of the architecture.** Never commit real tax returns, identity data, account numbers, credentials or private source documents.

## Repository map

- docs/ — product brief, research, architecture, ontology, temporal model, rule governance, validation and demo guide.
- ontology/ — RDF/OWL vocabulary and SHACL validation shapes.
- rules/ — versioned, source-linked example rules (synthetic/demo scope).
- src/dragdata/ — domain model, graph service, rule selection and API.
- tests/ — synthetic fixtures and automated checks.
- examples/ — safe, fictional walkthroughs.

## Start here

- [Project brief](docs/PROJECT_BRIEF.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Ontology](docs/ONTOLOGY.md)
- [Temporal model](docs/TEMPORAL_MODEL.md)
- [Rule governance](docs/RULE_GOVERNANCE.md)
- [Research notes](docs/RESEARCH.md)
- [Demo guide](docs/DEMO_GUIDE.md)
- [Security and privacy](docs/SECURITY_PRIVACY.md)

## Development

The project targets Python 3.11+. Create a virtual environment, install the project with its development dependencies, run the test suite, and start the local API with Uvicorn. The exact commands and configuration are documented in docs/DEVELOPMENT.md.

The API is a local demonstrator. Do not use real taxpayer documents with an unreviewed deployment.

## Status

The repository is being built in stages. Features are labelled as implemented, experimental, proposed or not yet implemented. A design document is not evidence that a production control or IRS rule is already operational.

## Sources

The project uses official IRS forms and instructions as the authority for tax-year-specific rules, alongside W3C standards for graph representation and validation. See docs/RESEARCH.md for the source register.

---

Built as an explainable engineering system: **from evidence, through rules, to a traceable result.**