"""Scheduled pulls that keep CashFlow up to date.

An owner says once what the rows of a source are (orders, deliveries, invoices or payments) and which column is
which. From then on each good pull replaces what the last one gave CashFlow, and the checks run again.

* **Nothing is guessed.** A row without a required value, or with an amount or date that cannot be read, is
  skipped and counted, never loaded as zero.
* **A pull that suddenly makes little sense is held**, like any other pull, until an owner says to load it.
* **Only its own records are removed.** What a person imported by hand stays.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.engine import Connection

from . import automations as AU
from . import cashflow_checks as C
from . import db as T
from .cashflow import amount
from .cashflow_bank import BANK, IN, OUT, PAID_OUT, line_ids
from .cashflow_ontology import sync
from .pipeline import jsonable
from .profiling import _MARKED, day_month_order, is_null, parse_date

RecordType = Literal["order", "delivery", "invoice", "payment", "bank"]
MAX_ROWS = 5000  # as for an import by hand
FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "order": {"required": ("external_id",), "amount": ("po_amount",), "date": ("order_date",),
              "text": ("order_ref", "customer", "po_ref")},
    "delivery": {"required": ("external_id", "order_ref", "delivered_amount", "pod_ref"), "amount": ("delivered_amount",),
                 "date": ("delivery_date",), "text": ("order_ref", "customer", "pod_ref")},
    "invoice": {"required": ("invoice_number", "invoice_amount"), "amount": ("invoice_amount", "paid_amount"),
                "date": ("invoice_date", "due_date"), "text": ("invoice_number", "order_ref", "customer", "po_ref")},
    "payment": {"required": ("external_id", "payment_amount"), "amount": ("payment_amount",), "date": ("payment_date",),
                "text": ("payment_ref", "invoice_ref", "order_ref", "customer", "bank_ref")},
    # A line of a bank statement. Its ID is worked out from what it says.
    "bank": {"required": ("payment_date", "narration", "payment_amount"), "amount": ("payment_amount",), "date": ("payment_date",),
             "text": ("narration", "bank_ref", "side")},
}
# What the record's own ID stands for when no column was chosen for it.
OWN_NAME = {"order": "order_ref", "delivery": "delivery_ref", "invoice": "invoice_number", "payment": "payment_ref"}



class FeedError(ValueError):
    pass


class Feed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_type: RecordType
    mapping: dict[str, str] = Field(max_length=20)  # CashFlow field -> column of the source

    @model_validator(mode="after")
    def _known(self) -> Feed:
        self.mapping = {k: v for k, v in self.mapping.items() if v}
        f = FIELDS[self.record_type]
        if unknown := set(self.mapping) - {"external_id", *f["amount"], *f["date"], *f["text"]}:
            raise ValueError(f"{sorted(unknown)[0]} is not a field of this kind of record")
        if missing := [k for k in f["required"] if k not in self.mapping]:
            raise ValueError(f"Choose a column for {missing[0].replace('_', ' ')}")
        return self


# --------------------------------------------------------------------------- reading rows
def _dates(values: list[Any], order: str | None = None) -> dict[str, str | None]:
    """Each value as a day. What one value shows about the order of day and month holds for the whole column."""
    texts = {str(v).strip() for v in values if not is_null(v)}
    found = day_month_order(texts)
    month_first = (order if found == "unknown" else found) == "month"
    return {t: _day(t, month_first) for t in texts}


def _day(text: str, month_first: bool = False) -> str | None:
    try:
        return datetime.fromisoformat(text).date().isoformat()  # with a time or a time zone, as databases write it
    except ValueError:
        return (parse_date(text, month_first) or "")[:10] or None


def _amounts(field: str, values: list[Any], bank: bool = False) -> list[Decimal | None]:
    """Each value as money. Where only some rows are marked Dr or Cr, the side opposite to the field's own is below zero.

    An invoice is a debit of the customer, so a Cr among invoices is a credit note. Money received is a credit, so
    a Dr among receipts is money paid out. A mark that every row has says nothing, and is dropped. "5 Cr" is not read
    in a column of small amounts without any Dr, since it may as well mean 5 crore. In a bank statement a Dr is always
    money paid out, also if every row has it.
    """
    marked = [_MARKED.match(v.strip()) if isinstance(v, str) else None for v in values]
    marked = [m if m and m[2] != "%" else None for m in marked]
    sides = [m[2].lower() if m else None for m in marked]
    found = [amount(m[1] if m else v) for m, v in zip(marked, values)]
    if "cr" in sides and "dr" not in sides and all(abs(n or 0) < 1000 for n, x in zip(found, sides) if x):
        found = [None if x else n for n, x in zip(found, sides)]
    given = {x for x, v in zip(sides, values) if not is_null(v)}
    against = ("dr" if field in ("payment_amount", "paid_amount") else "cr") if len(given) > 1 or bank else None
    return [-n if n is not None and against and x == against else n for n, x in zip(found, sides)]


def read_values(kind: str, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str | None], bool]:
    """The fields of rows from one table with their amounts and dates read, and what is wrong with a row, if anything.

    The order of day and month is settled per column. A column that does not show it follows the other dates of the
    same table when they agree, and is otherwise read with the day first. The last value says if that was assumed.
    """
    f = FIELDS[kind]
    read: list[dict[str, Any]] = [{k: v for k, v in row.items() if k.startswith("_") or not is_null(v)} for row in rows]
    problems: list[str | None] = [None] * len(rows)
    orders = {k: day_month_order(str(r[k]).strip() for r in read if k in r) for k in f["date"]}
    shown = {o for o in orders.values() if o in ("day", "month")}
    order = shown.pop() if len(shown) == 1 and "both" not in orders.values() else None
    for k in (*f["amount"], *f["date"]):
        at = [i for i, r in enumerate(read) if k in r]
        values = [read[i][k] for i in at]
        if k in f["amount"]:
            got: list[Any] = _amounts(k, values, kind == BANK)
        else:
            days = _dates(values, order)
            got = [v.isoformat()[:10] if isinstance(v, date) else days.get(str(v).strip()) for v in values]
        for i, v in zip(at, got):
            read[i][k] = v
            if v is None and problems[i] is None:
                problems[i] = f"unreadable {k.replace('_', ' ')}"
    for i, r in enumerate(read):
        if lacking := [k for k in f["required"] if (k in rows[i] or kind == BANK) and k not in r]:
            problems[i] = f"no {lacking[0].replace('_', ' ')}"
        if kind == BANK:
            problems[i] = _bank_problem(r, problems[i])
    return read, problems, "unknown" in orders.values() and order is None


def _bank_problem(line: dict[str, Any], problem: str | None) -> str | None:
    side = str(line.get("side") or "").strip().casefold().rstrip(".")
    if side in OUT or "payment_amount" not in line:
        return PAID_OUT
    if side and side not in IN:
        return "unreadable credit or debit"
    received = line["payment_amount"]
    return PAID_OUT if received is not None and received <= 0 else problem


def read_records(records: list[dict]) -> tuple[list[dict], Counter, dict | None, bool]:
    """Records mapped by hand, with their amounts and dates read table by table, and why the others cannot be used.

    What the file said is kept under ``_as_written`` where it was written another way. Also returns the first record
    that cannot be used, and whether any order of day and month was assumed.
    """
    tables: dict[tuple, list[int]] = {}
    for i, r in enumerate(records):
        where = r["attributes"].get("_source_location")
        sheet = str(where.get("sheet") or "") if isinstance(where, dict) else ""
        tables.setdefault((r["source_file"], sheet, r["record_type"]), []).append(i)
    out: dict[int, dict] = {}
    bad: dict[int, str] = {}
    assumed = False
    for (_, _, kind), at in tables.items():
        read, problems, guess = read_values(kind, [records[i]["attributes"] for i in at])
        assumed = assumed or guess
        for i, attrs, problem in zip(at, read, problems):
            if problem:
                bad[i] = problem
                continue
            raw, written = records[i]["attributes"], {}
            for k in (*FIELDS[kind]["amount"], *FIELDS[kind]["date"]):
                if k not in attrs:
                    continue
                if isinstance(attrs[k], Decimal):
                    number = isinstance(raw[k], (int, float))
                    attrs[k] = raw[k] if number and attrs[k] == amount(raw[k]) else format(attrs[k], "f")
                if attrs[k] != raw[k]:
                    written[k] = raw[k]
            out[i] = {**records[i], "attributes": attrs | ({"_as_written": written} if written else {})}
        if kind == BANK:
            here = [i for i in at if i in out]
            for i, own in zip(here, line_ids([out[i]["attributes"] for i in here])):
                out[i]["external_id"] = own
    wrong = [i for i, why in bad.items() if why != PAID_OUT]  # money paid out is no error, only not looked at
    first = records[min(wrong)] if wrong else None
    return [out[i] for i in sorted(out)], Counter(bad.values()), first, assumed


def read_rows(source_id: str, name: str, feed: Feed, columns: list[str], rows: list[dict], locations: list[dict]
              ) -> tuple[list[dict], Counter]:
    """The rows as CashFlow records, and why the others were left out."""
    if gone := [c for c in feed.mapping.values() if c not in columns]:
        raise FeedError(f"The column {gone[0]} that CashFlow uses is missing. Choose the columns again under CashFlow, or stop it there")
    if len(rows) > MAX_ROWS:
        raise FeedError(f"CashFlow takes at most {MAX_ROWS:,} rows from one source. Pull a view with fewer, such as open invoices")
    f, kind = FIELDS[feed.record_type], feed.record_type
    mapped = [{k: row.get(c) for k, c in feed.mapping.items() if not is_null(row.get(c))} for row in rows]
    values, problems, _ = read_values(kind, mapped)
    skipped: Counter = Counter()
    records: dict[str, dict] = {}
    same: Counter = Counter()
    bank_ids = iter(line_ids([g for g, p in zip(values, problems) if not p]) if kind == BANK else ())
    for got, problem, where in zip(values, problems, locations):
        if kind != BANK and (lacking := [k for k in f["required"] if k not in got]):
            skipped[f"no {lacking[0].replace('external_id', 'ID').replace('_', ' ')}"] += 1
            continue
        if problem:
            skipped[problem] += 1
            continue
        attrs: dict[str, Any] = {k: float(v) if k in f["amount"] else str(v).strip() for k, v in got.items()}
        own = next(bank_ids) if kind == BANK else attrs.pop("external_id", None)
        if own is None:  # invoices only: the same number twice is two records, which is what the duplicate check looks for
            number = attrs["invoice_number"]
            same[number.casefold()] += 1
            copy = same[number.casefold()]
            own = f"{name}:{number}" + (f"#{copy}" if copy > 1 else "")
        if len(own) > 120:
            skipped["ID longer than 120 characters"] += 1
            continue
        if own.casefold() in records:
            skipped["ID used twice"] += 1
            continue
        if kind in OWN_NAME:
            attrs.setdefault(OWN_NAME[kind], own)
        attrs |= {"_source_location": where, "_source_columns": feed.mapping, "_mapping_status": "scheduled_pull", "_source_id": source_id}
        records[own.casefold()] = {"record_type": kind, "external_id": own, "source_file": name, "origin": "imported",
                                   "attributes": jsonable(attrs)}
    return list(records.values()), skipped


def _owned(conn: Connection, ws: str, source_id: str) -> dict[tuple[str, str], str]:
    r = T.cashflow_records.c
    return {(x.record_type, x.external_id): x.id for x in conn.execute(sa.select(
        r.id, r.record_type, r.external_id, r.attributes).where(r.workspace_id == ws))
        if (x.attributes or {}).get("_source_id") == source_id}


def of(conn: Connection, source_id: str) -> Feed | None:
    f = T.cashflow_feeds
    row = conn.execute(sa.select(f.c.record_type, f.c.mapping).where(f.c.source_id == source_id)).first()
    return Feed(record_type=row.record_type, mapping=row.mapping) if row else None


def suspicious(conn: Connection, ws: str, source_id: str, records: list[dict], skipped: Counter) -> str | None:
    """Why these rows should not silently replace the last ones."""
    before = len(_owned(conn, ws, source_id))
    if records and len(records) * 2 >= before:
        return None
    if not records and not before and not skipped:
        return None
    return f"CashFlow could use {len(records):,} rows, after {before:,} last time" + (f" ({reasons(skipped)})" if skipped else "")


def reasons(skipped: Counter) -> str:
    return ", ".join(f"{n:,} with {why}" for why, n in skipped.most_common(3))


# --------------------------------------------------------------------------- writing
def save_records(conn: Connection, ws: str, records: list[dict]) -> tuple[int, int, int]:
    """Add or replace records by type and ID. Returns how many are new, changed, and only moved to another row."""
    r = T.cashflow_records
    known = {(x.record_type, x.external_id): x for x in conn.execute(sa.select(r).where(
        r.c.workspace_id == ws, r.c.record_type.in_({x["record_type"] for x in records})))}
    wanted = {(x["record_type"], x["external_id"]): x for x in records}  # the last of two with one ID stands
    new = [{**x, "id": T.new_id("cfr"), "workspace_id": ws, "created_at": T.now()} for k, x in wanted.items() if k not in known]
    changed = [{"b_id": known[k].id, "b_file": x["source_file"], "b_origin": x["origin"], "b_attributes": x["attributes"]}
               for k, x in wanted.items() if k in known and (
                   known[k].source_file, known[k].origin, known[k].attributes) != (x["source_file"], x["origin"], x["attributes"])]
    if new or changed:
        C.forget_tds(conn, ws)
    for i in range(0, len(new), 500):
        conn.execute(r.insert(), new[i:i + 500])
    if changed:
        conn.execute(r.update().where(r.c.id == sa.bindparam("b_id")).values(
            source_file=sa.bindparam("b_file"), origin=sa.bindparam("b_origin"),
            attributes=sa.bindparam("b_attributes", type_=sa.JSON)), changed)
    def said(attributes: dict) -> dict:
        return {k: v for k, v in attributes.items() if k != "_source_location"}
    before = {x.id: x for x in known.values()}
    moved = sum(before[c["b_id"]].source_file == c["b_file"] and said(before[c["b_id"]].attributes) == said(c["b_attributes"])
                for c in changed)
    return len(new), len(changed) - moved, moved


def refresh(conn: Connection, ws: str, removed: set[str] | None = None) -> dict:
    """Run the checks, bring the graph in line, and let the workspace's rules look again."""
    changed = C.reanalyse(conn, ws)
    changed["ontology_projection"] = sync(conn, ws, removed)
    AU.wake(conn, ws)
    return changed


