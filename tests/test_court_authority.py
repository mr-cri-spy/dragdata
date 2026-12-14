from datetime import datetime, timezone

import pytest

from dragdata.court_authority import (
    CourtAuthorityAssessmentLink,
    CourtAuthorityAssessmentRegistry,
)
from dragdata.court_precedent import (
    Court,
    CourtDecision,
    CourtPrecedentRegistry,
    CourtType,
    DecisionKind,
    Docket,
    ExtractionStatus,
    Holding,
    HoldingType,
    Jurisdiction,
    JurisdictionType,
    LegalIssue,
    OpinionVersion,
    PostureType,
    ProceduralPosture,
    PublicationStatus,
)
from dragdata.source_registry import (
    AuthorityAssessment,
    AuthorityType,
    PrecedentialStatus,
    RelianceTreatment,
    ReviewStatus,
    SourceArtifact,
    SourceKind,
    SourceRegistry,
    SourceVersion,
)

NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


def seeded():
    sources = SourceRegistry()
    sources.add_artifact(SourceArtifact(
        "artifact-a", "Synthetic opinion", "Synthetic court",
        SourceKind.COURT_OPINION, "https://example.org/opinion",
        "US Federal",
    ))
    sources.add_version(SourceVersion(
        "source-v1", "artifact-a", NOW, "fixture", "Synthetic public metadata",
    ))
    sources.add_version(SourceVersion(
        "source-v2", "artifact-a", NOW, "fixture", "Corrected synthetic metadata",
        supersedes_source_version_id="source-v1",
    ))
    sources.add_assessment(AuthorityAssessment(
        assessment_id="assessment-a",
        source_version_id="source-v1",
        authority_type=AuthorityType.JUDICIAL_DECISION,
        precedential_status=PrecedentialStatus.UNKNOWN,
        reliance_treatment=RelianceTreatment.UNKNOWN,
        jurisdiction="us-federal",
        binding_scope=("unknown",),
        issue_scope=("issue-a",),
        valid_from=NOW,
        recorded_at=NOW,
        review_status=ReviewStatus.LEGAL_REVIEW_REQUIRED,
    ))

    courts = CourtPrecedentRegistry(sources)
    courts.add_jurisdiction(Jurisdiction(
        "us", "United States", JurisdictionType.COUNTRY,
    ))
    courts.add_jurisdiction(Jurisdiction(
        "us-federal", "US Federal", JurisdictionType.FEDERAL,
        parent_jurisdiction_id="us",
    ))
    courts.add_court(Court(
        "court-a", "Synthetic Federal Court", "us-federal", CourtType.FEDERAL,
    ))
    courts.add_docket(Docket(
        "docket-a", "court-a", "SYN-001", "Example v. Example",
    ))
    courts.add_decision(CourtDecision(
        "decision-a", "docket-a", None, DecisionKind.OPINION, "source-v1",
    ))
    courts.add_opinion_version(OpinionVersion(
        "opinion-a-v1", "decision-a", "source-v1", PublicationStatus.SLIP, NOW,
    ))
    courts.add_opinion_version(OpinionVersion(
        "opinion-a-v2", "decision-a", "source-v2", PublicationStatus.CORRECTED, NOW,
        supersedes_opinion_version_id="opinion-a-v1",
    ))
    courts.add_issue(LegalIssue("issue-a", "Synthetic issue", "Synthetic definition"))
    courts.add_posture(ProceduralPosture(
        "posture-a", "decision-a", PostureType.APPEAL, NOW,
    ))
    courts.add_holding(Holding(
        "holding-a", "decision-a", "opinion-a-v1", "issue-a",
        "Synthetic holding only", HoldingType.MAJORITY, "¶ 1",
        ExtractionStatus.SOURCE_VERIFIED,
    ))
    return sources, courts


def link(**overrides):
    values = dict(
        link_id="link-a",
        assessment_id="assessment-a",
        decision_id="decision-a",
        opinion_version_id="opinion-a-v1",
        jurisdiction_id="us-federal",
        issue_ids=("issue-a",),
        posture_ids=("posture-a",),
        holding_ids=("holding-a",),
    )
    values.update(overrides)
    return CourtAuthorityAssessmentLink(**values)


