"""Form 1040 total income (line 9) and AGI (line 11 / 11a) against the official forms.

2024 Form 1040: line 9 = 1z + 2b + 3b + 4b + 5b + 6b + 7 + 8; line 11 = line 9 - line 10.
2025 Form 1040: line 9 = 1z + 2b + 3b + 4b + 5b + 6b + 7a + 8; line 11a = line 9 - line 10.
Line 1z = lines 1a through 1h; line 8 = Schedule 1 line 10; line 10 = Schedule 1 line 26.
Sources: https://www.irs.gov/pub/irs-prior/f1040--2024.pdf, https://www.irs.gov/pub/irs-prior/f1040--2025.pdf
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from dragdata.calc_engine import _impls, run_case, synthetic_case
from dragdata.tax_catalog import build_catalog, resolve_printed_line

NEW = {
    "src:evidence:1040-lines-1b-1h": [1000],
    "src:evidence:1040-line-4b": [2000],
    "src:evidence:1040-line-5b": [0],
    "src:evidence:1040-line-6b": [500],
    "src:evidence:schedule-1-line-10": [5000],
    "src:evidence:schedule-1-line-26": [3000],
}


def _case(year, **overrides):
    case = synthetic_case(year)
    case["sources"].update(overrides)
    return case


def _out(result, field):
    return result["outputs"][field]


@pytest.mark.parametrize("year", [2024, 2025])
def test_baseline_unchanged_when_new_lines_declared_not_applicable(year):
    r = run_case(synthetic_case(year))
    # 200000 wages + 1200 interest + 3000 dividends + 4000 gain, nothing else applies.
    assert _out(r, "out:1040:total-income")["value"] == "208200"
    assert _out(r, "out:1040:agi")["value"] == "208200"
    assert _out(r, "out:1040:adjustments")["value"] == "0"


@pytest.mark.parametrize("year", [2024, 2025])
def test_every_total_income_line_and_line_10_flow_through(year):
    r = run_case(_case(year, **NEW))
    assert _out(r, "out:1040:wages-total")["value"] == "201000"          # 1a + 1b..1h
    assert _out(r, "out:1040:additional-income")["value"] == "5000"      # line 8
    assert _out(r, "out:1040:total-income")["value"] == "216700"         # 208200 + 1000 + 2000 + 0 + 500 + 5000
    assert _out(r, "out:1040:adjustments")["value"] == "3000"            # line 10
    assert _out(r, "out:1040:agi")["value"] == "213700"                  # line 9 - line 10
    # Downstream: Schedule A line 3 is 7.5% of AGI, so it must move with adjustments.
    # 213700 * 0.075 = 16027.50; IRS whole-dollar rounding takes 50 cents up.
    assert _out(r, "out:scha:medical-floor")["value"] == "16028"


@pytest.mark.parametrize("year", [2024, 2025])
def test_missing_adjustments_block_agi_but_not_total_income(year):
    case = _case(year)
    del case["sources"]["src:evidence:schedule-1-line-26"]
    r = run_case(case)
    assert _out(r, "out:1040:total-income")["status"] == "COMPUTED"
    assert _out(r, "out:1040:agi")["status"] == "BLOCKED"
    assert _out(r, "out:1040:agi")["value"] is None
    taxable = _out(r, "out:1040:taxable-income")
    assert taxable["status"] == "BLOCKED" and taxable["value"] is None
    run = next(x for x in r["runs"] if x["output_field"] == "out:1040:taxable-income")
    assert "src:evidence:schedule-1-line-26" in run["blocked_by"]


@pytest.mark.parametrize("field", sorted(NEW))
def test_each_missing_total_income_input_blocks_line_9(field):
    case = _case(2025)
    del case["sources"][field]
    r = run_case(case)
    blocked = "out:1040:agi" if field.endswith("line-26") else "out:1040:total-income"
    assert _out(r, blocked)["status"] == "BLOCKED"
    assert any(e["node"] == field for e in r["missing_evidence"])


def test_agi_may_be_negative_and_taxable_income_floors_at_zero():
    r = run_case(_case(2025, **{"src:evidence:schedule-1-line-26": [300000]}))
    assert _out(r, "out:1040:agi")["value"] == "-91800"
    assert _out(r, "out:1040:taxable-income")["value"] == "0"


@pytest.mark.parametrize("year,line,field", [
    (2024, "1z", "out:1040:wages-total"), (2025, "1z", "out:1040:wages-total"),
    (2024, "8", "out:1040:additional-income"), (2025, "8", "out:1040:additional-income"),
    (2024, "10", "out:1040:adjustments"), (2025, "10", "out:1040:adjustments"),
])
def test_new_printed_lines_resolve(year, line, field):
    assert resolve_printed_line(build_catalog()[0], "Form 1040", line, year) == [field]


def test_graph_dependencies_match_executable_engine():
    """The graph's INPUT_TO / PRODUCES arcs and the engine's Calc definitions must be identical."""
    kg, calcs = build_catalog()
    for (cid, year), spec in calcs.items():
        g = kg.snapshot(year)
        node = f"calc:{cid}"
        graph_inputs = {s for s, _, d in g.in_edges(node, data=True) if d["relationship"] == "INPUT_TO"}
        graph_outputs = {t for _, t, d in g.out_edges(node, data=True) if d["relationship"] == "PRODUCES"}
        assert graph_inputs == set(spec.inputs), (cid, year)
        assert graph_outputs == {spec.output}, (cid, year)
        assert cid in _impls(year), (cid, year)


def test_engine_impls_read_only_declared_inputs():
    _, calcs = build_catalog()
    for (cid, year), spec in calcs.items():
        values = {i: Decimal(1) for i in spec.inputs}
        if cid == "salt":  # above $10,000 so the 2025 worksheet reads every input
            values["src:evidence:state-local-taxes"] = Decimal(50000)
        if cid == "line35a-refund":
            values["out:1040:overpaid"] = Decimal(3)
        if cid == "line37-amount-owed":
            values["out:1040:total-tax"] = Decimal(2)
        if cid == "line28-actc":  # line 27 (1) must fit line 16a = line 12 - line 14
            values["out:s8812:credit-after-phaseout"] = Decimal(3)
        if cid == "line16-tax":
            values["out:1040:taxable-income"] = Decimal(200000)
            values["out:1040:qualified-dividends"] = Decimal(1000)
            values["src:evidence:schedule-d-line15"] = Decimal(1000)
            values["src:evidence:capital-gain"] = Decimal(1000)
            values["src:evidence:line16-alternate-methods"] = Decimal(0)
        _impls(year)[cid](values)  # KeyError here means an undeclared dependency