def replace(conn: Connection, ws: str, source_id: str, name: str, records: list[dict]) -> str:
    """Make these the only records this source gives CashFlow. Returns what changed, in words."""
    C.lock(conn, ws)
    new, changed, moved = save_records(conn, ws, records) if records else (0, 0, 0)
    keep = {(x["record_type"], x["external_id"]) for x in records}
    gone = {rid for key, rid in _owned(conn, ws, source_id).items() if key not in keep}
    listed = sorted(gone)
    if gone:
        C.forget_tds(conn, ws)
    for i in range(0, len(listed), 500):
        conn.execute(T.cashflow_records.delete().where(T.cashflow_records.c.id.in_(listed[i:i + 500])))
    if not (new or changed or moved or gone):
        return "CashFlow: no change"
    cases = refresh(conn, ws, gone)
    conn.execute(T.audit_events.insert().values(
        workspace_id=ws, actor_id=None, action="cashflow.records_pulled", target=source_id, created_at=T.now(),
        detail={"source": name, "new": new, "changed": changed, "removed": len(gone),
                **{k: v for k, v in cases.items() if k != "ontology_projection"}}))
    opened = cases["cases_created"] + cases["cases_reopened"]
    return (f"CashFlow records: {new:,} new, {changed:,} changed, {len(gone):,} removed. "
            f"Cases: {opened:,} opened, {cases['cases_cleared']:,} cleared")


