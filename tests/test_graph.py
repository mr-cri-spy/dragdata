from dragdata.engine import select_rule
from dragdata.graph import build_demo_graph


def make_graph():
    return build_demo_graph(
        2025, select_rule(2025),
        [
            {"amount": 120000, "document_id": "SYNTHETIC-W2-A"},
            {"amount": 80000, "document_id": "SYNTHETIC-W2-B"}
        ],
        200000
    )


def test_graph_has_distinct_rule_formula_run_and_output_nodes():
    kinds = {node["kind"] for node in make_graph().as_dict()["nodes"]}
    assert {"SourceField", "RuleVersion", "Calculation", "CalculationRun",
            "TaxConcept", "OutputField"} <= kinds


def test_explanation_includes_upstream_sources_and_rule():
    trace = make_graph().explain("output:1040-line-1a:2025")
    ids = {node["id"] for node in trace["nodes"]}
    assert "synthetic:w2-1:box-1:2025" in ids
    assert "synthetic:w2-2:box-1:2025" in ids
    assert "rule:wage-aggregation:2025-demo-v1" in ids
    assert "calculation-run:wage-aggregation:2025:synthetic-demo" in ids
