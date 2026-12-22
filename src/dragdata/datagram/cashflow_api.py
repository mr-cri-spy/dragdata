"""Workspace-scoped API for DataGram CashFlow Intelligence."""
from __future__ import annotations

from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pathlib import PurePath
from pydantic import BaseModel, Field

from . import db as T
from .auth import require_csrf, require_role, user_from_request
from . import cashflow_checks as C
from .cashflow import sample_records
from .cashflow_ontology import project_cashflow_ontology
from .cashflow_settings import Checks
from .extract import ExtractionError, detect_format, extract
from .pipeline import jsonable
from .runtime import Runtime
from .tally_xml import TallyXmlError, preview_tally_xml
from .visibility import guard as visibility_guard


class TransitionBody(BaseModel):
    action: Literal["start_review", "resolve", "dismiss", "reopen"]
    note: str = Field(default="", max_length=2000)


class ChecksBody(BaseModel):
    version: int = Field(ge=0)
    checks: Checks


class FollowUpBody(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=5000)


class CashFlowRecordInput(BaseModel):
    record_type: Literal["order", "delivery", "invoice", "payment"]
    external_id: str = Field(min_length=1, max_length=120)
    source_file: str = Field(min_length=1, max_length=300)
    origin: Literal["imported", "synthetic"] = "imported"
    attributes: dict[str, Any] = Field(default_factory=dict, max_length=100)


class CashFlowImportBody(BaseModel):
    records: list[CashFlowRecordInput] = Field(min_length=1, max_length=5000)


