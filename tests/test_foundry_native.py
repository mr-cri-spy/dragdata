import csv
import json
from pathlib import Path

from dragdata.foundry_export import export
from dragdata.foundry_native import PLAN_FILENAME
from dragdata.foundry_preflight import validate_export


def read_rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_rows(path: Path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_dependency_binding_has_one_row_per_resolved_arc_endpoint_pair(tmp_path):
    export(tmp_path)
    links = read_rows(tmp_path / "links.csv")
    bindings = read_rows(tmp_path / "objects_DependencyBinding.csv")

    assert links
    assert len(bindings) == len(links)
    by_id = {row["version_id"]: row for row in bindings}
    assert len(by_id) == len(bindings)

    for link in links:
        binding = by_id[link["link_row_id"]]
        assert binding["link_version_id"] == link["link_version_id"]
        assert binding["source_object_type"] == link["source_object_type"]
        assert binding["source_version_id"] == link["source_version_id"]
        assert binding["target_object_type"] == link["target_object_type"]
        assert binding["target_version_id"] == link["target_version_id"]
        source_fk = f"source{link['source_object_type']}VersionId"
        target_fk = f"target{link['target_object_type']}VersionId"
        assert binding[source_fk] == link["source_version_id"]
        assert binding[target_fk] == link["target_version_id"]
        assert binding["valid_from"] == link["valid_from"]
        assert binding["system_recorded_at"] == link["system_recorded_at"]


def test_native_plan_expands_every_shorthand_endpoint_and_is_not_deployed(tmp_path):
    export(tmp_path)
    plan = json.loads((tmp_path / PLAN_FILENAME).read_text(encoding="utf-8"))
    pairs = plan["concreteLinkPairs"]

    assert plan["status"] == "LOCAL_PLAN_ONLY_NOT_DEPLOYED"
    assert plan["deployment"]["foundryTenantValidated"] is False
    assert plan["deployment"]["ontologyAsCodeGenerated"] is False
    assert pairs
    assert len({pair["apiName"] for pair in pairs}) == len(pairs)
    assert len({pair["projectionDataset"] for pair in pairs}) == len(pairs)
    assert plan["relationshipBacking"]["backingDataset"] == "objects_DependencyBinding"
    assert plan["relationshipBacking"]["sourceSideLinks"]
    assert plan["relationshipBacking"]["targetSideLinks"]
    for pair in pairs:
        assert "|" not in pair["sourceObjectType"]
        assert "|" not in pair["targetObjectType"]
        assert pair["sourceObjectType"] != "*"
        assert pair["targetObjectType"] != "*"
        assert pair["backingDataset"] == "objects_DependencyBinding"
        assert pair["backingObjectType"] == "DependencyBinding"
        assert pair["sourceForeignKey"] != "source_version_id"
        assert pair["targetForeignKey"] != "target_version_id"
        projection = tmp_path / pair["projectionDataset"]
        assert projection.is_file()
        rows = read_rows(projection)
        assert all(row["version_id"] == row["link_row_id"] for row in rows)
        assert all(
            row[pair["sourceForeignKey"]] == row["source_version_id"]
            and row[pair["targetForeignKey"]] == row["target_version_id"]
            for row in rows
        )


def test_preflight_blocks_dangling_dependency_binding_endpoint(tmp_path):
    export(tmp_path)
    path = tmp_path / "objects_DependencyBinding.csv"
    rows = read_rows(path)
    rows[0]["source_version_id"] = "missing-object-version"
    write_rows(path, rows)

    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(
        error["code"] in {
            "dependency_binding_link_mismatch",
            "dependency_binding_dangling_endpoint",
        }
        for error in report["errors"]
    )


def test_preflight_blocks_missing_native_link_backing_dataset(tmp_path):
    export(tmp_path)
    plan = json.loads((tmp_path / PLAN_FILENAME).read_text(encoding="utf-8"))
    target = tmp_path / plan["concreteLinkPairs"][0]["projectionDataset"]
    target.unlink()

    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(
        error["code"] == "missing_native_link_projection_dataset"
        for error in report["errors"]
    )


def test_preflight_reports_binding_counts_without_row_values(tmp_path):
    export(tmp_path)
    report = validate_export(tmp_path)

    assert report["status"] == "READY_FOR_REVIEW"
    assert report["counts"]["dependency_bindings"] == report["counts"]["link_rows"]
    assert report["counts"]["native_link_pairs"] > 0
    assert report["counts"]["native_link_projection_rows"] == report["counts"]["link_rows"]
    assert "SYNTHETIC-MFJ" not in str(report)


def test_preflight_blocks_dangling_endpoint_in_pair_backing_row(tmp_path):
    export(tmp_path)
    plan = json.loads((tmp_path / PLAN_FILENAME).read_text(encoding="utf-8"))
    populated_pair = next(
        (
            pair for pair in plan["concreteLinkPairs"]
            if read_rows(tmp_path / pair["projectionDataset"])
        ),
        None,
    )
    assert populated_pair is not None
    path = tmp_path / populated_pair["projectionDataset"]
    rows = read_rows(path)
    rows[0]["source_version_id"] = "missing-object-version"
    write_rows(path, rows)

    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(
        error["code"] in {
            "native_link_projection_dangling_endpoint",
            "native_link_projection_endpoint_type_mismatch",
            "native_link_projection_endpoint_or_identity_mismatch",
        }
        for error in report["errors"]
    )


def test_preflight_blocks_malformed_native_pair_field_types(tmp_path):
    export(tmp_path)
    path = tmp_path / PLAN_FILENAME
    plan = json.loads(path.read_text(encoding="utf-8"))
    plan["concreteLinkPairs"][0]["projectionDataset"] = []
    path.write_text(json.dumps(plan), encoding="utf-8")

    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(error["code"] == "native_link_pair_invalid" for error in report["errors"])


def test_preflight_blocks_native_pair_foreign_key_and_cardinality_changes(tmp_path):
    export(tmp_path)
    path = tmp_path / PLAN_FILENAME
    original = json.loads(path.read_text(encoding="utf-8"))

    plan = json.loads(json.dumps(original))
    plan["concreteLinkPairs"][0]["sourceForeignKey"] = "target_version_id"
    path.write_text(json.dumps(plan), encoding="utf-8")
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(error["code"] == "native_link_pair_expansion_mismatch" for error in report["errors"])

    plan = json.loads(json.dumps(original))
    plan["concreteLinkPairs"][0]["cardinality"] = "ONE_TO_ONE"
    path.write_text(json.dumps(plan), encoding="utf-8")
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(error["code"] == "native_link_pair_expansion_mismatch" for error in report["errors"])


def test_wildcard_manifest_link_rejects_dependency_binding_endpoint(tmp_path):
    import csv

    export(tmp_path)
    path = tmp_path / "links.csv"
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    target = next(row for row in rows if row["link_type"] == "VALID_FOR")
    binding_rows = read_rows(tmp_path / "objects_DependencyBinding.csv")
    target["source_version_id"] = binding_rows[0]["version_id"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)

    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(error["code"] == "link_source_type_mismatch" for error in report["errors"])


def test_lower_camel_normalizes_separators_and_pascal_case():
    from dragdata.foundry_native import _lower_camel

    assert _lower_camel("CONTAINS_FIELD") == "containsField"
    assert _lower_camel("sourceTaxDocumentTypeDependencyBinding") == "sourceTaxDocumentTypeDependencyBinding"
    assert _lower_camel("TaxDocumentType") == "taxDocumentType"
    assert _lower_camel("resolve-printed_line") == "resolvePrintedLine"


def test_native_plan_uses_conventional_side_link_api_names(tmp_path):
    export(tmp_path)
    plan = json.loads((tmp_path / PLAN_FILENAME).read_text(encoding="utf-8"))

    source_names = {
        side["apiName"]
        for side in plan["relationshipBacking"]["sourceSideLinks"]
    }
    target_names = {
        side["apiName"]
        for side in plan["relationshipBacking"]["targetSideLinks"]
    }
    assert "sourceTaxDocumentTypeDependencyBinding" in source_names
    assert "targetTaxYearDependencyBinding" in target_names
    assert all(name[0].islower() for name in source_names | target_names)
    assert all(not name.islower() for name in source_names | target_names)


def test_checked_in_native_projection_inventory_matches_the_plan():
    from pathlib import Path

    root = Path(__file__).parents[1] / "foundry" / "datasets"
    plan = json.loads((root / PLAN_FILENAME).read_text(encoding="utf-8"))
    expected = {
        pair["projectionDataset"]
        for pair in plan["concreteLinkPairs"]
    }
    actual = {
        path.relative_to(root).as_posix()
        for path in (root / "native_link_backings").glob("*.csv")
    }

    assert len(expected) == 34
    assert actual == expected

    for pair in plan["concreteLinkPairs"]:
        rows = read_rows(root / pair["projectionDataset"])
        assert all(row["version_id"] == row["link_row_id"] for row in rows)
        assert all(
            row[pair["sourceForeignKey"]] == row["source_version_id"]
            and row[pair["targetForeignKey"]] == row["target_version_id"]
            for row in rows
        )


def test_checked_in_native_plan_uses_lower_camel_side_link_names():
    from pathlib import Path

    root = Path(__file__).parents[1] / "foundry" / "datasets"
    plan = json.loads((root / PLAN_FILENAME).read_text(encoding="utf-8"))
    sides = [
        *plan["relationshipBacking"]["sourceSideLinks"],
        *plan["relationshipBacking"]["targetSideLinks"],
    ]

    assert len(plan["relationshipBacking"]["sourceSideLinks"]) == 16
    assert len(plan["relationshipBacking"]["targetSideLinks"]) == 8
    assert all(side["apiName"][0].islower() for side in sides)
    assert all(any(ch.isupper() for ch in side["apiName"][1:]) for side in sides)
