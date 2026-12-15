"""Schedule 8812 Part I (lines 1-14) and its limit on Form 1040 line 28, for 2024 and 2025.

Every expectation below is read from that year's Schedule 8812:
https://www.irs.gov/pub/irs-prior/f1040s8--2024.pdf and https://www.irs.gov/pub/irs-prior/f1040s8--2025.pdf.
All amounts are synthetic.
"""
from __future__ import annotations

import pytest

from dragdata.calc_engine import run_case, synthetic_case
from dragdata.tax_catalog import build_catalog

PER_CHILD = {2024: 2000, 2025: 2200}
SYNTHETIC_AGI = 208200  # Form 1040 line 11 (2025: 11a) of the synthetic case, both years
YEARS = pytest.mark.parametrize("year", [2024, 2025])


def _out(result, field):
    return result["outputs"][field]


def _value(result, field):
    return _out(result, field)["value"]


def _run(result, calc_id):
    return next(r for r in result["runs"] if r["calc_id"] == calc_id)


def _case(year, **sources):
    case = synthetic_case(year)
    case["sources"].update({f"src:evidence:schedule-8812-{k.replace('_', '-')}": v for k, v in sources.items()})
    return case


@YEARS
def test_no_children_or_dependents_gives_zero_credits_and_leaves_the_return_unchanged(year):
    result = run_case(synthetic_case(year))
    assert _value(result, "out:s8812:modified-agi") == str(SYNTHETIC_AGI)
    for field in ("out:s8812:credit-before-limit", "out:s8812:excess-over-threshold",
                  "out:s8812:phaseout-reduction", "out:s8812:credit-after-phaseout", "out:s8812:ctc-odc",
                  "out:1040:child-dependent-credit", "out:1040:actc"):
        assert _value(result, field) == "0", field
    # Totals of the synthetic case are unchanged by computing Part I.
    assert _value(result, "out:1040:amount-owed" if year == 2024 else "out:1040:refund") == (
        "1145" if year == 2024 else "1993")


@YEARS
def test_part1_below_the_threshold_uses_each_years_per_child_amount(year):
    result = run_case(_case(year, line_4=[1, 1], line_6=[1], line_13=[50000]))
    child = 2 * PER_CHILD[year]
    assert _value(result, "out:s8812:child-credit-amount") == str(child)
    assert _value(result, "out:s8812:other-dependent-credit-amount") == "500"
    assert _value(result, "out:s8812:credit-before-limit") == str(child + 500)
    assert _value(result, "out:s8812:excess-over-threshold") == "0"
    assert _value(result, "out:s8812:credit-after-phaseout") == str(child + 500)
    assert _out(result, "out:1040:child-dependent-credit") == {
        "printed_line": "19", "value": str(child + 500), "status": "COMPUTED"}
    assert _out(result, "out:s8812:ctc-odc")["printed_line"] == "14"
    run = _run(result, "s8812-line5")
    assert run["rule_version"] == f"s8812-line5@{year}"
    assert run["source_reference"] == f"https://www.irs.gov/pub/irs-prior/f1040s8--{year}.pdf"
    assert run["verification_status"] == "verified_irs_form"


@YEARS
@pytest.mark.parametrize("over, line10, line11", [
    (425, 1000, 50),      # the form's own examples: $425 -> $1,000
    (1025, 2000, 100),    # $1,025 -> $2,000
    (3000, 3000, 150),    # an exact multiple is not rounded up
    (0, 0, 0),            # exactly at the threshold: zero or less -> 0
])
def test_line10_rounds_the_excess_up_to_the_next_multiple_of_1000(year, over, line10, line11):
    # Line 2d lifts modified AGI (line 3) over $400,000 without changing the return's AGI.
    line2d = 400000 - SYNTHETIC_AGI + over
    result = run_case(_case(year, line_2d=[line2d], line_4=[1, 1], line_6="not_applicable", line_13=[50000]))
    assert _value(result, "out:s8812:modified-agi") == str(400000 + over)
    assert _value(result, "out:s8812:excess-over-threshold") == str(line10)
    assert _value(result, "out:s8812:phaseout-reduction") == str(line11)
    assert _value(result, "out:s8812:credit-after-phaseout") == str(2 * PER_CHILD[year] - line11)
    assert _value(result, "out:1040:agi") == str(SYNTHETIC_AGI)


@YEARS
def test_line12_stops_at_zero_when_the_reduction_reaches_line8(year):
    # One other dependent ($500) and an excess of $10,000 ($500 reduction): line 8 is not more than line 11.
    result = run_case(_case(year, line_2d=[400000 - SYNTHETIC_AGI + 10000], line_4="not_applicable",
                            line_6=[1], line_13=[50000]))
    assert _value(result, "out:s8812:phaseout-reduction") == "500"
    assert _value(result, "out:s8812:credit-after-phaseout") == "0"
    assert _value(result, "out:1040:child-dependent-credit") == "0"


