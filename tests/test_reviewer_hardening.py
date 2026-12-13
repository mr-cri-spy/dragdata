"""Regression tests for defects found in the 2026-12-13 reviewer-readiness audit."""
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.calc_engine import KnowledgeUnavailable, run_case, synthetic_case
from dragdata.foundry_export import ontology_spec
from dragdata.foundry_preflight import validate_export
from dragdata.scenarios import CORRECTED_AT, correction_graph, correction_replay
from dragdata.tax_catalog import FLOW_RELATIONSHIPS, RECORDED, build_catalog
from dragdata.temporal_kg import lineage

client = TestClient(app)
BEFORE_ANY_KNOWLEDGE = "2020-01-01T00:00:00Z"


def test_calculation_before_any_knowledge_fails_loudly():
    with pytest.raises(KnowledgeUnavailable):
        run_case(synthetic_case(2025), as_of=datetime(2020, 1, 1, tzinfo=UTC))
    for url in ("/v2/calculate/synthetic", "/v2/lineage/src:w2:box1"):
        assert client.get(url, params={"as_of": BEFORE_ANY_KNOWLEDGE}).status_code == 422


def test_mistyped_evidence_id_is_rejected_not_ignored():
    r = client.get("/v2/calculate/synthetic", params={"drop": "src:typo"})
    assert r.status_code == 422 and "src:typo" in r.json()["detail"]
    case = synthetic_case(2025)
    case["sources"]["src:w2:box99"] = [1]
    with pytest.raises(ValueError, match="src:w2:box99"):
        run_case(case)


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "not-a-number"])
def test_engine_rejects_non_finite_amounts(amount):
    case = synthetic_case(2025)
    case["sources"]["src:w2:box1"] = [amount]
    with pytest.raises(ValueError):
        run_case(case)


