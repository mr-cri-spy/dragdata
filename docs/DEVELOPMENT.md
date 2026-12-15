# Development

## Requirements

- Python 3.11 or newer
- Git
- A virtual environment

## Setup

    python -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"
    pytest
    uvicorn dragdata.api:app --reload

Open the local root page for the interactive graph explorer. FastAPI's endpoint reference is at /docs.

## Docker

    docker compose up --build

Then open http://localhost:8000. The container is configured as a local demo service with a read-only root filesystem, dropped Linux capabilities and no mounted taxpayer documents.

## Private PDF inventory

The local metadata-only inventory tool can inspect PDF folders without writing extracted text into the manifest.

    python -m dragdata.ingest /private/path/FROM_Account --role from_account --output /private/path/from_manifest.json
    python -m dragdata.ingest /private/path/TO_Account --role to_account --output /private/path/to_manifest.json

The manifest contains document hashes, page counts, candidate form types, AcroForm field counts and extraction status. It deliberately excludes filenames, extracted text, names, addresses, account numbers and reported amounts. Keep manifests private. Scanned documents are flagged for OCR; OCR is not implemented yet.

## First private reconciliation

The template-specific W-2 and Form 1040 mappings can be used to check two paths without printing values:

    python -m dragdata.reconcile_wages --w2 /private/path/w2-one.pdf --w2 /private/path/w2-two.pdf --form1040 /private/path/completed-1040.pdf

The command checks W-2 box 1 totals against Form 1040 line 1a and W-2 box 2 totals against Form 1040 line 25a. It prints only PASS or REVIEW_REQUIRED. The mapping is specific to the supplied 2025 IRS fillable PDF template.

## API

- GET /
- GET /health
- GET /rules/versions?tax_year=2025
- GET /rules/select?tax_year=2025
- GET /graph/demo?tax_year=2025
- GET /graph/trace/{node_id}?tax_year=2025
- GET /graph/package-map
- GET /graph/package-map/trace/{node_id}
- POST /demo/wage-aggregation

The API currently uses synthetic values and in-memory graph construction. Persistence, authentication, production document upload and cloud deployment are not implemented yet.

Run the same checks as CI before pushing changes:

    pytest -q
    ruff check --select E4,E7,E9,F src tests scripts
    mypy                                   # configured in pyproject.toml; checks src/dragdata
    python scripts/privacy_scan.py --tree  # credentials, SSN/EIN/ITIN shapes, private file types

`python scripts/privacy_scan.py --all-refs` scans every blob reachable from any local ref, for a history review. Fetch every branch and pull-request head first (`git fetch origin '+refs/heads/*:refs/remotes/origin/*' '+refs/pull/*/head:refs/remotes/pr/*/head'`). Neither mode prints matched values, and neither can recognise names or amounts copied from a private sample.

Never use a real tax document as an automated test fixture in this public repository.
