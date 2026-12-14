import json
from pathlib import Path

from dragdata.foundry_export import LINK_TYPES, OBJECT_TYPES
from dragdata.temporal_rdf import _DOMAIN_CLASS_BY_KIND
from dragdata.tax_catalog import build_catalog


ONTOLOGY_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "dragdata"
    / "foundry"
    / "ontology.json"
)

CROSSWALK_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "dragdata"
    / "mappings"
    / "ontology-crosswalk-v0.1.json"
)


def _crosswalk():
    return json.loads(CROSSWALK_PATH.read_text(encoding="utf-8"))


def test_every_runtime_node_kind_has_explicit_crosswalk_entry():
    crosswalk = _crosswalk()
    mapped = {item["runtime_kind"] for item in crosswalk["node_kinds"]}
    assert mapped == set(OBJECT_TYPES)
    actual = {node.kind for node in build_catalog()[0].nodes}
    assert actual == set(OBJECT_TYPES)


def test_every_runtime_relationship_has_explicit_crosswalk_entry():
    crosswalk = _crosswalk()
    mapped = {
        item["runtime_relationship"]
        for item in crosswalk["relationships"]
        if item["runtime_relationship"] is not None
    }
    assert mapped == set(LINK_TYPES)


def test_foundry_object_and_link_identifiers_exist_in_ontology_spec():
    crosswalk = _crosswalk()
    spec = json.loads(ONTOLOGY_PATH.read_text(encoding="utf-8"))
    object_names = {item["apiName"] for item in spec["objectTypes"]}
    link_names = {item["apiName"] for item in spec["linkTypes"]}
    mapped_objects = {
        item["foundry_object_type"] for item in crosswalk["node_kinds"]
    } | {
        item["foundry_object_type"]
        for item in crosswalk["foundry_specification_objects"]
    }
    mapped_links = {
        item["foundry_link_type"]
        for item in crosswalk["relationships"]
        if item["foundry_link_type"] is not None
    }
    assert mapped_objects <= object_names
    assert mapped_links <= link_names


def test_temporal_and_provenance_fields_have_cross_representation_mapping():
    crosswalk = _crosswalk()
    temporal = {item["semantic_field"] for item in crosswalk["temporal_fields"]}
    provenance = {item["semantic_field"] for item in crosswalk["provenance_fields"]}
    assert temporal == {
        "valid_from", "valid_to", "system_recorded_at", "superseded_at"
    }
    assert provenance == {
        "source_reference", "source_title", "source_publication_date",
        "jurisdiction", "confidence", "verification_status", "note"
    }
    assert all(item.get("okf") and item.get("runtime") for item in crosswalk["temporal_fields"])
    assert all(item.get("okf") and item.get("runtime") for item in crosswalk["provenance_fields"])


def test_crosswalk_does_not_claim_specification_only_types_are_runtime_kinds():
    crosswalk = _crosswalk()
    runtime_kinds = {item["runtime_kind"] for item in crosswalk["node_kinds"]}
    spec_only = {
        item["foundry_object_type"]
        for item in crosswalk["foundry_specification_objects"]
        if item["status"] == "foundry_specification_only"
    }
    assert "TaxCase" not in runtime_kinds
    assert "TaxDocumentType" not in runtime_kinds
    assert "ReconciliationResult" not in runtime_kinds
    assert spec_only == {"TaxCase", "TaxDocumentType", "TaxForm", "Dependency", "ReconciliationResult"}


def test_owl_domain_class_projection_matches_crosswalk_and_vocabulary():
    crosswalk = _crosswalk()
    projection = {
        item["runtime_kind"]: item["owl_class"]
        for item in crosswalk["node_kinds"]
    }
    assert projection == _DOMAIN_CLASS_BY_KIND

    owl_path = Path(__file__).resolve().parents[1] / "ontology" / "tax-core.ttl"
    owl_text = owl_path.read_text(encoding="utf-8")
    for class_name in projection.values():
        assert f"tax:{class_name} a owl:Class" in owl_text
