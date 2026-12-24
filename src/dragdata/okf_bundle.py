"""DataGram knowledge bundle 0.3: portable, deterministic JSON interchange for DragData.

Historically called the "OKF bundle". It is not Google's Open Knowledge Format (Markdown with
YAML front matter); that format is produced by ``dragdata.datagram.semantic_export.okf_bundle``.
The format identifier ``org.dragdata.okf-bundle`` and the module name are kept for compatibility.

The bundle is a transport format, not a replacement for the RDF/OWL ontology,
source documents, hybrid retrieval, or the deterministic calculation engine.
Only metadata and graph knowledge are serialized; source-document bytes are not.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any

from .temporal_kg import (
    EdgeVersion,
    NodeVersion,
    Provenance,
    Temporal,
    TemporalKnowledgeGraph,
)

FORMAT_ID = "org.dragdata.okf-bundle"
FORMAT_VERSION = "0.3.0"
_HASH_ALGORITHM = "sha256"


class BundleValidationError(ValueError):
    """Raised when a portable knowledge bundle is malformed or fails integrity checks."""


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise BundleValidationError(f"Bundle contains a non-JSON value: {exc}") from exc


def _thaw(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _thaw(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_thaw(v) for v in value), key=lambda item: _canonical(item))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _temporal(value: Temporal) -> dict[str, Any]:
    return {
        "valid_from": value.valid_from.isoformat(),
        "valid_to": value.valid_to.isoformat() if value.valid_to else None,
        "system_recorded_at": value.system_recorded_at.isoformat(),
        "superseded_at": value.superseded_at.isoformat() if value.superseded_at else None,
    }


def _provenance(value: Provenance) -> dict[str, Any]:
    return {
        "source_reference": value.source_reference,
        "source_title": value.source_title,
        "source_publication_date": value.source_publication_date,
        "jurisdiction": value.jurisdiction,
        "confidence": value.confidence,
        "verification_status": value.verification_status,
        "note": value.note,
    }


def _node(value: NodeVersion) -> dict[str, Any]:
    return {
        "node_id": value.node_id,
        "version_id": value.version_id,
        "kind": value.kind,
        "label": value.label,
        "tax_year": value.tax_year,
        "temporal": _temporal(value.temporal),
        "provenance": _provenance(value.provenance),
        "properties": _thaw(value.properties),
    }


def _edge(value: EdgeVersion) -> dict[str, Any]:
    return {
        "edge_id": value.edge_id,
        "version_id": value.version_id,
        "source": value.source,
        "target": value.target,
        "relationship": value.relationship,
        "tax_year": value.tax_year,
        "rule_version": value.rule_version,
        "temporal": _temporal(value.temporal),
        "provenance": _provenance(value.provenance),
        "conditional": value.conditional,
        "condition": value.condition,
        "properties": _thaw(value.properties),
    }


def _content(bundle: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in bundle.items() if key != "integrity"}


def build_bundle(
    kg: TemporalKnowledgeGraph,
    bundle_id: str = "dragdata-knowledge",
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Create an immutable-by-convention interchange document from the temporal KG."""
    if not bundle_id or not bundle_id.strip():
        raise BundleValidationError("bundle_id must be a non-empty string")
    created = created_at or datetime.now().astimezone()
    document: dict[str, Any] = {
        "format": FORMAT_ID,
        "version": FORMAT_VERSION,
        "manifest": {
            "bundle_id": bundle_id,
            "created_at": created.isoformat(),
            "jurisdiction": "US-federal",
            "tax_years": sorted({n.tax_year for n in kg.nodes if n.tax_year is not None}),
            "record_counts": {"nodes": len(kg.nodes), "edges": len(kg.edges)},
            "source_documents_included": False,
            "description": "DragData temporal tax knowledge metadata; source bytes are external.",
        },
        "nodes": [_node(n) for n in sorted(kg.nodes, key=lambda item: item.version_id)],
        "edges": [_edge(e) for e in sorted(kg.edges, key=lambda item: item.version_id)],
    }
    document["integrity"] = {
        "algorithm": _HASH_ALGORITHM,
        "content_sha256": hashlib.sha256(_canonical(document)).hexdigest(),
    }
    validate_bundle(document)
    return document


