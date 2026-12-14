from datetime import datetime, timezone

import pytest

from dragdata.court_precedent import (
    AppealPath,
    AppealRelationship,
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
    SubsequentTreatment,
    TreatmentReviewStatus,
    TreatmentType,
)
from dragdata.source_registry import SourceArtifact, SourceKind, SourceRegistry, SourceVersion

UTC = timezone.utc
NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)


def source_registry():
    registry = SourceRegistry()
    registry.add_artifact(SourceArtifact(
        source_id="public-opinion", title="Synthetic public opinion",
        publisher="Synthetic court", source_kind=SourceKind.COURT_OPINION,
        canonical_uri="https://example.org/opinion", jurisdiction="US-federal",
    ))
    registry.add_version(SourceVersion(
        source_version_id="opinion-v1", source_id="public-opinion",
        retrieved_at=NOW, retrieval_method="fixture",
        retrieval_evidence="Synthetic public metadata fixture",
    ))
    registry.add_version(SourceVersion(
        source_version_id="opinion-v2", source_id="public-opinion",
        retrieved_at=NOW, retrieval_method="fixture",
        retrieval_evidence="Synthetic corrected version fixture",
        supersedes_source_version_id="opinion-v1",
    ))
    return registry


def seeded_registry():
    registry = CourtPrecedentRegistry(source_registry())
    registry.add_jurisdiction(Jurisdiction(
        "us", "United States", JurisdictionType.COUNTRY,
    ))
    registry.add_jurisdiction(Jurisdiction(
        "us-federal", "United States Federal", JurisdictionType.FEDERAL,
        parent_jurisdiction_id="us",
    ))
    registry.add_court(Court(
        "court-a", "Synthetic Federal Court", "us-federal", CourtType.FEDERAL,
        court_level="appellate",
    ))
    registry.add_docket(Docket(
        "docket-a", "court-a", "SYN-001", "Example v. Example",
    ))
    registry.add_decision(CourtDecision(
        "decision-a", "docket-a", None, DecisionKind.OPINION, "opinion-v1",
    ))
    registry.add_opinion_version(OpinionVersion(
        "opinion-a-v1", "decision-a", "opinion-v1",
        PublicationStatus.SLIP, NOW,
    ))
    registry.add_issue(LegalIssue(
        "issue-a", "Synthetic issue", "A deliberately synthetic issue definition.",
    ))
    return registry


def test_entities_are_immutable_and_collections_read_only():
    registry = seeded_registry()
    decision = registry.decisions["decision-a"]
    with pytest.raises((AttributeError, TypeError)):
        decision.docket_id = "changed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        registry.decisions["other"] = decision  # type: ignore[index]


def test_decision_docket_and_opinion_version_are_distinct_identities():
    registry = seeded_registry()
    registry.add_opinion_version(OpinionVersion(
        "opinion-a-v2", "decision-a", "opinion-v2",
        PublicationStatus.CORRECTED, NOW,
        supersedes_opinion_version_id="opinion-a-v1",
    ))
    assert registry.decisions["decision-a"].docket_id == "docket-a"
    assert registry.opinion_versions["opinion-a-v1"].source_version_id == "opinion-v1"
    assert registry.opinion_versions["opinion-a-v2"].source_version_id == "opinion-v2"
    assert len(registry.opinion_versions) == 2


def test_holding_keeps_opinion_issue_type_and_pinpoint_provenance():
    registry = seeded_registry()
    registry.add_holding(Holding(
        "holding-majority", "decision-a", "opinion-a-v1", "issue-a",
        "Synthetic majority proposition.", HoldingType.MAJORITY, "¶ 12",
        ExtractionStatus.SOURCE_VERIFIED,
    ))
    registry.add_holding(Holding(
        "holding-dissent", "decision-a", "opinion-a-v1", "issue-a",
        "Synthetic dissent proposition.", HoldingType.DISSENT, "¶ 40",
        ExtractionStatus.CANDIDATE,
    ))
    registry.add_holding(Holding(
        "dicta-note", "decision-a", "opinion-a-v1", "issue-a",
        "Synthetic dicta note.", HoldingType.DICTA, "¶ 51",
        ExtractionStatus.CANDIDATE,
    ))
    assert registry.holdings["holding-majority"].holding_type is HoldingType.MAJORITY
    assert registry.holdings["holding-dissent"].holding_type is HoldingType.DISSENT
    assert registry.holdings["dicta-note"].holding_type is HoldingType.DICTA


def test_holding_cannot_reference_an_opinion_from_another_decision():
    registry = seeded_registry()
    registry.add_docket(Docket("docket-b", "court-a", "SYN-002", "Other v. Other"))
    registry.add_decision(CourtDecision(
        "decision-b", "docket-b", None, DecisionKind.OPINION,
    ))
    registry.add_opinion_version(OpinionVersion(
        "opinion-b-v1", "decision-b", "opinion-v1",
        PublicationStatus.PUBLISHED, NOW,
    ))
    with pytest.raises(ValueError, match="same decision"):
        registry.add_holding(Holding(
            "invalid-holding", "decision-a", "opinion-b-v1", "issue-a",
            "Synthetic proposition.", HoldingType.UNKNOWN, "¶ 1",
            ExtractionStatus.DISCOVERED,
        ))


