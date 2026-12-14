# DragData reviewer transcript (synthetic data only)

## 1. Application is up

```
GET /health
-> HTTP 200
{
  "status": "ok",
  "project": "dragdata",
  "mode": "synthetic_demo"
}
```
Check: PASS

## 2-3. Register synthetic W-2 evidence

```
POST /v2/calculate/evidence
{"data_classification":"SYNTHETIC","tax_year":2025,"documents":[{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box1","amount":120000},{"document_id":"SYNTHETIC-W2-B","field":"src:w2:box1","amount":80000},{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box2","amount":18000}]}
-> HTTP 200
{
  "registered_documents": [
    "SYNTHETIC-W2-A",
    "SYNTHETIC-W2-B"
  ],
  "evidence": [
    {
      "node": "src:w2:box1",
      "label": "W-2 box 1 \u2014 Wages, tips, other compensation",
      "status": "PROVIDED",
      "document_count": 2,
      "document_ids": [
        "SYNTHETIC-W2-A",
        "SYNTHETIC-W2-B"
      ]
    },
    {
      "node": "src:w2:box2",
      "label": "W-2 box 2 \u2014 Federal income tax withheld",
      "status": "PROVIDED",
      "document_count": 1,
      "document_ids": [
        "SYNTHETIC-W2-A"
      ]
    }
  ],
  "wages_output": {
    "printed_line": "1a",
    "value": "200000",
    "status": "COMPUTED"
  }
}
```
Check: PASS

## 4. Inspect the source field and its versions

```
GET /v2/history/src:w2:box1
-> HTTP 200
{
  "node_id": "src:w2:box1",
  "version_id": "src:w2:box1@2024-2025",
  "kind": "TaxField",
  "label": "W-2 box 1 \u2014 Wages, tips, other compensation",
  "tax_year": null,
  "valid_from": "2024-01-01",
  "valid_to": "2025-12-31",
  "system_recorded_at": "2026-12-11T12:00:00+00:00",
  "superseded_at": null,
  "source_reference": "https://www.irs.gov/forms-pubs/about-form-w-2",
  "source_title": "About Form W-2",
  "source_publication_date": null,
  "jurisdiction": "US-federal",
  "confidence": 1.0,
  "verification_status": "verified_irs_form",
  "note": "",
  "role": "FROM_Account"
}
```
Check: PASS

## 5-6. Follow the graph from W-2 box 1 to the outputs

```
GET /v2/lineage/src:w2:box1?tax_year=2025
-> HTTP 200
[
  {
    "from": "src:w2:box1",
    "to": "calc:wages",
    "rule_version": "wages@2025",
    "source": "https://www.irs.gov/instructions/i1040gi"
  },
  {
    "from": "calc:wages",
    "to": "out:1040:wages",
    "rule_version": "wages@2025",
    "source": "https://www.irs.gov/instructions/i1040gi"
  },
  {
    "from": "out:1040:wages",
    "to": "calc:total-income",
    "rule_version": "total-income@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:total-income",
    "to": "out:1040:total-income",
    "rule_version": "total-income@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:total-income",
    "to": "calc:agi",
    "rule_version": "agi@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:agi",
    "to": "out:1040:agi",
    "rule_version": "agi@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:agi",
    "to": "calc:agi-repeated",
    "rule_version": "agi-repeated@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:agi-repeated",
    "to": "out:1040:agi-repeated",
    "rule_version": "agi-repeated@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:agi-repeated",
    "to": "calc:medical-floor",
    "rule_version": "medical-floor@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "from": "calc:medical-floor",
    "to": "out:scha:medical-floor",
    "rule_version": "medical-floor@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "from": "out:scha:medical-floor",
    "to": "calc:medical-deduction",
    "rule_version": "medical-deduction@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "from": "calc:medical-deduction",
    "to": "out:scha:medical-deduction",
    "rule_version": "medical-deduction@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "from": "out:scha:medical-deduction",
    "to": "calc:itemized-total",
    "rule_version": "itemized-total@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "from": "calc:itemized-total",
    "to": "out:scha:total-itemized",
    "rule_version": "itemized-total@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "from": "out:scha:total-itemized",
    "to": "calc:deduction",
    "rule_version": "deduction@2025",
    "source": "https://www.irs.gov/instructions/i1040gi"
  },
  {
    "from": "calc:deduction",
    "to": "out:1040:deduction",
    "rule_version": "deduction@2025",
    "source": "https://www.irs.gov/instructions/i1040gi"
  },
  {
    "from": "out:1040:deduction",
    "to": "calc:total-deductions",
    "rule_version": "total-deductions@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:total-deductions",
    "to": "out:1040:total-deductions",
    "rule_version": "total-deductions@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:total-deductions",
    "to": "calc:taxable-income",
    "rule_version": "taxable-income@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:taxable-income",
    "to": "out:1040:taxable-income",
    "rule_version": "taxable-income@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  }
]
```
Check: PASS

