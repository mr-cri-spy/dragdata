import csv

from dragdata.foundry_export import export
from dragdata.foundry_preflight import validate_export


def test_preflight_blocks_incomplete_ontology_backing_datasets(tmp_path):
    export(tmp_path)
    report = validate_export(tmp_path)

    assert report["status"] == "BLOCKED"
    missing = {
        error["dataset"]
        for error in report["errors"]
        if error["code"] == "missing_backing_dataset"
    }
    assert missing == {
        "objects_TaxCase.csv",
        "objects_SourceDocument.csv",
        "objects_TaxDocumentType.csv",
        "objects_TaxForm.csv",
        "objects_TaxConcept.csv",
        "objects_TaxRule.csv",
        "objects_ReconciliationResult.csv",
    }
    run_error = next(
        error for error in report["errors"]
        if error.get("object_type") == "CalculationRun"
        and error["code"] == "missing_required_columns"
    )
    assert {"valid_from", "valid_to", "superseded_at"} <= set(run_error["columns"])
    assert report["counts"]["object_types_declared"] == 16
    assert report["counts"]["object_datasets_present"] == 9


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
