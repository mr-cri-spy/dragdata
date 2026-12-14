"""Additive CSV projection for source-authority and court-precedent registries.

This export is separate from the existing tax-graph Foundry bundle. It writes
only registry metadata supplied by the caller; it does not ingest documents,
connect to Foundry, classify legal authority, or change tax calculations.
"""
from __future__ import annotations

import argparse
import csv
import json
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from .court_authority import CourtAuthorityAssessmentRegistry
from .court_precedent import CourtPrecedentRegistry
from .source_registry import SourceRegistry

COLLECTIONS = {
    "SourceArtifact": ("artifacts", "source_id"),
    "SourceVersion": ("versions", "source_version_id"),
    "AuthorityAssessment": ("assessments", "assessment_id"),
    "Jurisdiction": ("jurisdictions", "jurisdiction_id"),
    "Court": ("courts", "court_id"),
    "Docket": ("dockets", "docket_id"),
    "CourtDecision": ("decisions", "decision_id"),
    "OpinionVersion": ("opinion_versions", "opinion_version_id"),
    "LegalIssue": ("issues", "issue_id"),
    "Holding": ("holdings", "holding_id"),
    "ProceduralPosture": ("postures", "posture_id"),
    "AppealPath": ("appeal_paths", "appeal_path_id"),
    "SubsequentTreatment": ("treatments", "treatment_id"),
    "CourtAuthorityAssessmentLink": ("links", "link_id"),
}

# Relationship rows retain exact registry keys; no display-name or latest-version joins.
RELATIONSHIPS = (
    ("SourceArtifact", "source_id", "SourceVersion", "source_id", "HAS_VERSION"),
    ("SourceVersion", "source_version_id", "AuthorityAssessment", "source_version_id", "ASSESSED_BY"),
    ("Court", "court_id", "Jurisdiction", "jurisdiction_id", "IN_JURISDICTION"),
    ("Docket", "docket_id", "Court", "court_id", "HEARD_BY"),
    ("CourtDecision", "decision_id", "Docket", "docket_id", "IN_DOCKET"),
    ("OpinionVersion", "opinion_version_id", "CourtDecision", "decision_id", "VERSION_OF"),
    ("OpinionVersion", "opinion_version_id", "SourceVersion", "source_version_id", "USES_SOURCE_VERSION"),
    ("Holding", "holding_id", "CourtDecision", "decision_id", "IN_DECISION"),
    ("Holding", "holding_id", "OpinionVersion", "opinion_version_id", "EXTRACTED_FROM"),
    ("Holding", "holding_id", "LegalIssue", "issue_id", "ADDRESSES_ISSUE"),
    ("ProceduralPosture", "posture_id", "CourtDecision", "decision_id", "FOR_DECISION"),
    ("AppealPath", "appeal_path_id", "Docket", "from_docket_id", "FROM_DOCKET"),
    ("AppealPath", "appeal_path_id", "Docket", "to_docket_id", "TO_DOCKET"),
    ("SubsequentTreatment", "treatment_id", "CourtDecision", "target_decision_id", "TARGETS_DECISION"),
    ("SubsequentTreatment", "treatment_id", "LegalIssue", "issue_id", "ADDRESSES_ISSUE"),
    ("SubsequentTreatment", "treatment_id", "SourceVersion", "source_version_id", "SUPPORTED_BY_SOURCE_VERSION"),
    ("CourtAuthorityAssessmentLink", "link_id", "AuthorityAssessment", "assessment_id", "LINKS_ASSESSMENT"),
    ("CourtAuthorityAssessmentLink", "link_id", "CourtDecision", "decision_id", "LINKS_DECISION"),
    ("CourtAuthorityAssessmentLink", "link_id", "OpinionVersion", "opinion_version_id", "LINKS_OPINION_VERSION"),
    ("CourtAuthorityAssessmentLink", "link_id", "Jurisdiction", "jurisdiction_id", "IN_JURISDICTION"),
    ("SubsequentTreatment", "treatment_id", "Holding", "target_holding_id", "TARGETS_HOLDING"),
    ("SubsequentTreatment", "treatment_id", "CourtDecision", "treating_decision_id", "ISSUED_BY_DECISION"),
    ("SubsequentTreatment", "treatment_id", "SourceVersion", "treating_source_version_id", "ISSUED_BY_SOURCE_VERSION"),
)


