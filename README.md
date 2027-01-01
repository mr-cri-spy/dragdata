# DragData — A time-aware tax knowledge graph

DragData explores a practical question: **can we explain every value on a tax return by tracing it back to the source document and the IRS rule that produced it for that tax year?**

The project models tax information as a versioned knowledge graph. It keeps tax concepts separate from the fields printed on a particular year's forms, and treats calculation rules as versioned, effective-dated knowledge rather than hard-coded assumptions.

## The experience

The interactive demo has two views: a sanitised 2025 package map with input documents, output forms, selected field versions and conditional paths; and a small synthetic calculation demo showing year-specific rule selection and calculation lineage.

The first private reconciliation slice also checks two real source-to-output paths from the supplied sample: W-2 box 1 totals to Form 1040 line 1a, and W-2 box 2 withholding totals to Form 1040 line 25a. Both checks reconciled. No taxpayer values or source PDFs are included in the repository.

## Technical evaluation

Start with the [six-workstream audit](docs/AUDIT_2026-12-15_SIX_WORKSTREAMS.md) (15 December 2026: current state, defects, hosted acceptance, tax coverage, Foundry, security, owner decisions), then the [final release-readiness report](docs/FINAL_RELEASE_READINESS_REPORT.md) (15 December 2026): verified state, security and privacy audit, limitations, verdict and owner actions. See the [technical evaluation brief](docs/EXECUTIVE_SUMMARY.md) for implemented capabilities, verification evidence, limitations and next readiness gates. The [14 December 2026 reviewer package](docs/REVIEWER_PACKAGE_2026-12-14.md) records the latest reproduction, live-demo checks, open pull requests and blockers.

## v0.3 highlights

- **Form 1040 tax and total-tax bridge (2024/2025 MFJ synthetic path).** Lines 17, 20 and 23 are evidence totals from Schedules 2 and 3. Lines 18, 21, 22 and 24 are deterministic aggregations. Other supporting schedule calculations remain out of scope. See [supported Form 1040 scope](docs/SUPPORTED_SCOPE_FORM1040.md).
  - **Line 16** chooses its method as the line 16 instructions do: the Qualified Dividends and Capital Gain Tax Worksheet, or tax on line 15 directly. It uses the **IRS Tax Table** below $100,000 and the Tax Computation Worksheet above. The table is extracted from the official 2024 and 2025 instructions and every row is checked against the rate schedules; see [src/dragdata/irs_tables](src/dragdata/irs_tables/SOURCES.json).
  - **Line 19** is calculated from **Schedule 8812 Part I**. Credit Limit Worksheet A stays evidence.
- **Sources checked against the IRS PDFs.** Schedules A, B, 2, 3 and 8812 and the Form 1040 instructions were read on 2026-12-15; [source verification](docs/SOURCE_VERIFICATION_2026-12-15.md) lists each file's SHA-256 and the lines checked. No formula has had qualified tax-professional review.

- **IRS-wide ontology and agent architecture evaluation.** Research-backed source/authority model, bitemporal ontology, safe agent workflow, vendor-neutral platform strategy and reproducible multi-LLM review protocol. See [the architecture evaluation](docs/IRS_ONTOLOGY_MULTI_LLM_EVALUATION.md).
- **Portable DataGram knowledge bundle (formerly "OKF bundle"; not Google's Markdown OKF).** The versioned JSON interchange layer preserves temporal node/edge versions, provenance, rule references and graph properties with canonical serialization, SHA-256 integrity validation and round-trip import. It carries metadata only; no source-document bytes or taxpayer documents. The Draft 2020-12 schema is packaged at `src/dragdata/schemas/okf-bundle-0.3.0.schema.json`. See [knowledge bundle v0.3](docs/OKF_BUNDLE_V0.3.md).

## v0.2 highlights

- **Time on nodes and arcs.** Every node version and every relationship version carries valid time, system time, rule version and an IRS citation. This makes it possible to ask *"which outputs depend on W-2 box 1 in 2025, through which calculations, under which rules?"* and to get the 2024 answer and the diff. See [docs/KG_STRATEGY.md](docs/KG_STRATEGY.md) and [docs/TAX_YEAR_COMPARISON.md](docs/TAX_YEAR_COMPARISON.md).
- **Unknown is not zero.** Missing evidence blocks downstream lines and names the root cause.
- **Real package, private.** 39 consistency checks across 18 return forms all pass locally; no values are published.
- **Foundry-ready, not Foundry-deployed.** See [docs/FOUNDRY_ARCHITECTURE.md](docs/FOUNDRY_ARCHITECTURE.md).

Try:

    uvicorn dragdata.api:app
    curl 'localhost:8000/v2/lineage/src:w2:box1?tax_year=2025'
    curl 'localhost:8000/v2/compare/src:evidence:state-local-taxes?years=2024&years=2025'
    curl 'localhost:8000/v2/calculate/synthetic?tax_year=2025&drop=src:evidence:state-local-taxes'
    pip install -e ".[pdf]"   # optional PyMuPDF extra (AGPL-3.0 or commercial), only for reconcile_package
    python -m dragdata.reconcile_package --from-dir /private/FROM --to-dir /private/TO   # local only
    python -m dragdata.foundry_export --out foundry/datasets

## Reviewer quick start

    python -m venv .venv && source .venv/bin/activate
    pip install -e ".[dev]"
    pytest -q
    uvicorn dragdata.api:app --host 127.0.0.1 --port 8000     # terminal 1
    python scripts/reviewer_demo.py                           # terminal 2: 15 checked steps

See the [demo guide](docs/DEMO_GUIDE.md), [API reference](docs/API.md), [recorded transcript](docs/DEMO_TRANSCRIPT.md) and [acceptance checklist](docs/ACCEPTANCE_CHECKLIST.md). This repository has no license file. `pymupdf` is AGPL-3.0 or commercial; it is an optional `pdf` extra used only by the local private reconciliation, and the API and container image do not include it. See [security and privacy](docs/SECURITY_PRIVACY.md).

## What is in the repository

- **Ontology:** starter RDF/OWL vocabulary and SHACL shapes.
- **Temporal model:** valid time, system-recorded time and an as-of rule selector.
- **Graph:** source documents, rule references, tax concepts, form versions, selected field versions and calculation runs.
- **API and demo UI:** FastAPI endpoints and a browser-based graph explorer.
- **Local PDF inventory:** a privacy-conscious CLI that classifies PDF form types and reports AcroForm structure without putting extracted text or taxpayer values into its manifest.
- **Private reconciliation tool:** template-specific W-2 and Form 1040 field mapping; it prints PASS/REVIEW_REQUIRED only.
- **Deployment:** Docker, Docker Compose, a manual Google Cloud Run workflow (not run) and a Render blueprint. A synthetic-only, unauthenticated public demo runs at https://dragdata-demo-5b2y.onrender.com; never send it real taxpayer data.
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

That is the synthetic tax demo. To run DataGram with your own files on your own computer, see [docs/DATAGRAM_OWN_COMPUTER.md](docs/DATAGRAM_OWN_COMPUTER.md).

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
