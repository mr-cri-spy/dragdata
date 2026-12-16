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
import math
import re
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .foundry_native import PLAN_FILENAME, concrete_link_pairs, foreign_key_property

TEMPORAL_COLUMNS = {"valid_from", "valid_to", "system_recorded_at", "superseded_at"}
REQUIRED_TEMPORAL_VALUES = {"valid_from", "system_recorded_at"}
LINK_COLUMNS = {
    "link_row_id", "link_version_id", "link_logical_id", "link_type",
    "source_object_type", "source_version_id", "target_object_type", "target_version_id",
    "relationship", "valid_from", "valid_to",
    "system_recorded_at", "superseded_at", "verification_status",
}


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def _date(value: str) -> date | None:
    """A complete ISO date, or None when empty (an open interval end)."""
    if not value:
        return None
    return date.fromisoformat(value)


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp without a timezone")
    return parsed


def _finite_float(value: str) -> None:
    if not math.isfinite(float(value)):
        raise ValueError("not finite")


def _finite_decimal(value: str) -> None:
    try:
        if not Decimal(value).is_finite():
            raise ValueError("not finite")
    except InvalidOperation as exc:
        raise ValueError("not a decimal") from exc


def _boolean(value: str) -> None:
    if value.lower() not in {"true", "false"}:
        raise ValueError("not a boolean")


# How each declared ontology property type must parse once Foundry casts the raw CSV column.
TYPE_CHECKS: dict[str, Callable[[str], object]] = {
    "integer": int,
    "double": _finite_float,
    "decimal": _finite_decimal,
    "date": date.fromisoformat,
    "timestamp": _timestamp,
    "boolean": _boolean,
}


def _type_errors(rows: list[dict[str, str]], typed: dict[str, str], where: dict[str, Any]) -> list[dict[str, Any]]:
    """Cells that would not cast to their declared type. Reports column and row only, never the value."""
    errors = []
    for row_number, row in enumerate(rows, start=2):
        for column, kind in typed.items():
            value = (row.get(column) or "").strip()
            if not value:
                continue
            try:
                TYPE_CHECKS[kind](value)
            except (ValueError, TypeError):
                errors.append({"code": "invalid_typed_value", **where, "column": column,
                               "declared_type": kind, "row": row_number})
    return errors


PUBLICATION_DATE = re.compile(r"^\d{4}(?:-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?)?$")


def _publication_date_errors(rows: list[dict[str, str]], where: dict[str, Any]) -> list[dict[str, Any]]:
    """`source_publication_date` is text at the source's precision: YYYY, YYYY-MM or YYYY-MM-DD."""
    errors = []
    for row_number, row in enumerate(rows, start=2):
        value = (row.get("source_publication_date") or "").strip()
        if not value:
            continue
        valid = bool(PUBLICATION_DATE.match(value))
        if valid and len(value) == 10:
            try:
                date.fromisoformat(value)
            except ValueError:
                valid = False
        if not valid:
            errors.append({"code": "invalid_publication_date", **where, "row": row_number})
    return errors


def _system_interval_errors(rows: list[dict[str, str]], where: dict[str, Any]) -> list[dict[str, Any]]:
    errors = []
    for row_number, row in enumerate(rows, start=2):
        recorded, superseded = row.get("system_recorded_at", ""), row.get("superseded_at", "")
        try:
            start = _timestamp(recorded) if recorded else None
            end = _timestamp(superseded) if superseded else None
        except ValueError:
            errors.append({"code": "invalid_system_timestamp", **where, "row": row_number})
            continue
        if start and end and end <= start:
            errors.append({"code": "invalid_system_interval", **where, "row": row_number})
    return errors


PARAMETER_TYPES = frozenset(TYPE_CHECKS) | {"string"}
ACTION_KINDS = frozenset({"create", "modify", "function", "link"})


