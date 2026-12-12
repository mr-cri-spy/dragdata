import csv
from pathlib import Path

from dragdata.foundry_export import export
from dragdata.foundry_preflight import validate_export


EXPECTED_SUPPLEMENTAL = {
    "TaxCase": 2,
    "SourceDocument": 8,
    "TaxDocumentType": 5,
    "TaxForm": 8,
    "TaxConcept": 7,
    "TaxRule": 3,
    "ReconciliationResult": 2,
}


def read_rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_export_emits_every_declared_object_dataset(tmp_path):
    counts = export(tmp_path)
    report = validate_export(tmp_path)

    assert report["counts"]["object_types_declared"] == 16
    assert report["counts"]["object_datasets_present"] == 16
    assert report["status"] == "READY_FOR_REVIEW"
    for object_type, expected_rows in EXPECTED_SUPPLEMENTAL.items():
        rows = read_rows(tmp_path / f"objects_{object_type}.csv")
        assert len(rows) == expected_rows
        assert counts[f"objects_{object_type}"] == expected_rows


def test_calculation_run_valid_time_is_derived_from_tax_year(tmp_path):
    export(tmp_path)
    rows = read_rows(tmp_path / "objects_CalculationRun.csv")

    assert rows
    for row in rows:
        year = int(row["tax_year"])
        assert row["valid_from"] == f"{year}-01-01"
        assert row["valid_to"] == f"{year}-12-31"
        assert row["superseded_at"] == ""
        assert row["system_recorded_at"]
        assert row["system_recorded_at"] != row["valid_from"]


def test_supplemental_seed_rows_are_synthetic_or_public(tmp_path):
    export(tmp_path)
    case_rows = read_rows(tmp_path / "objects_TaxCase.csv")
    recon_rows = read_rows(tmp_path / "objects_ReconciliationResult.csv")
    source_rows = read_rows(tmp_path / "objects_SourceDocument.csv")

    assert all(row["data_classification"] == "SYNTHETIC_ONLY" for row in case_rows)
    assert all(row["status"] == "NOT_RUN" for row in recon_rows)
    assert all(row["verification_status"] == "not_evaluated" for row in recon_rows)
    assert all(row["contains_taxpayer_data"] == "False" for row in source_rows)


def test_supplemental_datasets_rebuild_deterministically(tmp_path):
    export(tmp_path)
    paths = [tmp_path / f"objects_{name}.csv" for name in EXPECTED_SUPPLEMENTAL]
    before = {path.name: path.read_text(encoding="utf-8") for path in paths}

    export(tmp_path)
    after = {path.name: path.read_text(encoding="utf-8") for path in paths}

    assert before == after
