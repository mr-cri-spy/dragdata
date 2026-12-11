from dragdata.graph import build_2025_package_map


def test_package_map_has_all_sanitised_input_and_output_documents():
    graph = build_2025_package_map()
    nodes = graph.as_dict()["nodes"]
    inputs = [n for n in nodes if n["kind"] == "SourceDocument"]
    outputs = [n for n in nodes if n["kind"] == "OutputForm"]
    assert len(inputs) == 17
    assert len(outputs) == 18
    assert all(n["privacy"] == "document_category_only" for n in inputs)


def test_package_map_contains_year_specific_field_versions():
    nodes = build_2025_package_map().as_dict()["nodes"]
    fields = [n for n in nodes if n["kind"] == "FieldVersion"]
    assert any(n["field_identifier"] == "7a" and n["form_version_id"] == "form1040-2025" for n in fields)
    assert any(n["field_identifier"] == "13" and n["form_version_id"] == "form8889-2025" for n in fields)


def test_form_1040_capital_gain_field_trace_reaches_source_and_rule():
    trace = build_2025_package_map().explain("field:form1040:2025:7a")
    ids = {node["id"] for node in trace["nodes"]}
    assert "input:1099b:1" in ids
    assert "output:form8949:2025" in ids
    assert "output:scheduled:2025" in ids
    assert "rule:8949-instructions-2025" in ids


def test_hsa_field_trace_reaches_schedule_1_and_form_8889():
    trace = build_2025_package_map().explain("field:schedule1:2025:13")
    ids = {node["id"] for node in trace["nodes"]}
    assert "output:form8889:2025" in ids
    assert "input:5498sa:1" in ids


def test_form_8959_tax_and_withholding_are_separate_paths():
    graph = build_2025_package_map()
    tax_trace = graph.explain("field:form1040:2025:23")
    tax_ids = {node["id"] for node in tax_trace["nodes"]}
    assert "field:form8959:2025:18" in tax_ids
    assert "field:schedule2:2025:11" in tax_ids
    withholding_trace = graph.explain("field:form1040:2025:25c")
    withholding_ids = {node["id"] for node in withholding_trace["nodes"]}
    assert "field:form8959:2025:24" in withholding_ids
    assert "field:form8959:2025:19" in withholding_ids
    assert "input:w2:1" in withholding_ids


def test_package_map_marks_missing_evidence_and_conditional_paths():
    graph = build_2025_package_map()
    nodes = graph.as_dict()["nodes"]
    evidence = [n for n in nodes if n["kind"] == "EvidenceNeeded"]
    assert len(evidence) == 4
    edges = graph.as_dict()["edges"]
    assert any(e.get("evidence_status") == "conditional" for e in edges)
    assert any(e.get("evidence_status") == "missing_from_inventory" for e in edges)
