"""Offline Foundry adapter contract and temporal relationship projections.

This module generates deterministic, tenant-independent artifacts. It does not
call Foundry, deploy an Ontology, or claim that a generated plan is native
Ontology-as-code. A tenant pilot must validate the emitted contract.
"""
from __future__ import annotations

import csv
import json
import re
import shutil
from pathlib import Path
from typing import Any

PLAN_FILENAME = "native_ontology_plan.json"
BACKING_DIRNAME = "native_link_backings"

LINK_BACKING_COLUMNS = [
    "version_id", "link_row_id", "link_version_id", "link_logical_id", "link_type", "relationship",
    "source_object_type", "source_version_id", "source_logical_id",
    "target_object_type", "target_version_id", "target_logical_id", "tax_year",
    "rule_version", "conditional", "condition", "valid_from", "valid_to",
    "system_recorded_at", "superseded_at", "source_reference",
    "source_publication_date", "jurisdiction", "confidence", "verification_status",
    "properties_json",
]


def _endpoint_types(expression: str, object_types: set[str]) -> list[str]:
    """Expand one manifest endpoint expression into concrete object types."""
    token = str(expression or "").strip()
    if token == "*":
        # Relationship backing objects are implementation details, not graph vertices.
        return sorted(
            name for name in object_types
            if name not in {"DependencyBinding"}
        )
    names = sorted({part.strip() for part in token.split("|") if part.strip()})
    unknown = sorted(set(names) - object_types)
    if unknown:
        raise ValueError("Unknown object type in link endpoint expression")
    if not names:
        raise ValueError("Empty link endpoint expression")
    return names


def _lower_camel(value: str) -> str:
    """Convert snake, kebab, Pascal or camel case to conventional lowerCamelCase."""
    separated = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", value)
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", separated)
    parts = re.findall(r"[A-Za-z0-9]+", separated)
    if not parts:
        raise ValueError("Cannot build an API name from an empty value")
    return parts[0].lower() + "".join(part[:1].upper() + part[1:].lower() for part in parts[1:])


def foreign_key_property(side: str, object_type: str) -> str:
    """Return a type-specific FK property on the DependencyBinding backing object."""
    if side not in {"source", "target"}:
        raise ValueError("Foreign-key side must be source or target")
    return f"{side}{object_type}VersionId"


