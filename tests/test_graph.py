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


def test_temporal_snapshot_filters_nodes_and_edges_on_both_clocks():
    from datetime import date, datetime, timezone

    from dragdata.graph import TaxKnowledgeGraph

    graph = TaxKnowledgeGraph()
    graph.add_node(
        "source", kind="SourceDocument",
        valid_from="2025-01-01", valid_to="2025-12-31",
        recorded_at="2025-02-01T00:00:00+00:00",
    )
    graph.add_node("concept", kind="TaxConcept")
    graph.add_node(
        "future", kind="RuleVersion",
        valid_from="2025-01-01", valid_to="2025-12-31",
        recorded_at="2025-04-01T00:00:00+00:00",
    )
    graph.add_edge(
        "source", "concept", "SUPPORTS",
        valid_from="2025-03-01", valid_to="2025-10-31",
        recorded_at="2025-03-15T00:00:00+00:00",
    )

    before_recording = graph.temporal_snapshot(
        date(2025, 6, 1), datetime(2025, 2, 20, tzinfo=timezone.utc)
    )
    assert "source" in before_recording.graph
    assert "future" not in before_recording.graph
    assert before_recording.graph.number_of_edges() == 0

    active = graph.temporal_snapshot(
        date(2025, 6, 1), datetime(2025, 6, 1, tzinfo=timezone.utc)
    )
    assert active.graph.has_edge("source", "concept")

    outside_validity = graph.temporal_snapshot(
        date(2025, 11, 1), datetime(2025, 12, 1, tzinfo=timezone.utc)
    )
    assert outside_validity.graph.number_of_edges() == 0


def test_temporal_snapshot_requires_timezone_aware_system_time():
    from datetime import date, datetime

    import pytest

    from dragdata.graph import TaxKnowledgeGraph

    with pytest.raises(ValueError, match="timezone-aware"):
        TaxKnowledgeGraph().temporal_snapshot(date(2025, 1, 1), datetime(2025, 1, 1))
