from decimal import Decimal

import pytest

from dragdata.k1 import (
    EvidenceState,
    K1Facts,
    K1Item,
    K1ItemKind,
    assess_k1_item,
)


def item(kind, amount):
    return K1Item(
        evidence_id="synthetic-k1-item",
        activity_id="synthetic-activity",
        kind=kind,
        amount=Decimal(amount),
        tax_year=2025,
        source_box="1",
    )


def test_rental_loss_requires_basis_at_risk_and_passive_facts():
    result = assess_k1_item(
        item(K1ItemKind.RENTAL_REAL_ESTATE, "-12500"),
        K1Facts(),
    )
    assert result.status == "review_required"
    assert "outside_basis" in result.required_gates
    assert "at_risk_amount" in result.required_gates
    assert "rental_active_participation" in result.required_gates
    assert "modified_adjusted_gross_income" in result.required_gates
    assert "Form 8582 when applicable" in result.candidate_routes


def test_guaranteed_service_payment_keeps_self_employment_path_separate():
    result = assess_k1_item(
        item(K1ItemKind.GUARANTEED_PAYMENT_SERVICES, "1000"),
        K1Facts(),
    )
    assert "Schedule E Part II" in result.candidate_routes
    assert "self-employment tax analysis" in result.candidate_routes
    assert "self_employment_tax_character" in result.required_gates


def test_qbi_item_requires_statement_and_taxpayer_level_limits():
    result = assess_k1_item(item(K1ItemKind.QBI_STATEMENT, "1000"), K1Facts())
    assert result.status == "review_required"
    assert "Form 8995 or Form 8995-A analysis" in result.candidate_routes
    assert "qbi_statement" in result.required_gates


def test_verified_required_facts_allow_rule_evaluation_not_tax_approval():
    result = assess_k1_item(
        item(K1ItemKind.RENTAL_REAL_ESTATE, "-1000"),
        K1Facts(
            outside_basis=EvidenceState.VERIFIED,
            at_risk_amount=EvidenceState.VERIFIED,
            rental_active_participation=EvidenceState.VERIFIED,
            prior_year_suspended_losses=EvidenceState.VERIFIED,
            rental_activity_classification=EvidenceState.VERIFIED,
            modified_adjusted_gross_income=EvidenceState.VERIFIED,
        ),
    )
    assert result.status == "ready_for_rule_evaluation"


def test_rejects_missing_evidence_identity():
    with pytest.raises(ValueError, match="evidence_id"):
        K1Item("", "", K1ItemKind.ORDINARY_BUSINESS, Decimal("1"), 2025, "1")
    with pytest.raises(ValueError, match="activity_id"):
        K1Item("k1-doc-1", "", K1ItemKind.ORDINARY_BUSINESS, Decimal("1"), 2025, "1")


def test_charitable_k1_item_routes_to_schedule_a_with_substantiation_gates():
    result = assess_k1_item(
        item(K1ItemKind.CHARITABLE_CONTRIBUTION, "100"),
        K1Facts(),
    )
    assert "Schedule A itemized deduction analysis" in result.candidate_routes
    assert "substantiation" in result.required_gates
    assert result.status == "review_required"


def test_section_179_keeps_basis_at_risk_and_business_limits():
    result = assess_k1_item(item(K1ItemKind.SECTION_179, "100"), K1Facts())
    assert "Form 4562 / Schedule E analysis" in result.candidate_routes
    assert "outside_basis" in result.required_gates
    assert "at_risk_amount" in result.required_gates
    assert "taxable_income_and_business_income_limits" in result.required_gates

def test_charitable_k1_item_requires_each_partner_level_evidence_gate():
    result = assess_k1_item(
        item(K1ItemKind.CHARITABLE_CONTRIBUTION, "100"),
        K1Facts(
            charity_type_and_property_character=EvidenceState.VERIFIED,
            substantiation=EvidenceState.VERIFIED,
            basis_and_percentage_limits=EvidenceState.VERIFIED,
            partner_level_limitation=EvidenceState.VERIFIED,
        ),
    )
    assert result.status == "ready_for_rule_evaluation"

def test_all_rental_limitation_gates_must_be_verified():
    result = assess_k1_item(
        item(K1ItemKind.RENTAL_REAL_ESTATE, "-1000"),
        K1Facts(
            outside_basis=EvidenceState.VERIFIED,
            at_risk_amount=EvidenceState.VERIFIED,
            rental_active_participation=EvidenceState.VERIFIED,
            prior_year_suspended_losses=EvidenceState.VERIFIED,
            rental_activity_classification=EvidenceState.VERIFIED,
            modified_adjusted_gross_income=EvidenceState.VERIFIED,
        ),
    )
    assert result.status == "ready_for_rule_evaluation"

def test_explicitly_not_applicable_gate_is_resolved():
    result = assess_k1_item(
        item(K1ItemKind.RENTAL_REAL_ESTATE, "1000"),
        K1Facts(
            outside_basis=EvidenceState.VERIFIED,
            at_risk_amount=EvidenceState.VERIFIED,
            rental_activity_classification=EvidenceState.NOT_APPLICABLE,
        ),
    )
    assert result.status == "ready_for_rule_evaluation"
\n