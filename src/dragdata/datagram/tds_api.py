"""The TDS recovery page: files in, what to ask of whom out. The rules are in ``tds.py``, the reading in ``tds_files.py``."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import PurePath
from typing import Any, Literal
from urllib.parse import unquote

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection
from starlette.concurrency import run_in_threadpool

from . import cashflow_checks as C
from . import db as T
from . import tds
from .auth import require_csrf, require_role, user_from_request
from .extract import ExtractionError
from .runtime import Runtime
from .tds_files import Read, read_books, read_statement, unzip
from .tds_paper import workbook
from .visibility import guard as visibility_guard
from .visibility import sees_cashflow

Kind = Literal["statement", "books"]
INDIA = timezone(timedelta(hours=5, minutes=30))
MAX_FOLLOW_UPS = 500


_PAN = re.compile(r"[A-Z]{5}\d{4}[A-Z]", re.I)  # also inside a longer word: a name hidden too often does no harm


class LinkBody(BaseModel):
    customer: str = Field(max_length=200)  # empty: not a customer


class AskBody(BaseModel):
    customer: str = Field(min_length=1, max_length=200)
    year: str = Field(pattern=r"^20\d\d-\d\d$")
    note: str = Field(default="", max_length=2000)
    amount: float = Field(gt=0, le=1e13, allow_inf_nan=False)  # what the letter asked for, also if the files changed since
    letter_id: str = Field(pattern=r"^tda_[0-9a-f]{8,40}$")  # from the letter, so that a second press keeps one entry


def _report(conn: Connection, ws: str, today: date) -> dict[str, Any]:
    f, a = T.tds_files.c, T.tds_asks.c
    files = [dict(r) for r in conn.execute(sa.select(T.tds_files).where(f.workspace_id == ws).order_by(f.year.desc(), f.kind)).mappings()]
    example = next((x["lines"] for x in files if x["kind"] == "records"), None)
    files = [x for x in files if x["kind"] != "records"]
    records = example if example is not None else [dict(r) for r in conn.execute(sa.select(T.cashflow_records).where(
        T.cashflow_records.c.workspace_id == ws, T.cashflow_records.c.record_type.in_(("invoice", "payment", "bank"))).order_by(
        T.cashflow_records.c.id)).mappings()]
    links = {r.tan: r.customer for r in conn.execute(sa.select(T.tds_links).where(T.tds_links.c.workspace_id == ws))}
    out = tds.compare(records, files, links, today)
    asked: dict[tuple[str, str], list[dict]] = {}
    for r in conn.execute(sa.select(a.customer, a.year, a.amount, a.note, a.asked_at, T.users.c.name.label("by")).outerjoin(
            T.users, T.users.c.id == a.asked_by).where(a.workspace_id == ws).order_by(a.asked_at.desc())).mappings():
        asked.setdefault((tds.key_of(r["customer"]), r["year"]), []).append(
            {**{k: r[k] for k in ("amount", "note", "by")}, "asked_at": T.aware(r["asked_at"]).astimezone(INDIA).isoformat()})
    made = {x["year"]: x["made_on"] for x in files if x["kind"] == "statement"}
    for p in out["parties"]:
        p["asked"] = asked.get((p["key"], p["year"]), [])
        p["next"], on = tds.next_step(p, made.get(p["year"]), _last(p), today)
        p["next_on"] = on.isoformat() if on else None
        # Of what a letter asked for, that which the statement shows now.
        p["put_right"] = round(max(0.0, min(max((x["amount"] for x in p["asked"]), default=0) - p["ask"], p["found"])), 2)
    out["files"] = [{**{k: x[k] for k in ("id", "kind", "year", "source_file", "origin", "made_on", "unread")}, "lines": len(x["lines"]),
                     "tds": round(sum(line["tds"] for line in x["lines"]), 2)} for x in files]
    out["invoices"] = sum(r["record_type"] == "invoice" for r in records)
    return out


def _last(party: dict[str, Any]) -> tuple[date, float] | None:
    """The day of the last letter to a customer, in India, and the sum it asked for."""
    if not party["asked"]:
        return None
    last = party["asked"][0]
    return datetime.fromisoformat(last["asked_at"]).date(), last["amount"]


def _old(conn: Connection, ws: str, kind: str, years: list[str]) -> list[Any]:
    """The files that a new one of this kind takes the place of."""
    f = T.tds_files.c
    return list(conn.execute(sa.select(f.id, f.year, f.source_file, f.lines).where(
        f.workspace_id == ws, f.kind == kind, f.year.in_(years)).order_by(f.year)).all())


def _drop_example(conn: Connection, ws: str) -> int:
    """The example goes as a whole. It never was in CashFlow, so nothing of it is left."""
    f = T.tds_files
    return conn.execute(f.delete().where(f.c.workspace_id == ws, f.c.origin == "synthetic")).rowcount


def _save(conn: Connection, ws: str, kind: str, name: str, got: Read, user: dict, origin: str = "imported") -> list[str]:
    """Put the lines in the place of what was read before for the same tax years."""
    f = T.tds_files
    conn.execute(f.delete().where(f.c.workspace_id == ws, f.c.kind == kind, f.c.year.in_(got.years)))
    for year in got.years:
        conn.execute(f.insert().values(id=T.new_id("tdf"), workspace_id=ws, kind=kind, year=year, source_file=name, origin=origin,
                                       made_on=got.made_on, lines=[line for line in got.lines if line["year"] == year], unread=len(got.unread),
                                       read_by=user["id"], read_at=T.now()))
    return got.years


def build_tds_router(rt: Runtime) -> APIRouter:
    router = APIRouter(prefix="/api/dg", tags=["DataGram TDS recovery"], dependencies=[Depends(visibility_guard(rt.engine))])

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    def audit(conn: Connection, ws: str, user: dict, action: str, detail: dict) -> None:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=action, target="tds",
                                                    detail=detail, created_at=T.now()))

    async def read(request: Request, kind: Kind, filename: str) -> tuple[str, Read]:
        # The tax site puts the PAN in the name of the file. It is not kept, here or in the lines.
        name = _PAN.sub("PAN", PurePath(filename.replace("\\", "/")).name)
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > rt.settings.max_file_bytes:
            raise HTTPException(413, "The file is larger than this workspace allows")
        content = await request.body()
        if not content:
            raise HTTPException(422, "The file is empty")
        if len(content) > rt.settings.max_file_bytes:
            raise HTTPException(413, "The file is larger than this workspace allows")
        password = unquote(request.headers.get("x-file-password", ""))[:200]  # not in the address, which is logged

        def parse() -> tuple[str, Read]:
            called, data = name, content
            if called.lower().endswith(".zip"):
                called, data = unzip(called, data, password)
                called = _PAN.sub("PAN", called)[:300]
            return called, (read_statement if kind == "statement" else read_books)(called, data)
        try:
            name, got = await run_in_threadpool(parse)
        except ExtractionError as exc:
            raise HTTPException({"RESOURCE_LIMIT": 413, "PASSWORD": 423}.get(exc.code, 422), exc.message) from exc
        if not got.years and not got.unread:
            raise HTTPException(422, "The file has no line with TDS, and does not say which tax year it is for")
        return name, got

    @router.get("/workspaces/{ws}/cashflow/tds")
    def report(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user)
            return _report(conn, ws, date.today())

    @router.post("/workspaces/{ws}/cashflow/tds/files/preview")
    async def preview(ws: str, request: Request, kind: Kind, filename: str = Query(min_length=1, max_length=300),
                      user: dict = Depends(current_user)) -> dict:
        """What a file says, before anything is kept."""
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "editor")
        name, got = await read(request, kind, filename)
        with rt.engine.connect() as conn:
            return said(name, got, _old(conn, ws, kind, got.years))

    def said(name: str, got: Read, old: list[Any]) -> dict[str, Any]:
        return {"filename": name, "owner": got.owner, "years": got.years, "made_on": got.made_on, "lines": len(got.lines),
                "customers": len({line.get("tan") or tds.key_of(line["customer"]) for line in got.lines}),
                "tds": round(sum(line["tds"] for line in got.lines), 2), "unread": got.unread[:5], "unread_count": len(got.unread),
                "notes": got.notes, "replaces": [{"id": o.id, "year": o.year, "source_file": o.source_file, "lines": len(o.lines)} for o in old]}

    @router.post("/tds/files/preview")
    async def preview_of_any(request: Request, filename: str = Query(min_length=1, max_length=300), user: dict = Depends(current_user)) -> dict:
        """What a statement says, and which client of this person has the name in it. For adding many clients at once."""
        name, got = await read(request, "statement", filename)
        m, w, old = T.memberships.c, T.workspaces.c, []
        with rt.engine.connect() as conn:
            same = [r for r in conn.execute(sa.select(w.id, w.name, m.role).join(T.memberships, m.workspace_id == w.id).where(
                m.user_id == user["id"], m.role != "viewer", w.deleted_at.is_(None)).order_by(w.name, w.id))
                    if got.owner and tds.key_of(r.name) == tds.key_of(got.owner) and sees_cashflow(conn, r.id, user["id"], r.role)]
            client = {"id": same[0].id, "name": same[0].name} if len(same) == 1 else None  # two of one name: a person chooses
            if client:
                old = _old(conn, client["id"], "statement", got.years)
        return {**said(name, got, old), "client": client, "same_name": len(same)}

    @router.post("/workspaces/{ws}/cashflow/tds/files")
    async def save_file(ws: str, request: Request, kind: Kind, filename: str = Query(min_length=1, max_length=300),
                        skip_unread: bool = False, over: str = Query(default="", max_length=5000), made_on: date | None = None,
                        user: dict = Depends(current_user)) -> dict:
        """``over`` names the files that the person saw will be replaced. ``made_on`` is for a statement that does not say its day."""
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "editor")
        name, got = await read(request, kind, filename)
        if got.unread and not (skip_unread and got.years):
            raise HTTPException(422, f"{len(got.unread):,} lines cannot be read. The first is {got.unread[0]}")
        if kind == "statement" and not got.made_on:
            if made_on is None:
                raise HTTPException(422, "The statement does not say on which day it was made. Say when it was downloaded")
            if made_on > date.today():
                raise HTTPException(422, "The day of the statement is in the future")
            got.made_on = made_on.isoformat()
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "editor")
            C.lock(conn, ws)
            if {o.id for o in _old(conn, ws, kind, got.years)} != {x for x in over.split(",") if x}:
                raise HTTPException(409, "Another file was added or removed since you looked. Choose your file again to see what it replaces")
            _drop_example(conn, ws)
            years = _save(conn, ws, kind, name, got, user)
            audit(conn, ws, user, "tds.file_read", {"kind": kind, "file": name, "years": years, "lines": len(got.lines), "unread": len(got.unread)})
        return {"years": years, "lines": len(got.lines)}

    @router.delete("/workspaces/{ws}/cashflow/tds/files/{file_id}")
    def remove_file(ws: str, file_id: str, user: dict = Depends(current_user)) -> dict:
        f = T.tds_files
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "editor")
            row = conn.execute(sa.select(f.c.kind, f.c.year, f.c.source_file, f.c.origin).where(f.c.workspace_id == ws, f.c.id == file_id)).first()
            if row is None:
                raise HTTPException(404, "This file is not here any more")
            if row.origin == "synthetic":
                _drop_example(conn, ws)
            conn.execute(f.delete().where(f.c.id == file_id))
            audit(conn, ws, user, "tds.file_removed", dict(row._mapping))
        return {"ok": True}

    @router.put("/workspaces/{ws}/cashflow/tds/deductors/{tan}")
    def link(ws: str, tan: str, body: LinkBody, user: dict = Depends(current_user)) -> dict:
        """Say which customer a TAN belongs to. An empty name says that it is no customer."""
        table, tan = T.tds_links, tan.strip().upper()
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "editor")
            C.lock(conn, ws)
            known = {line["tan"] for lines in conn.execute(sa.select(T.tds_files.c.lines).where(
                T.tds_files.c.workspace_id == ws, T.tds_files.c.kind == "statement")).scalars() for line in lines}
            if tan not in known:
                raise HTTPException(404, "No statement here has this TAN")
            conn.execute(table.delete().where(table.c.workspace_id == ws, table.c.tan == tan))
            conn.execute(table.insert().values(id=T.new_id("tdl"), workspace_id=ws, tan=tan, customer=body.customer.strip(),
                                               made_by=user["id"], made_at=T.now()))
            audit(conn, ws, user, "tds.deductor_linked", {"tan": tan, "customer": body.customer.strip()})
        return {"ok": True}

    @router.delete("/workspaces/{ws}/cashflow/tds/deductors/{tan}")
    def unlink(ws: str, tan: str, user: dict = Depends(current_user)) -> dict:
        table, tan = T.tds_links, tan.strip().upper()
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "editor")
            if not conn.execute(table.delete().where(table.c.workspace_id == ws, table.c.tan == tan)).rowcount:
                raise HTTPException(404, "Nobody said which customer this TAN is")
            audit(conn, ws, user, "tds.deductor_unlinked", {"tan": tan})
        return {"ok": True}

    @router.get("/workspaces/{ws}/cashflow/tds/letter")
    def letter(ws: str, customer: str = Query(min_length=1, max_length=200), year: str = Query(pattern=r"^20\d\d-\d\d$"),
               user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "editor")
            got = _report(conn, ws, date.today())
        party = next((p for p in got["parties"] if p["key"] == tds.key_of(customer) and p["year"] == year), None)
        if party is None:
            raise HTTPException(404, "This customer has no TDS in that year")
        if not party["ask"]:
            raise HTTPException(409, "There is nothing to ask of this customer now")
        made_on = next((f["made_on"] for f in got["files"] if f["kind"] == "statement" and f["year"] == year), None)
        return {**tds.letter(party, made_on, _last(party)), "amount": party["ask"], "maybe": party["maybe"], "letter_id": T.new_id("tda")}

    @router.post("/workspaces/{ws}/cashflow/tds/asked")
    def asked(ws: str, body: AskBody, user: dict = Depends(current_user)) -> dict:
        """Keep that a person asked this customer, and for what. DataGram itself sends nothing."""
        a = T.tds_asks
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "editor")
            C.lock(conn, ws)
            if (before := conn.execute(sa.select(a.c.workspace_id).where(a.c.id == body.letter_id)).scalar()) is not None:
                if before != ws:
                    raise HTTPException(409, "This letter was kept already")
                return {"ok": True}
            conn.execute(a.insert().values(id=body.letter_id, workspace_id=ws, customer=body.customer.strip(), year=body.year,
                                           amount=body.amount, note=body.note.strip(), asked_by=user["id"], asked_at=T.now()))
            audit(conn, ws, user, "tds.customer_asked", {"customer": body.customer.strip(), "year": body.year, "amount": body.amount})
        return {"ok": True}

    @router.get("/workspaces/{ws}/cashflow/tds/report.xlsx")
    def working_paper(ws: str, user: dict = Depends(current_user)) -> Response:
        today = date.today()
        with rt.engine.connect() as conn:
            require_role(conn, ws, user)
            got = _report(conn, ws, today)
            name = conn.execute(sa.select(T.workspaces.c.name).where(T.workspaces.c.id == ws)).scalar_one()
        return Response(workbook(name, got, today), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"content-disposition": 'attachment; filename="tds-recovery.xlsx"'})

    @router.post("/workspaces/{ws}/cashflow/tds/demo")
    def demo(ws: str, user: dict = Depends(current_user)) -> dict:
        """A made-up company, read by the same code as a real file. While it is here, the report uses its invoices and not those of CashFlow."""
        records, statement, ledger = tds.sample(date.today())
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "editor")
            C.lock(conn, ws)
            if conn.execute(sa.select(T.tds_files.c.id).where(T.tds_files.c.workspace_id == ws).limit(1)).first():
                raise HTTPException(409, "This workspace has TDS files already. Load the example in a new workspace")
            year = tds.year_of(date.fromisoformat(records[0]["attributes"]["invoice_date"]))
            conn.execute(T.tds_files.insert().values(id=T.new_id("tdf"), workspace_id=ws, kind="records", year=year, source_file="example",
                                                     origin="synthetic", made_on=None, lines=records, unread=0, read_by=user["id"], read_at=T.now()))
            _save(conn, ws, "statement", "form-26as-example.txt", read_statement("form-26as-example.txt", statement), user, "synthetic")
            _save(conn, ws, "books", "tds-receivable-example.csv", read_books("tds-receivable-example.csv", ledger), user, "synthetic")
            audit(conn, ws, user, "tds.example_loaded", {"records": len(records)})
        return {"ok": True}

    @router.get("/tds/clients")
    def clients(user: dict = Depends(current_user)) -> dict:
        """Every workspace of this person with TDS files, for a firm that keeps one workspace per client."""
        m, w, today = T.memberships.c, T.workspaces.c, date.today()
        out, todo, closed = [], [], 0
        with rt.engine.connect() as conn:
            having = sa.select(T.tds_files.c.workspace_id)
            mine = conn.execute(sa.select(w.id, w.name, m.role).join(T.memberships, m.workspace_id == w.id).where(
                m.user_id == user["id"], w.deleted_at.is_(None), w.id.in_(having)).order_by(w.name, w.id)).all()
            for ws in mine:
                if not sees_cashflow(conn, ws.id, user["id"], ws.role):
                    closed += 1
                    continue
                got = _report(conn, ws.id, today)
                ask = [p for p in got["parties"] if p["ask"]]
                todo += [{"ws": ws.id, "client": ws.name, "can_edit": ws.role != "viewer", "times": len(p["asked"]),
                          "asked_at": p["asked"][0]["asked_at"] if p["asked"] else None,
                          **{k: p[k] for k in ("customer", "year", "ask", "fix_by", "next", "next_on")}} for p in ask]
                out.append({"id": ws.id, "name": ws.name, **got["totals"], "customers": len(ask), "not_asked": sum(not p["asked"] for p in ask),
                            "unknown": len(got["unknown"]), "put_right": round(sum(p["put_right"] for p in got["parties"]), 2), "fix_by": min((p["fix_by"] for p in ask if p["fix_by"]), default=None),
                            "statement": max((f["made_on"] for f in got["files"] if f["kind"] == "statement"), default=None),
                            "example": all(f["origin"] == "synthetic" for f in got["files"])})
        out.sort(key=lambda c: (-c["ask"], c["name"].casefold()))
        todo.sort(key=lambda p: (tds.STEPS.index(p["next"]), p["fix_by"] or "", -p["ask"], p["client"].casefold(), p["customer"].casefold()))
        return {"items": out, "closed": closed, "todo": todo[:MAX_FOLLOW_UPS], "todo_count": len(todo)}

    return router
