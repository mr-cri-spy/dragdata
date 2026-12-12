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
        "version_id,logical_id,label,tax_year,valid_from,valid_to,system_recorded_at,superseded_at,verification_status\n",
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

 
def test_preflight_blocks_missing_verification_status_column(tmp_path):
    export(tmp_path)
    path = tmp_path / "objects_TaxCase.csv"
    rows = read_rows(path)
    headers = [header for header in rows[0] if header != "verification_status"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows([{key: value for key, value in row.items() if key in headers} for row in rows])
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(
        e["code"] == "missing_required_columns" and "verification_status" in e["columns"]
        for e in report["errors"]
    )


def test_preflight_blocks_missing_status_vocabulary(tmp_path):
    import json
    export(tmp_path)
    ontology_path = tmp_path / "ontology.json"
    ontology = json.loads(ontology_path.read_text(encoding="utf-8"))
    tax_case = next(obj for obj in ontology["objectTypes"] if obj["apiName"] == "TaxCase")
    status = next(prop for prop in tax_case["properties"] if prop["apiName"] == "verification_status")
    status["description"] = ""
    ontology_path.write_text(json.dumps(ontology), encoding="utf-8")
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    assert any(
        e["code"] == "missing_verification_status_vocabulary" and e["object_type"] == "TaxCase"
        for e in report["errors"]
    )
    assert any(
        e["code"] == "invalid_verification_status" and e["object_type"] == "TaxCase"
        for e in report["errors"]
    )


def test_checked_in_generated_object_datasets_match_exporter(tmp_path):
    """Catch stale checked-in CSVs by comparing exporter output, not just row counts."""
    import difflib

    export(tmp_path)
    checked_in = Path(__file__).parents[1] / "foundry" / "datasets"
    generated_names = sorted(p.name for p in tmp_path.glob("objects_*.csv"))
    checked_in_names = sorted(p.name for p in checked_in.glob("objects_*.csv"))

    assert generated_names == checked_in_names, (
        f"Generated/checked-in object dataset inventory differs: "
        f"generated_only={sorted(set(generated_names) - set(checked_in_names))}, "
        f"checked_in_only={sorted(set(checked_in_names) - set(generated_names))}"
    )

    mismatches = []
    for name in generated_names:
        # CalculationRun contains a fresh system-time execution instant on each export.
        if name == "objects_CalculationRun.csv":
            continue
        expected = (tmp_path / name).read_text(encoding="utf-8").splitlines()
        actual = (checked_in / name).read_text(encoding="utf-8").splitlines()
        if expected != actual:
            diff = list(difflib.unified_diff(
                actual, expected, fromfile=f"checked-in/{name}", tofile=f"exported/{name}",
                lineterm="", n=1,
            ))
            mismatches.append("\\n".join(diff[:45]))

    assert not mismatches, "Checked-in object datasets are stale:\\n" + "\\n...\\n".join(mismatches)




def test_synthetic_exports_never_claim_private_reconciliation(tmp_path):
    """Synthetic demo runs must not inherit private-sample trust labels."""
    export(tmp_path)

    raw_runs = read_rows(tmp_path / "calculation_runs_synthetic.csv")
    assert raw_runs
    assert all(row["verification_status"] == "illustrative_synthetic" for row in raw_runs)

    checked_in_runs = read_rows(Path(__file__).parents[1] / "foundry" / "datasets" / "calculation_runs_synthetic.csv")
    assert checked_in_runs
    assert all(row["verification_status"] == "illustrative_synthetic" for row in checked_in_runs)

    for path in [*tmp_path.glob("objects_*.csv"), tmp_path / "links.csv"]:
        content = path.read_text(encoding="utf-8")
        assert "private_reconciled" not in content, path.name

    report = validate_export(tmp_path)
    assert report["status"] == "READY_FOR_REVIEW"
