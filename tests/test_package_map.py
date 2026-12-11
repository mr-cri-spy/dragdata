from dragdata.graph import build_2025_package_map


def test_package_map_has_all_sanitised_input_and_output_documents():
    graph = build_2025_package_map()
    nodes = graph.as_dict()["nodes"]
    inputs = [n for n in nodes if n["kind"] == "SourceDocument"]
    outputs = [n for n in nodes if n["kind"] == "OutputForm"]
    assert len(inputs) == 17
    assert len(outputs) == 18
    assert all(n["privacy"] == "document_category_only" for n in inputs)


def test_form_1040_trace_reaches_capital_gain_source_and_rule():
    trace = build_2025_package_map().explain("output:form1040:2025")
    ids = {node["id"] for node in trace["nodes"]}
    assert "input:1099b:1" in ids
    assert "output:form8949:2025" in ids
    assert "output:scheduled:2025" in ids
    assert "rule:8949-instructions-2025" in ids


def test_package_map_marks_missing_evidence_and_conditional_paths():
    graph = build_2025_package_map()
    nodes = graph.as_dict()["nodes"]
    evidence = [n for n in nodes if n["kind"] == "EvidenceNeeded"]
    assert len(evidence) == 3
    edges = graph.as_dict()["edges"]
    assert any(e.get("evidence_status") == "conditional" for e in edges)
    assert any(e.get("evidence_status") == "missing_from_inventory" for e in edges)
