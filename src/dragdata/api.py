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


# ---------------------------------------------------------------------------
# v2: bitemporal knowledge graph (synthetic + IRS-public data only)
# ---------------------------------------------------------------------------
from functools import lru_cache  # noqa: E402

from .calc_engine import run_case, synthetic_case  # noqa: E402
from .tax_catalog import FLOW_RELATIONSHIPS, build_catalog, resolve_printed_line  # noqa: E402
from .temporal_kg import compare_years, lineage  # noqa: E402

YEARS = Query(default=2025, ge=2024, le=2026)


@lru_cache(maxsize=1)
def _catalog():
    return build_catalog()


def _require_aware(as_of: datetime | None) -> None:
    if as_of is not None and as_of.tzinfo is None:
        raise HTTPException(status_code=422, detail="as_of must include a timezone, e.g. 2026-12-11T12:00:00Z")


def _snapshot(tax_year: int, as_of: datetime | None):
    _require_aware(as_of)
    kg, _ = _catalog()
    return kg, kg.snapshot(tax_year, as_of)


@app.get("/v2/years")
def v2_years() -> dict:
    kg, _ = _catalog()
    return {"years": kg.years(), "nodes": len(kg.nodes), "edges": len(kg.edges)}


@app.get("/v2/lineage/{node_id:path}")
def v2_lineage(node_id: str, tax_year: int = YEARS, direction: str = Query("downstream", pattern="^(downstream|upstream)$"),
               as_of: datetime | None = None, flow_only: bool = True) -> dict:
    """Which output fields depend on this field, through which calculations, under which IRS rules?"""
    _, g = _snapshot(tax_year, as_of)
    if node_id not in g:
        raise HTTPException(status_code=404, detail=f"{node_id} is not valid for tax year {tax_year}")
    return {"tax_year": tax_year, **lineage(g, node_id, direction, relationships=FLOW_RELATIONSHIPS if flow_only else None)}


@app.get("/v2/compare/{node_id:path}")
def v2_compare(node_id: str, years: list[int] = Query(default=[2024, 2025]),
               direction: str = Query("downstream", pattern="^(downstream|upstream)$")) -> dict:
    kg, _ = _catalog()
    return compare_years(kg, node_id, years, direction, relationships=FLOW_RELATIONSHIPS)


@app.get("/v2/resolve-line")
def v2_resolve_line(form: str, line: str, tax_year: int = YEARS) -> dict:
    kg, _ = _catalog()
    return {"form": form, "line": line, "tax_year": tax_year, "logical_fields": resolve_printed_line(kg, form, line, tax_year)}


@app.get("/v2/history/{node_id:path}")
def v2_history(node_id: str) -> dict:
    kg, _ = _catalog()
    hist = kg.node_history(node_id)
    if not hist:
        raise HTTPException(status_code=404, detail="Unknown logical id")
    return {"logical_id": node_id, "versions": hist}


@app.get("/v2/calculate/synthetic")
def v2_calculate(tax_year: int = Query(default=2025, ge=2024, le=2025), drop: list[str] = Query(default=[]),
                 as_of: datetime | None = None) -> dict:
    """Run the deterministic engine on the matched synthetic MFJ case. `drop` removes evidence to show blocking."""
    _require_aware(as_of)
    return run_case(synthetic_case(tax_year, tuple(drop)), as_of=as_of)


@app.get("/v2/foundry/ontology")
def v2_foundry_ontology() -> dict:
    from .foundry_export import ontology_spec

    return ontology_spec()
