# DragData reviewer transcript (synthetic data only)

## 1. Application is up

```
GET /health
-> HTTP 200
{
  "status": "ok",
  "project": "dragdata",
  "mode": "synthetic_demo",
  "build": {
    "version": "0.1.0",
    "commit": "619f01cfe9361eebba64d183051746735ae6dd25"
  }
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
  "system_recorded_at": "2026-12-15T11:27:28+00:00",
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
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "from": "calc:wages",
    "to": "out:1040:wages",
    "rule_version": "wages@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "from": "out:1040:wages",
    "to": "calc:wages-1z",
    "rule_version": "wages-1z@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:wages-1z",
    "to": "out:1040:wages-total",
    "rule_version": "wages-1z@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:wages-total",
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
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "from": "calc:medical-floor",
    "to": "out:scha:medical-floor",
    "rule_version": "medical-floor@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "from": "out:scha:medical-floor",
    "to": "calc:medical-deduction",
    "rule_version": "medical-deduction@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "from": "calc:medical-deduction",
    "to": "out:scha:medical-deduction",
    "rule_version": "medical-deduction@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "from": "out:scha:medical-deduction",
    "to": "calc:itemized-total",
    "rule_version": "itemized-total@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "from": "calc:itemized-total",
    "to": "out:scha:total-itemized",
    "rule_version": "itemized-total@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "from": "out:scha:total-itemized",
    "to": "calc:deduction",
    "rule_version": "deduction@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "from": "calc:deduction",
    "to": "out:1040:deduction",
    "rule_version": "deduction@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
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
  },
  {
    "from": "out:1040:taxable-income",
    "to": "calc:line16-tax",
    "rule_version": "line16-tax@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "from": "calc:line16-tax",
    "to": "out:1040:income-tax",
    "rule_version": "line16-tax@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "from": "out:1040:income-tax",
    "to": "calc:line18-tax-before-credits",
    "rule_version": "line18-tax-before-credits@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:line18-tax-before-credits",
    "to": "out:1040:tax-before-credits",
    "rule_version": "line18-tax-before-credits@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:tax-before-credits",
    "to": "calc:line22-tax-after-credits",
    "rule_version": "line22-tax-after-credits@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:line22-tax-after-credits",
    "to": "out:1040:tax-after-credits",
    "rule_version": "line22-tax-after-credits@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:tax-after-credits",
    "to": "calc:line24-total-tax",
    "rule_version": "line24-total-tax@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:line24-total-tax",
    "to": "out:1040:total-tax",
    "rule_version": "line24-total-tax@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:total-tax",
    "to": "calc:line34-overpaid",
    "rule_version": "line34-overpaid@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:line34-overpaid",
    "to": "out:1040:overpaid",
    "rule_version": "line34-overpaid@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:overpaid",
    "to": "calc:line36-applied",
    "rule_version": "line36-applied@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "calc:line36-applied",
    "to": "out:1040:applied-to-estimated-tax",
    "rule_version": "line36-applied@2025",
    "source": "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf"
  },
  {
    "from": "out:1040:applied-to-estimated-tax",
    "to": "calc:line35a-refund",
    "rule_version": "line35a-refund@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "from": "calc:line35a-refund",
    "to": "out:1040:refund",
    "rule_version": "line35a-refund@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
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
  "source_reference": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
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
  "out:1040:qbi-deduction": {
    "printed_line": "13a",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:additional-income": {
    "printed_line": "8",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:adjustments": {
    "printed_line": "10",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:1099-withholding": {
    "printed_line": "25b",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:other-withholding": {
    "printed_line": "25c",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:estimated-payments": {
    "printed_line": "26",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:eic": {
    "printed_line": "27a",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:aotc": {
    "printed_line": "29",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:schedule-3-payments": {
    "printed_line": "31",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:additional-tax": {
    "printed_line": "17",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:other-nonrefundable-credits": {
    "printed_line": "20",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:other-taxes": {
    "printed_line": "23",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:capital-gain": {
    "printed_line": "7a",
    "value": "4000",
    "status": "COMPUTED"
  },
  "out:1040:estimated-tax-penalty": {
    "printed_line": "38",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:refundable-adoption-credit": {
    "printed_line": "30",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:schedule-1a-deductions": {
    "printed_line": "13b",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:wages-total": {
    "printed_line": "1z",
    "value": "200000",
    "status": "COMPUTED"
  },
  "out:1040:ordinary-dividends": {
    "printed_line": "3b",
    "value": "3000",
    "status": "COMPUTED"
  },
  "out:1040:withholding-total": {
    "printed_line": "25d",
    "value": "27000",
    "status": "COMPUTED"
  },
  "out:1040:taxable-interest": {
    "printed_line": "2b",
    "value": "1200",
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
  "out:1040:actc": {
    "printed_line": "28",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:child-dependent-credit": {
    "printed_line": "19",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:taxable-income": {
    "printed_line": "15",
    "value": "161815",
    "status": "COMPUTED"
  },
  "out:1040:other-payments": {
    "printed_line": "32",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:total-credits": {
    "printed_line": "21",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:income-tax": {
    "printed_line": "16",
    "value": "25007",
    "status": "COMPUTED"
  },
  "out:1040:total-payments": {
    "printed_line": "33",
    "value": "27000",
    "status": "COMPUTED"
  },
  "out:1040:tax-before-credits": {
    "printed_line": "18",
    "value": "25007",
    "status": "COMPUTED"
  },
  "out:1040:tax-after-credits": {
    "printed_line": "22",
    "value": "25007",
    "status": "COMPUTED"
  },
  "out:1040:total-tax": {
    "printed_line": "24",
    "value": "25007",
    "status": "COMPUTED"
  },
  "out:1040:overpaid": {
    "printed_line": "34",
    "value": "1993",
    "status": "COMPUTED"
  },
  "out:1040:amount-owed": {
    "printed_line": "37",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:applied-to-estimated-tax": {
    "printed_line": "36",
    "value": "0",
    "status": "COMPUTED"
  },
  "out:1040:refund": {
    "printed_line": "35a",
    "value": "1993",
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
    "arc": "calc:line16-tax->out:1040:income-tax",
    "from": "line16-tax@2024",
    "to": "line16-tax@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "relationship": "PRODUCES",
    "type": "rule_changed",
    "arc": "calc:salt->out:scha:salt",
    "from": "salt@2024",
    "to": "salt@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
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
    "type": "rule_changed",
    "arc": "out:1040:taxable-income->calc:line16-tax",
    "from": "line16-tax@2024",
    "to": "line16-tax@2025",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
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
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
  },
  {
    "type": "node_property_changed",
    "node": "calc:line16-tax",
    "property": "formula",
    "from": "Method per the line 16 instructions: the Qualified Dividends and Capital Gain Tax Worksheet (lines 1\u201325) if line 3a > 0 or Schedule D lines 15 and 16 are both > 0 (worksheet line 3 = 0 when either is zero or a loss); otherwise tax on line 15 directly. Tax on an amount uses the IRS Tax Table below $100,000 (MFJ column, i1040gi 2024 pages 64-75, data sha256 bda93cb1437c) and the Tax Computation Worksheet at $100,000 or more",
    "to": "Method per the line 16 instructions: the Qualified Dividends and Capital Gain Tax Worksheet (lines 1\u201325) if line 3a > 0 or Schedule D lines 15 and 16 are both > 0 (worksheet line 3 = 0 when either is zero or a loss); otherwise tax on line 15 directly. Tax on an amount uses the IRS Tax Table below $100,000 (MFJ column, i1040gi 2025 pages 68-79, data sha256 ca9211cb059a) and the Tax Computation Worksheet at $100,000 or more",
    "source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
  },
  {
    "type": "node_property_changed",
    "node": "calc:salt",
    "property": "formula",
    "from": "min(line5d, 10000)",
    "to": "min(line5d, max(10000, 40000 - 0.30*max(0, Form1040.line11b + worksheet.line3e - 500000)))",
    "source": "https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf"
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
    ],
    "out:1040:income-tax": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:tax-before-credits": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:tax-after-credits": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:total-tax": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:overpaid": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:amount-owed": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:applied-to-estimated-tax": [
      "src:evidence:state-local-taxes"
    ],
    "out:1040:refund": [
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
      "system_recorded_at": "2026-12-15T11:27:28+00:00",
      "superseded_at": "2026-12-15T12:27:28+00:00",
      "source_reference": "https://www.irs.gov/pub/irs-drop/rp-24-40.pdf"
    },
    {
      "parameter_value": 31500,
      "system_recorded_at": "2026-12-15T12:27:28+00:00",
      "superseded_at": null,
      "source_reference": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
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
    },
    "out:1040:income-tax": {
      "before": "28612",
      "after": "28282"
    },
    "out:1040:tax-before-credits": {
      "before": "28612",
      "after": "28282"
    },
    "out:1040:tax-after-credits": {
      "before": "28612",
      "after": "28282"
    },
    "out:1040:total-tax": {
      "before": "28612",
      "after": "28282"
    },
    "out:1040:amount-owed": {
      "before": "1612",
      "after": "1282"
    }
  },
  "hash_before": "e410d4f747f676596ad272c5e7b45ab988f5c14dbd39a2e4c9f5aa8d7e49a2d4",
  "hash_after": "1aa01493eb02474f844bbc614686bad31321f52c2d3f37346d7b60dd0d7df750"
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
  "irs_source": "https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf"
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
    "src:1099int:box3",
    "src:evidence:1040-line-4b",
    "src:evidence:1040-line-5b",
    "src:evidence:1040-line-6b",
    "src:evidence:1040-lines-1b-1h",
    "src:evidence:capital-gain",
    "src:evidence:charity",
    "src:evidence:medical",
    "src:evidence:qbi",
    "src:evidence:salt-worksheet-line-3e",
    "src:evidence:schedule-1-line-10",
    "src:evidence:schedule-1-line-26",
    "src:evidence:schedule-1a",
    "src:evidence:schedule-b-line-3",
    "src:evidence:schedule-b-line1-other",
    "src:evidence:schedule-b-line1-subtractions",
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
  "detail": "No calculation rules for tax year 2025 were recorded as of 2020-01-01T00:00:00+00:00. This catalogue was recorded at 2026-12-15T11:27:28+00:00; earlier catalogue states are not retained, so DragData cannot say what it knew before then."
}
```
Check: PASS

Result: ALL CHECKS PASSED