def connect(conn: Connection, ws: str, source_id: str, feed: Feed, user: dict) -> None:
    f = T.cashflow_feeds
    conn.execute(f.delete().where(f.c.source_id == source_id))
    conn.execute(f.insert().values(source_id=source_id, workspace_id=ws, record_type=feed.record_type, mapping=feed.mapping,
                                   created_by=user["id"], created_at=T.now()))


def others(conn: Connection, ws: str, source_id: str, record_type: str) -> int:
    """Records of this type from elsewhere. The same document could then be counted twice."""
    r = T.cashflow_records.c
    return sum((x or {}).get("_source_id") != source_id for x in conn.execute(sa.select(r.attributes).where(
        r.workspace_id == ws, r.record_type == record_type)).scalars())


# --------------------------------------------------------------------------- time passing
def check_day(engine: sa.engine.Engine, today: str | None = None) -> str | None:
    """Run the checks once a day where nothing was imported: an invoice falls overdue without a new file."""
    today = today or date.today().isoformat()
    d, r = T.cashflow_days, T.cashflow_records
    with engine.begin() as conn:
        done = sa.select(d.c.workspace_id).where(d.c.checked_on >= today)
        living = sa.select(T.workspaces.c.id).where(T.workspaces.c.deleted_at.is_(None))
        ws = conn.execute(sa.select(r.c.workspace_id).where(r.c.workspace_id.in_(living), r.c.workspace_id.notin_(done)).limit(1)).scalar()
        if ws is None:
            return None
        # Marked first and on its own, so one workspace that fails cannot keep the others waiting.
        C.lock(conn, ws)
        if conn.execute(sa.select(d.c.checked_on).where(d.c.workspace_id == ws, d.c.checked_on >= today)).first():
            return ws
        conn.execute(d.delete().where(d.c.workspace_id == ws))
        conn.execute(d.insert().values(workspace_id=ws, checked_on=today))
    with engine.begin() as conn:
        refresh(conn, ws)
    return ws
