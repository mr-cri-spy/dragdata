# API reference

Start with `uvicorn dragdata.api:app`; interactive schemas are at `/docs`. The API has **no authentication**: bind it to `127.0.0.1` and send synthetic data only.

Request bodies larger than 64 KiB are refused with HTTP 413 before they are read into memory; set `DRAGDATA_MAX_BODY_BYTES` to change the cap. The largest valid body (50 synthetic documents) is a few kilobytes.

| Method and path | Purpose | Main errors |
|---|---|---|
| `GET /health` | Liveness, plus `build.version` and `build.commit`: the source commit from `DRAGDATA_BUILD_COMMIT` (set by `docker build --build-arg BUILD_COMMIT=<sha>`) or Render's `RENDER_GIT_COMMIT`, otherwise `unknown` | |
| `GET /v2/years` | Catalogued years and version counts | |
| `GET /v2/lineage/{id}?tax_year&direction&as_of&flow_only` | Downstream or upstream paths with rule version and IRS source per arc | 404 unknown for that year; 422 nothing recorded at `as_of` |
| `GET /v2/compare/{id}?years=2024&years=2025` | Difference between two years | 404 unknown id; 422 years |
| `GET /v2/resolve-line?form&line&tax_year` | Printed line to logical field (empty list if none) | |
| `GET /v2/history/{id}` | All node versions of a logical id | 404 |
| `GET /v2/calculate/synthetic?tax_year&drop&as_of` | Built-in synthetic MFJ case | 422 unknown `drop` id or no rules at `as_of` |
| `POST /v2/calculate/evidence` | Submit synthetic documents and calculate (stateless) | 413 body over the cap; 422 invalid request |
| `GET /v2/demo/correction-replay` | Same facts at two knowledge times (record times simulated) | |
| `GET /v2/foundry/ontology` | Ontology specification | |
| `GET /rules/versions`, `GET /rules/select`, `POST /demo/wage-aggregation` | v1 wage demo | 422 |
| `GET /graph/demo`, `/graph/trace/{id}`, `/graph/package-map[...]` | v1 browser graph | 404, 422 |

`as_of` must include a timezone. The catalogue content was recorded at `2026-12-15T11:27:28Z` (`RECORDED` in `tax_catalog.py`, the merge of #107). Earlier catalogue states are not retained, so earlier instants are refused with 422 and that reason, rather than answered with knowledge recorded later.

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

## Trace an output to its documents

`POST /v2/trace/evidence?output_field=<id>` takes the same body as `/v2/calculate/evidence`. It returns the calculation tree for one output. Each step carries its rule version, formula, IRS source and verification status. Each leaf is one of:

- a source field, with its synthetic documents and amounts;
- a rule parameter, with the version in force at `as_of` and its IRS source;
- missing evidence.

`support` is `SUPPORTED` only when every leaf is documented or declared not applicable. Otherwise it is `UNSUPPORTED` (provided without document ids) or `BLOCKED` (missing evidence; the value is `null`, never zero). An unknown output returns 404. Document amounts that do not add up to the value used return 422.

Not modelled yet: separate normalized-fact nodes between evidence and calculation, a return-package node above output fields, and an RDF export of the trace.

## Abuse controls

Responses carry defensive headers. Requests beyond the per-client rate limit (default 120 per minute, burst 60) receive HTTP 429 with a `Retry-After` header; `/health` is never limited. If `DRAGDATA_API_KEY_SHA256` is set, every route except `/health` returns 401 without a valid `Authorization: Bearer <key>` or `X-API-Key` header. Settings and limits are listed in [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md#http-controls--2026-12-14).
