"""Foundry action, function, role and separation-of-duties checks in the preflight.

These check the DragData ontology specification only. Nothing here was deployed or
validated in a Foundry tenant.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from dragdata.foundry_export import ontology_spec
from dragdata.foundry_preflight import _action_errors, validate_export

COMMITTED = Path(__file__).resolve().parents[1] / "foundry" / "datasets"


def _codes(spec: dict) -> list[str]:
    return [e["code"] for e in _action_errors(spec)]


def _action(spec: dict, name: str) -> dict:
    return next(a for a in spec["actionTypes"] if a["apiName"] == name)


def test_committed_export_has_no_preflight_errors_or_warnings():
    report = validate_export(COMMITTED)
    assert report["status"] == "READY_FOR_REVIEW"
    assert report["errors"] == [] and report["warnings"] == []


def test_every_action_is_fully_specified():
    spec = ontology_spec()
    assert _codes(spec) == []
    for action in spec["actionTypes"]:
        assert action["parameters"] and action["requiredRole"] and action["submissionCriteria"], action["apiName"]


def test_rule_versions_are_recorded_and_approved_by_different_roles():
    spec = ontology_spec()
    assert _action(spec, "recordRuleVersion")["requiredRole"] != _action(spec, "approveCandidateMapping")["requiredRole"]
    spec = copy.deepcopy(spec)
    _action(spec, "approveCandidateMapping")["requiredRole"] = _action(spec, "recordRuleVersion")["requiredRole"]
    assert _codes(spec) == ["separation_of_duties_violated"]


@pytest.mark.parametrize(("mutate", "code"), [
    (lambda s: _action(s, "recordRuleVersion")["parameters"].append(
        {"apiName": "x", "type": "string", "property": "not_a_property"}), "action_parameter_property_unknown"),
    (lambda s: _action(s, "recordRuleVersion")["parameters"][1].update(type="string"),
     "action_parameter_type_mismatch"),  # tax_year is declared integer
    (lambda s: _action(s, "attachEvidence")["parameters"][0].update(objectType="Nope"),
     "action_parameter_object_type_unknown"),
    (lambda s: _action(s, "markEvidenceMissing")["parameters"][2].update(type="text"), "action_parameter_type_unknown"),
    (lambda s: _action(s, "runCalculations").update(objectType="Nope"), "action_object_type_unknown"),
    (lambda s: _action(s, "runCalculations").update(requiredRole="admin"), "action_role_unknown"),
    (lambda s: _action(s, "runCalculations").update(function="notAFunction"), "action_function_unknown"),
    (lambda s: _action(s, "attachEvidence").update(linkType="NOT_A_LINK"), "action_link_type_unknown"),
    (lambda s: _action(s, "attachEvidence").update(kind="delete"), "action_kind_unknown"),
    (lambda s: _action(s, "attachEvidence").update(parameters=[]), "action_parameters_missing"),
    (lambda s: s["security"]["separationOfDuties"][0].update(actions=["recordRuleVersion", "nope"]),
     "separation_of_duties_action_unknown"),
])
def test_each_spec_defect_is_reported_by_name(mutate, code):
    spec = copy.deepcopy(ontology_spec())
    mutate(spec)
    assert _codes(spec) == [code]


def test_a_spec_defect_blocks_the_export_without_echoing_values(tmp_path):
    out = tmp_path / "export"
    shutil.copytree(COMMITTED, out)
    spec = json.loads((out / "ontology.json").read_text(encoding="utf-8"))
    _action(spec, "runCalculations")["requiredRole"] = "SECRET-ROLE-VALUE"
    (out / "ontology.json").write_text(json.dumps(spec), encoding="utf-8")
    report = validate_export(out)
    assert report["status"] == "BLOCKED"
    assert report["errors"] == [{"code": "action_role_unknown", "action": "runCalculations"}]
    assert "SECRET-ROLE-VALUE" not in json.dumps(report)


def test_rule_versions_carry_their_formula_and_runs_carry_properties_json():
    import csv
    with (COMMITTED / "objects_RuleVersion.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows and all(r["formula"] for r in rows)
    for name in ("objects_Dependency.csv", "objects_CalculationRun.csv"):
        with (COMMITTED / name).open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert rows and all(json.loads(r["properties_json"]) is not None for r in rows), name
