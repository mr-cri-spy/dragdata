"""Deterministic rule selection and a deliberately narrow synthetic demo."""
from datetime import UTC, date, datetime
from .domain import ReviewStatus, RuleVersion, TemporalMetadata


def demo_rule_catalog() -> list[RuleVersion]:
    """Illustrative metadata only; these are not IRS tax-law rules."""
    recorded = datetime(2026, 12, 11, tzinfo=UTC)
    return [
        RuleVersion(
            rule_id="demo:wage-aggregation", version_id="2024-demo-v1", tax_year=2024,
            temporal=TemporalMetadata(date(2024, 1, 1), date(2024, 12, 31), recorded),
            source_uri="https://www.irs.gov/forms-pubs/about-form-w-2",
            source_title="About Form W-2", authority_level="illustrative_mapping_only",
            status=ReviewStatus.APPROVED, operation="sum", input_concepts=("W2Box1",),
            output_concept="WageIncome",
            description="Demonstration only: aggregate synthetic W-2 box 1 values."
        ),
        RuleVersion(
            rule_id="demo:wage-aggregation", version_id="2025-demo-v1", tax_year=2025,
            temporal=TemporalMetadata(date(2025, 1, 1), date(2025, 12, 31), recorded),
            source_uri="https://www.irs.gov/forms-pubs/about-form-w-2",
            source_title="About Form W-2", authority_level="illustrative_mapping_only",
            status=ReviewStatus.APPROVED, operation="sum", input_concepts=("W2Box1",),
            output_concept="WageIncome",
            description="Demonstration only: aggregate synthetic W-2 box 1 values."
        ),
    ]


def select_rule(tax_year: int, as_of: datetime | None = None) -> RuleVersion:
    instant = as_of or datetime.now(UTC)
    if instant.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    matches = [r for r in demo_rule_catalog() if r.applies(tax_year, instant)]
    if len(matches) != 1:
        raise LookupError(
            f"Expected exactly one approved rule for {tax_year} at {instant.isoformat()}; "
            f"found {len(matches)}"
        )
    return matches[0]


def aggregate_wages(tax_year: int, amounts: list[float], as_of: datetime | None = None) -> dict:
    if not amounts:
        raise ValueError("At least one source amount is required")
    if any(amount < 0 for amount in amounts):
        raise ValueError("Wage source amounts cannot be negative in this demo")
    rule = select_rule(tax_year, as_of)
    return {
        "tax_year": tax_year, "rule_id": rule.rule_id, "rule_version": rule.version_id,
        "result": round(sum(amounts), 2), "currency": "USD", "inputs": amounts,
        "explanation": "Synthetic demonstration: sum supplied W-2 box 1 values. Not a full tax calculation.",
        "source": rule.source_uri, "status": "demo_only",
        "valid_from": rule.temporal.valid_from.isoformat(),
        "valid_to": rule.temporal.valid_to.isoformat() if rule.temporal.valid_to else None,
        "recorded_at": rule.temporal.recorded_at.isoformat(),
        "as_of": (as_of or datetime.now(UTC)).isoformat()
    }
