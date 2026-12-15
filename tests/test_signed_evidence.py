"""Signed evidence totals through the evidence API.

Schedule 1 line 10 (Form 1040 line 8) combines income with losses, such as business income or
(loss), other gains or (losses) and Schedule E income or loss, so its total can be negative.
Sources: https://www.irs.gov/pub/irs-prior/f1040s1--2024.pdf,
https://www.irs.gov/pub/irs-prior/f1040s1--2025.pdf
Every other evidence field keeps the non-negative rule.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from dragdata.api import SIGNED_EVIDENCE_FIELDS, app
from dragdata.calc_engine import synthetic_case
from dragdata.tax_catalog import build_catalog

client = TestClient(app)
LINE_10 = "src:evidence:schedule-1-line-10"
NA = ["src:evidence:qbi", "src:evidence:schedule-1a", "src:evidence:capital-gain",
      "src:evidence:1040-lines-1b-1h", "src:evidence:1040-line-4b", "src:evidence:1040-line-5b",
      "src:evidence:1040-line-6b", "src:evidence:schedule-1-line-26",
      "src:evidence:schedule-b-line-3", "src:evidence:salt-worksheet-line-3e",
      # Schedule B line 1 gates: 1099-INT box 3, other line 1 interest, line 1 subtractions.
      "src:1099int:box3", "src:evidence:schedule-b-line1-other", "src:evidence:schedule-b-line1-subtractions"]


def _body(year: int, line_10: int | None) -> dict:
    """Every synthetic field as a document; line 10 as a document or, if None, not applicable."""
    sources = synthetic_case(year)["sources"]
    docs = []
    for field, amounts in sources.items():
        if amounts == "not_applicable" or field in NA or field == LINE_10:
            continue
        for i, amount in enumerate(amounts):
            docs.append({"document_id": f"SYNTHETIC-{field.split(':')[1]}-{field.split(':')[-1]}-{i}",
                         "field": field, "amount": amount})
    not_applicable = [f for f in NA if f in sources]  # Schedule 1-A exists only from 2025
    if line_10 is None:
        not_applicable.append(LINE_10)
    else:
        docs.append({"document_id": "SYNTHETIC-SCH1-LOSS", "field": LINE_10, "amount": line_10})
    return {"data_classification": "SYNTHETIC", "tax_year": year, "documents": docs,
            "not_applicable": not_applicable}


def _value(result: dict, field: str) -> Decimal:
    out = result["outputs"][field]
    assert out["status"] == "COMPUTED", out
    return Decimal(out["value"])


def _nodes(tree):
    yield tree
    for child in tree.get("inputs", []):
        yield from _nodes(child)


@pytest.mark.parametrize("year", [2024, 2025])
def test_negative_schedule_1_line_10_is_accepted_and_lowers_total_income_and_agi(year):
    base = client.post("/v2/calculate/evidence", json=_body(year, None))
    loss = client.post("/v2/calculate/evidence", json=_body(year, -5000))
    assert base.status_code == 200, base.text
    assert loss.status_code == 200, loss.text
    b, r = base.json(), loss.json()
    assert _value(r, "out:1040:additional-income") == Decimal("-5000")
    assert _value(r, "out:1040:total-income") == _value(b, "out:1040:total-income") - 5000
    assert _value(r, "out:1040:agi") == _value(b, "out:1040:agi") - 5000


def test_negative_schedule_1_line_10_is_traced_to_its_document():
    r = client.post("/v2/trace/evidence", params={"output_field": "out:1040:agi"},
                    json=_body(2025, -5000))
    assert r.status_code == 200, r.text
    t = r.json()
    assert "SYNTHETIC-SCH1-LOSS" in t["documents"]
    leaves = [n for n in _nodes(t["trace"]) if n.get("field") == LINE_10]
    assert leaves, "Schedule 1 line 10 is missing from the AGI trace"
    assert [d["amount"] for d in leaves[0]["documents"]] == ["-5000"]


@pytest.mark.parametrize("path", ["/v2/calculate/evidence",
                                  "/v2/trace/evidence?output_field=out:1040:agi"])
@pytest.mark.parametrize("field", ["src:w2:box1", "src:evidence:schedule-1-line-26"])
def test_negative_amounts_are_still_rejected_for_fields_that_cannot_be_negative(path, field):
    body = {"data_classification": "SYNTHETIC", "tax_year": 2025, "documents": [
        {"document_id": "SYNTHETIC-NEG", "field": field, "amount": -1}]}
    r = client.post(path, json=body)
    assert r.status_code == 422, r.text
    assert "negative amount" in r.text


@pytest.mark.parametrize("amount", [-(10**12) - 1, 10**12 + 1])
def test_signed_amounts_stay_bounded(amount):
    body = {"data_classification": "SYNTHETIC", "tax_year": 2025, "documents": [
        {"document_id": "SYNTHETIC-BIG", "field": LINE_10, "amount": amount}]}
    assert client.post("/v2/calculate/evidence", json=body).status_code == 422


@pytest.mark.parametrize("year", [2024, 2025])
def test_every_signed_field_is_an_evidence_node_in_the_catalogue(year):
    kg, _ = build_catalog()
    g = kg.snapshot(year)
    for field in SIGNED_EVIDENCE_FIELDS:
        assert field in g, (field, year)
        assert g.nodes[field]["kind"] == "Evidence", (field, year)
