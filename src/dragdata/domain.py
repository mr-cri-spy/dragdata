"""Explicit domain types for versioned tax knowledge."""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any

class ReviewStatus(StrEnum):
    DRAFT = "draft"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    RETIRED = "retired"

@dataclass(frozen=True)
class TemporalMetadata:
    """Bitemporal metadata: legal applicability and system-recording time."""
    valid_from: date
    valid_to: date | None
    recorded_at: datetime
    superseded_at: datetime | None = None

    def valid_on(self, day: date) -> bool:
        return self.valid_from <= day and (self.valid_to is None or day <= self.valid_to)

    def known_at(self, instant: datetime) -> bool:
        return self.recorded_at <= instant and (self.superseded_at is None or instant < self.superseded_at)

@dataclass(frozen=True)
class RuleVersion:
    rule_id: str
    version_id: str
    tax_year: int
    temporal: TemporalMetadata
    source_uri: str
    source_title: str
    authority_level: str
    status: ReviewStatus
    operation: str
    input_concepts: tuple[str, ...]
    output_concept: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)

    def applies(self, tax_year: int, as_of: datetime) -> bool:
        return (
            self.tax_year == tax_year
            and self.temporal.valid_on(date(tax_year, 1, 1))
            and self.temporal.valid_on(date(tax_year, 12, 31))
            and self.temporal.known_at(as_of)
            and self.status == ReviewStatus.APPROVED
        )

def utc_now() -> datetime:
    return datetime.now(timezone.utc)
