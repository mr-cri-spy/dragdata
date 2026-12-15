"""Source-to-output trace: document -> source field -> calculation -> rule version -> output."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.calc_engine import run_case, synthetic_case
from dragdata.lineage_trace import BLOCKED, SUPPORTED, UNSUPPORTED, trace_output

client = TestClient(app)
NA = ["src:evidence:qbi", "src:evidence:schedule-1a", "src:evidence:capital-gain",
      "src:evidence:1040-lines-1b-1h", "src:evidence:1040-line-4b", "src:evidence:1040-line-5b",
      "src:evidence:1040-line-6b", "src:evidence:schedule-1-line-10", "src:evidence:schedule-1-line-26",
      "src:evidence:schedule-b-line-3", "src:evidence:salt-worksheet-line-3e",
      # Schedule B line 1 gates: 1099-INT box 3, other line 1 interest, line 1 subtractions.
      "src:1099int:box3", "src:evidence:schedule-b-line1-other", "src:evidence:schedule-b-line1-subtractions"]


def _all_fields_case(drop: str | None = None) -> dict:
    sources = synthetic_case(2025)["sources"]
    docs = []
    for field, amounts in sources.items():
        if amounts == "not_applicable" or field == drop or field in NA:
            continue
        for i, amount in enumerate(amounts):
            docs.append({"document_id": f"SYNTHETIC-{field.split(':')[1]}-{field.split(':')[-1]}-{i}",
                         "field": field, "amount": amount})
    return {"data_classification": "SYNTHETIC", "tax_year": 2025, "documents": docs,
            "not_applicable": NA}


def _nodes(tree):
    yield tree
    for child in tree.get("inputs", []):
        yield from _nodes(child)


def test_wages_trace_reaches_each_w2_document_with_rule_and_irs_source():
    body = {"data_classification": "SYNTHETIC", "tax_year": 2025, "documents": [
        {"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000},
        {"document_id": "SYNTHETIC-W2-B", "field": "src:w2:box1", "amount": 80000}]}
    r = client.post("/v2/trace/evidence", params={"output_field": "out:1040:wages"}, json=body)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["support"] == SUPPORTED and t["value"] == "200000"
    assert t["documents"] == ["SYNTHETIC-W2-A", "SYNTHETIC-W2-B"]
    step = t["trace"]
    assert step["rule_version"] == "wages@2025" and step["irs_source"].startswith("https://www.irs.gov/")
    leaf = step["inputs"][0]
    assert leaf["field"] == "src:w2:box1" and leaf["evidence_status"] == "PROVIDED"
    assert [d["amount"] for d in leaf["documents"]] == ["120000", "80000"]


def test_multi_step_trace_through_intermediate_outputs():
    r = client.post("/v2/trace/evidence", params={"output_field": "out:1040:taxable-income"},
                    json=_all_fields_case())
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["support"] == SUPPORTED and t["value"] is not None
    calcs = [n for n in _nodes(t["trace"]) if "calculation" in n]
    assert len(calcs) > 3 and all(n["rule_version"] and n["irs_source"] for n in calcs)
    assert "SYNTHETIC-w2-box1-0" in t["documents"]
    # The trace is a projection of the run: every step's value matches the run's output.
    calc = client.post("/v2/calculate/evidence", json=_all_fields_case()).json()
    for n in calcs:
        assert calc["outputs"][n["field"]]["value"] == n["value"]


def test_missing_evidence_blocks_with_null_not_zero():
    r = client.post("/v2/trace/evidence", params={"output_field": "out:1040:taxable-income"},
                    json=_all_fields_case(drop="src:w2:box1"))
    t = r.json()
    assert t["support"] == BLOCKED and t["value"] is None
    assert t["blocked_by"] == ["src:w2:box1"]
    leaf = next(n for n in _nodes(t["trace"]) if n["field"] == "src:w2:box1")
    assert leaf["value_used"] is None and leaf["documents"] == []


def test_evidence_without_document_ids_is_unsupported():
    case = synthetic_case(2025)  # built-in case: amounts but no registered documents
    t = trace_output(run_case(case), case, "out:1040:wages")
    assert t["support"] == UNSUPPORTED and t["unsupported"] == ["src:w2:box1"]


def test_document_amounts_must_reconcile_to_engine_value():
    case = _case = synthetic_case(2025)
    case["documents"] = {"src:w2:box1": ["SYNTHETIC-A", "SYNTHETIC-B"]}
    result = run_case(case)
    _case["sources"] = dict(case["sources"], **{"src:w2:box1": [120000, 1]})
    with pytest.raises(ValueError, match="documents total"):
        trace_output(result, _case, "out:1040:wages")


def test_document_count_must_match_amount_count():
    case = synthetic_case(2025)
    case["documents"] = {"src:w2:box1": ["SYNTHETIC-A"]}
    with pytest.raises(ValueError, match="1 document ids for 2 amounts"):
        trace_output(run_case(case), case, "out:1040:wages")


def test_unknown_output_fails_closed():
    r = client.post("/v2/trace/evidence", params={"output_field": "out:nope"},
                    json=_all_fields_case())
    assert r.status_code == 404


def test_trace_carries_knowledge_state_for_reproduction():
    a = client.post("/v2/trace/evidence", params={"output_field": "out:1040:wages"},
                    json=_all_fields_case()).json()
    b = client.post("/v2/trace/evidence", params={"output_field": "out:1040:wages"},
                    json=_all_fields_case()).json()
    assert a["knowledge_fingerprint"] == b["knowledge_fingerprint"]
    assert a["trace"] == b["trace"]


def test_rule_parameter_leaf_cites_the_version_in_force_at_as_of():
    from datetime import timedelta

    from dragdata.scenarios import CORRECTED_AT, NODE_ID, correction_graph, standard_deduction_case

    kg = correction_graph()
    case = standard_deduction_case()
    before = run_case(case, as_of=CORRECTED_AT - timedelta(seconds=1), kg=kg)
    after = run_case(case, as_of=CORRECTED_AT + timedelta(seconds=1), kg=kg)
    leaves = []
    for result in (before, after):
        field = next(r["output_field"] for r in result["runs"] if NODE_ID in r["inputs"])
        trace = trace_output(result, case, field, kg=kg)
        leaves.append(next(n for n in _nodes(trace["trace"]) if n["field"] == NODE_ID))
    assert [leaf["value_used"] for leaf in leaves] == ["30000", "31500"]
    assert leaves[0]["version_id"] != leaves[1]["version_id"]
    assert all(leaf["irs_source"].startswith("https://www.irs.gov/") for leaf in leaves)
