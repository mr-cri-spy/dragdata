"""The Foundry acceptance checklist quotes row counts; keep them equal to the committed export."""
from __future__ import annotations

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_acceptance_checklist_row_counts_match_the_committed_export():
    text = (ROOT / "docs" / "FOUNDRY_DEPLOYMENT_ACCEPTANCE.md").read_text(encoding="utf-8")
    quoted = {name: int(rows) for name, rows in re.findall(r"`(\w+)` \| (\d+)", text)}
    actual = {}
    for path in sorted((ROOT / "foundry" / "datasets").glob("*.csv")):
        with path.open(encoding="utf-8", newline="") as handle:
            actual[path.stem] = sum(1 for _ in csv.DictReader(handle))
    assert quoted == actual


def test_foundry_tenant_contracts_match_the_manifest_and_remain_unclaimed():
    import json

    ontology = json.loads((ROOT / "src" / "dragdata" / "foundry" / "ontology.json").read_text(encoding="utf-8"))
    plan = json.loads((ROOT / "foundry" / "datasets" / "native_ontology_plan.json").read_text(encoding="utf-8"))

    action_doc = (ROOT / "docs" / "FOUNDRY_ACTION_GOVERNANCE.md").read_text(encoding="utf-8")
    osdk_doc = (ROOT / "docs" / "FOUNDRY_OSDK_APPLICATION_CONTRACT.md").read_text(encoding="utf-8")
    workshop_doc = (ROOT / "docs" / "FOUNDRY_WORKSHOP_ACCEPTANCE.md").read_text(encoding="utf-8")
    superrepo_doc = (ROOT / "docs" / "FOUNDRY_SUPERREPO_BOOTSTRAP.md").read_text(encoding="utf-8")
    acceptance_doc = (ROOT / "docs" / "FOUNDRY_DEPLOYMENT_ACCEPTANCE.md").read_text(encoding="utf-8")

    assert len(ontology["objectTypes"]) == 17
    assert len(ontology["actionTypes"]) == 5
    assert len(ontology["workshopApp"]["views"]) == 12
    assert len(plan["concreteLinkPairs"]) == 34
    assert len(plan["relationshipBacking"]["sourceForeignKeyProperties"]) + len(
        plan["relationshipBacking"]["targetForeignKeyProperties"]
    ) == 24

    for action in ontology["actionTypes"]:
        assert action["apiName"] in action_doc
    for view in ontology["workshopApp"]["views"]:
        assert view.split(". ", 1)[-1] in workshop_doc
    for function_name in ("lineage", "compareYears", "resolvePrintedLine", "runCase"):
        assert function_name in osdk_doc

    assert "foundry import ontology" in superrepo_doc
    assert "deployment_record.template.json" in acceptance_doc
    assert "No Developer Console application" in osdk_doc
    assert "No Workshop application" in workshop_doc
    assert plan["status"] == "LOCAL_PLAN_ONLY_NOT_DEPLOYED"


def test_deployment_evidence_template_is_blank_and_contains_no_secrets():
    import json

    template = json.loads(
        (ROOT / "foundry" / "deployment" / "deployment_record.template.json").read_text(encoding="utf-8")
    )
    assert template["status"] == "NOT_STARTED_NO_FOUNDRY_TENANT"
    assert template["classification"] == "SYNTHETIC_ONLY"
    assert template["project"]["projectRid"] is None
    assert template["project"]["ontologyRid"] is None
    assert template["datasets"] == []
    assert template["approvals"]["approvedBy"] is None

    serialized = json.dumps(template).lower()
    assert "client_secret" not in serialized
    assert "access_token" not in serialized
    assert "taxpayer_name" not in serialized
