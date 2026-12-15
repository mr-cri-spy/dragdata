"""Schedule B line 1 and 2: all taxable interest, then the subtractions the instructions allow.

Sources: 2024 and 2025 Instructions for Schedule B, line 1 ("Report on line 1 all of your taxable
interest ... Include interest from series EE, H, HH, and I U.S. savings bonds"; nominee, accrued
interest, OID and ABP amounts are subtracted below the subtotal), and Form 1099-INT (Rev. January
2024): box 3 "is not included in box 1". All amounts are synthetic.
"""
from __future__ import annotations

import pytest

from dragdata.calc_engine import run_case, synthetic_case
from dragdata.tax_catalog import build_catalog

YEARS = pytest.mark.parametrize("year", [2024, 2025])


def _run(year, drop=(), **sources):
    case = synthetic_case(year, drop=drop)
    case["sources"].update(sources)
    result = run_case(case)
    return result, next(r for r in result["runs"] if r["calc_id"] == "schb-interest")


@YEARS
@pytest.mark.parametrize("box3, other, subtractions, line3, expected", [
    ("not_applicable", "not_applicable", "not_applicable", "not_applicable", "1200"),  # the synthetic case
    ([300], "not_applicable", "not_applicable", "not_applicable", "1500"),  # box 3 is not in box 1
    ([300], [100], "not_applicable", "not_applicable", "1600"),  # e.g. Form 1099-OID interest
    ([300], [100], [200], "not_applicable", "1400"),  # e.g. a nominee distribution
    ([300], [100], [200], [400], "1000"),  # line 4 = line 2 - line 3
])
def test_line4_adds_every_line1_source_and_subtracts_what_the_instructions_allow(
        year, box3, other, subtractions, line3, expected):
    result, run = _run(year, **{"src:1099int:box3": box3, "src:evidence:schedule-b-line1-other": other,
                                "src:evidence:schedule-b-line1-subtractions": subtractions,
                                "src:evidence:schedule-b-line-3": line3})
    assert (run["status"], run["value"]) == ("COMPUTED", expected)
    assert result["outputs"]["out:1040:taxable-interest"]["value"] == expected


@YEARS
@pytest.mark.parametrize("sources, reason", [
    ({"src:evidence:schedule-b-line1-subtractions": [1201]}, "schedule-b-line1-subtractions-exceed-subtotal"),
    ({"src:evidence:schedule-b-line1-subtractions": [200], "src:evidence:schedule-b-line-3": [1001]},
     "schedule-b-line3-exceeds-line2"),
])
def test_amounts_larger_than_what_they_reduce_block(year, sources, reason):
    result, run = _run(year, **sources)
    assert (run["status"], run["blocked_by"]) == ("BLOCKED", [f"unsupported:{reason}"])
    assert result["outputs"]["out:1040:agi"]["status"] == "BLOCKED"


@YEARS
@pytest.mark.parametrize("gate", ["src:1099int:box3", "src:evidence:schedule-b-line1-other",
                                  "src:evidence:schedule-b-line1-subtractions"])
def test_each_new_input_is_an_evidence_gate_not_a_silent_zero(year, gate):
    result, run = _run(year, drop=(gate,))
    assert (run["status"], run["blocked_by"]) == ("BLOCKED", [gate])
    for field in ("out:1040:taxable-interest", "out:1040:total-income", "out:1040:agi"):
        assert result["outputs"][field]["value"] is None, field
    assert any(m["node"] == gate for m in result["missing_evidence"])


@YEARS
def test_the_catalogue_cites_the_schedule_b_instructions_and_form_1099_int(year):
    kg, calcs = build_catalog()
    g = kg.snapshot(year)
    run = g.nodes["calc:schb-interest"]
    assert run["verification_status"] == "verified_irs_instructions"
    assert run["source_reference"] == f"https://www.irs.gov/pub/irs-prior/i1040sb--{year}.pdf"
    assert g.nodes["src:1099int:box3"]["source_reference"] == "https://www.irs.gov/pub/irs-prior/f1099int--2024.pdf"
    assert set(calcs[("schb-interest", year)].inputs) == {
        "src:1099int:box1", "src:1099int:box3", "src:evidence:schedule-b-line1-other",
        "src:evidence:schedule-b-line1-subtractions", "src:evidence:schedule-b-line-3"}
