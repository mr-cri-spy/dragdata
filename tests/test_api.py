from fastapi.testclient import TestClient
from dragdata.api import app

client = TestClient(app)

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

def test_unsupported_year_is_rejected():
    response = client.post(
        "/demo/wage-aggregation",
        json={"tax_year": 2026, "amounts": [100]}
    )
    assert response.status_code == 422
