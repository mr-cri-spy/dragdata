"""Fail-closed validation of the generated Foundry export.

This validates repository artifacts before any upload. It does not connect to
Foundry or deploy anything. A BLOCKED report means the ontology must not be
imported until its backing datasets and required schema are complete.

    python -m dragdata.foundry_preflight --dir foundry/datasets
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

TEMPORAL_COLUMNS = {"valid_from", "valid_to", "system_recorded_at", "superseded_at"}
REQUIRED_TEMPORAL_VALUES = {"valid_from", "system_recorded_at"}
LINK_COLUMNS = {
    "link_row_id", "link_version_id", "link_logical_id", "link_type",
    "source_version_id", "target_version_id", "valid_from", "valid_to",
    "system_recorded_at", "superseded_at", "verification_status",
}


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def _date(value: str) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value[:10])


def validate_export(out_dir: Path) -> dict[str, Any]:
    """Return a sanitized preflight report; never echo row values."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    object_keys: dict[str, set[str]] = {}
    declared = 0
    present = 0
    row_counts: dict[str, int] = {}

    ontology_path = out_dir / "ontology.json"
    if not ontology_path.is_file():
        return {
            "status": "BLOCKED",
            "errors": [{"code": "missing_ontology", "path": "ontology.json"}],
            "warnings": [],
            "counts": {"object_types_declared": 0, "object_datasets_present": 0},
        }

    spec = json.loads(ontology_path.read_text(encoding="utf-8"))
    object_types = spec.get("objectTypes", [])
    declared = len(object_types)

    for obj in object_types:
        api_name = obj.get("apiName", "")
        dataset = obj.get("backingDataset", "")
        path = out_dir / f"{dataset}.csv"
        if not api_name or not dataset:
            errors.append({"code": "invalid_object_declaration", "object_type": api_name or None})
            continue
        if not path.is_file():
            errors.append({
                "code": "missing_backing_dataset",
                "object_type": api_name,
                "dataset": path.name,
            })
            object_keys[api_name] = set()
            continue

        present += 1
        headers, rows = _read_csv(path)
        row_counts[api_name] = len(rows)
        required = {obj.get("primaryKey", ""), obj.get("titleProperty", ""), "verification_status"} | TEMPORAL_COLUMNS
        required.discard("")
        missing = sorted(required - set(headers))
        if missing:
            errors.append({
                "code": "missing_required_columns",
                "object_type": api_name,
                "dataset": path.name,
                "columns": missing,
            })

        primary_key = obj.get("primaryKey", "")
        values = [row.get(primary_key, "") for row in rows]
        nonempty = [value for value in values if value]
        duplicates = sorted(value for value, count in Counter(nonempty).items() if count > 1)
        if duplicates:
            errors.append({
                "code": "duplicate_primary_key",
                "object_type": api_name,
                "dataset": path.name,
                "duplicate_count": len(duplicates),
            })
        object_keys[api_name] = set(nonempty)
        if not rows:
            errors.append({
                "code": "empty_backing_dataset",
                "object_type": api_name,
                "dataset": path.name,
            })

        status_property: dict[str, Any] = next(
            (item for item in obj.get("properties", [])
             if item.get("apiName") == "verification_status"),
            {},
        )
        allowed_statuses = {
            value.strip()
            for value in status_property.get("description", "").split("|")
            if value.strip()
        }
        if not allowed_statuses:
            errors.append({"code": "missing_verification_status_vocabulary", "object_type": api_name,
                           "dataset": path.name})
        for row_number, row in enumerate(rows, start=2):
            if not row.get(primary_key, "").strip():
                errors.append({"code": "missing_primary_key", "object_type": api_name,
                               "dataset": path.name, "row": row_number})
            title_property = obj.get("titleProperty", "")
            if title_property and not row.get(title_property, "").strip():
                errors.append({"code": "missing_title", "object_type": api_name,
                               "dataset": path.name, "row": row_number})
            for column in REQUIRED_TEMPORAL_VALUES:
                if not row.get(column, "").strip():
                    errors.append({"code": "missing_temporal_value", "object_type": api_name,
                                   "dataset": path.name, "column": column, "row": row_number})
            status = row.get("verification_status", "").strip()
            if not status or not allowed_statuses or status not in allowed_statuses:
                errors.append({"code": "invalid_verification_status", "object_type": api_name,
                               "dataset": path.name, "row": row_number})
            start, end = row.get("valid_from", ""), row.get("valid_to", "")
            try:
                start_date, end_date = _date(start), _date(end)
            except ValueError:
                errors.append({
                    "code": "invalid_temporal_date",
                    "object_type": api_name,
                    "dataset": path.name,
                    "row": row_number,
                })
                continue
            if start_date and end_date and end_date < start_date:
                errors.append({
                    "code": "invalid_temporal_interval",
                    "object_type": api_name,
                    "dataset": path.name,
                    "row": row_number,
                })

    links_path = out_dir / "links.csv"
    link_rows_count = 0
    if not links_path.is_file():
        errors.append({"code": "missing_link_dataset", "dataset": "links.csv"})
    else:
        headers, links = _read_csv(links_path)
        link_rows_count = len(links)
        missing = sorted(LINK_COLUMNS - set(headers))
        if missing:
            errors.append({
                "code": "missing_link_columns",
                "dataset": "links.csv",
                "columns": missing,
            })
        link_ids = [row.get("link_row_id", "") for row in links if row.get("link_row_id")]
        if len(link_ids) != len(set(link_ids)):
            errors.append({"code": "duplicate_link_row_id", "dataset": "links.csv"})
        allowed_links = {item.get("apiName") for item in spec.get("linkTypes", [])}
        for row_number, row in enumerate(links, start=2):
            if row.get("link_type") and row["link_type"] not in allowed_links:
                errors.append({
                    "code": "unknown_link_type",
                    "dataset": "links.csv",
                    "row": row_number,
                })
            source, target = row.get("source_version_id", ""), row.get("target_version_id", "")
            all_keys = set().union(*object_keys.values()) if object_keys else set()
            if source and source not in all_keys:
                errors.append({"code": "dangling_source_endpoint", "dataset": "links.csv", "row": row_number})
            if target and target not in all_keys:
                errors.append({"code": "dangling_target_endpoint", "dataset": "links.csv", "row": row_number})

    return {
        "status": "BLOCKED" if errors else "READY_FOR_REVIEW",
        "errors": errors,
        "warnings": warnings,
        "counts": {
            "object_types_declared": declared,
            "object_datasets_present": present,
            "object_rows": sum(row_counts.values()),
            "link_rows": link_rows_count,
        },
        "privacy": "No dataset row values are included in this report.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate Foundry export artifacts before upload.")
    parser.add_argument("--dir", type=Path, default=Path("foundry/datasets"))
    args = parser.parse_args()
    report = validate_export(args.dir)
    print(json.dumps(report, indent=2))
    if report["status"] == "BLOCKED":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