## 7-8. Rule version and IRS source behind the wage line

```
GET /v2/calculate/synthetic?tax_year=2025
-> HTTP 200
{
  "calc_id": "wages",
  "rule_version": "wages@2025",
  "formula": "sum(W2.box1)",
  "inputs": {
    "src:w2:box1": "200000"
  },
  "value": "200000",
  "source_reference": "https://www.irs.gov/instructions/i1040gi"
}
```
Check: PASS

## 9. Form 1040 outputs

```
GET /v2/calculate/synthetic?tax_year=2025
-> HTTP 200
{
  "out:1040:wages": {
    "printed_line": "1a",
    "value": "200000",
    "status": "COMPUTED"
  },
  "out:1040:w2-withholding": {
    "printed_line": "25a",
    "value": "27000",
    "status": "COMPUTED"
  },
  "out:1040:qualified-dividends": {
    "printed_line": "3a",
    "value": "2000",
    "status": "COMPUTED"
  },
  "out:1040:capital-gain": {
    "printed_line": "7a",
    "value": "4000",
    "status": "COMPUTED"
  },
  "out:1040:qbi-deduction": {
    "printed_line": "13a",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:schedule-1a-deductions": {
    "printed_line": "13b",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:taxable-interest": {
    "printed_line": "2b",
    "value": "1200",
    "status": "COMPUTED"
  },
  "out:1040:ordinary-dividends": {
    "printed_line": "3b",
    "value": "3000",
    "status": "COMPUTED"
  },
  "out:1040:total-income": {
    "printed_line": "9",
    "value": "208200",
    "status": "COMPUTED"
  },
  "out:1040:agi": {
    "printed_line": "11a",
    "value": "208200",
    "status": "COMPUTED"
  },
  "out:1040:agi-repeated": {
    "printed_line": "11b",
    "value": "208200",
    "status": "COMPUTED"
  },
  "out:1040:deduction": {
    "printed_line": "12e",
    "value": "46385",
    "status": "COMPUTED"
  },
  "out:1040:total-deductions": {
    "printed_line": "14",
    "value": "46385",
    "status": "COMPUTED"
  },
  "out:1040:taxable-income": {
    "printed_line": "15",
    "value": "161815",
    "status": "COMPUTED"
  }
}
```
Check: PASS

## 10. What changed between 2024 and 2025

```
GET /v2/compare/src:evidence:state-local-taxes?years=2024&years=2025
-> HTTP 200
[
  {
    "relationship": "PRODUCES",
    "type": "rule_changed",
    "arc": "calc:salt->out:scha:salt",
    "from": "salt@2024",
    "to": "salt@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "relationship": "PRODUCES",
    "type": "layout_changed",
    "arc": "calc:taxable-income->out:1040:taxable-income",
    "from": "taxable-income@2024",
    "to": "taxable-income@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf",
    "note": "Same computation; only printed line references were renumbered"
  },
  {
    "relationship": "PRODUCES",
    "type": "rule_changed",
    "arc": "calc:total-deductions->out:1040:total-deductions",
    "from": "total-deductions@2024",
    "to": "total-deductions@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "relationship": "INPUT_TO",
    "type": "rule_changed",
    "arc": "out:1040:deduction->calc:total-deductions",
    "from": "total-deductions@2024",
    "to": "total-deductions@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "relationship": "INPUT_TO",
    "type": "layout_changed",
    "arc": "out:1040:total-deductions->calc:taxable-income",
    "from": "taxable-income@2024",
    "to": "taxable-income@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf",
    "note": "Same computation; only printed line references were renumbered"
  },
  {
    "relationship": "INPUT_TO",
    "type": "rule_changed",
    "arc": "src:evidence:state-local-taxes->calc:salt",
    "from": "salt@2024",
    "to": "salt@2025",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "type": "node_property_changed",
    "node": "calc:salt",
    "property": "formula",
    "from": "min(line5d, 10000)",
    "to": "min(line5d, max(10000, 40000 - 0.30*max(0, Form1040.line11b - 500000)))",
    "source": "https://www.irs.gov/instructions/i1040sca"
  },
  {
    "type": "node_property_changed",
    "node": "calc:taxable-income",
    "property": "formula",
    "from": "max(0, line11 - line14)",
    "to": "max(0, line11b - line14)",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "type": "node_property_changed",
    "node": "calc:total-deductions",
    "property": "formula",
    "from": "line12 + line13",
    "to": "line12e + line13a + line13b",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "type": "node_property_changed",
    "node": "out:1040:deduction",
    "property": "printed_line",
    "from": "12",
    "to": "12e",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  }
]
```
Check: PASS

## 11. Missing evidence blocks dependents, never becomes zero

