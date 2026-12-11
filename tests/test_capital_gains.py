from datetime import date
from decimal import Decimal

import pytest

from dragdata.capital_gains import CapitalTransaction, calculate_capital_gains


def test_calculates_short_and_long_term_form_8949_and_schedule_d_totals():
    transactions = [
        CapitalTransaction(
            evidence_id="synthetic-short",
            description="Synthetic short-term security",
            acquired=date(2025, 3, 15),
            disposed=date(2025, 11, 20),
            proceeds=Decimal("1234.00"),
            basis=Decimal("1000.00"),
            basis_reported_to_irs=True,
        ),
        CapitalTransaction(
            evidence_id="synthetic-long",
            description="Synthetic long-term security",
            acquired=date(2022, 6, 8),
            disposed=date(2025, 9, 12),
            proceeds=Decimal("3456.00"),
            basis=Decimal("2000.00"),
            basis_reported_to_irs=True,
        ),
    ]

    result = calculate_capital_gains(
        transactions,
        capital_gain_distributions=Decimal("321.00"),
    )

    assert result.form_8949["A"]["gain"] == 234
    assert result.form_8949["D"]["gain"] == 1456
    assert result.schedule_d["line_1b_short_term_form_8949"] == 234
    assert result.schedule_d["line_8b_long_term_form_8949"] == 1456
    assert result.schedule_d["line_13_capital_gain_distributions"] == 321
    assert result.schedule_d["line_7_net_short_term"] == 234
    assert result.schedule_d["line_15_net_long_term"] == 1777
    assert result.schedule_d["line_16_net_capital_gain_or_loss"] == 2011
    assert result.form_1040_line_7a == 2011
    assert result.status == "calculated_unreviewed"


def test_basis_not_reported_routes_to_form_8949_box_b_or_e():
    short = CapitalTransaction(
        evidence_id="synthetic-short-basis-unknown",
        description="Synthetic",
        acquired=date(2025, 1, 1),
        disposed=date(2025, 12, 31),
        proceeds=Decimal("100"),
        basis=Decimal("60"),
        basis_reported_to_irs=False,
    )
    result = calculate_capital_gains([short])
    assert result.form_8949["B"]["gain"] == 40
    assert result.schedule_d["line_2_short_term_form_8949"] == 40


def test_rejects_direct_schedule_d_exception_until_explicitly_implemented():
    row = CapitalTransaction(
        evidence_id="synthetic-direct",
        description="Synthetic",
        acquired=date(2025, 1, 1),
        disposed=date(2025, 12, 31),
        proceeds=Decimal("100"),
        basis=Decimal("60"),
        basis_reported_to_irs=True,
        reported_on_form_8949=False,
    )
    with pytest.raises(ValueError, match="not implemented"):
        calculate_capital_gains([row])


def test_rejects_disposal_before_acquisition():
    with pytest.raises(ValueError, match="cannot precede"):
        CapitalTransaction(
            evidence_id="synthetic-invalid",
            description="Synthetic",
            acquired=date(2025, 12, 1),
            disposed=date(2025, 11, 1),
            proceeds=Decimal("100"),
            basis=Decimal("60"),
            basis_reported_to_irs=True,
        )


def test_rounds_half_dollar_up_for_whole_dollar_form_values():
    row = CapitalTransaction(
        evidence_id="synthetic-rounding",
        description="Synthetic",
        acquired=date(2024, 1, 1),
        disposed=date(2025, 1, 2),
        proceeds=Decimal("10.50"),
        basis=Decimal("10.00"),
        basis_reported_to_irs=True,
    )
    result = calculate_capital_gains([row])
    assert result.form_8949["D"]["gain"] == 1
