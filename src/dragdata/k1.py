"""Conservative normalization and review gates for partnership K-1 items.

This module does not calculate deductible partnership losses or tax. It preserves
item character and identifies facts that must be established before routing.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class K1ItemKind(StrEnum):
    ORDINARY_BUSINESS = "ordinary_business_income_loss"
    RENTAL_REAL_ESTATE = "rental_real_estate_income_loss"
    GUARANTEED_PAYMENT_SERVICES = "guaranteed_payment_services"
    GUARANTEED_PAYMENT_CAPITAL = "guaranteed_payment_capital"
    INTEREST = "interest_income"
    ORDINARY_DIVIDENDS = "ordinary_dividends"
    SHORT_TERM_CAPITAL_GAIN = "short_term_capital_gain"
    LONG_TERM_CAPITAL_GAIN = "long_term_capital_gain"
    SECTION_179 = "section_179_deduction"
    CHARITABLE_CONTRIBUTION = "charitable_contribution"
    OTHER_DEDUCTION = "other_deduction"
    NONDEDUCTIBLE_EXPENSE = "nondeductible_expense"
    TAX_EXEMPT_INCOME = "tax_exempt_income"
    SELF_EMPLOYMENT_EARNINGS = "self_employment_earnings"
    DISTRIBUTION = "distribution"
    QBI_STATEMENT = "qbi_statement_item"
    OTHER_INFORMATION = "other_information"


class EvidenceState(StrEnum):
    VERIFIED = "verified"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class K1Item:
    """One normalized K-1 box/code assertion, not a tax-return conclusion."""

    evidence_id: str
    activity_id: str
    kind: K1ItemKind
    amount: Decimal
    tax_year: int
    source_box: str
    source_code: str | None = None

    def __post_init__(self) -> None:
        if not self.evidence_id.strip():
            raise ValueError("evidence_id is required")
        if not self.activity_id.strip():
            raise ValueError("activity_id is required")
        if not self.source_box.strip():
            raise ValueError("source_box is required")
        if not self.amount.is_finite():
            raise ValueError("amount must be finite")
        if self.tax_year < 1900:
            raise ValueError("tax_year is invalid")


@dataclass(frozen=True)
class K1Facts:
    """Partner/activity facts that must come from evidence, not inference."""

    outside_basis: EvidenceState = EvidenceState.UNKNOWN
    at_risk_amount: EvidenceState = EvidenceState.UNKNOWN
    material_participation: EvidenceState = EvidenceState.UNKNOWN
    rental_active_participation: EvidenceState = EvidenceState.UNKNOWN
    prior_year_suspended_losses: EvidenceState = EvidenceState.UNKNOWN
    activity_statement: EvidenceState = EvidenceState.UNKNOWN
    qbi_statement: EvidenceState = EvidenceState.UNKNOWN
    charity_type_and_property_character: EvidenceState = EvidenceState.UNKNOWN
    substantiation: EvidenceState = EvidenceState.UNKNOWN
    basis_and_percentage_limits: EvidenceState = EvidenceState.UNKNOWN
    partner_level_limitation: EvidenceState = EvidenceState.UNKNOWN
    business_use_and_section_179_limits: EvidenceState = EvidenceState.UNKNOWN
    taxable_income_and_business_income_limits: EvidenceState = EvidenceState.UNKNOWN
    passive_activity_limitation: EvidenceState = EvidenceState.UNKNOWN
    rental_activity_classification: EvidenceState = EvidenceState.UNKNOWN
    modified_adjusted_gross_income: EvidenceState = EvidenceState.UNKNOWN
    self_employment_tax_character: EvidenceState = EvidenceState.UNKNOWN
    self_employment_earnings_reconciliation: EvidenceState = EvidenceState.UNKNOWN
    section_199a_taxpayer_level_limitations: EvidenceState = EvidenceState.UNKNOWN
    outside_basis_and_liability_allocation: EvidenceState = EvidenceState.UNKNOWN
    tax_exempt_income_character_and_basis: EvidenceState = EvidenceState.UNKNOWN
    box_code_specific_tax_treatment: EvidenceState = EvidenceState.UNKNOWN


@dataclass(frozen=True)
class K1RoutingAssessment:
    candidate_routes: tuple[str, ...]
    required_gates: tuple[str, ...]
    status: str

    def as_dict(self) -> dict[str, object]:
        return {
            "candidate_routes": list(self.candidate_routes),
            "required_gates": list(self.required_gates),
            "status": self.status,
        }


def assess_k1_item(item: K1Item, facts: K1Facts) -> K1RoutingAssessment:
    """Return candidate routes and unresolved gates without allowing a loss."""
    routes: list[str] = []
    gates: list[str] = []

    if item.kind == K1ItemKind.ORDINARY_BUSINESS:
        routes.append("Schedule E Part II")
        gates.extend(("outside_basis", "at_risk_amount", "material_participation"))
        if item.amount < 0:
            gates.extend(("passive_activity_limitation", "prior_year_suspended_losses"))
    elif item.kind == K1ItemKind.RENTAL_REAL_ESTATE:
        routes.extend(("Schedule E Part II", "Form 8582 when applicable"))
        gates.extend(("outside_basis", "at_risk_amount", "rental_activity_classification"))
        if item.amount < 0:
            gates.extend((
                "rental_active_participation",
                "modified_adjusted_gross_income",
                "prior_year_suspended_losses",
            ))
    elif item.kind in (
        K1ItemKind.GUARANTEED_PAYMENT_SERVICES,
        K1ItemKind.GUARANTEED_PAYMENT_CAPITAL,
    ):
        routes.append("Schedule E Part II")
        if item.kind == K1ItemKind.GUARANTEED_PAYMENT_SERVICES:
            routes.append("self-employment tax analysis")
            gates.append("self_employment_tax_character")
    elif item.kind == K1ItemKind.SELF_EMPLOYMENT_EARNINGS:
        routes.append("Schedule SE analysis")
        gates.append("self_employment_earnings_reconciliation")
    elif item.kind == K1ItemKind.QBI_STATEMENT:
        routes.append("Form 8995 or Form 8995-A analysis")
        gates.extend(("qbi_statement", "section_199a_taxpayer_level_limitations"))
    elif item.kind == K1ItemKind.DISTRIBUTION:
        routes.append("outside-basis and distribution analysis")
        gates.append("outside_basis")
    elif item.kind == K1ItemKind.SECTION_179:
        routes.append("Form 4562 / Schedule E analysis")
        gates.extend(("outside_basis", "at_risk_amount", "business_use_and_section_179_limits", "taxable_income_and_business_income_limits"))
    elif item.kind == K1ItemKind.CHARITABLE_CONTRIBUTION:
        routes.append("Schedule A itemized deduction analysis")
        gates.extend(("charity_type_and_property_character", "substantiation", "basis_and_percentage_limits", "partner_level_limitation"))
    elif item.kind == K1ItemKind.NONDEDUCTIBLE_EXPENSE:
        routes.append("outside-basis reduction analysis")
        gates.append("outside_basis_and_liability_allocation")
    elif item.kind == K1ItemKind.TAX_EXEMPT_INCOME:
        routes.append("outside-basis increase analysis")
        gates.append("tax_exempt_income_character_and_basis")
    elif item.kind == K1ItemKind.OTHER_DEDUCTION:
        routes.append("box/code-specific deduction analysis")
        gates.append("box_code_specific_tax_treatment")
    else:
        routes.append("box/code-specific reporting analysis")
        gates.append("box_code_specific_tax_treatment")

    fact_by_gate = {
        "outside_basis": facts.outside_basis,
        "at_risk_amount": facts.at_risk_amount,
        "material_participation": facts.material_participation,
        "rental_active_participation": facts.rental_active_participation,
        "prior_year_suspended_losses": facts.prior_year_suspended_losses,
        "activity_statement": facts.activity_statement,
        "qbi_statement": facts.qbi_statement,
        "charity_type_and_property_character": facts.charity_type_and_property_character,
        "substantiation": facts.substantiation,
        "basis_and_percentage_limits": facts.basis_and_percentage_limits,
        "partner_level_limitation": facts.partner_level_limitation,
        "business_use_and_section_179_limits": facts.business_use_and_section_179_limits,
        "taxable_income_and_business_income_limits": facts.taxable_income_and_business_income_limits,
        "passive_activity_limitation": facts.passive_activity_limitation,
        "rental_activity_classification": facts.rental_activity_classification,
        "modified_adjusted_gross_income": facts.modified_adjusted_gross_income,
        "self_employment_tax_character": facts.self_employment_tax_character,
        "self_employment_earnings_reconciliation": facts.self_employment_earnings_reconciliation,
        "section_199a_taxpayer_level_limitations": facts.section_199a_taxpayer_level_limitations,
        "outside_basis_and_liability_allocation": facts.outside_basis_and_liability_allocation,
        "tax_exempt_income_character_and_basis": facts.tax_exempt_income_character_and_basis,
        "box_code_specific_tax_treatment": facts.box_code_specific_tax_treatment,
    }
    # Fail closed: every required gate must have an explicit verified fact.
    # A newly added gate with no model field is unresolved by default.
    unresolved = tuple(
        gate for gate in gates
        if (
            fact_by_gate.get(gate, EvidenceState.UNKNOWN)
            not in (EvidenceState.VERIFIED, EvidenceState.NOT_APPLICABLE)
        )
    )
    status = "review_required" if unresolved else "ready_for_rule_evaluation"
    return K1RoutingAssessment(tuple(routes), tuple(gates), status)
