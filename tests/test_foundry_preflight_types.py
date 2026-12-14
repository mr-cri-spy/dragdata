"""Typed columns, publication dates, system-time intervals and link direction in the preflight.

Each test corrupts one cell of a fresh synthetic export and checks that the fail-closed gate
reports it by code, dataset, column and row only, never the cell value.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from dragdata.foundry_export import export
from dragdata.foundry_preflight import validate_export

SENTINEL = "SENTINEL-VALUE-9f3c"
ROOT = Path(__file__).parents[1]


def _rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def _rewrite(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)


def _set_cell(path: Path, column: str, value: str, row: int = 0) -> None:
    fields, rows = _rows(path)
    rows[row][column] = value
    _rewrite(path, fields, rows)


def _codes(report: dict) -> set[str]:
    return {error["code"] for error in report["errors"]}


def test_clean_export_passes_the_stronger_checks(tmp_path):
    export(tmp_path)
    report = validate_export(tmp_path)
    assert report["status"] == "READY_FOR_REVIEW", report["errors"][:5]
    # Declared but not exported properties are warnings for the clean transform, not errors.
    assert {w["code"] for w in report["warnings"]} <= {"declared_property_not_in_dataset"}


@pytest.mark.parametrize(("dataset", "column"), [
    ("objects_TaxField.csv", "tax_year"),            # integer
    ("objects_Evidence.csv", "confidence"),          # double
    ("objects_RuleParameter.csv", "valid_from"),     # date
    ("objects_OutputField.csv", "system_recorded_at"),  # timestamp
])
def test_values_that_would_not_cast_to_the_declared_type_block_the_export(tmp_path, dataset, column):
    export(tmp_path)
    _set_cell(tmp_path / dataset, column, SENTINEL)
    report = validate_export(tmp_path)
    assert report["status"] == "BLOCKED"
    hits = [e for e in report["errors"] if e["code"] == "invalid_typed_value" and e["column"] == column]
    assert hits and hits[0]["dataset"] == dataset and hits[0]["row"] == 2
    assert SENTINEL not in json.dumps(report)


def test_a_timestamp_without_a_timezone_is_rejected(tmp_path):
    export(tmp_path)
    _set_cell(tmp_path / "objects_TaxRule.csv", "system_recorded_at", "2026-12-11T12:00:00")
    assert "invalid_typed_value" in _codes(validate_export(tmp_path))


@pytest.mark.parametrize("value", ["2025", "2024-12", "2024-12-16"])
def test_publication_dates_keep_the_precision_of_the_source(tmp_path, value):
    export(tmp_path)
    _set_cell(tmp_path / "objects_Calculation.csv", "source_publication_date", value)
    assert validate_export(tmp_path)["status"] == "READY_FOR_REVIEW"


@pytest.mark.parametrize("value", ["2025-13", "2024-02-30", "Dec 2024", "25"])
def test_malformed_publication_dates_block_the_export(tmp_path, value):
    export(tmp_path)
    _set_cell(tmp_path / "objects_Calculation.csv", "source_publication_date", value)
    assert "invalid_publication_date" in _codes(validate_export(tmp_path))


def test_a_version_superseded_before_it_was_recorded_is_rejected(tmp_path):
    export(tmp_path)
    path = tmp_path / "objects_RuleVersion.csv"
    fields, rows = _rows(path)
    rows[0]["superseded_at"] = rows[0]["system_recorded_at"]
    _rewrite(path, fields, rows)
    assert "invalid_system_interval" in _codes(validate_export(tmp_path))


def test_a_link_pointing_the_wrong_way_is_rejected(tmp_path):
    export(tmp_path)
    path = tmp_path / "links.csv"
    fields, rows = _rows(path)
    row = next(r for r in rows if r["link_type"] == "CALCULATED_BY")  # Calculation -> OutputField
    row["source_version_id"], row["target_version_id"] = row["target_version_id"], row["source_version_id"]
    _rewrite(path, fields, rows)
    codes = _codes(validate_export(tmp_path))
    assert {"link_source_type_mismatch", "link_target_type_mismatch"} <= codes


def test_publication_date_is_text_in_every_object_type_as_in_the_shacl_shape():
    spec = json.loads((ROOT / "src" / "dragdata" / "foundry" / "ontology.json").read_text(encoding="utf-8"))
    types = {prop["type"] for obj in spec["objectTypes"] for prop in obj["properties"]
             if prop["apiName"] == "source_publication_date"}
    assert types == {"string"}
    shapes = (ROOT / "src" / "dragdata" / "ontology" / "temporal-shapes.ttl").read_text(encoding="utf-8")
    assert "sh:path dd:sourcePublicationDate ; sh:maxCount 1 ; sh:datatype xsd:string" in shapes


@pytest.mark.parametrize("column", ["valid_from", "valid_to"])
def test_link_dates_must_be_complete_iso_dates(tmp_path, column):
    export(tmp_path)
    path = tmp_path / "links.csv"
    fields, rows = _rows(path)
    rows[0][column] = "2024-01-01garbage"
    _rewrite(path, fields, rows)
    assert "invalid_temporal_date" in _codes(validate_export(tmp_path))
