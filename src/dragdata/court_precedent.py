"""Immutable court-decision and precedent metadata.

This is a public-source metadata model only. It does not determine legal effect,
activate tax rules, or store taxpayer-specific facts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from dragdata.source_registry import SourceRegistry


class JurisdictionType(str, Enum):
    COUNTRY = "country"
    FEDERAL = "federal"
    STATE = "state"
    TERRITORY = "territory"
    CIRCUIT = "circuit"
    OTHER = "other"


class CourtType(str, Enum):
    FEDERAL = "federal"
    STATE = "state"
    TERRITORIAL = "territorial"
    TRIBAL = "tribal"
    OTHER = "other"


class DecisionKind(str, Enum):
    OPINION = "opinion"
    ORDER = "order"
    JUDGMENT = "judgment"
    MEMORANDUM = "memorandum"
    OTHER = "other"


class PublicationStatus(str, Enum):
    SLIP = "slip"
    PUBLISHED = "published"
    UNPUBLISHED = "unpublished"
    CORRECTED = "corrected"
    WITHDRAWN = "withdrawn"
    UNKNOWN = "unknown"


class HoldingType(str, Enum):
    MAJORITY = "majority"
    PLURALITY = "plurality"
    CONCURRENCE = "concurrence"
    DISSENT = "dissent"
    PROCEDURAL = "procedural"
    DICTA = "dicta"
    UNKNOWN = "unknown"


class ExtractionStatus(str, Enum):
    DISCOVERED = "discovered"
    CANDIDATE = "candidate"
    SOURCE_VERIFIED = "source_verified"
    REVIEWED = "reviewed"
    REJECTED = "rejected"


class PostureType(str, Enum):
    TRIAL = "trial"
    SUMMARY_JUDGMENT = "summary_judgment"
    APPEAL = "appeal"
    REMAND = "remand"
    REHEARING = "rehearing"
    JURISDICTIONAL_DISMISSAL = "jurisdictional_dismissal"
    OTHER = "other"


class AppealRelationship(str, Enum):
    APPEALED_TO = "appealed_to"
    TRANSFERRED_TO = "transferred_to"
    REMANDED_TO = "remanded_to"
    REHEARD_BY = "reheard_by"
    CONSOLIDATED_WITH = "consolidated_with"
    RELATED_PROCEEDING = "related_proceeding"


class TreatmentType(str, Enum):
    AFFIRM = "affirm"
    REVERSE = "reverse"
    VACATE = "vacate"
    REMAND = "remand"
    OVERRULE = "overrule"
    ABROGATE = "abrogate"
    DISTINGUISH = "distinguish"
    LIMIT = "limit"
    CRITICIZE = "criticize"
    FOLLOW = "follow"
    ADOPT = "adopt"
    DECLINE_TO_FOLLOW = "decline_to_follow"
    REHEAR = "rehear"
    UNKNOWN = "unknown"


class TreatmentReviewStatus(str, Enum):
    DISCOVERED = "discovered"
    CANDIDATE = "candidate"
    SOURCE_VERIFIED = "source_verified"
    LEGAL_REVIEW_REQUIRED = "legal_review_required"
    REVIEWED = "reviewed"
    REJECTED = "rejected"


def _text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _enum(name: str, value: Enum, expected: type[Enum]) -> None:
    if not isinstance(value, expected):
        raise ValueError(f"{name} must be a {expected.__name__} value")


def _aware(name: str, value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _optional_text(name: str, value: str | None) -> None:
    if value is not None:
        _text(name, value)


@dataclass(frozen=True, slots=True)
class Jurisdiction:
    jurisdiction_id: str
    name: str
    jurisdiction_type: JurisdictionType
    parent_jurisdiction_id: str | None = None

    def __post_init__(self) -> None:
        _text("jurisdiction_id", self.jurisdiction_id)
        _text("name", self.name)
        _enum("jurisdiction_type", self.jurisdiction_type, JurisdictionType)
        _optional_text("parent_jurisdiction_id", self.parent_jurisdiction_id)


@dataclass(frozen=True, slots=True)
class Court:
    court_id: str
    name: str
    jurisdiction_id: str
    court_type: CourtType
    court_level: str | None = None
    official_uri: str | None = None

    def __post_init__(self) -> None:
        for field in ("court_id", "name", "jurisdiction_id"):
            _text(field, getattr(self, field))
        _enum("court_type", self.court_type, CourtType)
        _optional_text("court_level", self.court_level)
        _optional_text("official_uri", self.official_uri)


@dataclass(frozen=True, slots=True)
class Docket:
    docket_id: str
    court_id: str
    docket_number: str
    case_title: str

    def __post_init__(self) -> None:
        for field in ("docket_id", "court_id", "docket_number", "case_title"):
            _text(field, getattr(self, field))


@dataclass(frozen=True, slots=True)
class CourtDecision:
    decision_id: str
    docket_id: str
    decision_date: date | None
    decision_kind: DecisionKind
    source_version_id: str | None = None

    def __post_init__(self) -> None:
        _text("decision_id", self.decision_id)
        _text("docket_id", self.docket_id)
        _enum("decision_kind", self.decision_kind, DecisionKind)
        _optional_text("source_version_id", self.source_version_id)


@dataclass(frozen=True, slots=True)
class OpinionVersion:
    opinion_version_id: str
    decision_id: str
    source_version_id: str
    publication_status: PublicationStatus
    retrieved_at: datetime
    reporter_citation: str | None = None
    official_citation: str | None = None
    publication_date: date | None = None
    correction_note: str | None = None
    content_sha256: str | None = None
    supersedes_opinion_version_id: str | None = None

    def __post_init__(self) -> None:
        for field in ("opinion_version_id", "decision_id", "source_version_id"):
            _text(field, getattr(self, field))
        _enum("publication_status", self.publication_status, PublicationStatus)
        _aware("retrieved_at", self.retrieved_at)
        for field in ("reporter_citation", "official_citation", "correction_note",
                      "content_sha256", "supersedes_opinion_version_id"):
            _optional_text(field, getattr(self, field))


@dataclass(frozen=True, slots=True)
class LegalIssue:
    issue_id: str
    label: str
    definition: str
    taxonomy_version: str = "1"

    def __post_init__(self) -> None:
        for field in ("issue_id", "label", "definition", "taxonomy_version"):
            _text(field, getattr(self, field))


@dataclass(frozen=True, slots=True)
class Holding:
    holding_id: str
    decision_id: str
    opinion_version_id: str
    issue_id: str
    holding_text_or_summary: str
    holding_type: HoldingType
    pinpoint_reference: str
    extraction_status: ExtractionStatus

    def __post_init__(self) -> None:
        for field in ("holding_id", "decision_id", "opinion_version_id", "issue_id",
                      "holding_text_or_summary", "pinpoint_reference"):
            _text(field, getattr(self, field))
        _enum("holding_type", self.holding_type, HoldingType)
        _enum("extraction_status", self.extraction_status, ExtractionStatus)


@dataclass(frozen=True, slots=True)
class ProceduralPosture:
    posture_id: str
    decision_id: str
    posture_type: PostureType
    recorded_at: datetime
    standard_of_review: str | None = None
    issue_preserved: bool | None = None
    disposition: str | None = None
    explanatory_note: str | None = None

    def __post_init__(self) -> None:
        for field in ("posture_id", "decision_id"):
            _text(field, getattr(self, field))
        _enum("posture_type", self.posture_type, PostureType)
        _aware("recorded_at", self.recorded_at)
        for field in ("standard_of_review", "disposition", "explanatory_note"):
            _optional_text(field, getattr(self, field))


@dataclass(frozen=True, slots=True)
class AppealPath:
    appeal_path_id: str
    from_docket_id: str
    to_docket_id: str
    relationship_type: AppealRelationship
    recorded_at: datetime

    def __post_init__(self) -> None:
        for field in ("appeal_path_id", "from_docket_id", "to_docket_id"):
            _text(field, getattr(self, field))
        if self.from_docket_id == self.to_docket_id:
            raise ValueError("appeal path must connect distinct dockets")
        _enum("relationship_type", self.relationship_type, AppealRelationship)
        _aware("recorded_at", self.recorded_at)


@dataclass(frozen=True, slots=True)
class SubsequentTreatment:
    treatment_id: str
    target_decision_id: str
    treatment_type: TreatmentType
    issue_id: str
    source_version_id: str
    recorded_at: datetime
    target_holding_id: str | None = None
    treating_decision_id: str | None = None
    treating_source_version_id: str | None = None
    review_status: TreatmentReviewStatus = TreatmentReviewStatus.DISCOVERED
    supersedes_treatment_id: str | None = None

    def __post_init__(self) -> None:
        for field in ("treatment_id", "target_decision_id", "issue_id", "source_version_id"):
            _text(field, getattr(self, field))
        _optional_text("target_holding_id", self.target_holding_id)
        _optional_text("treating_decision_id", self.treating_decision_id)
        _optional_text("treating_source_version_id", self.treating_source_version_id)
        _optional_text("supersedes_treatment_id", self.supersedes_treatment_id)
        if (self.treating_decision_id is None) == (self.treating_source_version_id is None):
            raise ValueError("provide exactly one treating decision or external source version")
        _enum("treatment_type", self.treatment_type, TreatmentType)
        _enum("review_status", self.review_status, TreatmentReviewStatus)
        _aware("recorded_at", self.recorded_at)


class CourtPrecedentRegistry:
    """Append-only in-memory registry; all relationships are validated on insertion."""

    _COLLECTIONS = (
        "jurisdictions", "courts", "dockets", "decisions", "opinion_versions",
        "issues", "holdings", "postures", "appeal_paths", "treatments",
    )

    def __init__(self, source_registry: SourceRegistry) -> None:
        self._sources = source_registry
        self._records: dict[str, dict[str, object]] = {name: {} for name in self._COLLECTIONS}

    def _add(self, collection: str, key: str, record: object) -> None:
        records = self._records[collection]
        if key in records:
            raise ValueError(f"duplicate {collection} identifier: {key}")
        records[key] = record

    def _require(self, collection: str, key: str, field: str) -> object:
        try:
            return self._records[collection][key]
        except KeyError as exc:
            raise ValueError(f"{field} references unknown {collection} identifier: {key}") from exc

    def add_jurisdiction(self, item: Jurisdiction) -> None:
        if item.parent_jurisdiction_id:
            self._require("jurisdictions", item.parent_jurisdiction_id, "parent_jurisdiction_id")
        self._add("jurisdictions", item.jurisdiction_id, item)

    def add_court(self, item: Court) -> None:
        self._require("jurisdictions", item.jurisdiction_id, "jurisdiction_id")
        self._add("courts", item.court_id, item)

    def add_docket(self, item: Docket) -> None:
        self._require("courts", item.court_id, "court_id")
        self._add("dockets", item.docket_id, item)

    def add_decision(self, item: CourtDecision) -> None:
        self._require("dockets", item.docket_id, "docket_id")
        if item.source_version_id:
            self._require_source_version(item.source_version_id)
        self._add("decisions", item.decision_id, item)

    def _require_source_version(self, source_version_id: str) -> None:
        if source_version_id not in self._sources.versions:
            raise ValueError(f"unknown exact source version: {source_version_id}")

    def add_opinion_version(self, item: OpinionVersion) -> None:
        self._require("decisions", item.decision_id, "decision_id")
        self._require_source_version(item.source_version_id)
        if item.supersedes_opinion_version_id:
            previous = self._require(
                "opinion_versions", item.supersedes_opinion_version_id,
                "supersedes_opinion_version_id",
            )
            if previous.decision_id != item.decision_id:  # type: ignore[attr-defined]
                raise ValueError("superseded opinion version must belong to the same decision")
            if item.retrieved_at < previous.retrieved_at:  # type: ignore[attr-defined]
                raise ValueError("replacement opinion version cannot predate the version it supersedes")
            if any(v.supersedes_opinion_version_id == item.supersedes_opinion_version_id
                   for v in self.opinion_versions.values()):
                raise ValueError("opinion version already superseded")
        self._add("opinion_versions", item.opinion_version_id, item)

    def add_issue(self, item: LegalIssue) -> None:
        self._add("issues", item.issue_id, item)

    def add_holding(self, item: Holding) -> None:
        self._require("decisions", item.decision_id, "decision_id")
        opinion = self._require("opinion_versions", item.opinion_version_id, "opinion_version_id")
        if opinion.decision_id != item.decision_id:  # type: ignore[attr-defined]
            raise ValueError("holding opinion version must belong to the same decision")
        self._require("issues", item.issue_id, "issue_id")
        self._add("holdings", item.holding_id, item)

    def add_posture(self, item: ProceduralPosture) -> None:
        self._require("decisions", item.decision_id, "decision_id")
        self._add("postures", item.posture_id, item)

    def add_appeal_path(self, item: AppealPath) -> None:
        self._require("dockets", item.from_docket_id, "from_docket_id")
        self._require("dockets", item.to_docket_id, "to_docket_id")
        self._add("appeal_paths", item.appeal_path_id, item)

    def add_treatment(self, item: SubsequentTreatment) -> None:
        self._require("decisions", item.target_decision_id, "target_decision_id")
        if item.target_holding_id:
            holding = self._require("holdings", item.target_holding_id, "target_holding_id")
            if holding.decision_id != item.target_decision_id:  # type: ignore[attr-defined]
                raise ValueError("target holding must belong to target decision")
            if holding.issue_id != item.issue_id:  # type: ignore[attr-defined]
                raise ValueError("treatment issue must match target holding issue")
        if item.treating_decision_id:
            self._require("decisions", item.treating_decision_id, "treating_decision_id")
        if item.treating_source_version_id:
            self._require_source_version(item.treating_source_version_id)
        self._require_source_version(item.source_version_id)
        self._require("issues", item.issue_id, "issue_id")
        if item.supersedes_treatment_id:
            previous = self._require("treatments", item.supersedes_treatment_id, "supersedes_treatment_id")
            if (previous.target_decision_id != item.target_decision_id  # type: ignore[attr-defined]
                    or previous.target_holding_id != item.target_holding_id  # type: ignore[attr-defined]
                    or previous.issue_id != item.issue_id):  # type: ignore[attr-defined]
                raise ValueError("replacement treatment must preserve target and issue scope")
            if item.recorded_at < previous.recorded_at:  # type: ignore[attr-defined]
                raise ValueError("replacement treatment cannot predate the treatment it supersedes")
            if any(t.supersedes_treatment_id == item.supersedes_treatment_id
                   for t in self.treatments.values()):
                raise ValueError("treatment already superseded")
        self._add("treatments", item.treatment_id, item)

    def _view(self, name: str) -> Mapping[str, object]:
        return MappingProxyType(self._records[name])

    @property
    def jurisdictions(self) -> Mapping[str, Jurisdiction]:
        return self._view("jurisdictions")  # type: ignore[return-value]

    @property
    def courts(self) -> Mapping[str, Court]:
        return self._view("courts")  # type: ignore[return-value]

    @property
    def dockets(self) -> Mapping[str, Docket]:
        return self._view("dockets")  # type: ignore[return-value]

    @property
    def decisions(self) -> Mapping[str, CourtDecision]:
        return self._view("decisions")  # type: ignore[return-value]

    @property
    def opinion_versions(self) -> Mapping[str, OpinionVersion]:
        return self._view("opinion_versions")  # type: ignore[return-value]

    @property
    def issues(self) -> Mapping[str, LegalIssue]:
        return self._view("issues")  # type: ignore[return-value]

    @property
    def holdings(self) -> Mapping[str, Holding]:
        return self._view("holdings")  # type: ignore[return-value]

    @property
    def postures(self) -> Mapping[str, ProceduralPosture]:
        return self._view("postures")  # type: ignore[return-value]

    @property
    def appeal_paths(self) -> Mapping[str, AppealPath]:
        return self._view("appeal_paths")  # type: ignore[return-value]

    @property
    def treatments(self) -> Mapping[str, SubsequentTreatment]:
        return self._view("treatments")  # type: ignore[return-value]
