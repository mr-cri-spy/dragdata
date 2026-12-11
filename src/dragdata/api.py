"""FastAPI surface for the public, synthetic-data demonstrator."""
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .engine import aggregate_wages, demo_rule_catalog, select_rule
from .graph import build_2025_package_map, build_demo_graph

app = FastAPI(
    title="DragData Tax Knowledge Graph",
    version="0.1.0",
    description="Time-aware, explainable tax graph demonstrator using synthetic data only.",
)
STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


class WageDemoRequest(BaseModel):
    tax_year: int = Field(ge=2024, le=2025)
    amounts: list[float] = Field(min_length=1, max_length=20)
    document_ids: list[str] = Field(default_factory=list)
    as_of: datetime | None = None


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "project": "dragdata", "mode": "synthetic_demo"}


@app.get("/rules/versions")
def rule_versions(tax_year: int | None = Query(default=None, ge=2024, le=2025)) -> dict:
    rules = demo_rule_catalog()
    if tax_year is not None:
        rules = [r for r in rules if r.tax_year == tax_year]
    return {"items": [{
        "rule_id": r.rule_id, "version_id": r.version_id, "tax_year": r.tax_year,
        "valid_from": r.temporal.valid_from.isoformat(),
        "valid_to": r.temporal.valid_to.isoformat() if r.temporal.valid_to else None,
        "recorded_at": r.temporal.recorded_at.isoformat(), "status": r.status.value,
        "authority_level": r.authority_level, "source_uri": r.source_uri
    } for r in rules]}


@app.get("/rules/select")
def select_rule_endpoint(
    tax_year: int = Query(ge=2024, le=2025),
    as_of: datetime | None = None
) -> dict:
    try:
        rule = select_rule(tax_year, as_of)
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "rule_id": rule.rule_id, "version_id": rule.version_id,
        "tax_year": rule.tax_year, "valid_from": rule.temporal.valid_from.isoformat(),
        "valid_to": rule.temporal.valid_to.isoformat() if rule.temporal.valid_to else None,
        "recorded_at": rule.temporal.recorded_at.isoformat(),
        "as_of": (as_of or datetime.now().astimezone()).isoformat(),
        "status": rule.status.value, "source_uri": rule.source_uri
    }


@app.post("/demo/wage-aggregation")
def wage_aggregation(request: WageDemoRequest) -> dict:
    try:
        rule = select_rule(request.tax_year, request.as_of)
        result = aggregate_wages(request.tax_year, request.amounts, request.as_of)
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    docs = request.document_ids or [
        f"SYNTHETIC-W2-{i}" for i in range(1, len(request.amounts) + 1)
    ]
    inputs = [
        {"amount": amount, "document_id": docs[i] if i < len(docs) else f"SYNTHETIC-W2-{i+1}"}
        for i, amount in enumerate(request.amounts)
    ]
    graph = build_demo_graph(request.tax_year, rule, inputs, result["result"], request.as_of)
    result["graph"] = graph.as_dict()
    result["lineage"] = graph.explain(f"output:1040-line-1a:{request.tax_year}")
    return result


@app.get("/graph/demo")
def demo_graph(tax_year: int = Query(default=2025, ge=2024, le=2025)) -> dict:
    result = aggregate_wages(tax_year, [120000, 80000])
    rule = select_rule(tax_year)
    inputs = [
        {"amount": 120000, "document_id": "SYNTHETIC-W2-A"},
        {"amount": 80000, "document_id": "SYNTHETIC-W2-B"}
    ]
    return build_demo_graph(tax_year, rule, inputs, result["result"]).as_dict()


@app.get("/graph/trace/{node_id:path}")
def trace(node_id: str, tax_year: int = Query(default=2025, ge=2024, le=2025)) -> dict:
    result = aggregate_wages(tax_year, [120000, 80000])
    rule = select_rule(tax_year)
    inputs = [
        {"amount": 120000, "document_id": "SYNTHETIC-W2-A"},
        {"amount": 80000, "document_id": "SYNTHETIC-W2-B"}
    ]
    graph = build_demo_graph(tax_year, rule, inputs, result["result"])
    try:
        return graph.explain(node_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Node not found in synthetic demo graph") from exc


@app.get("/graph/package-map")
def package_map(tax_year: int = Query(default=2025, ge=2025, le=2025)) -> dict:
    return build_2025_package_map().as_dict()


@app.get("/graph/package-map/trace/{node_id:path}")
def package_map_trace(node_id: str) -> dict:
    graph = build_2025_package_map()
    try:
        return graph.explain(node_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Node not found in package map") from exc