def _parameter_errors(params: list[Any], target: str | None, types: dict[str, dict[str, str]],
                      where: dict[str, Any]) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for param in params:
        if not isinstance(param, dict) or not param.get("apiName"):
            errors.append({"code": "action_parameter_invalid", **where})
            continue
        at = {**where, "parameter": param["apiName"]}
        ptype = param.get("type")
        if ptype == "objectReference":
            if param.get("objectType") not in types:
                errors.append({"code": "action_parameter_object_type_unknown", **at})
        elif ptype not in PARAMETER_TYPES:
            errors.append({"code": "action_parameter_type_unknown", **at})
        prop = param.get("property")
        if prop is not None and target in types:
            if prop not in types[target]:
                errors.append({"code": "action_parameter_property_unknown", **at})
            elif types[target][prop] != ptype:
                errors.append({"code": "action_parameter_type_mismatch", **at})
    return errors


def _action_errors(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Check actions, the functions and link types they use, their roles and separation of
    duties against the declared ontology. Reports names only."""
    errors: list[dict[str, Any]] = []
    types: dict[str, dict[str, str]] = {
        str(o.get("apiName")): {str(p.get("apiName")): str(p.get("type")) for p in o.get("properties", [])}
        for o in spec.get("objectTypes", []) if isinstance(o, dict)}
    links = {lt.get("apiName") for lt in spec.get("linkTypes", []) if isinstance(lt, dict)}
    functions = {f.get("apiName") for f in spec.get("functions", []) if isinstance(f, dict)}
    security = spec.get("security") or {}
    roles = {r.get("apiName") for r in security.get("roles", []) if isinstance(r, dict)}
    actions: dict[str, dict[str, Any]] = {}
    for action in spec.get("actionTypes", []):
        if not isinstance(action, dict) or not action.get("apiName"):
            errors.append({"code": "action_invalid"})
            continue
        name = action["apiName"]
        actions[name] = action
        where = {"action": name}
        target = action.get("objectType")
        kind = action.get("kind")
        if target not in types:
            errors.append({"code": "action_object_type_unknown", **where})
        if action.get("requiredRole") not in roles:
            errors.append({"code": "action_role_unknown", **where})
        if kind not in ACTION_KINDS:
            errors.append({"code": "action_kind_unknown", **where})
        elif kind == "function" and action.get("function") not in functions:
            errors.append({"code": "action_function_unknown", **where})
        elif kind == "link" and action.get("linkType") not in links:
            errors.append({"code": "action_link_type_unknown", **where})
        params = action.get("parameters")
        if not isinstance(params, list) or not params:
            errors.append({"code": "action_parameters_missing", **where})
            continue
        errors.extend(_parameter_errors(params, target, types, where))
    for rule in security.get("separationOfDuties", []):
        names = rule.get("actions", []) if isinstance(rule, dict) else []
        if len(names) < 2 or any(n not in actions for n in names):
            errors.append({"code": "separation_of_duties_action_unknown", "actions": names})
            continue
        required = [actions[n].get("requiredRole") for n in names]
        if len(set(required)) != len(required):
            errors.append({"code": "separation_of_duties_violated", "actions": names})
    return errors


def _native_adapter_errors(
    out_dir: Path,
    spec: dict[str, Any],
    object_keys: dict[str, set[str]],
    owner: dict[str, str],
    link_rows: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Validate typed intermediary-object FKs and concrete relationship projections."""
    errors: list[dict[str, Any]] = []
    counts = {
        "dependency_bindings": 0,
        "native_link_pairs": 0,
        "native_link_projection_rows": 0,
    }

    try:
        expected_pairs = concrete_link_pairs(spec)
    except (TypeError, ValueError):
        errors.append({"code": "invalid_manifest_link_endpoint"})
        expected_pairs = []

    object_specs = {
        str(item.get("apiName")): item
        for item in spec.get("objectTypes", [])
        if isinstance(item, dict) and item.get("apiName")
    }
    binding_spec = object_specs.get("DependencyBinding", {})
    binding_properties = {
        str(prop.get("apiName")): str(prop.get("type"))
        for prop in binding_spec.get("properties", [])
        if isinstance(prop, dict) and prop.get("apiName")
    }
    source_fk_fields = {pair["sourceForeignKey"] for pair in expected_pairs}
    target_fk_fields = {pair["targetForeignKey"] for pair in expected_pairs}
    expected_fk_fields = source_fk_fields | target_fk_fields

    binding_path = out_dir / "objects_DependencyBinding.csv"
    if not binding_path.is_file():
        errors.append({"code": "missing_dependency_binding_dataset"})
        bindings: list[dict[str, str]] = []
    else:
        headers, bindings = _read_csv(binding_path)
        counts["dependency_bindings"] = len(bindings)
        required = {
            "version_id", "link_version_id", "link_logical_id", "link_type",
            "source_object_type", "source_version_id", "target_object_type",
            "target_version_id", "valid_from", "valid_to", "system_recorded_at",
            "superseded_at", "source_reference", "confidence", "verification_status",
        } | expected_fk_fields
        missing = sorted(required - set(headers))
        if missing:
            errors.append({"code": "dependency_binding_missing_columns", "columns": missing})
        undeclared = sorted(field for field in expected_fk_fields if binding_properties.get(field) != "string")
        if undeclared:
            errors.append({"code": "dependency_binding_fk_property_undeclared", "properties": undeclared})

        by_id = {row.get("version_id", ""): row for row in bindings if row.get("version_id")}
        if len(by_id) != len(bindings):
            errors.append({"code": "dependency_binding_duplicate_or_missing_key"})
        if len(bindings) != len(link_rows):
            errors.append({
                "code": "dependency_binding_count_mismatch",
                "binding_count": len(bindings),
                "link_count": len(link_rows),
            })

        for row_number, link in enumerate(link_rows, start=2):
            binding = by_id.get(link.get("link_row_id", ""))
            if binding is None:
                errors.append({"code": "dependency_binding_missing_link", "row": row_number})
                continue
            for field in (
                "link_version_id", "link_logical_id", "link_type",
                "source_object_type", "source_version_id", "target_object_type",
                "target_version_id", "valid_from", "valid_to",
                "system_recorded_at", "superseded_at",
            ):
                if binding.get(field, "") != link.get(field, ""):
                    errors.append({
                        "code": "dependency_binding_link_mismatch",
                        "field": field,
                        "row": row_number,
                    })
                    break

            source_key = binding.get("source_version_id", "")
            target_key = binding.get("target_version_id", "")
            source_type = binding.get("source_object_type", "")
            target_type = binding.get("target_object_type", "")
            if source_key not in owner:
                errors.append({"code": "dependency_binding_dangling_source_endpoint", "row": row_number})
            elif owner[source_key] != source_type:
                errors.append({"code": "dependency_binding_source_type_mismatch", "row": row_number})
            if target_key not in owner:
                errors.append({"code": "dependency_binding_dangling_target_endpoint", "row": row_number})
            elif owner[target_key] != target_type:
                errors.append({"code": "dependency_binding_target_type_mismatch", "row": row_number})

            source_fk = foreign_key_property("source", source_type) if source_type else ""
            target_fk = foreign_key_property("target", target_type) if target_type else ""
            if source_fk not in binding_properties or binding.get(source_fk, "") != source_key:
                errors.append({"code": "dependency_binding_source_fk_mismatch", "row": row_number})
            if target_fk not in binding_properties or binding.get(target_fk, "") != target_key:
                errors.append({"code": "dependency_binding_target_fk_mismatch", "row": row_number})
            for field in source_fk_fields - ({source_fk} if source_fk else set()):
                if binding.get(field, ""):
                    errors.append({"code": "dependency_binding_unexpected_source_fk", "row": row_number})
                    break
            for field in target_fk_fields - ({target_fk} if target_fk else set()):
                if binding.get(field, ""):
                    errors.append({"code": "dependency_binding_unexpected_target_fk", "row": row_number})
                    break

    plan_path = out_dir / PLAN_FILENAME
    if not plan_path.is_file():
        errors.append({"code": "missing_native_ontology_plan"})
        return errors, counts
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        errors.append({"code": "invalid_native_ontology_plan"})
        return errors, counts
    if not isinstance(plan, dict):
        errors.append({"code": "invalid_native_ontology_plan"})
        return errors, counts

    pairs = plan.get("concreteLinkPairs", [])
    counts["native_link_pairs"] = len(pairs) if isinstance(pairs, list) else 0
    if plan.get("status") != "LOCAL_PLAN_ONLY_NOT_DEPLOYED":
        errors.append({"code": "native_plan_deployment_status_invalid"})
    if not isinstance(pairs, list):
        errors.append({"code": "native_link_pairs_invalid"})
        pairs = []

    pair_fields = (
        "apiName", "logicalLinkType", "sourceObjectType", "targetObjectType",
        "backingDataset", "projectionDataset", "backingObjectType",
        "backingObjectPrimaryKey", "sourceForeignKey", "sourcePrimaryKey",
        "targetForeignKey", "targetPrimaryKey", "sourceSideLinkApiName",
        "targetSideLinkApiName", "cardinality",
    )
    expected_keys = {
        tuple(str(pair[field]) for field in pair_fields)
        for pair in expected_pairs
    }
    actual_keys: set[tuple[str, ...]] = set()
    used_projections: set[str] = set()
    for pair in pairs:
        if not isinstance(pair, dict):
            errors.append({"code": "native_link_pair_invalid"})
            continue
        invalid_pair = False
        for field in pair_fields:
            value = pair.get(field)
            if not isinstance(value, str) or not value.strip():
                invalid_pair = True
                break
        if invalid_pair:
            errors.append({"code": "native_link_pair_invalid"})
            continue
        actual_keys.add(tuple(pair[field] for field in pair_fields))
        source = pair["sourceObjectType"]
        target = pair["targetObjectType"]
        dataset = pair["backingDataset"]
        projection = pair["projectionDataset"]
        if "|" in source or "|" in target or "*" in source or "*" in target:
            errors.append({"code": "native_link_endpoint_not_concrete"})
        if source not in object_keys or target not in object_keys:
            errors.append({"code": "native_link_endpoint_unknown"})
        if (
            dataset != "objects_DependencyBinding"
            or pair["backingObjectType"] != "DependencyBinding"
            or pair["backingObjectPrimaryKey"] != "version_id"
            or pair["sourcePrimaryKey"] != "version_id"
            or pair["targetPrimaryKey"] != "version_id"
        ):
            errors.append({"code": "native_link_backing_object_mapping_invalid"})
        if pair["sourceForeignKey"] != foreign_key_property("source", source):
            errors.append({"code": "native_link_source_fk_mapping_invalid"})
        if pair["targetForeignKey"] != foreign_key_property("target", target):
            errors.append({"code": "native_link_target_fk_mapping_invalid"})
        if Path(projection).is_absolute() or ".." in Path(projection).parts or projection in used_projections:
            errors.append({"code": "native_link_projection_dataset_invalid"})
            continue
        used_projections.add(projection)
        projection_path = out_dir / projection
        if not projection_path.is_file():
            errors.append({"code": "missing_native_link_projection_dataset"})
            continue
        projection_headers, projection_rows = _read_csv(projection_path)
        counts["native_link_projection_rows"] += len(projection_rows)
        missing_columns = sorted(
            (set(LINK_COLUMNS) | {
                "version_id", pair["sourceForeignKey"], pair["targetForeignKey"]
            }) - set(projection_headers)
        )
        if missing_columns:
            errors.append({
                "code": "native_link_projection_missing_columns",
                "columns": missing_columns,
            })

        expected_rows = [
            row for row in link_rows
            if row.get("link_type") == pair["logicalLinkType"]
            and row.get("source_object_type") == source
            and row.get("target_object_type") == target
        ]
        expected_by_id = {row.get("link_row_id", ""): row for row in expected_rows}
        expected_ids = set(expected_by_id)
        actual_ids = {row.get("link_row_id", "") for row in projection_rows}
        if len(actual_ids) != len(projection_rows) or actual_ids != expected_ids:
            errors.append({"code": "native_link_projection_membership_mismatch"})

        for row_number, row in enumerate(projection_rows, start=2):
            if row.get("version_id", "") != row.get("link_row_id", ""):
                errors.append({"code": "native_link_projection_primary_key_mismatch", "row": row_number})
            expected = expected_by_id.get(row.get("link_row_id", ""))
            if expected is None:
                errors.append({"code": "native_link_projection_row_unknown", "row": row_number})
                continue
            for field in (
                "link_version_id", "link_logical_id", "link_type",
                "source_object_type", "source_version_id",
                "target_object_type", "target_version_id",
            ):
                if row.get(field, "") != expected.get(field, ""):
                    errors.append({
                        "code": "native_link_projection_endpoint_or_identity_mismatch",
                        "field": field,
                        "row": row_number,
                    })
                    break
            if row.get(pair["sourceForeignKey"], "") != row.get("source_version_id", ""):
                errors.append({"code": "native_link_projection_source_fk_mismatch", "row": row_number})
            if row.get(pair["targetForeignKey"], "") != row.get("target_version_id", ""):
                errors.append({"code": "native_link_projection_target_fk_mismatch", "row": row_number})
            for key_field, type_field in (
                ("source_version_id", "source_object_type"),
                ("target_version_id", "target_object_type"),
            ):
                endpoint_key = row.get(key_field, "")
                endpoint_type = row.get(type_field, "")
                if endpoint_key not in owner:
                    errors.append({
                        "code": "native_link_projection_dangling_endpoint",
                        "endpoint": key_field,
                        "row": row_number,
                    })
                elif owner[endpoint_key] != endpoint_type:
                    errors.append({
                        "code": "native_link_projection_endpoint_type_mismatch",
                        "endpoint": key_field,
                        "row": row_number,
                    })

    relationship_backing = plan.get("relationshipBacking", {})
    expected_source_side_links = {
        tuple(sorted({
            ("apiName", pair["sourceSideLinkApiName"]),
            ("endpointObjectType", pair["sourceObjectType"]),
            ("foreignKeyOnBackingObject", pair["sourceForeignKey"]),
            ("backingObjectType", "DependencyBinding"),
            ("cardinality", "MANY_TO_ONE"),
        }))
        for pair in expected_pairs
    }
    expected_target_side_links = {
        tuple(sorted({
            ("apiName", pair["targetSideLinkApiName"]),
            ("endpointObjectType", pair["targetObjectType"]),
            ("foreignKeyOnBackingObject", pair["targetForeignKey"]),
            ("backingObjectType", "DependencyBinding"),
            ("cardinality", "MANY_TO_ONE"),
        }))
        for pair in expected_pairs
    }
    if not isinstance(relationship_backing, dict):
        errors.append({"code": "native_relationship_backing_invalid"})
    else:
        if (
            relationship_backing.get("objectType") != "DependencyBinding"
            or relationship_backing.get("backingDataset") != "objects_DependencyBinding"
            or relationship_backing.get("primaryKey") != "version_id"
        ):
            errors.append({"code": "native_relationship_backing_mapping_invalid"})
        for side, expected_side_links in (
            ("sourceSideLinks", expected_source_side_links),
            ("targetSideLinks", expected_target_side_links),
        ):
            declared_links = relationship_backing.get(side, [])
            if not isinstance(declared_links, list):
                errors.append({"code": "native_relationship_side_links_invalid", "side": side})
                continue
            actual_side_links = {
                tuple(sorted({
                    (key, str(link.get(key, "")))
                    for key in (
                        "apiName", "endpointObjectType", "foreignKeyOnBackingObject",
                        "backingObjectType", "cardinality",
                    )
                }))
                for link in declared_links if isinstance(link, dict)
            }
            if actual_side_links != expected_side_links:
                errors.append({"code": "native_relationship_side_link_expansion_mismatch", "side": side})

    if actual_keys != expected_keys:
        errors.append({"code": "native_link_pair_expansion_mismatch"})
    if len(actual_keys) != len(pairs):
        errors.append({"code": "native_link_pair_duplicate"})
    if len(used_projections) != len(pairs):
        errors.append({"code": "native_link_projection_duplicate"})
    return errors, counts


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
    errors.extend(_action_errors(spec))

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
        declared_types = {item.get("apiName", ""): item.get("type", "string")
                          for item in obj.get("properties", []) if item.get("apiName")}
        not_exported = sorted(set(declared_types) - set(headers))
        if not_exported:
            warnings.append({"code": "declared_property_not_in_dataset", "object_type": api_name,
                             "dataset": path.name, "columns": not_exported})
        unknown_types = sorted({kind for kind in declared_types.values() if kind not in TYPE_CHECKS | {"string": str}})
        if unknown_types:
            errors.append({"code": "unknown_property_type", "object_type": api_name, "types": unknown_types})
        where = {"object_type": api_name, "dataset": path.name}
        errors.extend(_type_errors(
            rows, {c: k for c, k in declared_types.items() if c in headers and k in TYPE_CHECKS}, where))
        errors.extend(_system_interval_errors(rows, where))
        errors.extend(_publication_date_errors(rows, where))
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
    link_rows: list[dict[str, str]] = []
    owner = {key: api for api, keys in object_keys.items() for key in keys}
    if not links_path.is_file():
        errors.append({"code": "missing_link_dataset", "dataset": "links.csv"})
    else:
        headers, links = _read_csv(links_path)
        link_rows = links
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
        link_specs = {item.get("apiName"): item for item in spec.get("linkTypes", [])}
        allowed_links = set(link_specs)
        all_keys = set().union(*object_keys.values()) if object_keys else set()
        def _allowed(endpoint: str) -> set[str]:
            if endpoint.strip() == "*":
                # Match concrete_link_pairs: the backing object is not a graph endpoint.
                return set(object_keys) - {"DependencyBinding"}
            return {t.strip() for t in endpoint.split("|")}

        errors.extend(_system_interval_errors(links, {"dataset": "links.csv"}))
        errors.extend(_publication_date_errors(links, {"dataset": "links.csv"}))
        for row_number, row in enumerate(links, start=2):
            if row.get("link_type") and row["link_type"] not in allowed_links:
                errors.append({
                    "code": "unknown_link_type",
                    "dataset": "links.csv",
                    "row": row_number,
                })
            source, target = row.get("source_version_id", ""), row.get("target_version_id", "")
            if source and source not in all_keys:
                errors.append({"code": "dangling_source_endpoint", "dataset": "links.csv", "row": row_number})
            if target and target not in all_keys:
                errors.append({"code": "dangling_target_endpoint", "dataset": "links.csv", "row": row_number})
            link_spec = link_specs.get(row.get("link_type", ""))
            if link_spec:
                # Direction: the source must be one of the declared `from` types, the target a `to` type.
                if source in owner and owner[source] not in _allowed(link_spec.get("from", "")):
                    errors.append({"code": "link_source_type_mismatch", "dataset": "links.csv",
                                   "link_type": row["link_type"], "row": row_number})
                if target in owner and owner[target] not in _allowed(link_spec.get("to", "")):
                    errors.append({"code": "link_target_type_mismatch", "dataset": "links.csv",
                                   "link_type": row["link_type"], "row": row_number})
            try:
                start_date, end_date = _date(row.get("valid_from", "")), _date(row.get("valid_to", ""))
            except ValueError:
                errors.append({"code": "invalid_temporal_date", "dataset": "links.csv", "row": row_number})
                continue
            if start_date and end_date and end_date < start_date:
                errors.append({"code": "invalid_temporal_interval", "dataset": "links.csv", "row": row_number})

    native_errors, native_counts = _native_adapter_errors(
        out_dir, spec, object_keys, owner, link_rows
    )
    errors.extend(native_errors)
    return {
        "status": "BLOCKED" if errors else "READY_FOR_REVIEW",
        "errors": errors,
        "warnings": warnings,
        "counts": {
            "object_types_declared": declared,
            "object_datasets_present": present,
            "object_rows": sum(row_counts.values()),
            "link_rows": link_rows_count,
            **native_counts,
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