@YEARS
def test_line14_is_the_smaller_of_line12_and_credit_limit_worksheet_a(year):
    result = run_case(_case(year, line_4=[2], line_6="not_applicable", line_13=[1234]))
    assert _value(result, "out:s8812:credit-after-phaseout") == str(2 * PER_CHILD[year])
    assert _value(result, "out:s8812:ctc-odc") == "1234"
    assert _value(result, "out:1040:child-dependent-credit") == "1234"


@YEARS
def test_line28_accepts_line27_within_the_line17_limit(year):
    # Line 12 = 2 children; line 13 limits line 14 to $1,000, so line 16a = line 12 - $1,000.
    line16a = 2 * PER_CHILD[year] - 1000
    line27 = min(line16a, 2 * 1700)
    result = run_case(_case(year, line_4=[2], line_6="not_applicable", line_13=[1000], line_27=[line27]))
    assert _out(result, "out:1040:actc") == {"printed_line": "28", "value": str(line27), "status": "COMPUTED"}


@YEARS
@pytest.mark.parametrize("children, line13, line27", [
    (2, 1000, None),     # above line 16a = line 12 - line 14
    (1, 0, 1701),        # above line 16b = 1 child * $1,700, although line 16a allows more
    (0, 0, 1),           # no qualifying children: line 16b is 0
])
def test_line28_blocks_line27_evidence_above_the_form_limit(year, children, line13, line27):
    if line27 is None:
        line27 = 2 * PER_CHILD[year] - line13 + 1
    result = run_case(_case(year, line_4=[children] if children else "not_applicable", line_6="not_applicable",
                            line_13=[line13] if line13 else "not_applicable", line_27=[line27]))
    run = _run(result, "line28-actc")
    assert run["status"] == "BLOCKED" and run["value"] is None
    assert run["blocked_by"] == ["unsupported:schedule-8812-line27-exceeds-line17-limit"]
    for field in ("out:1040:other-payments", "out:1040:total-payments", "out:1040:refund", "out:1040:amount-owed"):
        assert _out(result, field)["status"] == "BLOCKED", field


@YEARS
def test_line28_is_zero_only_when_line12_stops_the_form(year):
    # Line 12 is 0, so the 2024 form says enter -0- on line 27, and 2025 says no ACTC can be taken.
    result = run_case(_case(year, line_2d=[400000 - SYNTHETIC_AGI + 10000], line_4="not_applicable",
                            line_6=[1], line_13=[50000], line_27=[100]))
    assert _run(result, "line28-actc")["blocked_by"] == ["unsupported:schedule-8812-line27-exceeds-line17-limit"]


@YEARS
@pytest.mark.parametrize("field, amount, reason", [
    ("line_4", [1.5], "schedule-8812-line4-not-a-whole-count"),
    ("line_6", [0.5], "schedule-8812-line6-not-a-whole-count"),
    ("line_13", [-1], "schedule-8812-line13-negative"),
])
def test_invalid_part1_evidence_blocks_with_its_reason(year, field, amount, reason):
    result = run_case(_case(year, **{field: amount}))
    assert _out(result, "out:1040:child-dependent-credit")["status"] == "BLOCKED"
    blocked = {r["calc_id"]: r["blocked_by"] for r in result["runs"] if r["status"] == "BLOCKED"}
    assert any(b == [f"unsupported:{reason}"] for b in blocked.values()), blocked


@YEARS
def test_missing_child_count_blocks_the_credit_lines_and_names_the_evidence(year):
    case = synthetic_case(year, drop=("src:evidence:schedule-8812-line-4",))
    result = run_case(case)
    for field in ("out:s8812:child-credit-amount", "out:s8812:credit-before-limit", "out:s8812:ctc-odc",
                  "out:1040:child-dependent-credit", "out:1040:total-tax", "out:1040:actc"):
        out = _out(result, field)
        assert out["status"] == "BLOCKED" and out["value"] is None, field
    assert _run(result, "line19-child-credit")["blocked_by"] == ["src:evidence:schedule-8812-line-4"]
    # Paths that do not use the count still compute.
    assert _out(result, "out:s8812:modified-agi")["status"] == "COMPUTED"
    assert _out(result, "out:1040:taxable-income")["status"] == "COMPUTED"


@YEARS
def test_the_catalogue_records_part1_against_each_years_form(year):
    kg, calcs = build_catalog()
    g = kg.snapshot(year)
    assert g.nodes["param:ctc-per-child"]["parameter_value"] == PER_CHILD[year]
    assert g.nodes["param:ctc-threshold-mfj"]["parameter_value"] == 400000
    assert g.nodes["param:actc-per-child"]["parameter_value"] == 1700
    assert "src:evidence:schedule-8812-line-14" not in g  # line 14 is now calculated
    assert calcs[("line19-child-credit", year)].inputs == ("out:s8812:ctc-odc",)
    assert calcs[("s8812-line3", year)].formula == f"Form1040.line{'11' if year == 2024 else '11a'} + line2d"
    for nid in ("out:s8812:modified-agi", "out:s8812:ctc-odc"):
        assert g.nodes[nid]["form"] == "Schedule 8812"
        assert g.nodes[nid]["source_reference"] == f"https://www.irs.gov/pub/irs-prior/f1040s8--{year}.pdf"
