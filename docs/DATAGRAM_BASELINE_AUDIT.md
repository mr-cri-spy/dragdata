# DataGram baseline audit (2026-12-17)

This is what the repository held before DataGram work began, measured from `main` at
`94fa511` ("docs(status): record merged Foundry readiness contracts and CI"), 145 commits.

## What existed

| Area | State at baseline |
|---|---|
| Product | DragData: a time-aware, explainable US tax knowledge graph demonstrator (FastAPI + NetworkX), served as a synthetic-data-only public demo |
| API | `dragdata.api:app`. Tax graph, calculation engine, reconciliation, Foundry export, `/health` (mode `synthetic_demo`) |
| Tests | 574 passing in about 78 s (`pytest -q`) |
| CI (`ci.yml`) | pytest; `ruff check --select E4,E7,E9,F`; mypy on `src/dragdata`; `scripts/privacy_scan.py --tree`; pip-audit; Docker build, smoke and Trivy scan |
| Other workflows | `deploy-cloudrun.yml`, `hosted-acceptance.yml` |
| Deployment | `render.yaml` service `dragdata-demo` (free, Singapore, branch `main`, auto-deploy **off**). The live demo `dragdata-demo-5b2y.onrender.com` is in a Render workspace this session cannot see, so it was not touched |
| Image | `python:3.11-slim`, non-root uid 10001, uvicorn on 8000. PyMuPDF is an optional `pdf` extra and stays **out** of the image (AGPL); `pypdf` (BSD) is the runtime PDF reader |
| Whole-repo lint | `ruff check src tests` (all rules) reports 134 findings; CI deliberately runs only the selected rules above |
| Whole-repo mypy | With Python 3.13 locally, numpy's stubs stop mypy before it checks anything (`python_version = 3.11` config vs 3.13 interpreter). This is an environment quirk; CI runs 3.11 |

## Graph assets: the actual count

The brief mentions "about 60 graph assets". No single folder holds 60 items. These are the counts
measured from `git ls-files`:

| Asset group | Count | Where |
|---|---|---|
| Foundry dataset files | **55** | `foundry/datasets/` |
| of which object-type CSVs | 17 | `objects_*.csv` (2,233 data lines in total) |
| of which native link-backing CSVs | 34 | `native_link_backings/*.csv` |
| of which other | 4 | `links.csv` (835 rows), `calculation_runs_synthetic.csv`, `ontology.json`, `native_ontology_plan.json` |
| Ontology / shape files (Turtle) | 3 | `ontology/tax-core.ttl`, `ontology/tax-shapes.ttl`, `src/dragdata/ontology/temporal-shapes.ttl` |
| Structured data files in total (json, ttl, csv) | **69** | whole repository |
| Tax catalogue | 413 node versions, 835 edge versions | in-code catalogue |
| 2025 snapshot | 217 nodes, 430 edges | OutputField 57, Calculation 55, RuleVersion 55, Evidence 35, TaxField 7, TaxRule 7, TaxYear 1 |

The closest match to "about 60" is the **55 Foundry dataset files** (17 object types plus 34 link
backings plus 4 supporting files). None of them were modified or deleted. The 2025 snapshot is now
also importable into DataGram as the **IRS tax domain pack**, which keeps its IRS provenance.

## Open blockers carried over (from `docs/STATUS.md`)

- Issue #5: private evidence reconciliation still needs a reviewed private package.
- Review by a tax professional has not been done.
- Production security hardening was out of scope for the demo.
- There is no Palantir Foundry tenant to deploy to.
- PyMuPDF licence (AGPL): it is kept optional and out of the image.
- `main` has no branch protection.

## Constraints honoured by the DataGram work

- The package name `dragdata` and the repository name are unchanged. DataGram lives in `src/dragdata/datagram/` and is switched on only with `DATAGRAM_ENABLED=true`.
- With the flag off, routes, `/health` and the tax demo behave exactly as before. All 574 original tests still pass.
- No AGPL dependency was added. The new runtime dependencies are SQLAlchemy (MIT), psycopg (LGPL-3.0, used as an unmodified library), PyMySQL (MIT, added in December 2026), paramiko (LGPL-2.1, used as an unmodified library, added in January 2027), openpyxl (MIT), xlrd (BSD), python-docx (MIT), defusedxml (PSF), anthropic (MIT) and cryptography (Apache-2.0/BSD).
- No binary sample files (xlsx, docx, pdf) are committed. They are generated on demand, so the privacy scan keeps passing.