def build_cashflow_router(rt: Runtime) -> APIRouter:
    router = APIRouter(prefix="/api/dg", tags=["DataGram CashFlow"], dependencies=[Depends(visibility_guard(rt.engine))])

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    def guard(conn, ws: str, user: dict, minimum: str = "viewer") -> str:
        return require_role(conn, ws, user, minimum)

    def sync_ontology(conn, ws: str) -> dict:
        records = conn.execute(sa.select(T.cashflow_records).where(
            T.cashflow_records.c.workspace_id == ws)).mappings().all()
        exceptions = conn.execute(sa.select(T.cashflow_exceptions).where(
            T.cashflow_exceptions.c.workspace_id == ws)).mappings().all()
        return project_cashflow_ontology(conn, ws, [dict(row) for row in records],
                                         [dict(row) for row in exceptions])

    @router.get("/workspaces/{ws}/cashflow/summary")
    def summary(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
            rows = conn.execute(sa.select(T.cashflow_exceptions).where(
                T.cashflow_exceptions.c.workspace_id == ws)).mappings().all()
            record_count = conn.execute(sa.select(sa.func.count()).select_from(T.cashflow_records).where(
                T.cashflow_records.c.workspace_id == ws)).scalar() or 0
            source_count = conn.execute(sa.select(sa.func.count(sa.distinct(T.cashflow_records.c.source_file))).where(
                T.cashflow_records.c.workspace_id == ws)).scalar() or 0
        cases = [dict(row) for row in rows]
        active = [row for row in cases if row["status"] in ("open", "in_review")]
        resolved = [row for row in cases if row["status"] == "resolved"]
        by_type: dict[str, int] = {}
        for row in active:
            by_type[row["kind"]] = by_type.get(row["kind"], 0) + 1
        return {
            "open_cases": len(active),
            "high_priority": sum(1 for row in active if row["priority"] == "high"),
            "in_review": sum(1 for row in active if row["status"] == "in_review"),
            "resolved_cases": len(resolved),
            "cleared_cases": sum(1 for row in cases if row["status"] == "cleared"),
            "open_exposure": round(sum(float(row["exposure"]) for row in active), 2),
            "resolved_exposure": round(sum(float(row["exposure"]) for row in resolved), 2),
            "records": int(record_count),
            "source_documents": int(source_count),
            "synthetic_demo": bool(record_count and conn_origin_is_synthetic(cases, rt, ws)),
            "by_type": by_type,
        }

    @router.get("/workspaces/{ws}/cashflow/exceptions")
    def exceptions(
        ws: str,
        status: str | None = Query(default=None, max_length=20),
        kind: str | None = Query(default=None, max_length=50),
        limit: int = Query(default=150, ge=1, le=500),
        user: dict = Depends(current_user),
    ) -> dict:
        if status and status not in {"active", "open", "in_review", "resolved", "dismissed", "cleared"}:
            raise HTTPException(422, "Unsupported exception status")
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
            query = sa.select(T.cashflow_exceptions).where(T.cashflow_exceptions.c.workspace_id == ws)
            if status == "active":
                query = query.where(T.cashflow_exceptions.c.status.in_(("open", "in_review")))
            elif status:
                query = query.where(T.cashflow_exceptions.c.status == status)
            if kind:
                query = query.where(T.cashflow_exceptions.c.kind == kind)
            rows = conn.execute(query.order_by(T.cashflow_exceptions.c.priority_score.desc(),
                                               T.cashflow_exceptions.c.exposure.desc())
                                .limit(limit)).mappings().all()
        return {"items": [dict(row) for row in rows]}

    @router.post("/workspaces/{ws}/cashflow/files/preview")
    async def preview_tabular_file(
        ws: str, request: Request, filename: str = Query(min_length=1, max_length=300),
        user: dict = Depends(current_user)
    ) -> dict:
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
        safe_name = PurePath(filename.replace("\\", "/")).name
        fmt = detect_format(safe_name)
        if fmt not in {"csv", "xlsx", "xls"}:
            raise HTTPException(415, "Choose a CSV, XLSX, XLSM or XLS file")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > rt.settings.max_file_bytes:
            raise HTTPException(413, "The file exceeds this workspace upload limit")
        content = await request.body()
        if not content:
            raise HTTPException(422, "The selected file is empty")
        if len(content) > rt.settings.max_file_bytes:
            raise HTTPException(413, "The file exceeds this workspace upload limit")
        max_rows = min(5000, rt.settings.max_rows_per_file)
        try:
            result = extract(fmt, content, safe_name, max_rows=max_rows)
        except ExtractionError as exc:
            status = 413 if exc.code == "RESOURCE_LIMIT" else 422
            raise HTTPException(status, exc.message) from exc
        except Exception as exc:
            raise HTTPException(422, "The selected file could not be parsed") from exc
        return {
            "filename": safe_name,
            "format": fmt,
            "row_limit": max_rows,
            "warnings": result.warnings,
            "tables": [
                {
                    "name": table.name,
                    "part": table.part,
                    "columns": table.columns,
                    "row_count": len(table.rows),
                    "rows": jsonable(table.rows),
                    "locations": jsonable(table.locations),
                    "notes": table.notes,
                }
                for table in result.tables
            ],
        }

    @router.post("/workspaces/{ws}/cashflow/tally/preview")
    async def preview_tally_export(
        ws: str, request: Request, filename: str = Query(min_length=1, max_length=300),
        user: dict = Depends(current_user)
    ) -> dict:
        """Preview a read-only TallyPrime XML voucher export; never connects to Tally."""
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
        safe_name = PurePath(filename.replace("\\", "/")).name
        if not safe_name.lower().endswith(".xml"):
            raise HTTPException(415, "Choose a TallyPrime XML export (.xml)")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > rt.settings.max_file_bytes:
            raise HTTPException(413, "The file exceeds this workspace upload limit")
        content = await request.body()
        if not content:
            raise HTTPException(422, "The selected Tally XML file is empty")
        if len(content) > rt.settings.max_file_bytes:
            raise HTTPException(413, "The file exceeds this workspace upload limit")
        max_rows = min(5000, rt.settings.max_rows_per_file)
        try:
            return preview_tally_xml(content, safe_name, max_rows=max_rows)
        except TallyXmlError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/workspaces/{ws}/cashflow/records/example")
    def example_records(ws: str, user: dict = Depends(current_user)) -> JSONResponse:
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
        records = sample_records()
        payload = {
            "records": [
                {
                    "record_type": item["record_type"],
                    "external_id": item["external_id"],
                    "source_file": item["source_file"],
                    "origin": "synthetic",
                    "attributes": item["attributes"],
                }
                for item in records
            ]
        }
        return JSONResponse(
            content=payload,
            headers={"content-disposition": 'attachment; filename="cashflow-records-example.json"'},
        )

    @router.post("/workspaces/{ws}/cashflow/records/import")
    def import_records(ws: str, body: CashFlowImportBody, user: dict = Depends(current_user)) -> dict:
        inserted = 0
        updated = 0
        for record_input in body.records:
            if not record_input.external_id.strip() or not record_input.source_file.strip():
                raise HTTPException(422, "Record IDs and source filenames cannot be blank")

        with rt.engine.begin() as conn:
            guard(conn, ws, user, "editor")
            for record_input in body.records:
                external_id = record_input.external_id.strip()
                source_file = record_input.source_file.strip()
                existing = conn.execute(sa.select(T.cashflow_records.c.id).where(
                    T.cashflow_records.c.workspace_id == ws,
                    T.cashflow_records.c.record_type == record_input.record_type,
                    T.cashflow_records.c.external_id == external_id)).scalar()
                values = {
                    "source_file": source_file,
                    "origin": record_input.origin,
                    "attributes": record_input.attributes,
                }
                if existing:
                    conn.execute(T.cashflow_records.update().where(
                        T.cashflow_records.c.id == existing).values(**values))
                    updated += 1
                else:
                    conn.execute(T.cashflow_records.insert().values(
                        id=T.new_id("cfr"), workspace_id=ws, record_type=record_input.record_type,
                        external_id=external_id, created_at=T.now(), **values))
                    inserted += 1

            changed = C.reanalyse(conn, ws)
            ontology_projection = sync_ontology(conn, ws)
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="cashflow.records_imported",
                target="cashflow", detail={"inserted": inserted, "updated": updated,
                                           **changed,
                                           "ontology_projection": ontology_projection}, created_at=T.now()))
            origins = conn.execute(sa.select(T.cashflow_records.c.origin).where(
                T.cashflow_records.c.workspace_id == ws)).scalars().all()
            record_count = len(origins)
            synthetic = all(origin == "synthetic" for origin in origins)
        return {
            "records_inserted": inserted,
            "records_updated": updated,
            "records_total": record_count,
            **changed,
            "synthetic": synthetic,
            "ontology_projection": ontology_projection,
            "message": "Records imported, analysed and projected into the workspace ontology. No external accounting system was changed.",
        }

    @router.post("/workspaces/{ws}/cashflow/demo/load")
    def load_demo(ws: str, user: dict = Depends(current_user)) -> dict:
        added = 0
        with rt.engine.begin() as conn:
            guard(conn, ws, user, "editor")
            for item in sample_records():
                exists = conn.execute(sa.select(T.cashflow_records.c.id).where(
                    T.cashflow_records.c.workspace_id == ws,
                    T.cashflow_records.c.record_type == item["record_type"],
                    T.cashflow_records.c.external_id == item["external_id"])).first()
                if exists:
                    continue
                conn.execute(T.cashflow_records.insert().values(
                    id=T.new_id("cfr"), workspace_id=ws, record_type=item["record_type"],
                    external_id=item["external_id"], source_file=item["source_file"], origin="synthetic",
                    attributes=item["attributes"], created_at=T.now()))
                added += 1

            changed = C.reanalyse(conn, ws)
            ontology_projection = sync_ontology(conn, ws)
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="cashflow.demo_loaded",
                target="cashflow", detail={"records_added": added, **changed,
                                           "synthetic": True,
                                           "ontology_projection": ontology_projection}, created_at=T.now()))
            total_cases = conn.execute(sa.select(sa.func.count()).select_from(T.cashflow_exceptions).where(
                T.cashflow_exceptions.c.workspace_id == ws)).scalar() or 0
        return {"records_added": added, **changed, "total_cases": total_cases,
                "synthetic": True, "ontology_projection": ontology_projection,
                "message": "Synthetic demo records loaded and projected into the ontology; no ERP or bank system was changed."}

    # ---------------------------------------------------------------- the checks (owners change them)
    @router.get("/workspaces/{ws}/cashflow/checks")
    def checks(ws: str, user: dict = Depends(current_user)) -> dict:
        c = T.cashflow_checks.c
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
            version, now = C.current(conn, ws)
            history = conn.execute(sa.select(c.version, c.created_at, T.users.c.name.label("by")).outerjoin(
                T.users, T.users.c.id == c.created_by).where(c.workspace_id == ws).order_by(
                c.version.desc()).limit(20)).mappings().all()
        return jsonable({"version": version, "checks": now.model_dump(mode="json"),
                         "defaults": Checks().model_dump(mode="json"), "history": [dict(h) for h in history]})

    @router.post("/workspaces/{ws}/cashflow/checks/preview")
    def preview_checks(ws: str, body: Checks, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            guard(conn, ws, user, "owner")
            return C.preview(conn, ws, body)

    @router.put("/workspaces/{ws}/cashflow/checks")
    def save_checks(ws: str, body: ChecksBody, user: dict = Depends(current_user)) -> dict:
        with rt.engine.begin() as conn:
            guard(conn, ws, user, "owner")
            try:
                C.save(conn, ws, body.checks, body.version, user)
            except C.StaleVersion as exc:
                raise HTTPException(409, str(exc)) from exc
            changed = C.reanalyse(conn, ws)
            sync_ontology(conn, ws)
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="cashflow.checks_saved", target="cashflow",
                detail=changed, created_at=T.now()))
        return changed

    # ---------------------------------------------------------------- one case
    def one_case(conn, ws: str, case_id: str) -> dict:
        case = conn.execute(sa.select(T.cashflow_exceptions).where(
            T.cashflow_exceptions.c.workspace_id == ws, T.cashflow_exceptions.c.id == case_id)).mappings().first()
        if case is None:
            raise HTTPException(404, "Cash-flow exception not found")
        return dict(case)

    @router.get("/workspaces/{ws}/cashflow/exceptions/{case_id}/history")
    def case_history(ws: str, case_id: str, user: dict = Depends(current_user)) -> dict:
        e = T.cashflow_events.c
        with rt.engine.connect() as conn:
            guard(conn, ws, user)
            one_case(conn, ws, case_id)
            rows = conn.execute(sa.select(e.id, e.action, e.note, e.detail, e.created_at, T.users.c.name.label("by"))
                                .outerjoin(T.users, T.users.c.id == e.actor_id).where(e.exception_id == case_id)
                                .order_by(e.created_at.desc()).limit(50)).mappings().all()
        return jsonable({"items": [dict(r) for r in rows]})

    @router.get("/workspaces/{ws}/cashflow/exceptions/{case_id}/follow-up")
    def follow_up_draft(ws: str, case_id: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            guard(conn, ws, user, "editor")
            return {**C.draft(one_case(conn, ws, case_id)), "receivers": len(C.receivers(conn, ws))}

    @router.post("/workspaces/{ws}/cashflow/exceptions/{case_id}/follow-up")
    def send_follow_up(ws: str, case_id: str, body: FollowUpBody, user: dict = Depends(current_user)) -> dict:
        """Send the text a person approved to the workspace's webhooks. Nothing is sent without this call."""
        with rt.engine.begin() as conn:
            guard(conn, ws, user, "editor")
            case = one_case(conn, ws, case_id)
            if case["status"] not in C.ACTIVE:
                raise HTTPException(409, "This case is closed. Reopen it before sending a follow-up")
            if C.hidden_from_outside(conn, ws):
                raise HTTPException(409, "Some CashFlow fields are hidden from viewers, so they are not sent outside")
            subject, message = body.subject.strip(), body.message.strip()
            if not subject or not message:
                raise HTTPException(422, "The follow-up needs a subject and a message")
            sent = C.send_follow_up(conn, ws, case, subject, message, user)
            if not sent:
                raise HTTPException(409, "No webhook accepts CashFlow follow-ups yet. An owner can add one on the Integrations page")
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="cashflow.follow_up_sent", target=case_id,
                detail={"webhooks": sent}, created_at=T.now()))
        return {"queued": sent}

    @router.post("/workspaces/{ws}/cashflow/ontology/rebuild")
    def rebuild_ontology(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.begin() as conn:
            guard(conn, ws, user, "editor")
            projection = sync_ontology(conn, ws)
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="cashflow.ontology_rebuilt",
                target="cashflow", detail={"ontology_projection": projection}, created_at=T.now()))
        return {"ok": True, "ontology_projection": projection,
                "message": "CashFlow records and exceptions have been re-projected into the workspace ontology."}

    @router.post("/workspaces/{ws}/cashflow/exceptions/{case_id}/transition")
    def transition(
        ws: str, case_id: str, body: TransitionBody, user: dict = Depends(current_user)
    ) -> dict:
        with rt.engine.begin() as conn:
            guard(conn, ws, user, "editor")
            case = conn.execute(sa.select(T.cashflow_exceptions).where(
                T.cashflow_exceptions.c.workspace_id == ws,
                T.cashflow_exceptions.c.id == case_id)).mappings().first()
            if case is None:
                raise HTTPException(404, "Cash-flow exception not found")
            current = case["status"]
            next_status = {
                "start_review": ("open", "in_review"),
                "resolve": (("open", "in_review"), "resolved"),
                "dismiss": (("open", "in_review"), "dismissed"),
                "reopen": (("resolved", "dismissed"), "open"),
            }[body.action]
            allowed_from, target = next_status
            allowed = (current == allowed_from) if isinstance(allowed_from, str) else current in allowed_from
            if not allowed:
                raise HTTPException(409, f"Cannot {body.action.replace('_', ' ')} a case in {current} state")
            now = T.now()
            conn.execute(T.cashflow_exceptions.update().where(
                T.cashflow_exceptions.c.id == case_id).values(
                    status=target, resolved_at=now if target == "resolved" else None,
                    resolved_by=user["id"] if target == "resolved" else None, updated_at=now))
            conn.execute(T.cashflow_events.insert().values(
                id=T.new_id("cfe"), workspace_id=ws, exception_id=case_id, actor_id=user["id"],
                action=body.action, note=body.note.strip(),
                detail={"from": current, "to": target}, created_at=now))
            ontology_projection = sync_ontology(conn, ws)
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="cashflow.case_transition", target=case_id,
                detail={"action": body.action, "from": current, "to": target,
                        "ontology_projection": ontology_projection}, created_at=now))
        return {"id": case_id, "status": target, "ok": True,
                "ontology_projection": ontology_projection}

    return router


def conn_origin_is_synthetic(_cases: list[dict], rt: Runtime, ws: str) -> bool:
    with rt.engine.connect() as conn:
        origins = conn.execute(sa.select(sa.distinct(T.cashflow_records.c.origin)).where(
            T.cashflow_records.c.workspace_id == ws)).scalars().all()
    return bool(origins) and all(origin == "synthetic" for origin in origins)
