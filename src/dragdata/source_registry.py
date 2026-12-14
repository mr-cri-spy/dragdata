"""Typed, append-only registry for public source metadata and authority assessments.

This module deliberately does not classify existing IRS sources or participate in
tax calculations. Unknown legal classifications remain explicit until reviewed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlparse


class SourceKind(str, Enum):
    STATUTE = "statute"
    REGULATION = "regulation"
    REVENUE_RULING = "revenue_ruling"
    REVENUE_PROCEDURE = "revenue_procedure"
    NOTICE = "notice"
    ANNOUNCEMENT = "announcement"
    FORM = "form"
    INSTRUCTION = "instruction"
    PUBLICATION = "publication"
    FAQ = "faq"
    IRM = "irm"
    TECHNICAL_SPECIFICATION = "technical_specification"
    COURT_OPINION = "court_opinion"
    DATASET = "dataset"
    OTHER = "other"


class AuthorityType(str, Enum):
    UNKNOWN = "unknown"
    STATUTE = "statute"
    REGULATION = "regulation"
    JUDICIAL_DECISION = "judicial_decision"
    ADMINISTRATIVE_GUIDANCE = "administrative_guidance"
    FORM_OR_INSTRUCTION = "form_or_instruction"
    INFORMAL_PUBLICATION = "informal_publication"
    TECHNICAL_SPECIFICATION = "technical_specification"
    OTHER = "other"


class PrecedentialStatus(str, Enum):
    UNKNOWN = "unknown"
    PRECEDENTIAL = "precedential"
    NONPRECEDENTIAL = "nonprecedential"
    BINDING_ONLY_WITHIN_SCOPE = "binding_only_within_scope"
    PERSUASIVE = "persuasive"
    ADMINISTRATIVE_OR_INFORMAL = "administrative_or_informal"
    NOT_APPLICABLE = "not_applicable"


class RelianceTreatment(str, Enum):
    UNKNOWN = "unknown"
    PERMITTED = "permitted"
    LIMITED = "limited"
    NOT_RECOMMENDED = "not_recommended"
    PROHIBITED = "prohibited"
    NOT_APPLICABLE = "not_applicable"


class ReviewStatus(str, Enum):
    DISCOVERED = "discovered"
    CANDIDATE = "candidate"
    SOURCE_VERIFIED = "source_verified"
    LEGAL_REVIEW_REQUIRED = "legal_review_required"
    REVIEWED = "reviewed"
    REJECTED = "rejected"


def _required_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _aware_datetime(name: str, value: datetime | None, *, required: bool = False) -> None:
    if value is None:
        if required:
            raise ValueError(f"{name} is required")
        return
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _enum_value(name: str, value: Enum, enum_type: type[Enum]) -> None:
    if not isinstance(value, enum_type):
        raise ValueError(f"{name} must be a {enum_type.__name__} value")


def _uri_if_present(value: str | None) -> None:
    if value is None:
        return
    parsed = urlparse(value)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("canonical_uri must be an absolute HTTP(S) URL")


@dataclass(frozen=True, slots=True)
class SourceArtifact:
    source_id: str
    title: str
    publisher: str
    source_kind: SourceKind
    canonical_uri: str | None
    jurisdiction: str
    language: str | None = None

    def __post_init__(self) -> None:
        for name in ("source_id", "title", "publisher", "jurisdiction"):
            _required_text(name, getattr(self, name))
        _enum_value("source_kind", self.source_kind, SourceKind)
        _uri_if_present(self.canonical_uri)
        if self.language is not None:
            _required_text("language", self.language)


@dataclass(frozen=True, slots=True)
class SourceVersion:
    source_version_id: str
    source_id: str
    retrieved_at: datetime
    retrieval_method: str
    retrieval_evidence: str
    published_at: datetime | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    revision_label: str | None = None
    edition: str | None = None
    content_sha256: str | None = None
    supersedes_source_version_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("source_version_id", "source_id", "retrieval_method", "retrieval_evidence"):
            _required_text(name, getattr(self, name))
        _aware_datetime("retrieved_at", self.retrieved_at, required=True)
        _aware_datetime("published_at", self.published_at)
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to cannot precede effective_from")
        for name in ("revision_label", "edition"):
            value = getattr(self, name)
            if value is not None:
                _required_text(name, value)
        if self.content_sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", self.content_sha256):
            raise ValueError("content_sha256 must be a 64-character hexadecimal SHA-256 digest")


@dataclass(frozen=True, slots=True)
class AuthorityAssessment:
    assessment_id: str
    source_version_id: str
    authority_type: AuthorityType
    precedential_status: PrecedentialStatus
    reliance_treatment: RelianceTreatment
    jurisdiction: str
    binding_scope: tuple[str, ...]
    issue_scope: tuple[str, ...]
    valid_from: datetime
    recorded_at: datetime
    review_status: ReviewStatus = ReviewStatus.LEGAL_REVIEW_REQUIRED
    valid_to: datetime | None = None
    superseded_at: datetime | None = None
    reviewer_role: str | None = None
    reviewed_at: datetime | None = None
    review_rationale: str | None = None
    supersedes_assessment_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("assessment_id", "source_version_id", "jurisdiction"):
            _required_text(name, getattr(self, name))
        for name, enum_type in (
            ("authority_type", AuthorityType),
            ("precedential_status", PrecedentialStatus),
            ("reliance_treatment", RelianceTreatment),
            ("review_status", ReviewStatus),
        ):
            _enum_value(name, getattr(self, name), enum_type)
        if not self.issue_scope or any(not isinstance(v, str) or not v.strip() for v in self.issue_scope):
            raise ValueError("issue_scope must contain at least one non-empty issue")
        if not self.binding_scope or any(not isinstance(v, str) or not v.strip() for v in self.binding_scope):
            raise ValueError("binding_scope must contain at least one non-empty scope")
        _aware_datetime("valid_from", self.valid_from, required=True)
        _aware_datetime("valid_to", self.valid_to)
        _aware_datetime("recorded_at", self.recorded_at, required=True)
        _aware_datetime("superseded_at", self.superseded_at)
        _aware_datetime("reviewed_at", self.reviewed_at)
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("valid_to cannot precede valid_from")
        if self.superseded_at and self.superseded_at < self.recorded_at:
            raise ValueError("superseded_at cannot precede recorded_at")
        if self.review_status is ReviewStatus.REVIEWED:
            for name in ("reviewer_role", "review_rationale"):
                _required_text(name, getattr(self, name))
            _aware_datetime("reviewed_at", self.reviewed_at, required=True)
        for name in ("reviewer_role", "review_rationale"):
            value = getattr(self, name)
            if value is not None:
                _required_text(name, value)
        # Precedential force and reliance are independent. In particular, a
        # nonprecedential source may still have a separately assessed reliance treatment.


class SourceRegistry:
    """In-memory append-only registry with identity and supersession validation."""

    def __init__(self) -> None:
        self._artifacts: dict[str, SourceArtifact] = {}
        self._versions: dict[str, SourceVersion] = {}
        self._assessments: dict[str, AuthorityAssessment] = {}

    @property
    def artifacts(self) -> Mapping[str, SourceArtifact]:
        return MappingProxyType(self._artifacts)

    @property
    def versions(self) -> Mapping[str, SourceVersion]:
        return MappingProxyType(self._versions)

    @property
    def assessments(self) -> Mapping[str, AuthorityAssessment]:
        return MappingProxyType(self._assessments)

    def add_artifact(self, artifact: SourceArtifact) -> None:
        if artifact.source_id in self._artifacts:
            raise ValueError(f"Duplicate source artifact: {artifact.source_id}")
        self._artifacts[artifact.source_id] = artifact

    def add_version(self, version: SourceVersion) -> None:
        if version.source_version_id in self._versions:
            raise ValueError(f"Duplicate source version: {version.source_version_id}")
        if version.source_id not in self.artifacts:
            raise KeyError(f"Unknown source artifact: {version.source_id}")
        previous_id = version.supersedes_source_version_id
        if previous_id:
            previous = self.versions.get(previous_id)
            if previous is None:
                raise KeyError(f"Unknown superseded source version: {previous_id}")
            if previous.source_id != version.source_id:
                raise ValueError("A source version can only supersede a version of the same artifact")
            if any(v.supersedes_source_version_id == previous_id for v in self.versions.values()):
                raise ValueError(f"Source version already superseded: {previous_id}")
            if version.retrieved_at < previous.retrieved_at:
                raise ValueError("A superseding version cannot be retrieved before the version it supersedes")
        self._versions[version.source_version_id] = version

    def add_assessment(self, assessment: AuthorityAssessment) -> None:
        if assessment.assessment_id in self._assessments:
            raise ValueError(f"Duplicate authority assessment: {assessment.assessment_id}")
        if assessment.source_version_id not in self.versions:
            raise KeyError(f"Unknown source version: {assessment.source_version_id}")
        previous_id = assessment.supersedes_assessment_id
        if previous_id:
            previous = self.assessments.get(previous_id)
            if previous is None:
                raise KeyError(f"Unknown superseded assessment: {previous_id}")
            same_scope = (
                previous.source_version_id == assessment.source_version_id
                and previous.jurisdiction == assessment.jurisdiction
                and previous.issue_scope == assessment.issue_scope
            )
            if not same_scope:
                raise ValueError("An assessment correction must preserve source version and issue/jurisdiction scope")
            if assessment.recorded_at < previous.recorded_at:
                raise ValueError("A replacement assessment cannot predate the assessment it supersedes")
            if any(a.supersedes_assessment_id == previous_id for a in self.assessments.values()):
                raise ValueError(f"Assessment already superseded: {previous_id}")
        self._assessments[assessment.assessment_id] = assessment

    def active_assessments(self, source_version_id: str) -> tuple[AuthorityAssessment, ...]:
        superseded = {a.supersedes_assessment_id for a in self.assessments.values()
                      if a.supersedes_assessment_id is not None}
        return tuple(a for a in self.assessments.values()
                     if a.source_version_id == source_version_id
                     and a.assessment_id not in superseded
                     and a.superseded_at is None)

    def validate_rule_references(self, source_version_id: str,
                                 assessment_id: str | None = None) -> None:
        if source_version_id not in self.versions:
            raise KeyError(f"Unknown source version: {source_version_id}")
        if assessment_id is not None:
            assessment = self.assessments.get(assessment_id)
            if assessment is None:
                raise KeyError(f"Unknown authority assessment: {assessment_id}")
            if assessment.source_version_id != source_version_id:
                raise ValueError("Rule assessment must reference the exact source version")
