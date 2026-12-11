import csv

from fastapi.testclient import TestClient
from rdflib import Literal

from dragdata.api import app
from dragdata.foundry_export import export, ontology_spec
from dragdata.reconcile_package import salt_limit_2025
from dragdata.tax_catalog import build_catalog
from dragdata.temporal_rdf import DD, to_rdf, validate

client = TestClient(app)


def test_temporal_rdf_conforms_to_shacl():
    ok, report = validate(to_rdf(build_catalog()[0]))
    assert ok, report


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
