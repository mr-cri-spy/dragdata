import csv
from pathlib import Path

from dragdata.foundry_export import export
from dragdata.foundry_preflight import validate_export


EXPECTED_SUPPLEMENTAL = {
    "TaxCase": 2,
    "SourceDocument": 12,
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
    assert len(source_rows) == 12


def test_supplemental_datasets_rebuild_deterministically(tmp_path):
    export(tmp_path)
    paths = [tmp_path / f"objects_{name}.csv" for name in EXPECTED_SUPPLEMENTAL]
    before = {path.name: path.read_text(encoding="utf-8") for path in paths}

    export(tmp_path)
    after = {path.name: path.read_text(encoding="utf-8") for path in paths}

    assert before == after


def test_preflight_blocks_empty_backing_dataset(tmp_path):
    export(tmp_path)
    (tmp_path / "objects_TaxCase.csv").write_text(
        "version_id,logical_id,label,tax_year,valid_from,valid_to,system_recorded_at,superseded_at,verification_status\\n",
        encoding="utf-8",
    )
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(e["code"] == "empty_backing_dataset" for e in report["errors"])


def test_preflight_blocks_duplicate_primary_keys(tmp_path):
    export(tmp_path)
    path = tmp_path / "objects_TaxCase.csv"
    rows = read_rows(path)
    rows.append(dict(rows[0]))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(e["code"] == "duplicate_primary_key" for e in report["errors"])


def test_preflight_blocks_invalid_verification_status(tmp_path):
    export(tmp_path)
    path = tmp_path / "objects_TaxCase.csv"
    rows = read_rows(path)
    rows[0]["verification_status"] = "approved_without_evidence"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(e["code"] == "invalid_verification_status" for e in report["errors"])


def test_preflight_blocks_dangling_link_endpoint(tmp_path):
    export(tmp_path)
    path = tmp_path / "links.csv"
    rows = read_rows(path)
    assert rows
    rows[0]["source_version_id"] = "missing-object-version"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(e["code"] == "dangling_source_endpoint" for e in report["errors"])
