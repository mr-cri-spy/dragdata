"""Deterministic 2025 capital-gain aggregation for normalized 1099-B evidence.

This module deliberately does not parse taxpayer PDFs. A trusted local extraction
step must normalize each statement into a CapitalTransaction and preserve its
private evidence locator. It is a calculation component, not tax software.
"""
from __future__ import annotations

from dataclasses import dataclass
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable


CENT = Decimal("0.01")
WHOLE_DOLLAR = Decimal("1")


def money(value: Decimal | str | int) -> Decimal:
    result = Decimal(str(value)).quantize(CENT)
    if not result.is_finite():
        raise ValueError("Money values must be finite")
    return result


def form_dollar(value: Decimal) -> int:
    """IRS form whole-dollar convention: 50 cents or more rounds up."""
    return int(value.quantize(WHOLE_DOLLAR, rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class CapitalTransaction:
    evidence_id: str
    description: str
    acquired: date
    disposed: date
    proceeds: Decimal
    basis: Decimal
    basis_reported_to_irs: bool
    reported_on_form_8949: bool = True
    adjustment: Decimal = Decimal("0.00")

    def __post_init__(self) -> None:
        if not self.evidence_id.strip():
            raise ValueError("evidence_id is required")
        if self.disposed < self.acquired:
            raise ValueError("disposed date cannot precede acquired date")
        if self.proceeds < 0 or self.basis < 0:
            raise ValueError("proceeds and basis cannot be negative")
        if not self.basis_reported_to_irs and not self.reported_on_form_8949:
            raise ValueError("basis-not-reported transactions must be reported on Form 8949")

    @property
    def term(self) -> str:
        # A sale after the one-year anniversary is generally long-term.
        anniversary = date(
            self.acquired.year + 1,
            self.acquired.month,
            min(self.acquired.day, monthrange(self.acquired.year + 1, self.acquired.month)[1]),
        )
        return "long_term" if self.disposed > anniversary else "short_term"

    @property
    def form_8949_box(self) -> str:
        if self.term == "short_term":
            return "A" if self.basis_reported_to_irs else "B"
        return "D" if self.basis_reported_to_irs else "E"

    @property
    def gain(self) -> Decimal:
        return self.proceeds - self.basis + self.adjustment


@dataclass(frozen=True)
class CapitalGainsResult:
    form_8949: dict[str, dict[str, int]]
    schedule_d: dict[str, int]
    form_1040_line_7a: int
    transaction_count: int
    status: str = "calculated_unreviewed"

    def as_dict(self) -> dict:
        return {
            "form_8949": self.form_8949,
            "schedule_d": self.schedule_d,
            "form_1040_line_7a": self.form_1040_line_7a,
            "transaction_count": self.transaction_count,
            "status": self.status,
        }


def calculate_capital_gains(
    transactions: Iterable[CapitalTransaction],
    *,
    capital_gain_distributions: Decimal | str | int = Decimal("0.00"),
    other_short_term: Decimal | str | int = Decimal("0.00"),
    other_long_term: Decimal | str | int = Decimal("0.00"),
) -> CapitalGainsResult:
    """Calculate Form 8949 category totals, core Schedule D lines and 1040 line 7a.

    The caller supplies other Schedule D items explicitly. This function does
    not calculate capital-loss carryovers, special-rate worksheets, partnership
    gain character, QOF adjustments, wash-sale corrections or tax liability.
    """
    rows = list(transactions)
    if not rows:
        raise ValueError("At least one capital transaction is required")

    categories: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        if not row.reported_on_form_8949:
            raise ValueError(
                "Direct-to-Schedule-D 1099-B exception is not implemented; "
                "route the transaction through an explicitly reviewed path"
            )
        bucket = categories.setdefault(
            row.form_8949_box,
            {"proceeds": Decimal("0.00"), "basis": Decimal("0.00"),
             "adjustment": Decimal("0.00"), "gain": Decimal("0.00")},
        )
        bucket["proceeds"] += row.proceeds
        bucket["basis"] += row.basis
        bucket["adjustment"] += row.adjustment
        bucket["gain"] += row.gain

    def category_total(boxes: tuple[str, ...], field: str) -> int:
        return form_dollar(sum(
            (categories.get(box, {}).get(field, Decimal("0.00")) for box in boxes),
            Decimal("0.00"),
        ))

    short_gain = category_total(("A", "B"), "gain")
    long_gain = category_total(("D", "E"), "gain")
    short_gain += form_dollar(money(other_short_term))
    long_gain += form_dollar(money(other_long_term))
    distributions = form_dollar(money(capital_gain_distributions))

    line_7 = short_gain
    line_15 = long_gain + distributions
    line_16 = line_7 + line_15

    rendered_categories = {
        box: {field: form_dollar(amount) for field, amount in totals.items()}
        for box, totals in sorted(categories.items())
    }
    schedule_d = {
        "line_1b_short_term_form_8949": category_total(("A",), "gain"),
        "line_2_short_term_form_8949": category_total(("B",), "gain"),
        "line_7_net_short_term": line_7,
        "line_8b_long_term_form_8949": category_total(("D",), "gain"),
        "line_9_long_term_form_8949": category_total(("E",), "gain"),
        "line_13_capital_gain_distributions": distributions,
        "line_15_net_long_term": line_15,
        "line_16_net_capital_gain_or_loss": line_16,
    }
    return CapitalGainsResult(
        form_8949=rendered_categories,
        schedule_d=schedule_d,
        form_1040_line_7a=line_16,
        transaction_count=len(rows),
    )
