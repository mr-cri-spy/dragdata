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

On Windows, activate the virtual environment using .venv/Scripts/activate.

## API

- GET /health
- GET /rules/versions?tax_year=2025
- GET /graph/demo?tax_year=2025
- GET /graph/trace/{node_id}?tax_year=2025
- POST /demo/wage-aggregation

The API currently uses synthetic values and in-memory graph construction. Persistence, authentication, real document ingestion and production deployment are not implemented yet.

Run pytest and Ruff before pushing changes. Never use a real tax document as an automated test fixture in this public repository.