def test_link_resolves_exact_decision_opinion_issue_posture_and_holding():
    sources, courts = seeded()
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    item = link()
    registry.add_link(item)
    assert registry.links["link-a"] is item
    assert sources.assessments["assessment-a"].review_status is ReviewStatus.LEGAL_REVIEW_REQUIRED
    assert sources.assessments["assessment-a"].precedential_status is PrecedentialStatus.UNKNOWN
    with pytest.raises(TypeError):
        registry.links["other"] = item  # type: ignore[index]


def test_assessment_must_reference_exact_opinion_source_version():
    sources, courts = seeded()
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    with pytest.raises(ValueError, match="exact linked opinion source version"):
        registry.add_link(link(opinion_version_id="opinion-a-v2"))


def test_opinion_must_belong_to_linked_decision():
    sources, courts = seeded()
    courts.add_docket(Docket("docket-b", "court-a", "SYN-002", "Other case"))
    courts.add_decision(CourtDecision("decision-b", "docket-b", None, DecisionKind.OPINION))
    courts.add_opinion_version(OpinionVersion(
        "opinion-b-v1", "decision-b", "source-v1", PublicationStatus.PUBLISHED, NOW,
    ))
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    with pytest.raises(ValueError, match="belong to the linked decision"):
        registry.add_link(link(opinion_version_id="opinion-b-v1", holding_ids=()))


def test_jurisdiction_must_match_court_and_assessment_explicitly():
    sources, courts = seeded()
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    with pytest.raises(ValueError, match="court jurisdiction"):
        registry.add_link(link(jurisdiction_id="us"))
    sources.add_assessment(AuthorityAssessment(
        assessment_id="assessment-wrong-jurisdiction",
        source_version_id="source-v1",
        authority_type=AuthorityType.JUDICIAL_DECISION,
        precedential_status=PrecedentialStatus.UNKNOWN,
        reliance_treatment=RelianceTreatment.UNKNOWN,
        jurisdiction="somewhere-else",
        binding_scope=("unknown",),
        issue_scope=("issue-a",),
        valid_from=NOW,
        recorded_at=NOW,
    ))
    with pytest.raises(ValueError, match="assessment jurisdiction"):
        registry.add_link(link(assessment_id="assessment-wrong-jurisdiction"))


def test_issue_scope_must_use_explicit_registered_issue_ids():
    sources, courts = seeded()
    sources.add_assessment(AuthorityAssessment(
        assessment_id="assessment-no-issue",
        source_version_id="source-v1",
        authority_type=AuthorityType.JUDICIAL_DECISION,
        precedential_status=PrecedentialStatus.UNKNOWN,
        reliance_treatment=RelianceTreatment.UNKNOWN,
        jurisdiction="us-federal",
        binding_scope=("unknown",),
        issue_scope=("a similar human-readable label",),
        valid_from=NOW,
        recorded_at=NOW,
    ))
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    with pytest.raises(ValueError, match="explicitly include"):
        registry.add_link(link(assessment_id="assessment-no-issue"))


def test_posture_and_holding_must_be_scoped_to_linked_decision_and_opinion():
    sources, courts = seeded()
    courts.add_posture(ProceduralPosture(
        "posture-other", "decision-a", PostureType.TRIAL, NOW,
    ))
    courts.add_holding(Holding(
        "holding-corrected", "decision-a", "opinion-a-v2", "issue-a",
        "Corrected synthetic holding", HoldingType.MAJORITY, "¶ 2",
        ExtractionStatus.SOURCE_VERIFIED,
    ))
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    with pytest.raises(ValueError, match="exact linked opinion version"):
        registry.add_link(link(holding_ids=("holding-corrected",)))
    with pytest.raises(ValueError, match="procedural posture"):
        registry.add_link(link(posture_ids=("missing-posture",)))


def test_link_is_append_only_and_rejects_duplicate_identifier():
    sources, courts = seeded()
    registry = CourtAuthorityAssessmentRegistry(sources, courts)
    item = link()
    registry.add_link(item)
    with pytest.raises(ValueError, match="duplicate"):
        registry.add_link(item)
    with pytest.raises((AttributeError, TypeError)):
        item.issue_ids = ("changed",)  # type: ignore[misc]


def test_link_requires_nonempty_and_unique_scope_identifiers():
    with pytest.raises(ValueError, match="issue_ids"):
        link(issue_ids=())
    with pytest.raises(ValueError, match="duplicate"):
        link(issue_ids=("issue-a", "issue-a"))
