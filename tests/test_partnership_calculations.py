from decimal import Decimal

import pytest

from dragdata.partnership_calculations import (
    assess_qbi_candidate,
    calculate_schedule_se_2025,
)


def test_schedule_se_uses_box14_code_a_once_and_wage_base():
    result = calculate_schedule_se_2025(
        "110000", same_taxpayer_w2_social_security_wages="103000"
    )
    assert result.line_4a_net_earnings == 101585
    assert result.line_9_remaining_social_security_wage_base == 73100
    assert result.line_10_social_security_tax == 9064
    assert result.line_11_medicare_tax == 2946
    assert result.line_12_self_employment_tax == 12010
    assert result.line_13_deductible_half == 6005


def test_schedule_se_rejects_negative_inputs():
    with pytest.raises(ValueError):
        calculate_schedule_se_2025(-1, same_taxpayer_w2_social_security_wages=0)


def test_qbi_candidate_is_review_gated_by_default():
    result = assess_qbi_candidate(
        "80000", allocable_deductible_half_se_tax="6005"
    )
    assert result.candidate_qbi == Decimal("73995")
    assert result.status == "review_required"
    assert "complete_k1_section_199a_statement" in result.unresolved_gates


def test_qbi_ready_status_requires_all_evidence_gates():
    result = assess_qbi_candidate(
        "80000",
        allocable_deductible_half_se_tax="6005",
        qualified_items_included_in_taxable_income_verified=True,
        activity_and_sstb_status_verified=True,
        qbi_statement_complete=True,
        suspended_or_disallowed_items_resolved=True,
    )
    assert result.status == "ready_for_section_199a_rule_evaluation"
    assert result.candidate_qbi == Decimal("73995")
