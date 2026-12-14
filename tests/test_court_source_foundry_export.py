import csv
from datetime import datetime, timedelta, timezone
import json

from dragdata.court_authority import CourtAuthorityAssessmentLink, CourtAuthorityAssessmentRegistry
from dragdata.court_precedent import (
    Court, CourtDecision, CourtPrecedentRegistry, CourtType, DecisionKind, Docket,
    ExtractionStatus, Holding, HoldingType, Jurisdiction, JurisdictionType, LegalIssue,
    OpinionVersion, PostureType, ProceduralPosture, PublicationStatus,
    SubsequentTreatment, TreatmentType,
)
from dragdata.court_source_foundry_export import build_projection, export_projection
from dragdata.source_registry import (
    AuthorityAssessment, AuthorityType, PrecedentialStatus, RelianceTreatment,
    ReviewStatus, SourceArtifact, SourceKind, SourceRegistry, SourceVersion,
)

NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


def seeded():
    sources = SourceRegistry()
    sources.add_artifact(SourceArtifact(
        "artifact-synthetic", "Synthetic opinion", "Synthetic court",
        SourceKind.COURT_OPINION, "https://example.org/opinion", "us-federal",
    ))
    sources.add_version(SourceVersion(
        "source-v1", "artifact-synthetic", NOW, "fixture", "Synthetic public metadata",
    ))
    sources.add_assessment(AuthorityAssessment(
        "assessment-synthetic", "source-v1", AuthorityType.UNKNOWN,
        PrecedentialStatus.UNKNOWN, RelianceTreatment.UNKNOWN, "us-federal",
        ("unknown",), ("issue-synthetic",), NOW, NOW,
        review_status=ReviewStatus.LEGAL_REVIEW_REQUIRED,
    ))

    courts = CourtPrecedentRegistry(sources)
    courts.add_jurisdiction(Jurisdiction("us-country", "United States", JurisdictionType.COUNTRY))
    courts.add_jurisdiction(Jurisdiction("us-federal", "US Federal", JurisdictionType.FEDERAL, "us-country"))
    courts.add_court(Court("court-synthetic", "Synthetic Court", "us-federal", CourtType.FEDERAL))
    courts.add_docket(Docket("docket-synthetic", "court-synthetic", "SYN-001", "Example v. Example"))
    courts.add_decision(CourtDecision(
        "decision-synthetic", "docket-synthetic", None, DecisionKind.OPINION, "source-v1",
    ))
    courts.add_opinion_version(OpinionVersion(
        "opinion-synthetic", "decision-synthetic", "source-v1", PublicationStatus.UNKNOWN, NOW,
    ))
    courts.add_issue(LegalIssue("issue-synthetic", "Synthetic issue", "Synthetic-only issue definition"))
    courts.add_posture(ProceduralPosture(
        "posture-synthetic", "decision-synthetic", PostureType.APPEAL, NOW,
    ))
    courts.add_holding(Holding(
        "holding-synthetic", "decision-synthetic", "opinion-synthetic", "issue-synthetic",
        "Synthetic holding summary", HoldingType.UNKNOWN, "¶ 1", ExtractionStatus.CANDIDATE,
    ))
    links = CourtAuthorityAssessmentRegistry(sources, courts)
    links.add_link(CourtAuthorityAssessmentLink(
        "authority-link-synthetic", "assessment-synthetic", "decision-synthetic",
        "opinion-synthetic", "us-federal", ("issue-synthetic",),
        ("posture-synthetic",), ("holding-synthetic",),
    ))
    return sources, courts, links


def test_projection_exports_all_registry_records_and_exact_links():
    sources, courts, links = seeded()
    datasets = build_projection(sources, courts, links)

    assert len(datasets["objects_SourceArtifact"]) == 1
    assert len(datasets["objects_SourceVersion"]) == 1
    assert len(datasets["objects_AuthorityAssessment"]) == 1
    assert len(datasets["objects_CourtAuthorityAssessmentLink"]) == 1
    link_types = {row["link_type"] for row in datasets["links"]}
    assert {
        "HAS_VERSION", "ASSESSED_BY", "IN_JURISDICTION", "HEARD_BY",
        "IN_DOCKET", "VERSION_OF", "USES_SOURCE_VERSION", "ASSESSES_SOURCE_VERSION", "IN_DECISION",
        "EXTRACTED_FROM", "ADDRESSES_ISSUE", "FOR_DECISION",
        "LINKS_ASSESSMENT", "LINKS_DECISION", "LINKS_OPINION_VERSION",
        "PARENT_JURISDICTION", "CITES_SOURCE_VERSION",
        "SCOPES_ISSUE", "SCOPES_POSTURE", "SCOPES_HOLDING",
    } <= link_types


def test_projection_preserves_unknown_and_review_required_without_promotion():
    sources, courts, links = seeded()
    datasets = build_projection(sources, courts, links)
    row = datasets["objects_AuthorityAssessment"][0]

    assert row["authority_type"] == "unknown"
    assert row["precedential_status"] == "unknown"
    assert row["reliance_treatment"] == "unknown"
    assert row["review_status"] == "legal_review_required"
    assert sources.assessments["assessment-synthetic"].review_status is ReviewStatus.LEGAL_REVIEW_REQUIRED


