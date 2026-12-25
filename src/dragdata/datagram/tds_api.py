"""The TDS recovery page: files in, what to ask of whom out. The rules are in ``tds.py``, the reading in ``tds_files.py``."""
from __future__ import annotations

import re
import time
from datetime import date
from pathlib import PurePath
from typing import Any, Literal
from urllib.parse import unquote

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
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
from .tds_summary import kept, last, report, summary
from .visibility import guard as visibility_guard
from .visibility import sees_cashflow

Kind = Literal["statement", "books"]
MAX_FOLLOW_UPS = 500
PATIENCE = 5.0  # seconds that one look at the list may work out clients. The page asks again for the rest


_PAN = re.compile(r"[A-Z]{5}\d{4}[A-Z]", re.I)  # also inside a longer word: a name hidden too often does no harm


_EMAIL = re.compile(r"[^@\s,;<>\"?&%]+@[^@\s,;<>\"?&%]+\.[^@\s,;<>\"?&%.]+")


class LinkBody(BaseModel):
    customer: str = Field(max_length=200)  # empty: not a customer


class AskBody(BaseModel):
    customer: str = Field(min_length=1, max_length=200)
    year: str = Field(pattern=r"^20\d\d-\d\d$")
    note: str = Field(default="", max_length=2000)
    amount: float = Field(gt=0, le=1e13, allow_inf_nan=False)  # what the letter asked for, also if the files changed since
    letter_id: str = Field(pattern=r"^tda_[0-9a-f]{8,40}$")  # from the letter, so that a second press keeps one entry
    email: str | None = Field(default=None, max_length=500)  # where it went. Left out: as before
    signature: str | None = Field(default=None, max_length=500)

    @field_validator("email")
    @classmethod
    def addresses(cls, value: str | None) -> str | None:
        if value is None:
            return None
        found = [a.strip() for a in value.split(",") if a.strip()]
        if wrong := next((a for a in found if not _EMAIL.fullmatch(a)), None):
            raise ValueError(f"{wrong[:80]} is not an email address")
        return ", ".join(found)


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


def _keep(conn: Connection, ws: str, user: dict, body: AskBody) -> None:
    """The address of the customer, and what the person signs with, for the next letter. Empty takes it away."""
    k, s = T.tds_contacts, T.tds_signatures
    if body.email is not None:
        key = tds.key_of(body.customer)
        conn.execute(k.delete().where(k.c.workspace_id == ws, k.c.customer_key == key))
        if body.email:
            conn.execute(k.insert().values(id=T.new_id("tdc"), workspace_id=ws, customer_key=key, email=body.email))
    if body.signature is not None:
        conn.execute(sa.select(T.users.c.id).where(T.users.c.id == user["id"]).with_for_update())  # two letters at once
        conn.execute(s.delete().where(s.c.user_id == user["id"]))
        if body.signature.strip():
            conn.execute(s.insert().values(user_id=user["id"], text=body.signature.strip()))


