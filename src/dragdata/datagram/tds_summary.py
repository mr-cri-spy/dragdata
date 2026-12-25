"""The TDS report of one workspace, and its row in the list of all clients.

A firm may have a hundred clients. Working all of them out for each look at the list took seconds and read every line of
every file, so each row is kept until a file, an invoice, a letter or a name changes
(``cashflow_checks.forget_tds``), or until a day comes that changes it.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import cashflow_checks as C
from . import db as T
from . import tds

INDIA = timezone(timedelta(hours=5, minutes=30))
# A new version of the rules works everything out again.
RULES = hashlib.sha256(b"".join((Path(__file__).parent / f"{name}.py").read_bytes()
                                for name in ("cashflow", "cashflow_bank", "tds", "tds_files", "tds_summary"))).hexdigest()


def report(conn: Connection, ws: str, today: date) -> dict[str, Any]:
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
        p["next"], on = tds.next_step(p, made.get(p["year"]), last(p), today)
        p["next_on"] = on.isoformat() if on else None
        # Of what a letter asked for, that which the statement shows now.
        p["put_right"] = round(max(0.0, min(max((x["amount"] for x in p["asked"]), default=0) - p["ask"], p["found"])), 2)
    out["files"] = [{**{k: x[k] for k in ("id", "kind", "year", "source_file", "origin", "made_on", "unread")}, "lines": len(x["lines"]),
                     "tds": round(sum(line["tds"] for line in x["lines"]), 2)} for x in files]
    out["invoices"] = sum(r["record_type"] == "invoice" for r in records)
    return out


def last(party: dict[str, Any]) -> tuple[date, float] | None:
    """The day of the last letter to a customer, in India, and the sum it asked for."""
    if not party["asked"]:
        return None
    last = party["asked"][0]
    return datetime.fromisoformat(last["asked_at"]).date(), last["amount"]


# --------------------------------------------------------------------------- the list of all clients
def kept(conn: Connection, ids: list[str], today: date) -> dict[str, dict[str, Any]]:
    """The rows that are still right."""
    s = T.tds_summaries.c
    return {r.workspace_id: r.content for i in range(0, len(ids), 500) for r in conn.execute(sa.select(s.workspace_id, s.content).where(
        s.workspace_id.in_(ids[i:i + 500]), s.rules == RULES, s.until >= today.isoformat()))}


def summary(engine: Engine, ws: str, today: date) -> dict[str, Any]:
    """Work one client out, and keep it."""
    with engine.begin() as conn:
        C.lock(conn, ws)
        if had := kept(conn, [ws], today).get(ws):
            return had
        # Before anything is read: on SQLite, where C.lock does nothing, this first write keeps other writers out.
        conn.execute(T.tds_summaries.delete().where(T.tds_summaries.c.workspace_id == ws))
        got = report(conn, ws, today)
        ask = [p for p in got["parties"] if p["ask"]]
        content = {
            "client": {**got["totals"], "customers": len(ask), "not_asked": sum(not p["asked"] for p in ask), "unknown": len(got["unknown"]),
                       "put_right": round(sum(p["put_right"] for p in got["parties"]), 2),
                       "fix_by": min((p["fix_by"] for p in ask if p["fix_by"]), default=None),
                       "statement": max((f["made_on"] for f in got["files"] if f["kind"] == "statement"), default=None),
                       "example": all(f["origin"] == "synthetic" for f in got["files"])},
            "todo": [{"times": len(p["asked"]), "asked_at": p["asked"][0]["asked_at"] if p["asked"] else None,
                      **{k: p[k] for k in ("customer", "year", "ask", "fix_by", "next", "next_on")}} for p in ask]}
        until = min((tds.same_until(p, today) for p in got["parties"]), default=date.max)
        conn.execute(T.tds_summaries.insert().values(workspace_id=ws, rules=RULES, until=until.isoformat(), content=content))
        return content
