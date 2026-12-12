# API reference

Start with `uvicorn dragdata.api:app`; interactive schemas are at `/docs`. The API has **no authentication**: bind it to `127.0.0.1` and send synthetic data only.

| Method and path | Purpose | Main errors |
|---|---|---|
| `GET /health` | Liveness | |
| `GET /v2/years` | Catalogued years and version counts | |
| `GET /v2/lineage/{id}?tax_year&direction&as_of&flow_only` | Downstream or upstream paths with rule version and IRS source per arc | 404 unknown for that year; 422 nothing recorded at `as_of` |
| `GET /v2/compare/{id}?years=2024&years=2025` | Difference between two years | 404 unknown id; 422 years |
| `GET /v2/resolve-line?form&line&tax_year` | Printed line to logical field (empty list if none) | |
| `GET /v2/history/{id}` | All node versions of a logical id | 404 |
| `GET /v2/calculate/synthetic?tax_year&drop&as_of` | Built-in synthetic MFJ case | 422 unknown `drop` id or no rules at `as_of` |
| `POST /v2/calculate/evidence` | Submit synthetic documents and calculate (stateless) | 422 invalid request |
| `GET /v2/demo/correction-replay` | Same facts at two knowledge times (record times simulated) | |
| `GET /v2/foundry/ontology` | Ontology specification | |
| `GET /rules/versions`, `GET /rules/select`, `POST /demo/wage-aggregation` | v1 wage demo | 422 |
| `GET /graph/demo`, `/graph/trace/{id}`, `/graph/package-map[...]` | v1 browser graph | 404, 422 |

`as_of` must include a timezone. Catalogue knowledge was recorded at `2026-12-11T12:00:00Z`; earlier instants are refused.

## Register evidence

```bash
curl -s http://127.0.0.1:8000/v2/calculate/evidence -H 'content-type: application/json' -d '{
  "data_classification": "SYNTHETIC",
  "tax_year": 2025,
  "documents": [
    {"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000},
    {"document_id": "SYNTHETIC-W2-B", "field": "src:w2:box1", "amount": 80000}
  ]
}'
```

Fields with no document are reported as `MISSING_EVIDENCE` unless listed in `not_applicable`. Nothing is stored: "registration" lasts for one request. A durable evidence registry is not implemented.

Real responses for the whole journey are in [DEMO_TRANSCRIPT.md](DEMO_TRANSCRIPT.md).
