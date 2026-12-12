from dragdata.foundry_export import export
from dragdata.foundry_preflight import validate_export


def test_preflight_blocks_incomplete_ontology_backing_datasets(tmp_path):
    export(tmp_path)
    report = validate_export(tmp_path)

    assert report["status"] == "READY_FOR_REVIEW"
    assert not any(error["code"] == "missing_backing_dataset" for error in report["errors"])
    assert not any(error["code"] == "missing_required_columns" for error in report["errors"])
    assert report["counts"]["object_types_declared"] == 16
    assert report["counts"]["object_datasets_present"] == 16


def test_preflight_detects_missing_links_dataset(tmp_path):
    export(tmp_path)
    (tmp_path / "links.csv").unlink()

    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(error["code"] == "missing_link_dataset" for error in report["errors"])


def test_preflight_report_does_not_expose_dataset_values(tmp_path):
    export(tmp_path)
    report = validate_export(tmp_path)
    serialized = str(report)
    assert "SYNTHETIC-MFJ" not in serialized
    assert "param:salt-limit" not in serialized