def validate_bundle(bundle: dict[str, Any]) -> None:
    """Validate format, temporal/provenance fields, references, uniqueness and digest."""
    if not isinstance(bundle, dict) or bundle.get("format") != FORMAT_ID:
        raise BundleValidationError("Unsupported or missing bundle format")
    if bundle.get("version") != FORMAT_VERSION:
        raise BundleValidationError(f"Unsupported bundle version: {bundle.get('version')!r}")
    manifest = bundle.get("manifest")
    nodes, edges = bundle.get("nodes"), bundle.get("edges")
    if not isinstance(manifest, dict) or not isinstance(nodes, list) or not isinstance(edges, list):
        raise BundleValidationError("manifest, nodes and edges are required")
    if not isinstance(manifest.get("bundle_id"), str) or not manifest["bundle_id"].strip():
        raise BundleValidationError("manifest.bundle_id is required")
    try:
        datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise BundleValidationError("manifest.created_at must be an ISO-8601 timestamp") from exc
    counts = manifest.get("record_counts", {})
    if counts != {"nodes": len(nodes), "edges": len(edges)}:
        raise BundleValidationError("manifest.record_counts does not match the records")

    logical_ids: set[str] = set()
    version_ids: set[str] = set()
    for item in nodes:
        if not isinstance(item, dict):
            raise BundleValidationError("Each node must be an object")
        _validate_common(item, "node")
        for field in ("node_id", "version_id", "kind", "label"):
            if not isinstance(item.get(field), str) or not item[field]:
                raise BundleValidationError(f"Node {field} is required")
        if item["version_id"] in version_ids:
            raise BundleValidationError(f"Duplicate version id: {item['version_id']}")
        version_ids.add(item["version_id"])
        logical_ids.add(item["node_id"])
        if item.get("tax_year") is not None and (
            isinstance(item["tax_year"], bool) or not isinstance(item["tax_year"], int)
        ):
            raise BundleValidationError("Node tax_year must be an integer or null")
        if not isinstance(item.get("properties", {}), dict):
            raise BundleValidationError("Node properties must be an object")

    edge_version_ids: set[str] = set()
    for item in edges:
        if not isinstance(item, dict):
            raise BundleValidationError("Each edge must be an object")
        _validate_common(item, "edge")
        for field in ("edge_id", "version_id", "source", "target", "relationship"):
            if not isinstance(item.get(field), str) or not item[field]:
                raise BundleValidationError(f"Edge {field} is required")
        if item["version_id"] in version_ids or item["version_id"] in edge_version_ids:
            raise BundleValidationError(f"Duplicate version id: {item['version_id']}")
        edge_version_ids.add(item["version_id"])
        if item["source"] not in logical_ids or item["target"] not in logical_ids:
            raise BundleValidationError(f"Edge {item['version_id']} has an unresolved endpoint")
        if item.get("tax_year") is not None and (
            isinstance(item["tax_year"], bool) or not isinstance(item["tax_year"], int)
        ):
            raise BundleValidationError("Edge tax_year must be an integer or null")
        if not isinstance(item.get("conditional", False), bool):
            raise BundleValidationError("Edge conditional must be boolean")
        if not isinstance(item.get("properties", {}), dict):
            raise BundleValidationError("Edge properties must be an object")

    years = sorted({n.get("tax_year") for n in nodes if n.get("tax_year") is not None})
    if manifest.get("tax_years") != years:
        raise BundleValidationError("manifest.tax_years does not match node records")

    integrity = bundle.get("integrity", {})
    if integrity.get("algorithm") != _HASH_ALGORITHM:
        raise BundleValidationError("Unsupported integrity algorithm")
    expected = hashlib.sha256(_canonical(_content(bundle))).hexdigest()
    if integrity.get("content_sha256") != expected:
        raise BundleValidationError("Bundle content digest mismatch")


