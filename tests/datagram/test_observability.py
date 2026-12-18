"""The metrics endpoint for external monitoring: off by default, token-only, content-free."""
from __future__ import annotations

TOKEN = "metrics-example-token-0123456789abcdef"


def test_metrics_off_without_token(dg):
    assert dg.client.get("/api/dg/system/metrics").status_code == 404


def test_metrics_need_the_token_and_carry_no_content(dg_with):
    dg = dg_with(metrics_token=TOKEN)
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    from fastapi.testclient import TestClient
    anon = TestClient(dg.app)
    assert anon.get("/api/dg/system/metrics").status_code == 401
    assert anon.get("/api/dg/system/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = anon.get("/api/dg/system/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["jobs"]["completed_24h"] == 4 and m["jobs"]["failed_24h"] == 0
    assert m["database"]["up"] == 1  # numeric, so a Grafana threshold can alert on it
    assert m["totals"]["objects"] > 0 and m["timeline"] and m["stage_seconds_p95"]
    # Aggregates only: no filenames, values, workspace ids or emails.
    for leak in ("customers.csv", "Acme", "C004", ws, "@"):
        assert leak not in r.text
