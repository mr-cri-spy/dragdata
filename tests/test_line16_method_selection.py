"""Form 1040 line 16: choosing the tax method as the 2024 and 2025 line 16 instructions say.

"Qualified Dividends and Capital Gain Tax Worksheet. Use [it] ... if you don't have to use the
Schedule D Tax Worksheet and if any of the following applies: You reported qualified dividends
on Form 1040 ... line 3a. ... You are filing Schedule D, and Schedule D, lines 15 and 16, are
both more than zero." Otherwise: "If your taxable income is less than $100,000, you must use the
Tax Table ... If your taxable income is $100,000 or more, use the Tax Computation Worksheet."

Every expected value below was worked by hand from the worksheet, the Tax Table
(src/dragdata/irs_tables) and the Tax Computation Worksheet. All amounts are synthetic.
"""
from __future__ import annotations

import pytest

from dragdata.calc_engine import run_case, synthetic_case

NONE = "not_applicable"


def _line16(year, **sources):
    case = synthetic_case(year)
    case["sources"].update({k.replace("__", ":").replace("_", "-"): v for k, v in sources.items()})
    result = run_case(case)
    run = next(r for r in result["runs"] if r["calc_id"] == "line16-tax")
    return result["outputs"]["out:1040:taxable-income"]["value"], run["value"], run["status"], run["blocked_by"]


# Keys spelled with "__" for ":" and "_" for "-".
NO_QD = {"src__1099div__box1b": NONE}
NO_SCHEDULE_D = {"src__evidence__schedule_d_line15": NONE, "src__evidence__capital_gain": NONE}


@pytest.mark.parametrize("year, taxable, tax", [
    # No qualified dividends, no Schedule D gains: Tax Computation Worksheet on line 15.
    # 2024: 170,515 x 22% - 9,894 = 27,619.30 -> 27,619. 2025: 157,515 x 22% - 10,172 = 24,481.30 -> 24,481.
    (2024, "170515", "27619"),
    (2025, "157515", "24481"),
])
def test_without_a_worksheet_trigger_the_tax_computation_worksheet_applies(year, taxable, tax):
    assert _line16(year, **NO_QD, **NO_SCHEDULE_D) == (taxable, tax, "COMPUTED", [])


@pytest.mark.parametrize("year, taxable, tax", [
    # Wages $100,000: Tax Table row for line 15. 2024 row 63,000-63,050 -> 7,099; 2025 row 50,000-50,050 -> 5,526.
    (2024, "63015", "7099"),
    (2025, "50015", "5526"),
])
def test_without_a_worksheet_trigger_below_100000_the_tax_table_applies(year, taxable, tax):
    assert _line16(year, **NO_QD, **NO_SCHEDULE_D, src__w2__box1=[60000, 40000]) == (taxable, tax, "COMPUTED", [])


@pytest.mark.parametrize("year, taxable, tax", [
    # Schedule D line 15 positive but line 16 zero, and no qualified dividends: no trigger.
    (2024, "170515", "27619"),
    (2025, "157515", "24481"),
])
def test_schedule_d_lines_not_both_positive_and_no_qualified_dividends_is_not_a_trigger(year, taxable, tax):
    assert _line16(year, **NO_QD, src__evidence__schedule_d_line15=[4000], src__evidence__capital_gain=[0]) == (
        taxable, tax, "COMPUTED", [])


@pytest.mark.parametrize("year, taxable, tax", [
    # Qualified dividends $2,000, Schedule D zero: worksheet with line 3 = 0. 2024: line 5 = 168,515, all
    # $2,000 above the 0% ceiling -> line 18 = 300; line 22 = 168,515 x 22% - 9,894 = 27,179; line 23 = 27,479;
    # line 24 = 27,619; line 16 = 27,479. 2025: line 22 = 155,515 x 22% - 10,172 = 24,041; 300 + 24,041 = 24,341.
    (2024, "170515", "27479"),
    (2025, "157515", "24341"),
])
def test_qualified_dividends_alone_trigger_the_worksheet_with_line3_zero(year, taxable, tax):
    assert _line16(year, src__evidence__schedule_d_line15=[0], src__evidence__capital_gain=[0]) == (
        taxable, tax, "COMPUTED", [])


@pytest.mark.parametrize("year, taxable, tax", [
    # Schedule D lines 15 and 16 both $4,000 and no qualified dividends: worksheet with line 3 = 4,000.
    # 2024: line 22 = 170,815 x 22% - 9,894 = 27,685; line 18 = 600; line 16 = 28,285 (line 24 = 28,565).
    # 2025: line 22 = 157,815 x 22% - 10,172 = 24,547; line 16 = 25,147.
    (2024, "174815", "28285"),
    (2025, "161815", "25147"),
])
def test_schedule_d_gains_alone_trigger_the_worksheet(year, taxable, tax):
    assert _line16(year, **NO_QD) == (taxable, tax, "COMPUTED", [])


@pytest.mark.parametrize("year", [2024, 2025])
def test_a_special_method_declaration_still_blocks_every_route(year):
    for extra in ({}, {**NO_QD, **NO_SCHEDULE_D}):
        taxable, value, status, blocked = _line16(year, **extra, src__evidence__line16_alternate_methods=[1])
        assert (value, status, blocked) == (None, "BLOCKED", ["unsupported:line16-case-outside-supported-worksheet"])
