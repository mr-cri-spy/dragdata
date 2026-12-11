"""Local-only reconciliation for two W-2 to Form 1040 wage/withholding paths.

The command prints only PASS/REVIEW_REQUIRED and counts. It never prints
taxpayer values, names, source filenames or identifiers.
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pypdf import PdfReader

MAPPING_DIR = Path(__file__).parent / "mappings" / "2025"


def load_mapping(filename: str) -> dict[str, Any]:
    return json.loads((MAPPING_DIR / filename).read_text(encoding="utf-8"))


def _amount(value: Any) -> Decimal:
    cleaned = str(value).replace(",", "").replace("$", "").strip()
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError("Mapped field is not a numeric amount") from exc


def unique_amount_from_fields(fields: dict[str, Any], selector: dict[str, str]) -> Decimal:
    if "field_name" in selector:
        names = [selector["field_name"]]
    else:
        suffix = selector["field_name_suffix"]
        names = [name for name in fields if name.endswith(suffix)]

    values: set[Decimal] = set()
    for name in names:
        field = fields.get(name)
        if not isinstance(field, dict):
            continue
        raw = field.get("/V")
        if raw in (None, "", "/Off"):
            continue
        values.add(_amount(raw))

    if len(values) != 1:
        raise ValueError("Mapped field is missing or repeated copies conflict")
    return next(iter(values))


def read_pdf_amount(path: Path, selector: dict[str, str]) -> Decimal:
    fields = PdfReader(str(path), strict=False).get_fields() or {}
    return unique_amount_from_fields(fields, selector)


def reconcile_w2_to_1040(w2_paths: list[Path], form1040_path: Path) -> dict[str, Any]:
    w2_map = load_mapping("w2.json")
    form_map = load_mapping("form1040.json")
    checks: list[dict[str, Any]] = []

    for check_name, w2_field, form_field in [
        ("W-2 box 1 total -> Form 1040 line 1a", "box_1", "line_1a"),
        ("W-2 box 2 total -> Form 1040 line 25a", "box_2", "line_25a"),
    ]:
        try:
            source_total = sum(
                (read_pdf_amount(path, w2_map["fields"][w2_field]) for path in w2_paths),
                Decimal("0")
            )
            output_amount = read_pdf_amount(form1040_path, form_map["fields"][form_field])
            passed = source_total == output_amount
            checks.append({
                "check": check_name,
                "status": "PASS" if passed else "REVIEW_REQUIRED",
            })
        except (OSError, ValueError, KeyError):
            checks.append({
                "check": check_name,
                "status": "REVIEW_REQUIRED",
                "reason": "A mapped field was missing, unreadable or ambiguous.",
            })

    return {
        "tax_year": 2025,
        "mapping_versions": [w2_map["mapping_id"], form_map["mapping_id"]],
        "source_document_count": len(w2_paths),
        "checks": checks,
        "privacy": "No taxpayer values, names, source filenames or identifiers are included.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Privately reconcile W-2 wages/withholding to selected 2025 Form 1040 fields."
    )
    parser.add_argument("--w2", action="append", required=True, type=Path, help="W-2 PDF; repeat for each W-2")
    parser.add_argument("--form1040", required=True, type=Path, help="Completed Form 1040 PDF")
    args = parser.parse_args()
    report = reconcile_w2_to_1040(args.w2, args.form1040)
    print(json.dumps(report, indent=2))
    if any(check["status"] != "PASS" for check in report["checks"]):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