def test_projection_is_deterministic_and_manifest_is_aggregate_only(tmp_path):
    sources, courts, links = seeded()
    first = export_projection(sources, courts, links, tmp_path)
    before = {p.name: p.read_text(encoding="utf-8") for p in tmp_path.glob("*.csv")}
    second = export_projection(sources, courts, links, tmp_path)
    after = {p.name: p.read_text(encoding="utf-8") for p in tmp_path.glob("*.csv")}

    assert first == second
    assert before == after
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "LOCAL_EXPORT_ONLY"
    assert manifest["dataset_counts"] == first
    assert "taxpayer data" in manifest["privacy"]


def test_projection_rejects_missing_exact_relationship_reference():
    sources, courts, links = seeded()
    # Registry objects are immutable; corrupting an internal collection is deliberately
    # outside supported use, but the exporter still must fail closed if encountered.
    courts._records["dockets"].clear()
    try:
        build_projection(sources, courts, links)
    except ValueError as exc:
        assert "unresolved exact registry key" in str(exc)
    else:
        raise AssertionError("unresolved relationship must be rejected")



def test_empty_registries_export_every_object_csv_with_stable_headers(tmp_path):
    sources = SourceRegistry()
    courts = CourtPrecedentRegistry(sources)
    links = CourtAuthorityAssessmentRegistry(sources, courts)

    counts = export_projection(sources, courts, links, tmp_path)

    expected_types = {
        "SourceArtifact", "SourceVersion", "AuthorityAssessment", "Jurisdiction",
        "Court", "Docket", "CourtDecision", "OpinionVersion", "LegalIssue",
        "Holding", "ProceduralPosture", "AppealPath", "SubsequentTreatment",
        "CourtAuthorityAssessmentLink",
    }
    for object_type in expected_types:
        path = tmp_path / f"objects_{object_type}.csv"
        assert path.is_file()
        with path.open(newline="", encoding="utf-8") as handle:
            assert next(csv.reader(handle))  # Header is present even when there are no rows.
        assert counts[f"objects_{object_type}"] == 0

    links_path = tmp_path / "links.csv"
    assert links_path.is_file()
    with links_path.open(newline="", encoding="utf-8") as handle:
        assert next(csv.reader(handle)) == [
            "link_row_id", "link_type", "source_type", "source_id", "target_type", "target_id",
        ]
    assert counts["links"] == 0


def test_empty_and_populated_exports_use_identical_object_headers(tmp_path):
    empty_sources = SourceRegistry()
    empty_courts = CourtPrecedentRegistry(empty_sources)
    empty_links = CourtAuthorityAssessmentRegistry(empty_sources, empty_courts)
    empty_dir = tmp_path / "empty"
    export_projection(empty_sources, empty_courts, empty_links, empty_dir)

    populated_sources, populated_courts, populated_links = seeded()
    populated_dir = tmp_path / "populated"
    export_projection(populated_sources, populated_courts, populated_links, populated_dir)

    for object_type in {
        "SourceArtifact", "SourceVersion", "AuthorityAssessment", "Jurisdiction",
        "Court", "Docket", "CourtDecision", "OpinionVersion", "LegalIssue",
        "Holding", "ProceduralPosture", "AppealPath", "SubsequentTreatment",
        "CourtAuthorityAssessmentLink",
    }:
        def header(path):
            with path.open(newline="", encoding="utf-8") as handle:
                return next(csv.reader(handle))
        assert header(empty_dir / f"objects_{object_type}.csv") == header(
            populated_dir / f"objects_{object_type}.csv"
        )



def test_projection_exports_exact_supersession_relationships():
    sources, courts, links = seeded()
    later = NOW + timedelta(days=1)
    sources.add_version(SourceVersion(
        "source-v2", "artifact-synthetic", later, "fixture", "Synthetic corrected metadata",
        supersedes_source_version_id="source-v1",
    ))
    sources.add_assessment(AuthorityAssessment(
        "assessment-synthetic-v2", "source-v1", AuthorityType.UNKNOWN,
        PrecedentialStatus.UNKNOWN, RelianceTreatment.UNKNOWN, "us-federal",
        ("unknown",), ("issue-synthetic",), later, later,
        review_status=ReviewStatus.LEGAL_REVIEW_REQUIRED,
        supersedes_assessment_id="assessment-synthetic",
    ))
    courts.add_opinion_version(OpinionVersion(
        "opinion-synthetic-v2", "decision-synthetic", "source-v1",
        PublicationStatus.CORRECTED, later,
        supersedes_opinion_version_id="opinion-synthetic",
    ))
    courts.add_treatment(SubsequentTreatment(
        "treatment-synthetic-v1", "decision-synthetic", TreatmentType.FOLLOW,
        "issue-synthetic", "source-v1", NOW, treating_decision_id="decision-synthetic",
    ))
    courts.add_treatment(SubsequentTreatment(
        "treatment-synthetic-v2", "decision-synthetic", TreatmentType.LIMIT,
        "issue-synthetic", "source-v1", later, treating_decision_id="decision-synthetic",
        supersedes_treatment_id="treatment-synthetic-v1",
    ))

    datasets = build_projection(sources, courts, links)
    pairs = {
        (row["link_type"], row["source_id"], row["target_id"])
        for row in datasets["links"]
    }
    assert ("SUPERSEDES_SOURCE_VERSION", "source-v2", "source-v1") in pairs
    assert ("SUPERSEDES_ASSESSMENT", "assessment-synthetic-v2", "assessment-synthetic") in pairs
    assert ("SUPERSEDES_OPINION_VERSION", "opinion-synthetic-v2", "opinion-synthetic") in pairs
    assert ("SUPERSEDES_TREATMENT", "treatment-synthetic-v2", "treatment-synthetic-v1") in pairs