def test_procedural_posture_is_explicit_and_time_aware():
    registry = seeded_registry()
    registry.add_posture(ProceduralPosture(
        "posture-a", "decision-a", PostureType.APPEAL, NOW,
        standard_of_review="de novo", issue_preserved=True,
    ))
    assert registry.postures["posture-a"].recorded_at == NOW


def test_appeal_path_does_not_encode_reversal_or_precedential_outcome():
    registry = seeded_registry()
    registry.add_docket(Docket("docket-b", "court-a", "SYN-002", "Appeal caption"))
    path = AppealPath(
        "appeal-a", "docket-a", "docket-b", AppealRelationship.APPEALED_TO, NOW,
    )
    registry.add_appeal_path(path)
    assert registry.appeal_paths["appeal-a"].relationship_type is AppealRelationship.APPEALED_TO
    assert not hasattr(path, "reversal_status")
    assert not hasattr(path, "precedential_status")


def test_subsequent_treatment_is_issue_scoped_and_source_versioned():
    registry = seeded_registry()
    registry.add_docket(Docket("docket-b", "court-a", "SYN-002", "Later synthetic case"))
    registry.add_decision(CourtDecision(
        "decision-b", "docket-b", None, DecisionKind.OPINION, "opinion-v2",
    ))
    registry.add_holding(Holding(
        "holding-a", "decision-a", "opinion-a-v1", "issue-a",
        "Synthetic proposition.", HoldingType.MAJORITY, "¶ 12",
        ExtractionStatus.SOURCE_VERIFIED,
    ))
    treatment = SubsequentTreatment(
        "treatment-a", "decision-a", TreatmentType.LIMIT, "issue-a",
        "opinion-v2", NOW, target_holding_id="holding-a",
        treating_decision_id="decision-b",
        review_status=TreatmentReviewStatus.LEGAL_REVIEW_REQUIRED,
    )
    registry.add_treatment(treatment)
    assert registry.treatments["treatment-a"].source_version_id == "opinion-v2"


def test_treatment_rejects_issue_mismatch_and_unknown_source_version():
    registry = seeded_registry()
    registry.add_holding(Holding(
        "holding-a", "decision-a", "opinion-a-v1", "issue-a",
        "Synthetic proposition.", HoldingType.MAJORITY, "¶ 12",
        ExtractionStatus.SOURCE_VERIFIED,
    ))
    registry.add_issue(LegalIssue("issue-b", "Other issue", "Different synthetic issue."))
    with pytest.raises(ValueError, match="issue must match"):
        registry.add_treatment(SubsequentTreatment(
            "bad-issue", "decision-a", TreatmentType.LIMIT, "issue-b",
            "opinion-v1", NOW, target_holding_id="holding-a",
            treating_source_version_id="opinion-v2",
        ))
    with pytest.raises(ValueError, match="unknown exact source version"):
        registry.add_treatment(SubsequentTreatment(
            "bad-source", "decision-a", TreatmentType.UNKNOWN, "issue-a",
            "missing-version", NOW, treating_source_version_id="opinion-v1",
        ))


def test_treatment_must_have_exactly_one_treating_authority_reference():
    with pytest.raises(ValueError, match="exactly one"):
        SubsequentTreatment(
            "missing-source", "decision-a", TreatmentType.UNKNOWN, "issue-a",
            "opinion-v1", NOW,
        )
    with pytest.raises(ValueError, match="exactly one"):
        SubsequentTreatment(
            "both-sources", "decision-a", TreatmentType.UNKNOWN, "issue-a",
            "opinion-v1", NOW, treating_decision_id="decision-a",
            treating_source_version_id="opinion-v2",
        )


def test_unknown_classifications_remain_explicit():
    assert HoldingType.UNKNOWN.value == "unknown"
    assert TreatmentType.UNKNOWN.value == "unknown"
    assert PublicationStatus.UNKNOWN.value == "unknown"


def test_exact_source_version_is_required_for_opinion_and_treatment():
    registry = seeded_registry()
    with pytest.raises(ValueError, match="unknown exact source version"):
        registry.add_opinion_version(OpinionVersion(
            "bad-opinion", "decision-a", "not-registered",
            PublicationStatus.UNKNOWN, NOW,
        ))


def test_treatment_correction_is_append_only_and_scope_preserving():
    registry = seeded_registry()
    first = SubsequentTreatment(
        "treatment-v1", "decision-a", TreatmentType.UNKNOWN, "issue-a",
        "opinion-v1", NOW, treating_source_version_id="opinion-v2",
    )
    registry.add_treatment(first)
    replacement = SubsequentTreatment(
        "treatment-v2", "decision-a", TreatmentType.LIMIT, "issue-a",
        "opinion-v2", NOW, treating_source_version_id="opinion-v1",
        supersedes_treatment_id="treatment-v1",
    )
    registry.add_treatment(replacement)
    assert registry.treatments["treatment-v1"] is first
    assert registry.treatments["treatment-v2"].supersedes_treatment_id == "treatment-v1"