def _value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, tuple):
        return json.dumps(list(value), separators=(",", ":"))
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _record_row(record: object) -> dict[str, str]:
    if not is_dataclass(record):
        raise TypeError("registry values must be dataclass records")
    return {item.name: _value(getattr(record, item.name)) for item in fields(record)}


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    if not rows:
        return
    columns = sorted({column for row in rows for column in row})
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def build_projection(
    sources: SourceRegistry,
    courts: CourtPrecedentRegistry,
    authority_links: CourtAuthorityAssessmentRegistry,
) -> dict[str, list[dict[str, str]]]:
    """Build deterministic object/link datasets from already validated registries."""
    datasets: dict[str, list[dict[str, str]]] = {}
    records_by_type: dict[str, list[object]] = {}
    for object_type, (collection_name, key_name) in COLLECTIONS.items():
        if object_type == "CourtAuthorityAssessmentLink":
            collection = authority_links.links
        elif object_type in {"SourceArtifact", "SourceVersion", "AuthorityAssessment"}:
            collection = getattr(sources, collection_name)
        else:
            collection = getattr(courts, collection_name)
        records = [collection[key] for key in sorted(collection)]
        records_by_type[object_type] = records
        datasets[f"objects_{object_type}"] = [_record_row(record) for record in records]

    object_keys: dict[str, set[str]] = {}
    for object_type, records in records_by_type.items():
        key_name = COLLECTIONS[object_type][1]
        object_keys[object_type] = {str(getattr(record, key_name)) for record in records}

    link_rows: list[dict[str, str]] = []
    for from_type, from_key, to_type, to_key, relationship in RELATIONSHIPS:
        for record in records_by_type[from_type]:
            target_id = getattr(record, to_key, None)
            if target_id is None or target_id == "":
                continue
            # Multi-value scopes are emitted as explicit one-to-many link rows below.
            if isinstance(target_id, tuple):
                targets = target_id
            else:
                targets = (target_id,)
            for target in targets:
                target_value = str(target)
                if target_value not in object_keys[to_type]:
                    raise ValueError(f"{relationship} contains an unresolved exact registry key")
                link_rows.append({
                    "link_row_id": f"{relationship}|{getattr(record, from_key)}|{target_value}",
                    "link_type": relationship,
                    "source_type": from_type,
                    "source_id": str(getattr(record, from_key)),
                    "target_type": to_type,
                    "target_id": target_value,
                })
    # Tuple-valued authority scopes are explicit one-to-many relationships.
    for record in records_by_type["CourtAuthorityAssessmentLink"]:
        for field_name, target_type, relationship in (
            ("issue_ids", "LegalIssue", "SCOPES_ISSUE"),
            ("posture_ids", "ProceduralPosture", "SCOPES_POSTURE"),
            ("holding_ids", "Holding", "SCOPES_HOLDING"),
        ):
            for target in getattr(record, field_name):
                target_value = str(target)
                if target_value not in object_keys[target_type]:
                    raise ValueError(f"{relationship} contains an unresolved exact registry key")
                link_rows.append({
                    "link_row_id": f"{relationship}|{record.link_id}|{target_value}",
                    "link_type": relationship,
                    "source_type": "CourtAuthorityAssessmentLink",
                    "source_id": record.link_id,
                    "target_type": target_type,
                    "target_id": target_value,
                })
    datasets["links"] = sorted(link_rows, key=lambda row: row["link_row_id"])
    return datasets


def export_projection(
    sources: SourceRegistry,
    courts: CourtPrecedentRegistry,
    authority_links: CourtAuthorityAssessmentRegistry,
    out_dir: Path,
) -> dict[str, int]:
    """Write the additive projection and a sanitized aggregate manifest."""
    datasets = build_projection(sources, courts, authority_links)
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for name, rows in datasets.items():
        _write_csv(out_dir / f"{name}.csv", rows)
        counts[name] = len(rows)
    manifest = {
        "projection": "court_source_authority_v1",
        "status": "LOCAL_EXPORT_ONLY",
        "dataset_counts": counts,
        "privacy": "Registry metadata only; no source-document bytes or taxpayer data.",
        "legal_effect": "No legal conclusions or taxpayer-specific applicability are inferred.",
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a supplied registry projection (library API only).")
    parser.add_argument("--out", type=Path, default=Path("foundry/court-source-authority"))
    parser.parse_args()
    parser.error("CLI registry loading is intentionally not implemented; call export_projection() with validated registries.")


if __name__ == "__main__":
    main()
