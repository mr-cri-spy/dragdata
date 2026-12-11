"""Privacy-conscious local PDF inventory.

The CLI extracts text in memory for coarse form classification. It never writes
PDF text, names, amounts, account numbers or identifiers into the manifest.
Scanned PDFs are flagged for an OCR workflow; OCR is not implemented here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pypdf import PdfReader

FORM_PATTERNS = [
    (r"FORM\s+W-?2|WAGE AND TAX STATEMENT", "W-2"),
    (r"FORM\s+1099-B|PROCEEDS FROM BROKER", "1099-B"),
    (r"FORM\s+1099-DIV|DIVIDENDS AND DISTRIBUTIONS", "1099-DIV"),
    (r"FORM\s+1099-INT|INTEREST INCOME", "1099-INT"),
    (r"SCHEDULE K-1|FORM 1065", "Schedule K-1 (1065)"),
    (r"FORM\s+1098|MORTGAGE INTEREST STATEMENT", "1098"),
    (r"FORM\s+5498-SA|HSA, ARCHER MSA", "5498-SA"),
    (r"FORM\s+1040-\s?V|PAYMENT VOUCHER|USE THIS VOUCHER", "1040-V"),
    (r"SCHEDULE 1(?![-0-9A-Z])", "Schedule 1"),
    (r"SCHEDULE 2(?![-0-9A-Z])", "Schedule 2"),
    (r"FORM\s+1040|U\.S\. INDIVIDUAL INCOME TAX RETURN", "1040"),
    (r"SCHEDULE A|ITEMIZED DEDUCTIONS", "Schedule A"),
    (r"SCHEDULE B|INTEREST AND ORDINARY DIVIDENDS", "Schedule B"),
    (r"SCHEDULE D|CAPITAL GAINS AND LOSSES", "Schedule D"),
    (r"SCHEDULE E|SUPPLEMENTAL INCOME AND LOSS", "Schedule E"),
    (r"SCHEDULE SE|SELF-EMPLOYMENT TAX", "Schedule SE"),
    (r"FORM\s+8949|SALES AND OTHER DISPOSITIONS", "8949"),
    (r"FORM\s+8582|PASSIVE ACTIVITY LOSS LIMITATIONS", "8582"),
    (r"FORM\s+8889|HEALTH SAVINGS ACCOUNTS", "8889"),
    (r"FORM\s+8959|ADDITIONAL MEDICARE TAX", "8959"),
    (r"FORM\s+8960|NET INVESTMENT INCOME TAX", "8960"),
    (r"FORM\s+8995|QUALIFIED BUSINESS INCOME DEDUCTION", "8995"),
    (r"FORM\s+2441|CHILD AND DEPENDENT CARE", "2441"),
    (r"FORM\s+8867|PAID PREPARER'S DUE DILIGENCE", "8867"),
    (r"SCHEDULE 8812|CREDITS FOR QUALIFYING CHILDREN", "Schedule 8812"),
    # Supporting evidence (not IRS forms). Matched last on ties.
    (r"PROPERTY TAX STATEMENT", "Property tax statement"),
    (r"CONTRIBUTION STATEMENT|DONATION RECEIPT|THANK YOU FOR YOUR (GENEROUS )?(GIFT|DONATION|CONTRIBUTION)|GENEROUS CONTRIBUTION", "Charitable contribution evidence"),
    (r"EXPLANATION OF BENEFITS|PRESCRIPTION|PHARMACY|COPAY|EYEGLASSES|OPTICAL|VISION", "Medical expense evidence"),
]


def classify_document(text: str) -> str:
    """Classify by the *earliest* form title in the document.

    Completed returns cross-reference other forms ("from Form(s) W-2", "attach
    Schedule B"), so first-pattern-wins mislabels them. The form's own title is
    printed at the top, so the earliest match is the document's identity.
    """
    normalized = re.sub(r"\s+", " ", text.upper())
    best: tuple[int, int, str] | None = None
    for priority, (pattern, label) in enumerate(FORM_PATTERNS):
        match = re.search(pattern, normalized)
        if match and (best is None or (match.start(), priority) < best[:2]):
            best = (match.start(), priority, label)
    return best[2] if best else "unclassified"


def inspect_pdf(path: Path, role: str) -> dict[str, Any]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        reader = PdfReader(str(path), strict=False)
        page_text = [page.extract_text() or "" for page in reader.pages]
        combined = "\n".join(page_text)
        pages = len(reader.pages)
        acro_fields = reader.get_fields() or {}
        acroform_field_count = len(acro_fields)
        populated_acroform_field_count = sum(
            1 for field in acro_fields.values()
            if isinstance(field, dict) and field.get("/V") not in (None, "", "/Off")
        )
        status = "text_extracted" if combined.strip() else "ocr_required"
        form_type = classify_document(combined)
        if status == "ocr_required":
            form_type = "unclassified"
    except Exception:
        pages = None
        acroform_field_count = 0
        populated_acroform_field_count = 0
        status = "read_error"
        form_type = "unclassified"
        combined = ""
    return {
        "document_id": f"{role.upper()}-{digest[:12]}",
        "role": role,
        "sha256": digest,
        "page_count": pages,
        "acroform_field_count": acroform_field_count,
        "populated_acroform_field_count": populated_acroform_field_count,
        "form_type_candidate": form_type,
        "text_character_count": len(combined),
        "extraction_status": status,
    }


def inspect_directory(directory: Path, role: str) -> dict[str, Any]:
    if role not in {"from_account", "to_account"}:
        raise ValueError("role must be from_account or to_account")
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    documents = [
        inspect_pdf(path, role)
        for path in sorted(directory.rglob("*.pdf"))
        if path.is_file()
    ]
    return {
        "manifest_version": "0.1",
        "role": role,
        "source_directory_name_included": False,
        "documents": documents,
        "summary": {
            "document_count": len(documents),
            "text_extracted": sum(d["extraction_status"] == "text_extracted" for d in documents),
            "ocr_required": sum(d["extraction_status"] == "ocr_required" for d in documents),
            "read_errors": sum(d["extraction_status"] == "read_error" for d in documents),
        },
        "privacy_note": "No PDF text, taxpayer names, addresses, account numbers or extracted amounts are stored in this manifest. Keep the manifest private because document hashes are still identifiers.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a private, metadata-only PDF inventory.")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--role", required=True, choices=["from_account", "to_account"])
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    manifest = inspect_directory(args.directory, args.role)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest["summary"], indent=2))
    print("Manifest written. Keep it in private storage; do not commit it to the public repository.")


if __name__ == "__main__":
    main()
