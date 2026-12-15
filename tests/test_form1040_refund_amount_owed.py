"""Form 1040 lines 27-38 and the evidence gates added with them.

Sources (read for this change):
- 2024 and 2025 Form 1040, page 2 (lines 27-38).
- 2024 and 2025 Instructions for Form 1040, line 38: add the penalty to any tax due on
  line 37; with an overpayment, lines 35a, 36 and 38 must equal line 34.
- 2024 and 2025 Schedule 8812: line 27 goes to Form 1040 line 28.
- 2025 Instructions for Schedule A, line 5e worksheet: line 4 adds line 3e to Form 1040 line 11b.

Every amount here is synthetic.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.calc_engine import run_case, synthetic_case

client = TestClient(app)


def _set(year: int, updates: dict, drop: tuple[str, ...] = ()) -> dict[str, dict]:
    case = synthetic_case(year, drop=drop)
    case["sources"].update(updates)
    return {r["output_field"]: r for r in run_case(case)["runs"]}


def _value(runs: dict[str, dict], field: str) -> str | None:
    return runs[f"out:1040:{field}"]["value"]


def _status(runs: dict[str, dict], field: str) -> str:
    return runs[f"out:1040:{field}"]["status"]


REFUNDABLE = {
    "src:evidence:eic": [100],
    "src:evidence:schedule-8812-line-27": [200],
    # Schedule 8812 line 27 must fit its line 17 limit, min(line 12 - line 14, line 4 * $1,700):
    # one qualifying child, and Credit Limit Worksheet A (evidence, not calculated) at 0, which
    # keeps line 19 at 0 so the tax lines of the synthetic case do not change.
    "src:evidence:schedule-8812-line-4": [1],
    "src:evidence:schedule-8812-line-13": "not_applicable",
    "src:evidence:form-8863-line-8": [400],
    "src:evidence:schedule-3-line-15": [1600],
}


def test_line32_adds_the_years_own_lines():
    r24 = _set(2024, dict(REFUNDABLE))
    assert runs_line(r24, "eic") == ("27", "100")
    assert "out:1040:refundable-adoption-credit" not in r24  # 2024 line 30 is reserved
    assert _value(r24, "other-payments") == "2300"  # 27 + 28 + 29 + 31

    r25 = _set(2025, {**REFUNDABLE, "src:evidence:form-8839-line-13": [800]})
    assert runs_line(r25, "eic") == ("27a", "100")
    assert runs_line(r25, "refundable-adoption-credit") == ("30", "800")
    assert _value(r25, "other-payments") == "3100"  # 27a + 28 + 29 + 30 + 31


def runs_line(runs: dict[str, dict], field: str) -> tuple[str, str]:
    r = runs[f"out:1040:{field}"]
    return r["printed_line"], r["value"]


def test_overpayment_is_refunded_when_nothing_is_applied_and_there_is_no_penalty():
    r = _set(2025, {})
    assert _value(r, "total-tax") == "25007" and _value(r, "total-payments") == "27000"
    assert runs_line(r, "overpaid") == ("34", "1993")
    assert runs_line(r, "refund") == ("35a", "1993")
    assert runs_line(r, "applied-to-estimated-tax") == ("36", "0")
    assert runs_line(r, "amount-owed") == ("37", "0")


def test_lines_35a_36_and_38_equal_line_34_with_an_election_and_a_penalty():
    r = _set(2025, {"src:evidence:1040-line-36": [500], "src:evidence:estimated-tax-penalty": [93]})
    overpaid, refund = Decimal(_value(r, "overpaid")), Decimal(_value(r, "refund"))
    applied, penalty = Decimal(_value(r, "applied-to-estimated-tax")), Decimal(_value(r, "estimated-tax-penalty"))
    assert (overpaid, refund, applied, penalty) == (1993, 1400, 500, 93)
    assert refund + applied + penalty == overpaid
    assert _value(r, "amount-owed") == "0"


def test_penalty_is_added_to_the_amount_owed():
    r = _set(2024, {"src:evidence:estimated-tax-penalty": [50]})
    assert _value(r, "total-tax") == "28145" and _value(r, "total-payments") == "27000"
    assert _value(r, "overpaid") == "0"
    assert runs_line(r, "amount-owed") == ("37", "1195")  # 1145 tax due + 50 penalty
    assert _value(r, "refund") == "0"


def test_penalty_larger_than_the_overpayment_is_blocked_not_approximated():
    r = _set(2025, {"src:evidence:estimated-tax-penalty": [2500]})
    assert _value(r, "overpaid") == "1993"
    for field, reason in (("amount-owed", "unsupported:line38-penalty-exceeds-line34-overpayment"),
                          ("refund", "unsupported:line36-plus-line38-exceed-line34-overpayment")):
        assert _status(r, field) == "BLOCKED" and _value(r, field) is None
        assert r[f"out:1040:{field}"]["blocked_by"] == [reason]


def test_line36_cannot_exceed_the_overpayment():
    r = _set(2024, {"src:evidence:1040-line-36": [10]})  # 2024 synthetic case owes tax
    assert _status(r, "applied-to-estimated-tax") == "BLOCKED"
    assert r["out:1040:applied-to-estimated-tax"]["blocked_by"] == ["unsupported:line36-exceeds-line34-overpayment"]
    # The refund line depends on line 36 and inherits the reason; the amount owed does not.
    assert r["out:1040:refund"]["blocked_by"] == ["unsupported:line36-exceeds-line34-overpayment"]
    assert _value(r, "amount-owed") == "1145"


def test_exact_payment_with_a_penalty_is_blocked_and_without_one_owes_nothing():
    exact = {"src:w2:box2": [25007]}
    r = _set(2025, exact)
    assert (_value(r, "overpaid"), _value(r, "refund"), _value(r, "amount-owed")) == ("0", "0", "0")
    r = _set(2025, {**exact, "src:evidence:estimated-tax-penalty": [10]})
    assert r["out:1040:amount-owed"]["blocked_by"] == ["unsupported:line38-penalty-exceeds-line34-overpayment"]


@pytest.mark.parametrize("year", [2024, 2025])
@pytest.mark.parametrize("gate", ["src:evidence:estimated-tax-penalty", "src:evidence:1040-line-36"])
def test_missing_refund_evidence_blocks_with_null_not_zero(year, gate):
    r = _set(year, {}, drop=(gate,))
    assert _value(r, "overpaid") is not None  # line 34 needs neither gate
    assert _status(r, "refund") == "BLOCKED" and _value(r, "refund") is None
    assert r["out:1040:refund"]["blocked_by"] == [gate]


@pytest.mark.parametrize("year", [2024, 2025])
def test_missing_refundable_credit_evidence_blocks_total_payments(year):
    r = _set(year, {}, drop=("src:evidence:schedule-8812-line-27",))
    for field in ("actc", "other-payments", "total-payments", "overpaid", "refund", "amount-owed"):
        assert _status(r, field) == "BLOCKED" and _value(r, field) is None, field
    assert r["out:1040:amount-owed"]["blocked_by"] == ["src:evidence:schedule-8812-line-27"]


@pytest.mark.parametrize("year", [2024, 2025])
def test_schedule_b_line3_is_an_evidence_gate_not_an_assumed_zero(year):
    r = _set(year, {}, drop=("src:evidence:schedule-b-line-3",))
    assert r["out:schb:total-interest"]["status"] == "BLOCKED"
    assert r["out:1040:agi"]["blocked_by"] == ["src:evidence:schedule-b-line-3"]
    r = _set(year, {"src:evidence:schedule-b-line-3": [200]})
    assert r["out:schb:total-interest"]["value"] == "1000"  # line 2 (1,200) minus line 3
    r = _set(year, {"src:evidence:schedule-b-line-3": [1300]})
    assert r["out:schb:total-interest"]["blocked_by"] == ["unsupported:schedule-b-line3-exceeds-line2"]


def test_2025_salt_worksheet_adds_excluded_income_before_the_500000_threshold():
    base = {"src:evidence:state-local-taxes": [45000]}
    r = _set(2025, base)
    assert r["out:scha:salt"]["value"] == "40000"  # AGI 208,200: no reduction
    r = _set(2025, {**base, "src:evidence:salt-worksheet-line-3e": [300000]})
    # 208,200 + 300,000 - 500,000 = 8,200; 30% = 2,460; 40,000 - 2,460 = 37,540
    assert r["out:scha:salt"]["value"] == "37540"
    r = _set(2025, base, drop=("src:evidence:salt-worksheet-line-3e",))
    assert r["out:scha:salt"]["status"] == "BLOCKED"
    assert r["out:scha:salt"]["blocked_by"] == ["src:evidence:salt-worksheet-line-3e"]


def test_2024_salt_has_no_worksheet_line_3e_gate():
    r = _set(2024, {"src:evidence:state-local-taxes": [45000]})
    assert r["out:scha:salt"]["value"] == "10000"


def test_unsupported_line16_case_blocks_downstream_lines_with_its_reason():
    r = _set(2025, {"src:evidence:line16-alternate-methods": [1]})
    reason = ["unsupported:line16-case-outside-supported-worksheet"]
    for field in ("income-tax", "total-tax", "overpaid", "refund", "amount-owed"):
        assert _status(r, field) == "BLOCKED" and r[f"out:1040:{field}"]["blocked_by"] == reason, field


def _full_return_request(year: int) -> dict:
    sources = synthetic_case(year)["sources"]
    documents, not_applicable = [], []
    for field, amounts in sources.items():
        if amounts == "not_applicable":
            not_applicable.append(field)
            continue
        for i, amount in enumerate(amounts):
            documents.append({"document_id": f"SYNTHETIC-{i}-{field.split(':')[-1]}", "field": field,
                              "amount": amount})
    return {"data_classification": "SYNTHETIC", "tax_year": year, "documents": documents,
            "not_applicable": not_applicable}


@pytest.mark.parametrize("year", [2024, 2025])
def test_api_accepts_a_full_return_of_not_applicable_declarations(year):
    body = _full_return_request(year)
    assert len(body["not_applicable"]) > 20  # the earlier limit could not describe a full return
    response = client.post("/v2/calculate/evidence", json=body)
    assert response.status_code == 200, response.text
    runs = {r["output_field"]: r for r in response.json()["runs"]}
    assert all(r["status"] == "COMPUTED" for r in runs.values())
    expected = {2024: ("amount-owed", "1145"), 2025: ("refund", "1993")}[year]
    assert runs[f"out:1040:{expected[0]}"]["value"] == expected[1]


def test_api_still_bounds_not_applicable_declarations():
    body = _full_return_request(2025)
    body["not_applicable"] = [f"src:evidence:x{i}" for i in range(65)]
    assert client.post("/v2/calculate/evidence", json=body).status_code == 422


@pytest.mark.parametrize("year", [2024, 2025])
def test_capital_loss_blocks_instead_of_passing_through_without_the_line21_limit(year):
    r = _set(year, {"src:evidence:capital-gain": [-5000]})
    assert r["out:1040:capital-gain"]["status"] == "BLOCKED"
    assert r["out:1040:capital-gain"]["blocked_by"] == ["unsupported:capital-loss-schedule-d-line21-limit-not-modelled"]
    assert r["out:1040:agi"]["status"] == "BLOCKED"