def concrete_link_pairs(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand union/wildcard link endpoints into deterministic type pairs."""
    declared = {
        str(item.get("apiName"))
        for item in spec.get("objectTypes", [])
        if isinstance(item, dict) and item.get("apiName")
    }
    pairs: list[dict[str, Any]] = []
    seen_api_names: set[str] = set()
    for link in spec.get("linkTypes", []):
        if not isinstance(link, dict) or not link.get("apiName"):
            raise ValueError("Invalid link declaration")
        sources = _endpoint_types(link.get("from", ""), declared)
        targets = _endpoint_types(link.get("to", ""), declared)
        for source in sources:
            for target in targets:
                api_name = (
                    _lower_camel(str(link["apiName"]))
                    + source
                    + "To"
                    + target
                )
                if api_name in seen_api_names:
                    raise ValueError("Duplicate concrete link API name")
                seen_api_names.add(api_name)
                pairs.append({
                    "apiName": api_name,
                    "logicalLinkType": str(link["apiName"]),
                    "sourceObjectType": source,
                    "targetObjectType": target,
                    "cardinality": str(link.get("cardinality", "")),
                    "backingDataset": "objects_DependencyBinding",
                    "projectionDataset": f"{BACKING_DIRNAME}/{api_name}.csv",
                    "backingObjectType": "DependencyBinding",
                    "backingObjectPrimaryKey": "version_id",
                    "sourceForeignKey": foreign_key_property("source", source),
                    "sourcePrimaryKey": "version_id",
                    "targetForeignKey": foreign_key_property("target", target),
                    "targetPrimaryKey": "version_id",
                    "sourceSideLinkApiName": _lower_camel(f"source{source}DependencyBinding"),
                    "targetSideLinkApiName": _lower_camel(f"target{target}DependencyBinding"),
                })
    return pairs


def build_native_ontology_plan(spec: dict[str, Any]) -> dict[str, Any]:
    """Build a reviewable contract; never describe it as a deployed Foundry Ontology."""
    pairs = concrete_link_pairs(spec)
    actions = []
    for action in spec.get("actionTypes", []):
        if not isinstance(action, dict):
            continue
        actions.append({
            "apiName": action.get("apiName"),
            "targetObjectType": action.get("objectType"),
            "kind": action.get("kind"),
            "requiredRoleIntent": action.get("requiredRole"),
            "parameters": action.get("parameters", []),
            "tenantConfigurationStatus": "REQUIRES_NATIVE_ACTION_CONFIGURATION",
        })
    return {
        "formatVersion": 1,
        "status": "LOCAL_PLAN_ONLY_NOT_DEPLOYED",
        "ontologyApiName": spec.get("ontologyApiName"),
        "objectTypes": [
            item.get("apiName") for item in spec.get("objectTypes", [])
            if isinstance(item, dict) and item.get("apiName")
        ],
        "relationshipBacking": {
            "objectType": "DependencyBinding",
            "backingDataset": "objects_DependencyBinding",
            "primaryKey": "version_id",
            "sourceForeignKeyProperties": sorted({
                pair["sourceForeignKey"] for pair in pairs
            }),
            "targetForeignKeyProperties": sorted({
                pair["targetForeignKey"] for pair in pairs
            }),
            "sourceSideLinks": [
                {
                    "apiName": _lower_camel(f"source{object_type}DependencyBinding"),
                    "endpointObjectType": object_type,
                    "backingObjectType": "DependencyBinding",
                    "foreignKeyOnBackingObject": foreign_key_property("source", object_type),
                    "endpointPrimaryKey": "version_id",
                    "cardinality": "MANY_TO_ONE",
                }
                for object_type in sorted({pair["sourceObjectType"] for pair in pairs})
            ],
            "targetSideLinks": [
                {
                    "apiName": _lower_camel(f"target{object_type}DependencyBinding"),
                    "endpointObjectType": object_type,
                    "backingObjectType": "DependencyBinding",
                    "foreignKeyOnBackingObject": foreign_key_property("target", object_type),
                    "endpointPrimaryKey": "version_id",
                    "cardinality": "MANY_TO_ONE",
                }
                for object_type in sorted({pair["targetObjectType"] for pair in pairs})
            ],
            "purpose": (
                "One immutable intermediary object per resolved arc-version/source-version/"
                "target-version binding. Type-specific source/target FK properties support "
                "the two many-to-one side links required by Foundry object-backed links."
            ),
        },
        "concreteLinkPairs": pairs,
        "actions": actions,
        "governance": {
            "rolesAreIntentsOnly": True,
            "tenantPermissionsConfigured": False,
            "separationOfDutiesConfigured": False,
            "markingsConfigured": False,
        },
        "deployment": {
            "foundryTenantValidated": False,
            "ontologyAsCodeGenerated": False,
            "osdkGenerated": False,
            "workshopDeployed": False,
        },
        "acceptanceBoundary": (
            "Compile/import and validate this contract in an authorised synthetic-only "
            "Foundry enrollment before claiming native Foundry compatibility."
        ),
    }


def dependency_binding_rows(
    link_rows: list[dict[str, Any]],
    spec: dict[str, Any],
) -> list[dict[str, Any]]:
    """Reify each edge/version pair with every typed FK declared for the manifest."""
    pairs = concrete_link_pairs(spec)
    source_fields = {pair["sourceForeignKey"] for pair in pairs}
    target_fields = {pair["targetForeignKey"] for pair in pairs}
    rows: list[dict[str, Any]] = []
    for link in link_rows:
        row = {
            "version_id": link["link_row_id"],
            "logical_id": link["link_logical_id"],
            "label": (
                f"{link['source_object_type']} {link['link_type']} "
                f"{link['target_object_type']}"
            ),
            "tax_year": link.get("tax_year", ""),
            "valid_from": link["valid_from"],
            "valid_to": link.get("valid_to", ""),
            "system_recorded_at": link["system_recorded_at"],
            "superseded_at": link.get("superseded_at", ""),
            "jurisdiction": link.get("jurisdiction", ""),
            "source_reference": link.get("source_reference", ""),
            "source_title": "",
            "source_publication_date": link.get("source_publication_date", ""),
            "confidence": link.get("confidence", ""),
            "verification_status": link["verification_status"],
            "properties_json": json.dumps({
                "condition": link.get("condition", ""),
                "properties": json.loads(link.get("properties_json") or "{}"),
            }, sort_keys=True),
            "link_version_id": link["link_version_id"],
            "link_logical_id": link["link_logical_id"],
            "link_type": link["link_type"],
            "relationship": link.get("relationship", ""),
            "source_object_type": link["source_object_type"],
            "source_version_id": link["source_version_id"],
            "source_logical_id": link["source_logical_id"],
            "target_object_type": link["target_object_type"],
            "target_version_id": link["target_version_id"],
            "target_logical_id": link["target_logical_id"],
            "rule_version": link.get("rule_version", ""),
            "conditional": bool(link.get("conditional", False)),
            "condition": link.get("condition", ""),
        }
        for field in sorted(source_fields | target_fields):
            row[field] = ""
        row[foreign_key_property("source", str(link["source_object_type"]))] = link["source_version_id"]
        row[foreign_key_property("target", str(link["target_object_type"]))] = link["target_version_id"]
        rows.append(row)
    return rows


def write_native_artifacts(
    out_dir: Path,
    spec: dict[str, Any],
    link_rows: list[dict[str, Any]],
) -> dict[str, int]:
    """Write a native-link plan and pair-specific validation projection CSVs."""
    plan = build_native_ontology_plan(spec)
    backing_dir = out_dir / BACKING_DIRNAME
    if backing_dir.exists():
        shutil.rmtree(backing_dir)
    backing_dir.mkdir(parents=True, exist_ok=True)

    pair_counts: dict[str, int] = {}
    for pair in plan["concreteLinkPairs"]:
        selected = []
        for row in link_rows:
            if (
                row.get("link_type") == pair["logicalLinkType"]
                and row.get("source_object_type") == pair["sourceObjectType"]
                and row.get("target_object_type") == pair["targetObjectType"]
            ):
                selected.append({
                    **row,
                    "version_id": row["link_row_id"],
                    pair["sourceForeignKey"]: row["source_version_id"],
                    pair["targetForeignKey"]: row["target_version_id"],
                })
        path = out_dir / pair["projectionDataset"]
        path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            *LINK_BACKING_COLUMNS,
            pair["sourceForeignKey"],
            pair["targetForeignKey"],
        ]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\r\n")
            writer.writeheader()
            writer.writerows(selected)
        pair_counts[pair["apiName"]] = len(selected)

    (out_dir / PLAN_FILENAME).write_text(
        json.dumps(plan, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return pair_counts
