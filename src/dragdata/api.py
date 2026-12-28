"""FastAPI surface for the public, synthetic-data demonstrator."""
import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, model_validator

from .engine import aggregate_wages, demo_rule_catalog, select_rule
from .graph import build_2025_package_map, build_demo_graph
from .http_security import html_page_csp
from .request_limits import BodySizeLimitMiddleware, max_body_bytes_from_env

app = FastAPI(
    title="DragData Tax Knowledge Graph",
    version="0.1.0",
    description="Time-aware, explainable tax graph demonstrator using synthetic data only.",
)
# Refuse oversized bodies before they are buffered (default 64 KiB; DRAGDATA_MAX_BODY_BYTES).
# DataGram (off unless DATAGRAM_ENABLED=true) uploads to object storage through signed URLs;
# only its development local-storage route, and the routes that read one file from the request
# after checking who sent it, get a larger, explicit cap.
from .datagram.attached import MAX_BYTES as _ATTACHED  # noqa: E402
from .datagram.config import load_settings as _dg_settings  # noqa: E402
from .datagram import intake as _intake  # noqa: E402

_DG = _dg_settings()
app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_body_bytes_from_env(),
                   path_limits={"/api/dg/local-store/": _DG.max_file_bytes, "/api/dg/tds/files/preview": _DG.max_file_bytes, **{
                       f"/api/dg/workspaces/*/{route}": _DG.max_file_bytes for route in (
                           "uploads/preview", "cashflow/files/preview", "cashflow/tally/preview", "cashflow/tds/files")},
                       _intake.PATH: _intake.MAX_BODY,
                       "/api/dg/workspaces/*/objects/*/attachments": min(_DG.max_file_bytes, _ATTACHED),
                       "/api/dg/workspaces/*/action-files": min(_DG.max_file_bytes, _ATTACHED)}
                   if _DG.enabled else None)
STATIC_INDEX = Path(__file__).parent / "static" / "index.html"

# Finite and bounded: NaN/Infinity would otherwise surface as `null` results.
Amount = Annotated[float, Field(ge=0, le=1e12, allow_inf_nan=False)]


