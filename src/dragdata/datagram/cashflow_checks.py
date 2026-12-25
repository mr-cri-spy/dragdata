"""The CashFlow checks as saved, versioned settings, and what happens when they run.

How each check reads the records is fixed code in ``cashflow.py``. When it fires, and how a case is
ranked, is stored per workspace and edited by its owners. With nothing saved, the defaults apply.
"""
from __future__ import annotations

from datetime import date

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import webhooks as W
from .cashflow import amount, analyse_records, rupees
from .cashflow_bank import looks_like_tds
from .cashflow_ontology import TYPE_DEFS
from .cashflow_settings import Checks
from .pipeline import type_id_for
from .visibility import View

ACTIVE = ("open", "in_review")
FOLLOW_UP = "cashflow.follow_up"


class StaleVersion(ValueError):
    pass


def current(conn: Connection, ws: str) -> tuple[int, Checks]:
    """The version in force and its settings. Version 0 is the built-in defaults."""
    c = T.cashflow_checks.c
    row = conn.execute(sa.select(c.version, c.definition).where(c.workspace_id == ws)
                       .order_by(c.version.desc()).limit(1)).first()
    return (row.version, Checks.model_validate(row.definition)) if row else (0, Checks())


def lock(conn: Connection, ws: str) -> None:
    """One change to a workspace's cases at a time (a no-op on SQLite, which has one writer anyway)."""
    conn.execute(sa.select(T.workspaces.c.id).where(T.workspaces.c.id == ws).with_for_update())


def forget_tds(conn: Connection, ws: str) -> None:
    """Drop the kept TDS row of this client (``tds_summary``). Every change to a file, record, letter or name that the
    TDS report reads calls it in its own transaction. The lock keeps a row that is being worked out from coming back late."""
    lock(conn, ws)
    conn.execute(T.tds_summaries.delete().where(T.tds_summaries.c.workspace_id == ws))


def save(conn: Connection, ws: str, checks: Checks, based_on: int, user: dict) -> int:
    """Store ``checks`` as the next version. Earlier versions are kept."""
    lock(conn, ws)
    version, before = current(conn, ws)
    if version != based_on:
        raise StaleVersion("Someone else changed the checks. Reload and try again")
    if checks == before:
        return version
    conn.execute(T.cashflow_checks.insert().values(
        id=T.new_id("cfk"), workspace_id=ws, version=version + 1, definition=checks.model_dump(mode="json"),
        created_by=user["id"], created_at=T.now()))
    return version + 1


# --------------------------------------------------------------------------- running them
def _found(conn: Connection, ws: str, checks: Checks) -> tuple[dict[str, dict], dict[str, dict]]:
    r, x = T.cashflow_records, T.cashflow_exceptions
    records = [dict(row) for row in conn.execute(sa.select(r).where(r.c.workspace_id == ws)).mappings()]
    found = {case["fingerprint"]: case for case in analyse_records(records, date.today(), checks)}
    known = {row["fingerprint"]: dict(row) for row in conn.execute(
        sa.select(x.c.id, x.c.fingerprint, x.c.status, x.c.kind, x.c.priority).where(x.c.workspace_id == ws)).mappings()}
    return found, known


def preview(conn: Connection, ws: str, checks: Checks) -> dict:
    """What saving ``checks`` would do to the queue, without changing anything."""
    found, known = _found(conn, ws, checks)
    after = [c for f, c in found.items() if f not in known or known[f]["status"] in (*ACTIVE, "cleared")]
    return {"opened": sum(1 for c in after if known.get(c["fingerprint"], {}).get("status") not in ACTIVE),
            "cleared": sum(1 for f, k in known.items() if k["status"] in ACTIVE and f not in found),
            "active": len(after), "high_priority": sum(1 for c in after if c["priority"] == "high"),
            "open_exposure": round(sum(c["exposure"] for c in after), 2)}


def reanalyse(conn: Connection, ws: str) -> dict:
    """Run the checks and bring the queue in line with what they find.

    A person's decision (resolved or dismissed) always stands. An active case that is no longer
    found, for example because the invoice has since been paid, becomes ``cleared``. If it is found
    again later it opens again. Both are written to the case's history.
    """
    lock(conn, ws)
    version, checks = current(conn, ws)
    found, known = _found(conn, ws, checks)
    x, now = T.cashflow_exceptions, T.now()
    new: list[dict] = []
    events: list[dict] = []

    def log(case_id: str, action: str, was: str, to: str) -> None:
        events.append({"id": T.new_id("cfe"), "workspace_id": ws, "exception_id": case_id, "actor_id": None,
                       "action": action, "note": "", "detail": {"from": was, "to": to, "checks_version": version},
                       "created_at": now})

    updates: list[dict] = []
    reopened = cleared = 0
    for fingerprint, case in found.items():
        old = known.get(fingerprint)
        if old is None:
            new.append({**case, "id": T.new_id("cfx"), "workspace_id": ws, "status": "open",
                        "created_at": now, "updated_at": now})
            continue
        values = {**case, "updated_at": now}
        if old["status"] == "cleared":
            values["status"] = "open"
            log(old["id"], "found_again", "cleared", "open")
            reopened += 1
        updates.append({"b_id": old["id"], "status": old["status"], **values})
    for fingerprint, old in known.items():
        if old["status"] in ACTIVE and fingerprint not in found:
            conn.execute(x.update().where(x.c.id == old["id"]).values(status="cleared", updated_at=now))
            log(old["id"], "cleared", old["status"], "cleared")
            cleared += 1
    if updates:
        conn.execute(x.update().where(x.c.id == sa.bindparam("b_id")), updates)
    if new:
        conn.execute(x.insert(), new)
    if events:
        conn.execute(T.cashflow_events.insert(), events)
    return {"cases_created": len(new), "cases_reopened": reopened, "cases_cleared": cleared, "checks_version": version}


