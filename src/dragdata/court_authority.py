"""Explicit links between court-precedent records and governed authority assessments.

This adapter validates identity and scope references only. It never determines
binding force, precedential effect, legal applicability, or reliance treatment.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from dragdata.court_precedent import CourtPrecedentRegistry
from dragdata.source_registry import SourceRegistry


@dataclass(frozen=True, slots=True)
class CourtAuthorityAssessmentLink:
    """Reviewed-scope linkage; it is not itself a legal conclusion."""

    link_id: str
    assessment_id: str
    decision_id: str
    opinion_version_id: str
    jurisdiction_id: str
    issue_ids: tuple[str, ...]
    posture_ids: tuple[str, ...]
    holding_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in (
            "link_id", "assessment_id", "decision_id", "opinion_version_id",
            "jurisdiction_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        for name in ("issue_ids", "posture_ids"):
            values = getattr(self, name)
            if not values or any(not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError(f"{name} must contain at least one non-empty identifier")
            if len(set(values)) != len(values):
                raise ValueError(f"{name} must not contain duplicate identifiers")
        if any(not isinstance(value, str) or not value.strip() for value in self.holding_ids):
            raise ValueError("holding_ids must contain only non-empty identifiers")
        if len(set(self.holding_ids)) != len(self.holding_ids):
            raise ValueError("holding_ids must not contain duplicate identifiers")


class CourtAuthorityAssessmentRegistry:
    """Append-only structural adapter over existing source and court registries."""

    def __init__(self, sources: SourceRegistry, courts: CourtPrecedentRegistry) -> None:
        self._sources = sources
        self._courts = courts
        self._links: dict[str, CourtAuthorityAssessmentLink] = {}

    @property
    def links(self) -> Mapping[str, CourtAuthorityAssessmentLink]:
        return MappingProxyType(self._links)

    def add_link(self, link: CourtAuthorityAssessmentLink) -> None:
        if link.link_id in self._links:
            raise ValueError(f"duplicate court authority assessment link: {link.link_id}")

        assessment = self._sources.assessments.get(link.assessment_id)
        if assessment is None:
            raise ValueError(f"unknown authority assessment: {link.assessment_id}")

        decision = self._courts.decisions.get(link.decision_id)
        if decision is None:
            raise ValueError(f"unknown court decision: {link.decision_id}")

        opinion = self._courts.opinion_versions.get(link.opinion_version_id)
        if opinion is None:
            raise ValueError(f"unknown opinion version: {link.opinion_version_id}")
        if opinion.decision_id != link.decision_id:
            raise ValueError("opinion version must belong to the linked decision")
        if assessment.source_version_id != opinion.source_version_id:
            raise ValueError("assessment must reference the exact linked opinion source version")

        docket = self._courts.dockets[decision.docket_id]
        court = self._courts.courts[docket.court_id]
        if court.jurisdiction_id != link.jurisdiction_id:
            raise ValueError("linked jurisdiction must match the decision court jurisdiction")
        jurisdiction = self._courts.jurisdictions[link.jurisdiction_id]
        if assessment.jurisdiction not in {link.jurisdiction_id, jurisdiction.name}:
            raise ValueError("assessment jurisdiction must explicitly match the linked jurisdiction")

        for issue_id in link.issue_ids:
            issue = self._courts.issues.get(issue_id)
            if issue is None:
                raise ValueError(f"unknown legal issue: {issue_id}")
            if issue_id not in assessment.issue_scope:
                raise ValueError("assessment issue_scope must explicitly include every linked issue id")

        for posture_id in link.posture_ids:
            posture = self._courts.postures.get(posture_id)
            if posture is None:
                raise ValueError(f"unknown procedural posture: {posture_id}")
            if posture.decision_id != link.decision_id:
                raise ValueError("procedural posture must belong to the linked decision")

        for holding_id in link.holding_ids:
            holding = self._courts.holdings.get(holding_id)
            if holding is None:
                raise ValueError(f"unknown holding: {holding_id}")
            if holding.decision_id != link.decision_id:
                raise ValueError("holding must belong to the linked decision")
            if holding.opinion_version_id != link.opinion_version_id:
                raise ValueError("holding must cite the exact linked opinion version")
            if holding.issue_id not in link.issue_ids:
                raise ValueError("holding issue must be included in the linked issue scope")

        # The link records traceability only. Review status and classifications remain
        # exactly as recorded on AuthorityAssessment; this adapter never upgrades them.
        self._links[link.link_id] = link
