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
            proceeds=Decimal("12500.00"),
            basis=Decimal("11700.00"),
            basis_reported_to_irs=True,
        ),
        CapitalTransaction(
            evidence_id="synthetic-long",
            description="Synthetic long-term security",
            acquired=date(2022, 6, 8),
            disposed=date(2025, 9, 12),
            proceeds=Decimal("22300.00"),
            basis=Decimal("18100.00"),
            basis_reported_to_irs=True,
        ),
    ]

    result = calculate_capital_gains(
        transactions,
        capital_gain_distributions=Decimal("500.00"),
    )

    assert result.form_8949["A"]["gain"] == 800
    assert result.form_8949["D"]["gain"] == 4200
    assert result.schedule_d["line_1b_short_term_form_8949"] == 800
    assert result.schedule_d["line_8b_long_term_form_8949"] == 4200
    assert result.schedule_d["line_13_capital_gain_distributions"] == 500
    assert result.schedule_d["line_7_net_short_term"] == 800
    assert result.schedule_d["line_15_net_long_term"] == 4700
    assert result.schedule_d["line_16_net_capital_gain_or_loss"] == 5500
    assert result.form_1040_line_7a == 5500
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