def _named(texts: list[str], clients: list[Any]) -> list[Any]:
    """The clients that these texts name. Of two names in one text the longest counts: 'Asha Foods' is not 'Asha'.

    Texts that name different clients give all of them, so that a person chooses."""
    said = [f" {tds.key_of(t.replace('_', ' '))} " for t in texts]
    keys = {c.id: tds.key_of(c.name.replace("_", " ")) for c in clients}
    named: set[str] = set()
    for text in said:
        named.add(max((k for k in keys.values() if len(k) > 2 and f" {k} " in text), key=len, default=""))
    return [c for c in clients if keys[c.id] in named - {""}]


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
    def of_company(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user)
            return report(conn, ws, date.today())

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
    async def preview_of_any(request: Request, kind: Kind = "statement", filename: str = Query(min_length=1, max_length=300),
                             user: dict = Depends(current_user)) -> dict:
        """What a file says, and which client of this person it is of. For adding the files of many clients at once.

        A statement names its owner. A ledger may name the company above its table, or a person put it in the name of the file."""
        name, got = await read(request, kind, filename)
        m, w, old = T.memberships.c, T.workspaces.c, []
        with rt.engine.connect() as conn:
            mine = conn.execute(sa.select(w.id, w.name, m.role).join(T.memberships, m.workspace_id == w.id).where(
                m.user_id == user["id"], m.role != "viewer", w.deleted_at.is_(None)).order_by(w.name, w.id)).all()
            if kind == "statement":
                same = [r for r in mine if got.owner and tds.key_of(r.name) == tds.key_of(got.owner)]
            else:
                same = _named(got.titles, mine) or _named([PurePath(filename.replace("\\", "/")).stem, PurePath(name).stem], mine)
            same = [r for r in same if sees_cashflow(conn, r.id, user["id"], r.role)]
            client = {"id": same[0].id, "name": same[0].name} if len(same) == 1 else None  # two of one name: a person chooses
            if client:
                old = _old(conn, client["id"], kind, got.years)
        return {**said(name, got, old), "titles": got.titles, "client": client, "same_name": len(same)}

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
            C.forget_tds(conn, ws)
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
            C.forget_tds(conn, ws)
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
            C.forget_tds(conn, ws)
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
            C.forget_tds(conn, ws)
            if not conn.execute(table.delete().where(table.c.workspace_id == ws, table.c.tan == tan)).rowcount:
                raise HTTPException(404, "Nobody said which customer this TAN is")
            audit(conn, ws, user, "tds.deductor_unlinked", {"tan": tan})
        return {"ok": True}

    @router.get("/workspaces/{ws}/cashflow/tds/letter")
    def letter(ws: str, customer: str = Query(min_length=1, max_length=200), year: str = Query(pattern=r"^20\d\d-\d\d$"),
               user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "editor")
            got = report(conn, ws, date.today())
            company = conn.execute(sa.select(T.workspaces.c.name).where(T.workspaces.c.id == ws)).scalar_one()
            k, s = T.tds_contacts.c, T.tds_signatures.c
            email = conn.execute(sa.select(k.email).where(k.workspace_id == ws, k.customer_key == tds.key_of(customer))).scalar()
            signature = conn.execute(sa.select(s.text).where(s.user_id == user["id"])).scalar()
        party = next((p for p in got["parties"] if p["key"] == tds.key_of(customer) and p["year"] == year), None)
        if party is None:
            raise HTTPException(404, "This customer has no TDS in that year")
        if not party["ask"]:
            raise HTTPException(409, "There is nothing to ask of this customer now")
        made_on = next((f["made_on"] for f in got["files"] if f["kind"] == "statement" and f["year"] == year), None)
        return {**tds.letter(party, made_on, last(party), company), "email": email or "", "signature": signature or "", "amount": party["ask"], "maybe": party["maybe"], "letter_id": T.new_id("tda")}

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
            C.forget_tds(conn, ws)
            _keep(conn, ws, user, body)
            conn.execute(a.insert().values(id=body.letter_id, workspace_id=ws, customer=body.customer.strip(), year=body.year,
                                           amount=body.amount, note=body.note.strip(), asked_by=user["id"], asked_at=T.now()))
            audit(conn, ws, user, "tds.customer_asked", {"customer": body.customer.strip(), "year": body.year, "amount": body.amount})
        return {"ok": True}

    @router.get("/workspaces/{ws}/cashflow/tds/report.xlsx")
    def working_paper(ws: str, user: dict = Depends(current_user)) -> Response:
        today = date.today()
        with rt.engine.connect() as conn:
            require_role(conn, ws, user)
            got = report(conn, ws, today)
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
            C.forget_tds(conn, ws)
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
        m, w, today, start = T.memberships.c, T.workspaces.c, date.today(), time.monotonic()
        out, todo, waiting = [], [], 0
        with rt.engine.connect() as conn:
            having = sa.select(T.tds_files.c.workspace_id)
            mine = conn.execute(sa.select(w.id, w.name, m.role).join(T.memberships, m.workspace_id == w.id).where(
                m.user_id == user["id"], w.deleted_at.is_(None), w.id.in_(having)).order_by(w.name, w.id)).all()
            seen = [ws for ws in mine if sees_cashflow(conn, ws.id, user["id"], ws.role)]
            ready = kept(conn, [ws.id for ws in seen], today)
        worked = False
        for ws in seen:
            if ws.id not in ready:
                if worked and time.monotonic() - start > PATIENCE:
                    waiting += 1
                    continue
                ready[ws.id], worked = summary(rt.engine, ws.id, today), True
            out.append({"id": ws.id, "name": ws.name, **ready[ws.id]["client"]})
            todo += [{"ws": ws.id, "client": ws.name, "can_edit": ws.role != "viewer", **p} for p in ready[ws.id]["todo"]]
        out.sort(key=lambda c: (-c["ask"], c["name"].casefold()))
        todo.sort(key=lambda p: (tds.STEPS.index(p["next"]), p["fix_by"] or "", -p["ask"], p["client"].casefold(), p["customer"].casefold()))
        return {"items": out, "closed": len(mine) - len(seen), "waiting": waiting, "todo": todo[:MAX_FOLLOW_UPS], "todo_count": len(todo)}

    return router