@app.exception_handler(RequestValidationError)
def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """422 without echoing submitted values back (they could be sensitive, or NaN)."""
    errors = [{k: v for k, v in e.items() if k in ("type", "loc", "msg")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


class WageDemoRequest(BaseModel):
    tax_year: int = Field(ge=2024, le=2025)
    amounts: list[Amount] = Field(min_length=1, max_length=20)
    document_ids: list[str] = Field(default_factory=list, max_length=20)
    as_of: datetime | None = None


STATIC_REVIEW_WORKSPACE = Path(__file__).parent / "static" / "review_workspace.html"
# Each page's policy is fixed at import from the file that will be served.
PAGE_CSP = {page: html_page_csp(page.read_text(encoding="utf-8"))
            for page in (STATIC_INDEX, STATIC_REVIEW_WORKSPACE)}


@app.get("/", include_in_schema=False, response_model=None)
def home() -> FileResponse | RedirectResponse:
    if _DG.enabled:
        return RedirectResponse("/app/")
    return FileResponse(STATIC_INDEX, headers={"content-security-policy": PAGE_CSP[STATIC_INDEX]})


@app.get("/tax-demo", include_in_schema=False)
def tax_demo() -> FileResponse:
    """The original synthetic tax demonstrator page (also served at / when DataGram is off)."""
    return FileResponse(STATIC_INDEX, headers={"content-security-policy": PAGE_CSP[STATIC_INDEX]})


_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")


def build_commit() -> str:
    """The deployed source commit, so a hosted check can confirm which build it is testing.

    ``DRAGDATA_BUILD_COMMIT`` is baked into the image by ``docker build --build-arg
    BUILD_COMMIT=<sha>``; Render sets ``RENDER_GIT_COMMIT`` at runtime. Anything that is not a
    hexadecimal commit id is ignored.
    """
    for name in ("DRAGDATA_BUILD_COMMIT", "RENDER_GIT_COMMIT"):
        value = os.environ.get(name, "").strip().lower()
        if _COMMIT.match(value):
            return value
    return "unknown"


@app.get("/review-workspace", include_in_schema=False)
def review_workspace() -> FileResponse:
    """Configurable reviewer UI over the same synthetic calculation endpoint."""
    return FileResponse(STATIC_REVIEW_WORKSPACE,
                        headers={"content-security-policy": PAGE_CSP[STATIC_REVIEW_WORKSPACE]})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "project": "dragdata",
            "mode": "datagram" if _DG.enabled else "synthetic_demo",
            "build": {"version": app.version, "commit": build_commit()}}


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
    if request.document_ids and len(request.document_ids) != len(request.amounts):
        raise HTTPException(status_code=422, detail="document_ids must match amounts one to one")
    docs = request.document_ids or [
        f"SYNTHETIC-W2-{i}" for i in range(1, len(request.amounts) + 1)
    ]
    inputs = [
        {"amount": amount, "document_id": docs[i]}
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

from .calc_engine import KnowledgeUnavailable, run_case, synthetic_case  # noqa: E402
from .lineage_trace import trace_output  # noqa: E402
from .scenarios import correction_replay  # noqa: E402
from .tax_catalog import FLOW_RELATIONSHIPS, build_catalog, resolve_printed_line  # noqa: E402
from .temporal_kg import compare_years, lineage  # noqa: E402

YEARS = Query(default=2025, ge=2024, le=2026)


@lru_cache(maxsize=1)
def _catalog():
    return build_catalog()


def _require_aware(as_of: datetime | None) -> None:
    if as_of is not None and as_of.tzinfo is None:
        raise HTTPException(status_code=422, detail="as_of must include a timezone, e.g. 2026-12-15T12:00:00Z")


def _snapshot(tax_year: int, as_of: datetime | None):
    _require_aware(as_of)
    kg, _ = _catalog()
    g = kg.snapshot(tax_year, as_of)
    if as_of is not None and not g:
        raise HTTPException(status_code=422,
                            detail=f"Nothing was recorded for tax year {tax_year} as of {as_of.isoformat()}."
                            + kg.retention_note(as_of))
    return kg, g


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
    if len(set(years)) != 2 or not set(years) <= set(kg.years()):
        raise HTTPException(status_code=422, detail=f"years must be two different values from {kg.years()}")
    if not kg.node_history(node_id):
        raise HTTPException(status_code=404, detail="Unknown logical id")
    return compare_years(kg, node_id, sorted(years), direction, relationships=FLOW_RELATIONSHIPS)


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
    try:
        return run_case(synthetic_case(tax_year, tuple(drop)), as_of=as_of)
    except (KnowledgeUnavailable, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# Evidence totals the form allows to be negative. Schedule 1 line 10 (Form 1040 line 8)
# combines income with losses, e.g. "Other gains or (losses)" and Schedule E income or loss
# (2025 Schedule 1: https://www.irs.gov/pub/irs-prior/f1040s1--2025.pdf). Every other field
# keeps the non-negative rule.
SIGNED_EVIDENCE_FIELDS = frozenset({"src:evidence:schedule-1-line-10"})


class SyntheticDocument(BaseModel):
    # The prefix is a deliberate speed bump against pasting real document identifiers.
    document_id: str = Field(pattern=r"^SYNTHETIC-[A-Za-z0-9-]{1,40}$")
    field: str = Field(max_length=80, examples=["src:w2:box1"])
    amount: Decimal = Field(ge=-(10**12), le=10**12, allow_inf_nan=False, decimal_places=2)

    @model_validator(mode="after")
    def _sign_allowed_for_field(self) -> "SyntheticDocument":
        if self.amount < 0 and self.field not in SIGNED_EVIDENCE_FIELDS:
            raise ValueError("A negative amount is only accepted for evidence totals that can be "
                             "negative on the form")
        return self


class EvidenceCase(BaseModel):
    data_classification: Literal["SYNTHETIC"]
    tax_year: int = Field(ge=2024, le=2025)
    documents: list[SyntheticDocument] = Field(min_length=1, max_length=50)
    # Room for every evidence gate of a full return (about 30 in 2025); still bounded.
    not_applicable: list[str] = Field(default_factory=list, max_length=64)
    as_of: datetime | None = None


def _evidence_case(request: EvidenceCase) -> dict:
    _require_aware(request.as_of)
    keys = [(d.document_id, d.field) for d in request.documents]
    if len(set(keys)) != len(keys):
        raise HTTPException(status_code=422, detail="The same document field was registered twice")
    sources: dict = {}
    documents: dict[str, list[str]] = {}
    for doc in request.documents:
        sources.setdefault(doc.field, []).append(str(doc.amount))
        documents.setdefault(doc.field, []).append(doc.document_id)
    both = sorted(set(sources) & set(request.not_applicable))
    if both:
        raise HTTPException(status_code=422,
                            detail=f"Fields cannot have documents and be not_applicable: {', '.join(both)}")
    sources.update({name: "not_applicable" for name in request.not_applicable})
    return {"case_id": "SYNTHETIC-REQUEST", "tax_year": request.tax_year, "filing_status": "MFJ",
            "sources": sources, "documents": documents}


def _run_evidence(request: EvidenceCase) -> tuple[dict, dict]:
    case = _evidence_case(request)
    try:
        result = run_case(case, as_of=request.as_of)
    except (KnowledgeUnavailable, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result["registered_documents"] = sorted({d.document_id for d in request.documents})
    return case, result


@app.post("/v2/calculate/evidence")
def v2_calculate_evidence(request: EvidenceCase) -> dict:
    """Register synthetic documents for one request and calculate from them.

    Stateless: nothing is stored or logged by the application. Fields with no document and
    not listed in `not_applicable` are reported as MISSING_EVIDENCE.
    """
    return _run_evidence(request)[1]


@app.post("/v2/trace/evidence")
def v2_trace_evidence(request: EvidenceCase,
                      output_field: str = Query(max_length=80, examples=["out:1040:wages"])) -> dict:
    """Trace one output back to the synthetic documents that support it.

    Each step names the calculation, rule version and IRS source. `support` is SUPPORTED only
    when every leaf is backed by a registered document or declared not applicable; missing
    evidence gives BLOCKED with a null value, never zero.
    """
    case, result = _run_evidence(request)
    try:
        return trace_output(result, case, output_field)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/v2/demo/correction-replay")
def v2_correction_replay() -> dict:
    """Same facts, same tax year, two knowledge times: history is preserved, not overwritten."""
    return correction_replay()


@app.get("/v2/foundry/ontology")
def v2_foundry_ontology() -> dict:
    from .foundry_export import ontology_spec

    return ontology_spec()


# ---------------------------------------------------------------------------
# HTTP hardening: security headers, per-client rate limit, optional API-key gate,
# and query strings removed from access logs. See docs/SECURITY_PRIVACY.md.
# ---------------------------------------------------------------------------
from .http_security import install_access_log_redaction, install_http_security  # noqa: E402

# DataGram Core (generic data intelligence). Mounted only when DATAGRAM_ENABLED=true.
from .datagram.mount import install_datagram  # noqa: E402

install_datagram(app, _DG)

install_http_security(app)
install_access_log_redaction()
