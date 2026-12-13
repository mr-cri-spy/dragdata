from datetime import UTC, datetime

import pytest

from dragdata.okf_bundle import (
    BundleValidationError,
    build_bundle,
    load_bundle,
    serialize_bundle,
    to_knowledge_graph,
    validate_bundle,
)
from dragdata.tax_catalog import RECORDED, build_catalog


def test_okf_bundle_round_trip_preserves_temporal_graph():
    original, _ = build_catalog()
    bundle = build_bundle(
        original, bundle_id="synthetic-tax-catalogue",
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
    )
    restored = to_knowledge_graph(load_bundle(serialize_bundle(bundle)))

    assert len(restored.nodes) == len(original.nodes)
    assert len(restored.edges) == len(original.edges)
    assert restored.snapshot(2025, RECORDED).nodes["param:salt-limit"]["parameter_value"] == 40000
    assert restored.snapshot(2024, RECORDED).nodes["param:salt-limit"]["parameter_value"] == 10000
    assert restored.node_history("param:salt-limit") == original.node_history("param:salt-limit")


def test_okf_serialization_is_deterministic():
    kg, _ = build_catalog()
    instant = datetime(2026, 12, 14, tzinfo=UTC)
    first = serialize_bundle(build_bundle(kg, "same-id", instant))
    second = serialize_bundle(build_bundle(kg, "same-id", instant))
    assert first == second


def test_okf_digest_detects_content_tampering():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, "tamper-test", datetime(2026, 12, 14, tzinfo=UTC))
    bundle["nodes"][0]["label"] = "tampered"
    with pytest.raises(BundleValidationError, match="digest"):
        validate_bundle(bundle)


def test_okf_rejects_unresolved_edge_endpoints():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, "endpoint-test", datetime(2026, 12, 14, tzinfo=UTC))
    bundle["edges"][0]["source"] = "missing-node"
    # Recompute the digest so this tests graph integrity rather than checksum handling.
    import hashlib
    from dragdata.okf_bundle import _canonical

    bundle.pop("integrity")
    bundle["integrity"] = {
        "algorithm": "sha256",
        "content_sha256": hashlib.sha256(_canonical(bundle)).hexdigest(),
    }
    with pytest.raises(BundleValidationError, match="unresolved endpoint"):
        validate_bundle(bundle)


def test_okf_rejects_unsupported_versions_and_invalid_json():
    with pytest.raises(BundleValidationError, match="valid UTF-8 JSON"):
        load_bundle("{not-json")
    kg, _ = build_catalog()
    bundle = build_bundle(kg, "version-test", datetime(2026, 12, 14, tzinfo=UTC))
    bundle["version"] = "99.0"
    with pytest.raises(BundleValidationError, match="Unsupported bundle version"):
        validate_bundle(bundle)



def test_okf_rejects_invalid_temporal_ordering():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, "temporal-order-test", datetime(2026, 12, 14, tzinfo=UTC))
    bundle["nodes"][0]["temporal"]["valid_to"] = "1900-01-01"
    import hashlib
    from dragdata.okf_bundle import _canonical

    bundle.pop("integrity")
    bundle["integrity"] = {
        "algorithm": "sha256",
        "content_sha256": hashlib.sha256(_canonical(bundle)).hexdigest(),
    }
    with pytest.raises(BundleValidationError, match="valid_to predates"):
        validate_bundle(bundle)



def test_okf_rejects_boolean_node_tax_year():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, "boolean-year-test", datetime(2026, 12, 14, tzinfo=UTC))
    bundle["nodes"][0]["tax_year"] = True
    import hashlib
    from dragdata.okf_bundle import _canonical

    bundle.pop("integrity")
    bundle["integrity"] = {
        "algorithm": "sha256",
        "content_sha256": hashlib.sha256(_canonical(bundle)).hexdigest(),
    }
    with pytest.raises(BundleValidationError, match="Node tax_year"):
        validate_bundle(bundle)