```
GET /v2/calculate/synthetic?tax_year=2025&drop=src:evidence:state-local-taxes
-> HTTP 200
{
  "missing": [
    "src:evidence:state-local-taxes"
  ],
  "blocked": {
    "out:scha:salt": [
      "src:evidence:state-local-taxes"
    ],
    "out:scha:total-itemized": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:deduction": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:total-deductions": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:taxable-income": [
      "src:evidence:state-local-taxes"
    ]
  },
  "still_computed": {
    "printed_line": "1a",
    "value": "200000",
    "status": "COMPUTED"
  }
}
```
Check: PASS

## 12. History is preserved across a correction (record times SIMULATED)

```
GET /v2/demo/correction-replay
-> HTTP 200
{
  "record_times": "SIMULATED",
  "versions": [
    {
      "parameter_value": 30000,
      "system_recorded_at": "2026-12-11T12:00:00+00:00",
      "superseded_at": "2026-12-11T13:00:00+00:00",
      "source_reference": "https://www.irs.gov/pub/irs-drop/rp-24-40.pdf"
    },
    {
      "parameter_value": 31500,
      "system_recorded_at": "2026-12-11T13:00:00+00:00",
      "superseded_at": null,
      "source_reference": "https://www.irs.gov/instructions/i1040gi"
    }
  ],
  "changed_outputs": {
    "out:1040:deduction": {
      "before": "30000",
      "after": "31500"
    },
    "out:1040:total-deductions": {
      "before": "30000",
      "after": "31500"
    },
    "out:1040:taxable-income": {
      "before": "178200",
      "after": "176700"
    }
  },
  "hash_before": "0719a73a4d332e2aa8c028c35d588a77b42e5860a9d9ece1495ac34847ef7ade",
  "hash_after": "04ae04f206a2b8898afd85c17d6036b28da0ab9e92abeb12d1bc32e8169316cf"
}
```
Check: PASS

## 13. Trace the wage output back to its synthetic documents

```
POST /v2/trace/evidence?output_field=out:1040:wages
{"data_classification":"SYNTHETIC","tax_year":2025,"documents":[{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box1","amount":120000},{"document_id":"SYNTHETIC-W2-B","field":"src:w2:box1","amount":80000},{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box2","amount":18000}]}
-> HTTP 200
{
  "value": "200000",
  "support": "SUPPORTED",
  "documents": [
    "SYNTHETIC-W2-A",
    "SYNTHETIC-W2-B"
  ],
  "rule_version": "wages@2025",
  "irs_source": "https://www.irs.gov/instructions/i1040gi"
}
```
Check: PASS

## 14. An output whose evidence is missing traces as BLOCKED, never zero

```
POST /v2/trace/evidence?output_field=out:1040:taxable-income
{"data_classification":"SYNTHETIC","tax_year":2025,"documents":[{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box1","amount":120000},{"document_id":"SYNTHETIC-W2-B","field":"src:w2:box1","amount":80000},{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box2","amount":18000}]}
-> HTTP 200
{
  "value": null,
  "support": "BLOCKED",
  "blocked_by": [
    "src:1098:box1",
    "src:1099div:box1a",
    "src:1099int:box1",
    "src:evidence:capital-gain",
    "src:evidence:charity",
    "src:evidence:medical",
    "src:evidence:qbi",
    "src:evidence:schedule-1a",
    "src:evidence:state-local-taxes"
  ]
}
```
Check: PASS

## 15. Foundry ontology is a specification, not a deployment

```
GET /v2/foundry/ontology
-> HTTP 200
{
  "status": "SPECIFICATION \u2014 not deployed. No Foundry tenant is available to this project.",
  "object_types": 16,
  "link_types": 10
}
```
Check: PASS

## Negative: tracing an unknown output is refused

```
POST /v2/trace/evidence?output_field=out:1040:not-a-field
{"data_classification":"SYNTHETIC","tax_year":2025,"documents":[{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box1","amount":120000},{"document_id":"SYNTHETIC-W2-B","field":"src:w2:box1","amount":80000},{"document_id":"SYNTHETIC-W2-A","field":"src:w2:box2","amount":18000}]}
-> HTTP 404
{
  "detail": "'out:1040:not-a-field' is not an output of this run"
}
```
Check: PASS

## Negative: a mistyped evidence id is refused

```
GET /v2/calculate/synthetic?drop=src:typo
-> HTTP 422
{
  "detail": "Cannot drop unknown evidence for tax year 2025: src:typo"
}
```
Check: PASS

## Negative: asking before anything was recorded is refused

```
GET /v2/calculate/synthetic?as_of=2020-01-01T00:00:00Z
-> HTTP 422
{
  "detail": "No calculation rules for tax year 2025 were recorded as of 2020-01-01T00:00:00+00:00"
}
```
Check: PASS

Result: ALL CHECKS PASSED
