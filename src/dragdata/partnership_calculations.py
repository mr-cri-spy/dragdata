"""Limited deterministic calculations for 2025 partnership reporting.

Inputs must be normalized from private evidence. This module does not decide
whether a K-1 amount is allowable, whether a partner is a limited partner under
IRC 1402(a)(13), or whether a QBI item qualifies under section 199A.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
DOLLAR = Decimal("1")
SE_NET_FACTOR = Decimal("0.9235")
SOCIAL_SECURITY_RATE = Decimal("0.124")
MEDICARE_RATE = Decimal("0.029")
SOCIAL_SECURITY_WAGE_BASE_2025 = Decimal("176100")


def _d(value: Decimal | str | int) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("amounts must be finite")
    return result


def _whole(value: Decimal) -> int:
    return int(value.quantize(DOLLAR, rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class ScheduleSEResult:
    line_4a_net_earnings: int
    line_6_total_net_earnings: int
    line_9_remaining_social_security_wage_base: int
    line_10_social_security_tax: int
    line_11_medicare_tax: int
    line_12_self_employment_tax: int
    line_13_deductible_half: int
    status: str = "calculated_unreviewed"


def calculate_schedule_se_2025(
    box14_code_a: Decimal | str | int,
    *,
    same_taxpayer_w2_social_security_wages: Decimal | str | int,
) -> ScheduleSEResult:
    """Calculate Schedule SE Part I for one spouse using K-1 box 14 code A.

    Do not add guaranteed payments again when they are already reflected in
    the partnership's box 14 code A amount. This function assumes the K-1
    preparer correctly determined the partner's SE earnings and that no
    optional-method or church-employee amounts apply.
    """
    net = _d(box14_code_a)
    wages = _d(same_taxpayer_w2_social_security_wages)
    if net < 0 or wages < 0:
        raise ValueError("this limited calculator accepts nonnegative inputs")
    line4a = _whole(net * SE_NET_FACTOR)
    line6 = line4a
    remaining = max(Decimal("0"), SOCIAL_SECURITY_WAGE_BASE_2025 - wages)
    line9 = _whole(remaining)
    line10 = _whole(min(Decimal(line6), remaining) * SOCIAL_SECURITY_RATE)
    line11 = _whole(Decimal(line6) * MEDICARE_RATE)
    line12 = line10 + line11
    line13 = _whole(Decimal(line12) * Decimal("0.5"))
    return ScheduleSEResult(
        line_4a_net_earnings=line4a,
        line_6_total_net_earnings=line6,
        line_9_remaining_social_security_wage_base=line9,
        line_10_social_security_tax=line10,
        line_11_medicare_tax=line11,
        line_12_self_employment_tax=line12,
        line_13_deductible_half=line13,
    )


@dataclass(frozen=True)
class QBIAssessment:
    candidate_qbi: Decimal
    unresolved_gates: tuple[str, ...]
    status: str


def assess_qbi_candidate(
    k1_qbi_statement_amount: Decimal | str | int,
    *,
    allocable_deductible_half_se_tax: Decimal | str | int,
    allocable_other_qbi_deductions: Decimal | str | int = 0,
    qualified_items_included_in_taxable_income_verified: bool = False,
    activity_and_sstb_status_verified: bool = False,
    qbi_statement_complete: bool = False,
    suspended_or_disallowed_items_resolved: bool = False,
) -> QBIAssessment:
    """Produce a review-gated QBI candidate, not a section 199A deduction.

    The caller must establish allocation and taxability of each K-1 item.
    Guaranteed payments are excluded from QBI by the 2025 Form 8995 rules;
    this helper therefore expects the supplied K-1 QBI statement amount to
    have already excluded them and other non-QBI items.
    """
    qbi = _d(k1_qbi_statement_amount)
    half_se = _d(allocable_deductible_half_se_tax)
    other = _d(allocable_other_qbi_deductions)
    if half_se < 0 or other < 0:
        raise ValueError("allocable deductions must be nonnegative")
    candidate = qbi - half_se - other
    gates = []
    if not qbi_statement_complete:
        gates.append("complete_k1_section_199a_statement")
    if not qualified_items_included_in_taxable_income_verified:
        gates.append("qualified_items_included_in_taxable_income")
    if not activity_and_sstb_status_verified:
        gates.append("activity_trade_or_business_and_sstb_status")
    if not suspended_or_disallowed_items_resolved:
        gates.append("suspended_or_disallowed_items")
    return QBIAssessment(
        candidate_qbi=candidate,
        unresolved_gates=tuple(gates),
        status="review_required" if gates else "ready_for_section_199a_rule_evaluation",
    )
