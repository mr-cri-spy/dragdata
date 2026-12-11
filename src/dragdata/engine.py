"""Deterministic rule selection and a deliberately narrow synthetic demo."""
from datetime import date, datetime, timezone
from .domain import ReviewStatus, RuleVersion, TemporalMetadata

def demo_rule_catalog() -> list[RuleVersion]:
    """Illustrative metadata only; these are not IRS tax-law rules."""
    recorded = datetime(2026, 12, 11, tzinfo=timezone.utc)
    return [
        RuleVersion("demo:wage-aggregation", "2024-demo-v1", 2024,
            TemporalMetadata(date(2024,1,1), date(2024,12,31), recorded),
            "https://www.irs.gov/forms-pubs/about-form-w-2", "About Form W-2",
            "illustrative_mapping_only", ReviewStatus.APPROVED, "sum", ("W2Box1",),
            "WageIncome", "Demonstration only: aggregate synthetic W-2 box 1 values."),
        RuleVersion("demo:wage-aggregation", "2025-demo-v1", 2025,
            TemporalMetadata(date(2025,1,1), date(2025,12,31), recorded),
            "https://www.irs.gov/forms-pubs/about-form-w-2", "About Form W-2",
            "illustrative_mapping_only", ReviewStatus.APPROVED, "sum", ("W2Box1",),
            "WageIncome", "Demonstration only: aggregate synthetic W-2 box 1 values.")
    ]

def select_rule(tax_year: int, as_of: datetime | None = None) -> RuleVersion:
    instant = as_of or datetime.now(timezone.utc)
    matches = [r for r in demo_rule_catalog() if r.applies(tax_year, instant)]
    if len(matches) != 1:
        raise LookupError(f"Expected exactly one approved rule for {tax_year}; found {len(matches)}")
    return matches[0]

def aggregate_wages(tax_year: int, amounts: list[float]) -> dict:
    if not amounts:
        raise ValueError("At least one source amount is required")
    if any(amount < 0 for amount in amounts):
        raise ValueError("Wage source amounts cannot be negative in this demo")
    rule = select_rule(tax_year)
    return {
        "tax_year": tax_year, "rule_id": rule.rule_id, "rule_version": rule.version_id,
        "result": round(sum(amounts), 2), "currency": "USD", "inputs": amounts,
        "explanation": "Synthetic demonstration: sum supplied W-2 box 1 values. Not a full tax calculation.",
        "source": rule.source_uri, "status": "demo_only"
    }