def _validate_common(item: dict[str, Any], label: str) -> None:
    temporal = item.get("temporal")
    provenance = item.get("provenance")
    if not isinstance(temporal, dict) or not isinstance(provenance, dict):
        raise BundleValidationError(f"{label} temporal and provenance objects are required")
    try:
        valid_from = date.fromisoformat(temporal["valid_from"])
        valid_to = date.fromisoformat(temporal["valid_to"]) if temporal.get("valid_to") else None
        recorded_at = datetime.fromisoformat(temporal["system_recorded_at"].replace("Z", "+00:00"))
        superseded_at = (
            datetime.fromisoformat(temporal["superseded_at"].replace("Z", "+00:00"))
            if temporal.get("superseded_at") else None
        )
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise BundleValidationError(f"{label} has invalid temporal values") from exc
    if valid_to is not None and valid_to < valid_from:
        raise BundleValidationError(f"{label} valid_to predates valid_from")
    if superseded_at is not None:
        if recorded_at.tzinfo is None or superseded_at.tzinfo is None:
            raise BundleValidationError(f"{label} system timestamps must include a timezone")
        if superseded_at < recorded_at:
            raise BundleValidationError(f"{label} superseded_at predates system_recorded_at")
    if not isinstance(provenance.get("source_reference"), str) or not isinstance(
        provenance.get("verification_status"), str
    ):
        raise BundleValidationError(f"{label} provenance reference and status are required")
    confidence = provenance.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        raise BundleValidationError(f"{label} provenance confidence must be between 0 and 1")


def serialize_bundle(bundle: dict[str, Any]) -> bytes:
    """Return canonical UTF-8 JSON bytes suitable for hashing, signing or transport."""
    validate_bundle(bundle)
    return _canonical(bundle) + b"\n"


def load_bundle(payload: bytes | str) -> dict[str, Any]:
    """Parse and verify a JSON bundle before returning it to a caller."""
    try:
        bundle = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        raise BundleValidationError("Bundle must be valid UTF-8 JSON") from exc
    validate_bundle(bundle)
    return bundle


def to_knowledge_graph(bundle: dict[str, Any]) -> TemporalKnowledgeGraph:
    """Import a verified bundle into the existing in-memory bitemporal graph model."""
    validate_bundle(bundle)
    kg = TemporalKnowledgeGraph()
    for item in bundle["nodes"]:
        t, p = item["temporal"], item["provenance"]
        kg.add_node(NodeVersion(
            node_id=item["node_id"], version_id=item["version_id"], kind=item["kind"],
            label=item["label"], tax_year=item.get("tax_year"),
            temporal=Temporal(
                date.fromisoformat(t["valid_from"]),
                date.fromisoformat(t["valid_to"]) if t.get("valid_to") else None,
                datetime.fromisoformat(t["system_recorded_at"].replace("Z", "+00:00")),
                datetime.fromisoformat(t["superseded_at"].replace("Z", "+00:00"))
                if t.get("superseded_at") else None,
            ),
            provenance=Provenance(**p), properties=item.get("properties", {}),
        ))
    for item in bundle["edges"]:
        t, p = item["temporal"], item["provenance"]
        kg.add_edge(EdgeVersion(
            edge_id=item["edge_id"], version_id=item["version_id"], source=item["source"],
            target=item["target"], relationship=item["relationship"],
            tax_year=item.get("tax_year"), rule_version=item.get("rule_version"),
            temporal=Temporal(
                date.fromisoformat(t["valid_from"]),
                date.fromisoformat(t["valid_to"]) if t.get("valid_to") else None,
                datetime.fromisoformat(t["system_recorded_at"].replace("Z", "+00:00")),
                datetime.fromisoformat(t["superseded_at"].replace("Z", "+00:00"))
                if t.get("superseded_at") else None,
            ),
            provenance=Provenance(**p), conditional=item.get("conditional", False),
            condition=item.get("condition", ""), properties=item.get("properties", {}),
        ))
    return kg
