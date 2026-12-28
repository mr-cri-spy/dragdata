"""An email that says notes wait in the app, for a member who asked for it.

* **Each person decides**, for one workspace at a time, and it starts off. It goes to the address they sign in with.
* **It holds no data.** It says how many notes wait, of what kind and where to read them. What a note says stays behind
  the sign-in, where its reader's limits are asked each time. Mail servers and phones keep what they are sent.
* **Few emails.** Notes of the same moment go together, and the next email comes a quarter of an hour later at the earliest.
  A note that was read in the meantime is left out, and so is one that the person may not see.
* **Off until a mail server is set** (``DATAGRAM_SMTP_HOST``), and off where anyone can sign up: see ``Settings.emails``.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from collections.abc import Callable
from datetime import timedelta
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import db as T
from . import notices as NT
from .config import Settings
from .row_limits import Rows
from .visibility import View

log = logging.getLogger("datagram.emails")
SETTLE = timedelta(seconds=30)  # a change that is still being saved can hold a note older than the newest one
GAP = timedelta(minutes=15)
LEASE = timedelta(minutes=2)
RETRY_AFTER = [timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=12)]
TIMEOUT_SECONDS = 15
E = T.note_emails


def want(conn: Connection, ws: str, user_id: str, on: bool) -> None:
    mine = sa.and_(E.c.workspace_id == ws, E.c.user_id == user_id)
    has = conn.execute(sa.select(E.c.id).where(mine)).first()
    if on and not has:
        now = T.now()
        conn.execute(E.insert().values(id=T.new_id("ne"), workspace_id=ws, user_id=user_id, told_until=now, next_at=now,
                                       attempts=0, last_error="", created_at=now))
    elif not on:
        conn.execute(E.delete().where(mine))


def wanted(conn: Connection, settings: Settings, ws: str, user: dict) -> dict:
    """Whether emails can be sent here, whether this person asked for them, and what went wrong with the last one."""
    row = conn.execute(sa.select(E.c.last_error).where(E.c.workspace_id == ws, E.c.user_id == user["id"])).first()
    return {"offered": settings.emails, "on": row is not None, "address": user["email"], "problem": row.last_error if row else ""}


def _write(settings: Settings, to: str, ws: str, name: str, notes: list[dict]) -> EmailMessage:
    asked = sum(n["count"] for n in notes if n["waits"])
    other = sum(not n["waits"] for n in notes)
    parts = [f"{n} {one if n == 1 else many}" for n, one, many in (
        (asked, "request to approve", "requests to approve"), (other, "note to read", "notes to read")) if n]
    said, name = " and ".join(parts), " ".join(name.split())
    m = EmailMessage()
    m["Subject"] = f"{said} in {name}"
    m["From"], m["To"] = f"DataGram <{settings.email_from}>", to
    m["Date"], m["Message-ID"] = format_datetime(T.now()), make_msgid(domain=settings.email_from.rpartition("@")[2])
    m["Auto-Submitted"] = "auto-generated"  # so that an out-of-office answer does not come back
    m.set_content(f"You have {said} in {name}.\n\nOpen DataGram and look under the bell:\n"
                  f"{settings.public_url}/app/w/{ws}/{'reviews' if asked else 'overview'}\n\n"
                  "You asked for these emails. You can stop them under the bell too.\n")
    return m


def send(settings: Settings, m: EmailMessage) -> None:
    safe = ssl.create_default_context()
    here = settings.email_from.rpartition("@")[2]  # said to the mail server instead of this computer's own name
    if settings.smtp_security == "tls":
        server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, here, timeout=TIMEOUT_SECONDS, context=safe)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, here, timeout=TIMEOUT_SECONDS)
    with server:
        if settings.smtp_security == "starttls":
            server.starttls(context=safe)  # raises where the server has none, so a password is never sent in the open
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(m)


def _problem(exc: Exception) -> str:
    """Said to a member, so it names no server and repeats nothing the server said."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "The mail server refused this address"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "The mail server refused DataGram's sign-in"
    return "The mail server could not be reached or refused the email"


def mail_one(engine: Engine, settings: Settings, sender: Callable[[Settings, EmailMessage], None] | None = None) -> str | None:
    """Write to the next person whose notes wait. Returns the id of their request, or None when nobody is due."""
    now = T.now()
    until, n, w = now - SETTLE, NT.N.c, T.workspaces.c
    news = sa.exists().where(n.workspace_id == E.c.workspace_id, n.user_id == E.c.user_id, n.read_at.is_(None),
                             n.created_at > E.c.told_until, n.created_at <= until)
    with engine.begin() as conn:
        row = conn.execute(sa.select(E, w.name.label("workspace")).join(T.workspaces, w.id == E.c.workspace_id).where(
            E.c.next_at <= now, w.deleted_at.is_(None), news).order_by(E.c.next_at).limit(1)).mappings().first()
        # Claimed like a webhook delivery: if this process dies, another one writes later.
        if row is None or not conn.execute(E.update().where(E.c.id == row["id"], E.c.next_at == row["next_at"]).values(
                next_at=now + LEASE)).rowcount:
            return None
        ws, uid = row["workspace_id"], row["user_id"]
        email, role = NT._members(conn, ws).get(uid, ("", ""))
        if not role:  # no longer a member. If they come back, they decide again
            conn.execute(E.delete().where(E.c.id == row["id"]))
            return row["id"]
        new = set(conn.execute(sa.select(n.id).where(n.workspace_id == ws, n.user_id == uid, n.read_at.is_(None),
                                                     n.created_at > row["told_until"], n.created_at <= until)).scalars())
        # Someone who sees only some records, or whom a label keeps from a kind of record, has no page with notes either.
        notes = [] if Rows.load(conn, ws, uid, role).limited else [
            x for x in NT.listed(conn, ws, View.load(conn, ws, role, uid), uid)["items"] if x["id"] in new]
    mine = sa.and_(E.c.id == row["id"], E.c.next_at == now + LEASE)
    done = {"told_until": until, "attempts": 0, "last_error": ""}
    values: dict = {**done, "next_at": now}
    if notes:
        try:
            (sender or send)(settings, _write(settings, email, ws, row["workspace"], notes))
            values["next_at"] = now + GAP
        except (OSError, smtplib.SMTPException, ValueError) as exc:  # includes TLS errors, timeouts and an address that cannot be written
            log.warning("email %s attempt %s: %s", row["id"], row["attempts"] + 1, type(exc).__name__)
            tried = row["attempts"]
            values = {"attempts": tried + 1, "last_error": _problem(exc), "next_at": now + RETRY_AFTER[tried]} if tried < len(RETRY_AFTER) \
                else {**done, "last_error": _problem(exc), "next_at": now + GAP}  # these notes are given up, the next ones are tried
    with engine.begin() as conn:
        conn.execute(E.update().where(mine).values(**values))
    return row["id"]
