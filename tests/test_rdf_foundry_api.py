import csv
from decimal import Decimal

from fastapi.testclient import TestClient
from rdflib import Literal, RDF, XSD

from dragdata.api import app
from dragdata.foundry_export import export, ontology_spec
from dragdata.reconcile_package import salt_limit_2025
from dragdata.tax_catalog import build_catalog
from dragdata.temporal_rdf import DD, TAX, _uri, to_rdf, validate

client = TestClient(app)


def test_temporal_rdf_conforms_to_shacl():
    ok, report = validate(to_rdf(build_catalog()[0]))
    assert ok, report


def test_rdf_preserves_full_runtime_provenance_for_nodes_and_arcs():
    kg = build_catalog()[0]
    graph = to_rdf(kg)
    for item in [*kg.nodes, *kg.edges]:
        subject = _uri(item.version_id)
        p = item.provenance
        assert (subject, DD.sourceTitle, Literal(p.source_title)) in graph
        assert (subject, DD.confidence, Literal(Decimal(str(p.confidence)), datatype=XSD.decimal)) in graph
        assert (subject, DD.note, Literal(p.note)) in graph
        if p.source_publication_date is not None:
            assert (subject, DD.sourcePublicationDate, Literal(p.source_publication_date)) in graph


def test_shacl_rejects_arc_without_rule_version():
    g = to_rdf(build_catalog()[0])
    arc = next(s for s in g.subjects(DD.relationship, Literal("PRODUCES")))
    g.remove((arc, DD.ruleVersion, None))
    ok, _ = validate(g)
    assert not ok


def test_foundry_export_is_complete_and_synthetic(tmp_path):
    counts = export(tmp_path)
    assert counts["links"] > 200 and counts["objects_OutputField"] > 30
    rows = list(csv.DictReader((tmp_path / "calculation_runs_synthetic.csv").open()))
    assert {r["case_id"] for r in rows} == {"SYNTHETIC-MFJ-2024", "SYNTHETIC-MFJ-2025"}
    spec = ontology_spec()
    names = {o["apiName"] for o in spec["objectTypes"]}
    assert {"TaxCase", "SourceDocument", "TaxRule", "RuleVersion", "Evidence", "ReconciliationResult"} <= names
    assert {lt["apiName"] for lt in spec["linkTypes"]} >= {"CONTAINS_FIELD", "MAPS_TO", "DEPENDS_ON", "CALCULATED_BY",
                                                         "GOVERNED_BY", "VALID_FOR", "DERIVED_FROM", "SUPPORTED_BY",
                                                         "RECONCILED_AGAINST"}
    assert len(spec["workshopApp"]["views"]) == 12
    assert "not deployed" in spec["status"]


def test_salt_worksheet_2025():
    from decimal import Decimal as D
    assert salt_limit_2025(D("208200")) == D("40000")
    assert salt_limit_2025(D("550000")) == D("25000")
    assert salt_limit_2025(D("700000")) == D("10000")


def test_api_v2_endpoints():
    r = client.get("/v2/lineage/src:w2:box1", params={"tax_year": 2024}).json()
    assert "out:1040:wages" in {n["id"] for n in r["nodes"]}
    assert client.get("/v2/lineage/src:evidence:schedule-1a", params={"tax_year": 2024}).status_code == 404
    assert client.get("/v2/resolve-line", params={"form": "1040", "line": "13a", "tax_year": 2026}).json()[
        "logical_fields"] == ["out:1040:schedule-1a-deductions"]
    calc = client.get("/v2/calculate/synthetic", params={"tax_year": 2025, "drop": ["src:evidence:medical"]}).json()
    assert calc["missing_evidence"][0]["node"] == "src:evidence:medical"
    assert client.get("/v2/compare/src:w2:box1").json()["changes"]
    assert client.get("/v2/history/param:std-deduction-mfj").status_code == 200
    assert client.get("/v2/foundry/ontology").json()["ontologyApiName"] == "dragdata-tax"


def test_reviewer_journey_w2_source_to_rule_version_and_output():
    trace = client.get(
        "/v2/lineage/src:w2:box1",
        params={"tax_year": 2025, "direction": "downstream"},
    )
    assert trace.status_code == 200
    body = trace.json()
    assert body["terminals"] == ["out:1040:amount-owed", "out:1040:refund"]

    wage_path = next(
        path for path in body["paths"]
        if any(arc["rule_version"] == "wages@2025" for arc in path["arcs"])
    )
    assert wage_path["nodes"][0]["id"] == "src:w2:box1"
    assert "calc:wages" in {node["id"] for node in wage_path["nodes"]}
    assert "out:1040:wages" in {node["id"] for node in wage_path["nodes"]}
    wage_arc = next(arc for arc in wage_path["arcs"] if arc["rule_version"] == "wages@2025")
    assert wage_arc["source_reference"].startswith("https://www.irs.gov/")

    result = client.get("/v2/calculate/synthetic", params={"tax_year": 2025})
    assert result.status_code == 200
    calculated = result.json()
    evidence = next(item for item in calculated["evidence_register"] if item["node"] == "src:w2:box1")
    assert evidence["status"] == "PROVIDED"
    wage_output = calculated["outputs"]["out:1040:wages"]
    assert wage_output == {"printed_line": "1a", "value": "200000", "status": "COMPUTED"}
    wage_run = next(run for run in calculated["runs"] if run["calc_id"] == "wages")
    assert wage_run["rule_version"] == "wages@2025"
    assert wage_run["source_reference"].startswith("https://www.irs.gov/")