@pytest.mark.parametrize("amounts", ["[NaN]", "[Infinity]", "[1e308,1e308]", "[-1]"])
def test_wage_demo_rejects_bad_amounts_without_echoing_them(amounts):
    r = client.post("/demo/wage-aggregation", content=f'{{"tax_year":2025,"amounts":{amounts}}}',
                    headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert all("input" not in error for error in r.json()["detail"])


def test_compare_validates_node_and_years():
    assert client.get("/v2/compare/does-not-exist").status_code == 404
    for years in ([2025], [2025, 2025], [1900, 3000]):
        assert client.get("/v2/compare/src:w2:box1", params={"years": years}).status_code == 422


def test_unmodelled_year_is_not_reported_as_rules_removed():
    body = client.get("/v2/compare/out:1040:qbi-deduction", params={"years": [2025, 2026]}).json()
    types = [c["type"] for c in body["changes"]]
    assert "rules_not_modelled" in types and "arc_removed" not in types
    assert any(c.get("property") == "printed_line" for c in body["changes"])


def test_correction_cannot_change_logical_identity():
    kg, _ = build_catalog()
    node = next(n for n in kg.nodes if n.version_id == "param:salt-limit@2025")
    with pytest.raises(ValueError, match="identity"):
        kg.supersede(node.version_id, datetime(2026, 12, 12, tzinfo=UTC),
                     replace(node, node_id="param:other", version_id="other"))


def test_historical_result_is_reconstructed_after_a_correction():
    replay = correction_replay()
    assert replay["record_times"] == "SIMULATED"
    assert replay["changed_outputs"]["out:1040:taxable-income"] == {"before": "178200", "after": "176700"}
    assert [v["parameter_value"] for v in replay["versions"]] == [30000, 31500]
    # Asking again, after the correction exists, still yields the original answer.
    again = correction_replay()
    assert again["before"]["reproducibility_hash"] == replay["before"]["reproducibility_hash"]
    assert replay["before"]["reproducibility_hash"] != replay["after"]["reproducibility_hash"]
    # The replay never mutates the published catalogue.
    kg, _ = build_catalog()
    assert not any(n.temporal.superseded_at for n in kg.nodes)
    assert correction_graph().snapshot(2025, RECORDED).nodes["param:std-deduction-mfj"]["parameter_value"] == 30000
    assert correction_graph().snapshot(2025, CORRECTED_AT).nodes["param:std-deduction-mfj"]["parameter_value"] == 31500


def test_fingerprint_covers_version_content_not_only_ids():
    kg, _ = build_catalog()
    original = run_case(synthetic_case(2025), as_of=RECORDED)["knowledge_fingerprint"]
    index = next(i for i, n in enumerate(kg.nodes) if n.version_id == "param:salt-limit@2025")
    kg.nodes[index] = replace(kg.nodes[index], provenance=replace(
        kg.nodes[index].provenance, source_reference="https://example.invalid/changed"))
    assert run_case(synthetic_case(2025), as_of=RECORDED, kg=kg)["knowledge_fingerprint"] != original


@pytest.mark.parametrize("year", [2024, 2025])
def test_blocked_outputs_are_exactly_the_lineage_downstream_of_the_evidence(year):
    kg, _ = build_catalog()
    graph = kg.snapshot(year)
    for source in synthetic_case(year)["sources"]:
        runs = run_case(synthetic_case(year, (source,)))["runs"]
        blocked = {r["output_field"] for r in runs if r["status"] == "BLOCKED"}
        reached = lineage(graph, source, relationships=FLOW_RELATIONSHIPS)["nodes"]
        assert blocked == {n["id"] for n in reached if n["id"].startswith("out:")}, source


def test_each_year_cites_its_own_medical_floor_instructions():
    for year in (2024, 2025):
        kg, _ = build_catalog()
        node = kg.snapshot(year).nodes["param:medical-floor-rate"]
        assert node["source_publication_date"].startswith(str(year))


def _documents():
    return [{"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000},
            {"document_id": "SYNTHETIC-W2-B", "field": "src:w2:box1", "amount": 80000},
            {"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box2", "amount": 18000}]


def test_register_synthetic_w2_and_trace_it_to_the_output():
    r = client.post("/v2/calculate/evidence", json={
        "data_classification": "SYNTHETIC", "tax_year": 2025, "documents": _documents()})
    assert r.status_code == 200
    body = r.json()
    assert body["outputs"]["out:1040:wages"] == {"printed_line": "1a", "value": "200000",
                                                 "status": "COMPUTED"}
    wages = next(e for e in body["evidence_register"] if e["node"] == "src:w2:box1")
    assert wages["document_ids"] == ["SYNTHETIC-W2-A", "SYNTHETIC-W2-B"]
    assert body["outputs"]["out:1040:taxable-income"]["status"] == "BLOCKED"
    assert body["missing_evidence"]


@pytest.mark.parametrize("patch", [
    {"data_classification": "PRIVATE"},
    {"documents": [{"document_id": "REAL-123", "field": "src:w2:box1", "amount": 1}]},
    {"documents": [{"document_id": "SYNTHETIC-A", "field": "src:nope", "amount": 1}]},
    {"documents": [{"document_id": "SYNTHETIC-A", "field": "src:w2:box1", "amount": 1}] * 2},
    {"not_applicable": ["src:w2:box1"]},
])
def test_evidence_registration_rejects_unsafe_or_inconsistent_requests(patch):
    request = {"data_classification": "SYNTHETIC", "tax_year": 2025, "documents": _documents(), **patch}
    assert client.post("/v2/calculate/evidence", json=request).status_code == 422


def test_committed_foundry_datasets_pass_preflight_and_match_the_ontology():
    """CI only validated a fresh export; the committed folder is what a reviewer opens."""
    datasets = Path(__file__).parents[1] / "foundry" / "datasets"
    assert json.loads((datasets / "ontology.json").read_text(encoding="utf-8")) == ontology_spec()
    assert validate_export(datasets)["status"] == "READY_FOR_REVIEW"

def test_calculation_catalogue_documentation_matches_temporal_catalogue_provenance():
    """The human-readable catalogue must not drift from the executable source of truth."""
    catalogue = Path(__file__).parents[1] / "docs" / "CALCULATION_CATALOGUE.md"
    kg, _ = build_catalog()
    expected = {
        (node.node_id.removeprefix("calc:"), node.tax_year): node.provenance.verification_status
        for node in kg.nodes
        if node.kind == "Calculation" and node.tax_year is not None
    }

    documented = {}
    for line in catalogue.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ") or line.startswith("|---"):
            continue
        columns = [column.strip() for column in line.strip("|").split("|")]
        if len(columns) < 10 or columns[0] == "Calc":
            continue
        calc_id, year, status = columns[0], int(columns[1]), columns[6]
        documented[(calc_id, year)] = status

    assert documented == expected
