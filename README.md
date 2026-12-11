# DragData — A time-aware tax knowledge graph

DragData explores a practical question: **can we explain every value on a tax return by tracing it back to the source document and the IRS rule that produced it for that tax year?**

The project models tax information as a versioned knowledge graph. It keeps tax concepts separate from the fields printed on a particular year's forms, and treats calculation rules as versioned, effective-dated knowledge rather than hard-coded assumptions.

## The experience

The interactive demo has two views: a sanitised 2025 package map with input documents, output forms, selected field versions and conditional paths; and a small synthetic calculation demo showing year-specific rule selection and calculation lineage.

The first private reconciliation slice also checks two real source-to-output paths from the supplied sample: W-2 box 1 totals to Form 1040 line 1a, and W-2 box 2 withholding totals to Form 1040 line 25a. Both checks reconciled. No taxpayer values or source PDFs are included in the repository.

## What is in the repository

- **Ontology:** starter RDF/OWL vocabulary and SHACL shapes.
- **Temporal model:** valid time, system-recorded time and an as-of rule selector.
- **Graph:** source documents, rule references, tax concepts, form versions, selected field versions and calculation runs.
- **API and demo UI:** FastAPI endpoints and a browser-based graph explorer.
- **Local PDF inventory:** a privacy-conscious CLI that classifies PDF form types and reports AcroForm structure without putting extracted text or taxpayer values into its manifest.
- **Private reconciliation tool:** template-specific W-2 and Form 1040 field mapping; it prints PASS/REVIEW_REQUIRED only.
- **Deployment preparation:** Docker, Docker Compose and a manual Google Cloud Run workflow. Deployment has not been run.
- **Research and design:** architecture, 2025 dependency-map research, IRS source register, rule governance, demo guide and privacy notes.
- **Tests and CI:** automated tests and GitHub Actions checks.

## The first real-world case

The supplied private sample is a 2025 package with 17 input documents and 18 output documents. A sanitised inventory is documented in the repository. The original PDFs, taxpayer identities, account details and actual tax-return values are deliberately excluded from this public project.

## Start the demo locally

Python 3.11+ is required.

    python -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"
    pytest
    uvicorn dragdata.api:app --reload

Open http://localhost:8000 for the graph explorer and http://localhost:8000/docs for the API.

Or use Docker:

    docker compose up --build

## Private PDF inventory and reconciliation

The local CLI can inspect the two folders without copying extracted text or tax values into a manifest:

    python -m dragdata.ingest /private/path/FROM_Account --role from_account --output /private/path/from_manifest.json
    python -m dragdata.ingest /private/path/TO_Account --role to_account --output /private/path/to_manifest.json

The manifest contains document hashes, page counts, candidate form types, AcroForm field counts and extraction status only. Keep it private.

The first reconciliation command checks W-2 box 1 and box 2 totals against Form 1040 lines 1a and 25a:

    python -m dragdata.reconcile_wages --w2 /private/path/w2-one.pdf --w2 /private/path/w2-two.pdf --form1040 /private/path/completed-1040.pdf

It prints only PASS or REVIEW_REQUIRED. The field mappings are specific to the supplied 2025 IRS fillable PDF template.

## Design principles

1. **Meaning is not a form label.** A tax concept can appear on different forms and in different years.
2. **A field is versioned.** Identify a field by form, tax year, revision and line/box—not by its printed label alone.
3. **Rules are first-class, versioned objects.** Keep source, effective dates, conditions, formula, dependencies and review status.
4. **Calculations are auditable events.** Record inputs, selected rule version, output, execution time and validation results.
5. **Unknown is not zero.** Missing, conflicting, estimated and verified values remain distinct.
6. **LLMs assist; deterministic rules decide.** Any tax computation must be reproducible and reviewable.
7. **Privacy is part of the architecture.** Never commit real tax returns, identity data, account numbers, credentials or private source documents.

## Start reading

- [Project brief](docs/PROJECT_BRIEF.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Ontology](docs/ONTOLOGY.md)
- [Temporal model](docs/TEMPORAL_MODEL.md)
- [2025 case inventory](docs/CASE_INVENTORY_2025.md)
- [2025 dependency map](docs/DEPENDENCY_MAP_2025.md)
- [2025 field-version map](docs/FIELD_VERSION_MAP_2025.md)
- [Private reconciliation notes](docs/RECONCILIATION.md)
- [Rule governance](docs/RULE_GOVERNANCE.md)
- [Research notes](docs/RESEARCH.md)
- [Demo guide](docs/DEMO_GUIDE.md)
- [Deployment plan](docs/DEPLOYMENT.md)
- [Security and privacy](docs/SECURITY_PRIVACY.md)
- [Implementation status](docs/STATUS.md)

## What this is not

This is an engineering demonstrator, not production tax-preparation software. It does not file returns, transmit taxpayer data to the IRS, provide taxpayer-specific tax advice or claim complete IRS rule coverage. Real tax computations require source-by-source validation, tax-domain review, secure infrastructure and human approval.

**The standard we are working toward:** every output value should have an explainable, reproducible path back to its evidence and the rule version that applied.