# --------------------------------------------------------------------------- follow-up
_ASK = {
    "delivered_not_invoiced": ("Invoice to raise for order {order}",
                               "Our records show this delivery was accepted, but we could not find an invoice for it. "
                               "Please confirm the delivery and raise the invoice."),
    "overdue_invoice": ("Payment due on invoice {ref}",
                        "Our records show no payment against this invoice, which is past its due date. "
                        "Please let us know when payment is planned, or if something is holding it up."),
    "short_payment": ("Balance open on invoice {ref}",
                      "Our records show a part payment against this invoice. Please send the remittance advice, "
                      "or the reason for any deduction, so we can close the balance."),
    "duplicate_invoice": ("Please check invoice {ref}", "This invoice number appears more than once in our records. "
                          "Please confirm which copy is valid before anything is paid."),
    "po_mismatch": ("Invoice {ref} does not match its purchase order",
                    "The invoice and purchase order amounts differ. Please confirm any approved change to the order."),
    "unmatched_payment": ("Which invoice does this payment settle?",
                          "We received this payment but could not match it to an invoice. "
                          "Please tell us which invoice it settles."),
    "receipt_not_in_bank": ("Payment {ref} has not reached our bank",
                            "We recorded this payment, but our bank statement does not show it. "
                            "Please send us the date and the bank reference of the transfer."),
}


def draft(case: dict) -> dict:
    """A message for a person to edit. Built from the case's own figures, with no AI and nothing sent."""
    subject, ask = _ASK[case["kind"]]
    if case["kind"] == "short_payment":
        whole = ((case.get("evidence") or [{}])[0].get("fields") or {}).get("invoice_amount")
        if tds := looks_like_tds(float(amount(whole) or 0), float(case["exposure"])):
            subject, ask = ("TDS certificate for invoice {ref}",
                            f"The amount still open on this invoice equals {tds}. If you deducted TDS, please send us "
                            "the TDS certificate. If not, please let us know the reason for the difference.")
    lines = [f"Customer: {case['customer']}", f"Reference: {case['reference'] or 'not recorded'}"]
    if case["order_ref"]:
        lines.append(f"Order: {case['order_ref']}")
    lines.append(f"Amount: {rupees(case['exposure'], 2)}")
    return {"subject": subject.format(order=case["order_ref"] or "not recorded", ref=case["reference"] or "not recorded"),
            "message": "Hello,\n\n" + ask + "\n\n" + "\n".join(lines) + "\n\nThank you."}


def receivers(conn: Connection, ws: str) -> list[str]:
    h = T.webhooks.c
    return [row.id for row in conn.execute(sa.select(h.id, h.events).where(
        h.workspace_id == ws, h.active.is_(True)).order_by(h.created_at)) if FOLLOW_UP in row.events]


def hidden_from_outside(conn: Connection, ws: str) -> bool:
    """Another system sees what a viewer sees, and a follow-up carries CashFlow's own fields."""
    view = View.load(conn, ws)
    return any(view.hides(type_id_for(ws, concept), p[0]) for concept, d in TYPE_DEFS.items() for p in d["properties"])


def send_follow_up(conn: Connection, ws: str, case: dict, subject: str, message: str, user: dict) -> int:
    """Queue the text a person approved to every webhook that wants it. Returns how many."""
    to = receivers(conn, ws)
    data = {"workspace_id": ws, "case": {k: case[k] for k in (
        "id", "kind", "title", "customer", "reference", "order_ref", "exposure", "age_days", "priority")},
        "subject": subject, "message": message}
    for hook in to:
        W.queue(conn, ws, hook, FOLLOW_UP, data)
    if to:
        conn.execute(T.cashflow_events.insert().values(
            id=T.new_id("cfe"), workspace_id=ws, exception_id=case["id"], actor_id=user["id"], action="follow_up_sent",
            note=subject, detail={"message": message, "webhooks": len(to)}, created_at=T.now()))
    return len(to)
