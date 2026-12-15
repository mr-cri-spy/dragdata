from fastapi.testclient import TestClient
from dragdata.api import app

client = TestClient(app)


def test_home_serves_interactive_demo():
    response = client.get("/")
    assert response.status_code == 200
    assert "Explainable tax intelligence" in response.text
    assert "Choose a return line" in response.text
    assert "Technical details" in response.text


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["mode"] == "synthetic_demo"


def test_demo_calculation_returns_lineage():
    response = client.post(
        "/demo/wage-aggregation",
        json={"tax_year": 2025, "amounts": [120000, 80000]}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["result"] == 200000
    assert body["lineage"]["target"] == "output:1040-line-1a:2025"


def test_historical_knowledge_time_is_respected():
    response = client.post(
        "/demo/wage-aggregation",
        json={"tax_year": 2025, "amounts": [100], "as_of": "2026-01-01T00:00:00Z"}
    )
    assert response.status_code == 422


def test_unsupported_year_is_rejected():
    response = client.post(
        "/demo/wage-aggregation",
        json={"tax_year": 2026, "amounts": [100]}
    )
    assert response.status_code == 422


def test_2025_package_map_endpoint():
    response = client.get("/graph/package-map")
    assert response.status_code == 200
    assert len([n for n in response.json()["nodes"] if n["kind"] == "SourceDocument"]) == 17


def test_reviewer_workspace_route_serves_impact_and_comparison_controls():
    response = client.get("/review-workspace")
    assert response.status_code == 200
    assert "Impact &amp; tax-year comparison" in response.text
    assert "run-impact" in response.text
    assert "run-compare" in response.text


def test_impact_lineage_endpoint_reports_downstream_outputs():
    response = client.get("/v2/lineage/src:w2:box1?tax_year=2025&direction=downstream")
    assert response.status_code == 200
    body = response.json()
    assert body["start"] == "src:w2:box1"
    assert body["terminals"] == ["out:1040:amount-owed", "out:1040:refund"]
    assert body["path_count"] > 0


def test_year_comparison_endpoint_classifies_real_graph_changes():
    response = client.get("/v2/compare/src:evidence:state-local-taxes?years=2024&years=2025")
    assert response.status_code == 200
    body = response.json()
    kinds = {change["type"] for change in body["changes"]}
    assert "unchanged" in kinds
    assert "rule_changed" in kinds