def test_rdf_iris_are_injective():
    from dragdata.temporal_rdf import _uri
    assert _uri("rule:a@2025") != _uri("rule/a@2025")


def test_foundry_links_resolve_to_object_version_keys(tmp_path):
    export(tmp_path)
    keys = set()
    for f in tmp_path.glob("objects_*.csv"):
        if f.name in ("objects_Dependency.csv", "objects_CalculationRun.csv"):
            continue
        keys |= {r["version_id"] for r in csv.DictReader(f.open())}
    links = list(csv.DictReader((tmp_path / "links.csv").open()))
    assert links and all(r["source_version_id"] in keys and r["target_version_id"] in keys for r in links)
    params = list(csv.DictReader((tmp_path / "objects_RuleParameter.csv").open()))
    assert any(r["logical_id"] == "param:salt-limit" for r in params)
    out = list(csv.DictReader((tmp_path / "objects_OutputField.csv").open()))
    assert any(r["logical_id"] == "out:1040:agi" and r["printed_line"] == "11a" for r in out)
    runs = list(csv.DictReader((tmp_path / "objects_CalculationRun.csv").open()))
    assert len({r["version_id"] for r in runs}) == len(runs) and all(r["label"] for r in runs)
    assert (tmp_path / "objects_Dependency.csv").exists()


def test_api_rejects_naive_as_of():
    c = TestClient(app)
    assert c.get("/v2/lineage/src:w2:box1", params={"as_of": "2026-12-12T00:00:00"}).status_code == 422
    assert c.get("/v2/calculate/synthetic", params={"as_of": "2026-12-12T00:00:00"}).status_code == 422


def test_shacl_rejects_node_without_source_reference():
    g = to_rdf(build_catalog()[0])
    node = next(g.subjects(DD.kind, None))
    g.remove((node, DD.sourceReference, None))
    ok, report = validate(g)
    assert not ok, report


def test_rdf_projects_every_runtime_kind_to_explicit_owl_domain_class():
    kg = build_catalog()[0]
    graph = to_rdf(kg)
    expected = {
        "TaxYear": TAX.TaxYear,
        "TaxField": TAX.SourceFieldVersion,
        "Evidence": TAX.EvidenceAssertion,
        "TaxRule": TAX.TaxRule,
        "Calculation": TAX.Calculation,
        "RuleVersion": TAX.TaxRuleVersion,
        "OutputField": TAX.OutputFieldVersion,
    }
    assert {node.kind for node in kg.nodes} == set(expected)
    for node in kg.nodes:
        assert (_uri(node.version_id), RDF.type, expected[node.kind]) in graph


def test_rdf_fails_closed_for_unmapped_runtime_kind():
    from dataclasses import replace

    kg = build_catalog()[0]
    kg.nodes[0] = replace(kg.nodes[0], kind="UnmappedKind")
    try:
        to_rdf(kg)
    except ValueError as exc:
        assert "No OWL domain-class mapping" in str(exc)
    else:
        raise AssertionError("Unmapped runtime kind must not silently become generic RDF")


def test_parameter_bearing_tax_rules_also_receive_rule_parameter_class():
    kg = build_catalog()[0]
    graph = to_rdf(kg)
    parameter_rules = [
        node for node in kg.nodes
        if node.kind == "TaxRule" and node.properties.get("parameter_value") is not None
    ]
    assert parameter_rules
    for node in parameter_rules:
        subject = _uri(node.version_id)
        assert (subject, RDF.type, TAX.TaxRule) in graph
        assert (subject, RDF.type, TAX.RuleParameter) in graph


def test_rdf_projects_runtime_arcs_as_explicit_owl_object_properties():
    kg = build_catalog()[0]
    graph = to_rdf(kg)
    expected = {
        "INPUT_TO": (TAX.consumes, True),
        "PRODUCES": (TAX.produces, False),
        "MAPS_TO": (TAX.mapsTo, False),
        "GOVERNED_BY": (TAX.usesRuleVersion, False),
        "VALID_FOR": (TAX.validFor, False),
    }
    assert {edge.relationship for edge in kg.edges} == set(expected)
    for edge in kg.edges:
        predicate, inverse = expected[edge.relationship]
        source = next(
            node for node in kg.nodes
            if node.node_id == edge.source
            and node.temporal.valid_from <= edge.temporal.valid_from
            and (node.temporal.valid_to is None or (
                edge.temporal.valid_to is not None
                and node.temporal.valid_to >= edge.temporal.valid_to
            ))
        )
        target = next(
            node for node in kg.nodes
            if node.node_id == edge.target
            and node.temporal.valid_from <= edge.temporal.valid_from
            and (node.temporal.valid_to is None or (
                edge.temporal.valid_to is not None
                and node.temporal.valid_to >= edge.temporal.valid_to
            ))
        )
        subject, obj = (_uri(target.version_id), _uri(source.version_id)) if inverse else (
            _uri(source.version_id), _uri(target.version_id)
        )
        assert (subject, predicate, obj) in graph
        # The reified arc remains present so its temporal/provenance metadata is not lost.
        assert (_uri(edge.version_id), RDF.type, DD.Arc) in graph


def test_rdf_fails_closed_for_unmapped_runtime_relationship():
    from dataclasses import replace

    kg = build_catalog()[0]
    kg.edges[0] = replace(kg.edges[0], relationship="UNMAPPED_RELATIONSHIP")
    try:
        to_rdf(kg)
    except ValueError as exc:
        assert "No OWL object-property mapping" in str(exc)
    else:
        raise AssertionError("Unmapped runtime relationship must fail closed")
