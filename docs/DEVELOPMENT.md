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

The manifest contains document hashes, page counts, candidate form types and extraction status. It deliberately excludes filenames, extracted text, names, addresses, account numbers and amounts. Keep manifests private. Scanned documents are flagged as OCR required; OCR is not implemented yet.

## API

- GET /
- GET /health
- GET /rules/versions?tax_year=2025
- GET /rules/select?tax_year=2025
- GET /graph/demo?tax_year=2025
- GET /graph/trace/{node_id}?tax_year=2025
- POST /demo/wage-aggregation

The API currently uses synthetic values and in-memory graph construction. Persistence, authentication, production document upload and cloud deployment are not implemented yet.

Run pytest and focused Ruff checks before pushing changes. Never use a real tax document as an automated test fixture in this public repository.
