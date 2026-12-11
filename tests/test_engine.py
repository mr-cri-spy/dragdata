from datetime import UTC, datetime
import pytest
from dragdata.engine import aggregate_wages, select_rule


def test_selects_rule_version_for_requested_tax_year():
    assert select_rule(2024).version_id == "2024-demo-v1"
    assert select_rule(2025).version_id == "2025-demo-v1"


def test_bitemporal_selection_does_not_use_a_rule_before_it_was_recorded():
    before_recording = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(LookupError):
        select_rule(2025, before_recording)


def test_rejects_naive_as_of_timestamp():
    with pytest.raises(ValueError):
        select_rule(2025, datetime(2026, 12, 11))


def test_aggregates_synthetic_inputs_deterministically():
    result = aggregate_wages(2025, [120000, 80000])
    assert result["result"] == 200000
    assert result["rule_version"] == "2025-demo-v1"
    assert result["status"] == "demo_only"


def test_rejects_empty_inputs():
    with pytest.raises(ValueError):
        aggregate_wages(2025, [])


def test_rejects_negative_demo_input():
    with pytest.raises(ValueError):
        aggregate_wages(2025, [100, -1])


def test_unknown_year_has_no_rule():
    with pytest.raises(LookupError):
        select_rule(2026)
