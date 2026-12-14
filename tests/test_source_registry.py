from datetime import date, datetime, timedelta, timezone

import pytest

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

UTC = timezone.utc
NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)


def artifact(source_id="irs-form-1040"):
    return SourceArtifact(
        source_id=source_id,
        title="Form 1040",
        publisher="Internal Revenue Service",
        source_kind=SourceKind.FORM,
        canonical_uri="https://www.irs.gov/pub/irs-pdf/f1040.pdf",
        jurisdiction="US-federal",
        language="en",
    )


def version(version_id="f1040-2025", source_id="irs-form-1040", **kwargs):
    values = dict(
        source_version_id=version_id,
        source_id=source_id,
        retrieved_at=NOW,
        retrieval_method="official_https",
        retrieval_evidence="Public IRS URL retrieved for synthetic test fixture",
    )
    values.update(kwargs)
    return SourceVersion(**values)


def assessment(assessment_id="assessment-1", **kwargs):
    values = dict(
        assessment_id=assessment_id,
        source_version_id="f1040-2025",
        authority_type=AuthorityType.UNKNOWN,
        precedential_status=PrecedentialStatus.UNKNOWN,
        reliance_treatment=RelianceTreatment.UNKNOWN,
        jurisdiction="US-federal",
        binding_scope=("unknown",),
        issue_scope=("individual income tax return form layout",),
        valid_from=NOW,
        recorded_at=NOW,
        review_status=ReviewStatus.LEGAL_REVIEW_REQUIRED,
    )
    values.update(kwargs)
    return AuthorityAssessment(**values)


def registry_with_version():
    registry = SourceRegistry()
    registry.add_artifact(artifact())
    registry.add_version(version())
    return registry


def test_registry_collections_are_read_only():
    registry = registry_with_version()
    with pytest.raises(TypeError):
        registry.artifacts["unauthorized"] = artifact("unauthorized")  # type: ignore[index]


def test_add_typed_public_source_records_and_keep_unknown_explicit():
    registry = registry_with_version()
    item = assessment()
    registry.add_assessment(item)
    assert registry.versions["f1040-2025"].published_at is None
    assert registry.active_assessments("f1040-2025") == (item,)
    assert item.precedential_status is PrecedentialStatus.UNKNOWN
    assert item.reliance_treatment is RelianceTreatment.UNKNOWN


def test_reject_invalid_controlled_vocabulary():
    with pytest.raises(ValueError, match="source_kind"):
        SourceArtifact("x", "Title", "Publisher", "form", None, "US-federal")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="precedential_status"):
        assessment(precedential_status="nonprecedential")  # type: ignore[arg-type]


def test_reject_missing_issue_scope_and_empty_jurisdiction():
    with pytest.raises(ValueError, match="issue_scope"):
        assessment(issue_scope=())
    with pytest.raises(ValueError, match="jurisdiction"):
        assessment(jurisdiction=" ")


def test_reject_missing_binding_scope():
    with pytest.raises(ValueError, match="binding_scope"):
        assessment(binding_scope=())


def test_keep_publication_effective_and_retrieval_times_distinct():
    published = NOW - timedelta(days=30)
    item = version(
        published_at=published,
        effective_from=date(2025, 1, 1),
        effective_to=date(2025, 12, 31),
    )
    assert item.published_at == published
    assert item.retrieved_at == NOW
    assert item.effective_from == date(2025, 1, 1)


def test_reject_bad_time_order_and_naive_datetimes():
    with pytest.raises(ValueError, match="effective_to"):
        version(effective_from=date(2025, 12, 31), effective_to=date(2025, 1, 1))
    with pytest.raises(ValueError, match="timezone-aware"):
        version(retrieved_at=datetime(2026, 12, 15))


def test_nonprecedential_does_not_automatically_change_reliance():
    registry = registry_with_version()
    item = assessment(
        precedential_status=PrecedentialStatus.NONPRECEDENTIAL,
        reliance_treatment=RelianceTreatment.LIMITED,
    )
    registry.add_assessment(item)
    assert item.reliance_treatment is RelianceTreatment.LIMITED


def test_source_version_supersession_preserves_history_and_identity():
    registry = registry_with_version()
    newer = version(
        version_id="f1040-2025-revised",
        supersedes_source_version_id="f1040-2025",
        retrieved_at=NOW + timedelta(days=1),
    )
    registry.add_version(newer)
    assert registry.versions["f1040-2025"] is not newer
    registry.add_artifact(artifact("different-artifact"))
    with pytest.raises(ValueError, match="same artifact"):
        registry.add_version(version(
            version_id="other-source-version",
            source_id="different-artifact",
            supersedes_source_version_id="f1040-2025",
            retrieved_at=NOW + timedelta(days=2),
        ))


def test_assessment_supersession_is_append_only_and_scope_preserving():
    registry = registry_with_version()
    first = assessment()
    registry.add_assessment(first)
    second = assessment(
        assessment_id="assessment-2",
        supersedes_assessment_id="assessment-1",
        recorded_at=NOW + timedelta(days=1),
        authority_type=AuthorityType.FORM_OR_INSTRUCTION,
    )
    registry.add_assessment(second)
    assert registry.assessments["assessment-1"] is first
    assert registry.active_assessments("f1040-2025") == (second,)
    with pytest.raises(ValueError, match="preserve source version"):
        registry.add_assessment(assessment(
            assessment_id="assessment-3",
            supersedes_assessment_id="assessment-2",
            issue_scope=("different issue",),
            recorded_at=NOW + timedelta(days=2),
        ))


def test_reviewed_assessment_requires_reviewer_evidence():
    with pytest.raises(ValueError, match="reviewer_role"):
        assessment(review_status=ReviewStatus.REVIEWED)


def test_rule_reference_must_resolve_to_exact_source_version():
    registry = registry_with_version()
    registry.add_assessment(assessment())
    registry.validate_rule_references("f1040-2025", "assessment-1")
    registry.add_artifact(artifact("another-artifact"))
    registry.add_version(version("other-version", "another-artifact"))
    with pytest.raises(ValueError, match="exact source version"):
        registry.validate_rule_references("other-version", "assessment-1")
