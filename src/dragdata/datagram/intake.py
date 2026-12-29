"""Rows that another system sends, instead of DataGram fetching them.

* **A table of its own.** What arrives changes a table kept here, row by row, as soon as it is accepted. A pull then reads that
  table like any other source: cleaning, checks, "is this pull suspicious" and lineage work as they do for every pull.
* **Sending twice does no harm.** A row is known by its key, so a sender that got no answer can send the same again.
* **All or nothing.** One bad row refuses the whole request and says which row it was, so a sender never has to guess what
  was kept.
* **The token opens one door.** It can send rows to its own table and nothing else: not read them, nor touch another table.
  Only its digest is stored. It stops when the person who made it is no longer an owner.
* **Old copies are not kept for ever.** A table that is loaded all day would fill the storage in a day, so only the
  newest versions keep their file. What they said, and when, stays in the graph.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.engine import Connection
from starlette.concurrency import run_in_threadpool

from . import attached
from . import db as T
from . import sources as S
from .auth import token_digest
from .config import Settings
from .pipeline import jsonable
from .runtime import Runtime

PREFIX = "dgin_"
PATH = "/api/dg/rows"
MAX_BODY = 5 * 1024 * 1024
MAX_ROWS = 10_000  # in one request
MAX_COLUMNS = 500
MAX_NAME = 200
GAP = timedelta(minutes=1)  # between two loads of a table that changes all the time
QUICK = timedelta(seconds=5)  # and of one that changes now and then
SETTLE = timedelta(seconds=2)  # what is sent in several requests is loaded together
SHARE = 10  # loading one table takes at most this part of the time: a tenth
OFTEN = 30  # loads in an hour, after which it is once a minute. Every load leaves a version, and storage is small
KEEP_FILES = 10
_CHUNK = 500
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
P, R = T.pushed_tables, T.pushed_rows


class Refused(ValueError):
    """What is wrong with a request, for the people who built the sender."""


@dataclass
class Sent:
    rows: dict[str, dict[str, str]]  # by the digest of the key
    remove: list[str]
    columns: list[str]  # in the order they first came
    whole: bool


# --------------------------------------------------------------------------- reading a request
def _no_twins(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, v in pairs:
        if name in out:
            raise Refused(f"{name[:80]!r} is there twice in one object")
        out[name] = v
    return out


def _no_number(text: str) -> Any:
    raise Refused(f"{text} is not a number that can be loaded. Leave the cell out, or send null")


def _cell(v: Any, where: str) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if not isinstance(v, str):  # numbers arrive as the text that was sent, so 1.10 stays 1.10
        raise Refused(f"{where} holds a list or an object. Send one value for each column")
    if len(v) > S.MAX_CELL:
        raise Refused(f"{where} is longer than {S.MAX_CELL:,} characters")
    if _CONTROL.search(v):
        raise Refused(f"{where} holds a control character")
    return v


def _names(row: Any, at: str) -> dict[str, str]:
    """The cells of a row, by the name of their column without spaces at the ends."""
    if not isinstance(row, dict):
        raise Refused(f"{at} must be an object, such as {{\"id\": \"A1\", \"amount\": 100}}")
    out: dict[str, str] = {}
    for name, v in row.items():
        name = name.strip()
        if not name or len(name) > MAX_NAME or _CONTROL.search(name) or "\n" in name or "\r" in name:
            raise Refused(f"{at} has a column whose name is empty, too long or on several lines")
        if name in out:
            raise Refused(f"{at} has the column {name!r} twice")
        out[name] = _cell(v, f"{name!r} of {at.lower()}")
    return out


def digest(key: list[str], row: dict[str, str], at: str) -> str:
    """Which row this is, by the values of the key."""
    parts = []
    for name in key:
        if not row.get(name, "").strip():
            raise Refused(f"{at} has no {name!r}, which tells rows apart")
        parts.append(row[name].strip())
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def read(raw: bytes, key: list[str]) -> Sent:
    """What a request asks for. Raises Refused, and then nothing of it is kept."""
    try:
        text = raw.decode("utf-8")
        body = json.loads(text, parse_float=str, parse_int=str, parse_constant=_no_number, object_pairs_hook=_no_twins)
        json.dumps(body, ensure_ascii=False).encode()  # half a character, written as an escape
    except Refused:
        raise
    except (ValueError, RecursionError) as exc:
        raise Refused("The body is not valid JSON in UTF-8") from exc
    if not isinstance(body, dict) or (odd := sorted(body.keys() - {"rows", "remove", "whole"})):
        raise Refused(f"{odd[0][:80]!r} is not known here. Send rows, remove or whole" if isinstance(body, dict) else
                      'Send an object, such as {"rows": [{"id": "A1", "amount": 100}]}')
    rows, remove, whole = body.get("rows", []), body.get("remove", []), body.get("whole", False)
    if not isinstance(rows, list) or not isinstance(remove, list) or not isinstance(whole, bool):
        raise Refused("rows and remove are lists, and whole is true or false")
    if len(rows) + len(remove) > MAX_ROWS:
        raise Refused(f"Send at most {MAX_ROWS:,} rows at a time")
    if whole and (remove or not rows):
        raise Refused("With whole, the rows are the entire table. There must be some, and nothing to remove")
    if not rows and not remove:
        raise Refused("There are no rows in this request")
    kept: dict[str, dict[str, str]] = {}
    columns: dict[str, None] = {}
    for i, x in enumerate(rows, 1):
        row = _names(x, f"Row {i:,}")
        kept[digest(key, row, f"Row {i:,}")] = row  # the last one counts: a sender lists what happened in order
        columns |= dict.fromkeys(row)
    gone = []
    for i, x in enumerate(remove, 1):
        at = f"Row {i:,} of remove"
        named = _names(x if isinstance(x, dict) or len(key) > 1 else {key[0]: x}, at)
        if extra := named.keys() - set(key):
            raise Refused(f"{at} names {sorted(extra)[0]!r}. Only what tells rows apart belongs there: {', '.join(key)}")
        gone.append(digest(key, named, at))
    if kept.keys() & set(gone):
        raise Refused("A row is both in rows and in remove")
    return Sent(kept, list(dict.fromkeys(gone)), list(columns), whole)


# --------------------------------------------------------------------------- the table
def _cost(text: str) -> int:
    """The bytes that it takes in the file: in quotes where it needs them, with those inside it doubled."""
    return len(text.encode()) + (text.count('"') + 2 if any(ch in text for ch in '",\r\n;\t|') else 0)


def _weight(row: dict[str, str]) -> int:
    return sum(_cost(v) for v in row.values())


def _as_file(size: int, rows: int, columns: list[str]) -> int:
    """The bytes that the table takes as a file, a few more at most: a row also has a comma for each column that it left out."""
    quotes = 2 * rows if len(columns) == 1 else 0  # ``as_written`` can put every value of a single column in quotes
    return size + quotes + (rows + 1) * len(columns) + sum(_cost(n) + 2 for n in columns)


def take(conn: Connection, settings: Settings, source, sent: Sent) -> dict:
    """Change the table. The caller's transaction makes it all or nothing."""
    ws, sid = source.workspace_id, source.source_id
    now = T.now()
    # Written first, so that senders to one table take turns. The token is asked for again: it may be a new one since.
    if not conn.execute(P.update().where(P.c.source_id == sid, P.c.token_hash == source.token_hash).values(last_at=now)).rowcount:
        raise HTTPException(401, "The token is not valid any more")
    was = conn.execute(sa.select(P).where(P.c.source_id == sid)).one()
    mine = R.c.source_id == sid
    if sent.whole:
        gone, freed = was.rows, was.bytes
        conn.execute(R.delete().where(mine))
        columns, replaced = sent.columns, 0
    else:
        gone = freed = replaced = 0
        touched = [*sent.rows, *sent.remove]
        for i in range(0, len(touched), _CHUNK):
            part = sa.and_(mine, R.c.key.in_(touched[i:i + _CHUNK]))
            for k, size in conn.execute(sa.select(R.c.key, R.c.size).where(part)):
                gone += 1
                replaced += k in sent.rows
                freed += size
            conn.execute(R.delete().where(part))
        columns = list(dict.fromkeys([*was.columns, *sent.columns]))
    new = [{"source_id": sid, "key": k, "row": row, "size": _weight(row)} for k, row in sent.rows.items()]
    rows, size = was.rows - gone + len(new), was.bytes - freed + sum(x["size"] for x in new)
    if len(columns) > MAX_COLUMNS:
        raise Refused(f"The table would have more than {MAX_COLUMNS} columns")
    if rows > settings.max_rows_per_file:
        raise Refused(f"The table would have {rows:,} rows. It can hold {settings.max_rows_per_file:,}")
    if _as_file(size, rows, columns) > settings.max_file_bytes:
        raise Refused(f"The table would be larger than {settings.max_file_bytes // (1024 * 1024)} MB")
    if size > was.bytes:
        attached.in_turn(conn, ws)
    if size > was.bytes and attached.stored(conn, ws) - was.bytes + size > settings.workspace_quota_bytes:
        raise HTTPException(507, "The workspace's storage is full. Nothing was kept")
    for i in range(0, len(new), _CHUNK):
        conn.execute(R.insert(), new[i:i + _CHUNK])
    conn.execute(P.update().where(P.c.source_id == sid).values(columns=columns, rows=rows, bytes=size))
    return {"received": len(sent.rows), "replaced": was.rows if sent.whole else replaced,
            "removed": 0 if sent.whole else gone - replaced, "rows": rows,
            "loads_at": _due(conn, sid, first=not was.columns, now=now)}


def _due(conn: Connection, sid: str, first: bool, now: datetime) -> datetime | None:
    """When what arrived is loaded. The first rows at once, later ones a little later, together with all that came until then."""
    s = T.data_sources
    every, planned = conn.execute(sa.select(s.c.every, s.c.next_run_at).where(s.c.id == sid)).one()
    if not first and every != S.ARRIVAL:
        return T.aware(planned) if planned else None
    if planned and T.aware(planned) <= (now if first else now + GAP):
        return T.aware(planned)
    # A time further away is the lease of a pull that runs now, and may have missed these. ``sooner`` follows when it ends.
    due = now if first else now + GAP if planned else _next_load(conn, sid, now)
    conn.execute(s.update().where(s.c.id == sid).values(next_run_at=due))
    return due


def _next_load(conn: Connection, sid: str, now: datetime) -> datetime:
    """Within seconds if the table changes now and then, and once a minute if it changes all the time or takes long to load."""
    r, j = T.source_runs, T.jobs
    last = conn.execute(sa.select(r.c.status, r.c.started_at).where(r.c.source_id == sid).order_by(r.c.started_at.desc()).limit(1)).first()
    if last is None or last.status not in ("loaded", "unchanged"):
        return now + GAP  # what went wrong needs time, and a few failures in a row stop the schedule
    loaded = sa.and_(r.c.source_id == sid, r.c.status == "loaded")
    lately = conn.execute(sa.select(sa.func.count()).select_from(r).where(loaded, r.c.started_at > now - timedelta(hours=1))).scalar_one()
    # Until the rows were in the graph, or until now if they are not yet. The first job of the file, as it can be processed
    # again much later.
    took = conn.execute(sa.select(r.c.started_at, sa.func.min(j.c.finished_at).label("ready")).outerjoin(j, j.c.file_id == r.c.file_id)
                        .where(loaded).group_by(r.c.id, r.c.started_at)
                        .order_by(r.c.started_at.desc()).limit(1)).first()
    gap = GAP
    if took is not None and lately < OFTEN:
        gap = min(GAP, max(QUICK, SHARE * ((T.aware(took.ready) if took.ready else now) - T.aware(took.started_at))))
    return min(now + GAP, max(now + SETTLE, T.aware(last.started_at) + gap))


def not_yet(conn: Connection, sid: str, now: datetime) -> datetime:
    """When to try again, if the last load is still going on. It takes longer than it was thought to when this one was planned."""
    return max(now + S.SOON, _next_load(conn, sid, now))


def sooner(conn: Connection, sid: str, now: datetime) -> None:
    """Rows came while a pull ran, so nobody knew when it would end. It has now."""
    s = T.data_sources
    every, planned = conn.execute(sa.select(s.c.every, s.c.next_run_at).where(s.c.id == sid)).one()
    if every == S.ARRIVAL and planned and (due := _next_load(conn, sid, now)) < T.aware(planned):
        conn.execute(s.update().where(s.c.id == sid).values(next_run_at=due))


def fill(conn: Connection, source_id: str, c: S.Pushed) -> None:
    """Put the table as it is now into the configuration, for ``sources.read``."""
    p = conn.execute(sa.select(P.c.columns, P.c.last_at).where(P.c.source_id == source_id)).one()
    if p.last_at is None:
        raise S.SourceError("Nothing has been sent yet")
    c.table = list(p.columns), [[row.get(n, "") for n in p.columns] for row in
                                conn.execute(sa.select(R.c.row).where(R.c.source_id == source_id)).scalars()]


# --------------------------------------------------------------------------- definitions
def _token(user: dict) -> tuple[str, dict]:
    token = PREFIX + secrets.token_urlsafe(32)
    return token, {"token_hash": token_digest(token), "hint": token[-4:], "made_by": user["id"], "made_at": T.now()}


def create(conn: Connection, settings: Settings, ws: str, name: str, key: list[str], every: str | None, user: dict) -> dict:
    """A new table to send rows to. The token is returned here once and never again."""
    sid = S.create(conn, settings, ws, name, S.Pushed(kind="push", key=key), "", every, user)
    conn.execute(T.data_sources.update().where(T.data_sources.c.id == sid).values(next_run_at=None))  # there is nothing to load yet
    token, about = _token(user)
    conn.execute(P.insert().values(source_id=sid, workspace_id=ws, columns=[], rows=0, bytes=0, **about))
    return {"id": sid, "token": token}


def renew(conn: Connection, source_id: str, user: dict) -> str:
    """Another token. The one before it stops working at once."""
    token, about = _token(user)
    conn.execute(P.update().where(P.c.source_id == source_id).values(**about))
    return token


def tables(conn: Connection, ws: str) -> dict[str, dict]:
    """What owners see of each: how much there is and when the last rows came. Never the token."""
    return {p.source_id: {"rows": p.rows, "last_at": p.last_at, "hint": p.hint} for p in
            conn.execute(sa.select(P).where(P.c.workspace_id == ws))}


def not_kept(conn: Connection, source_id: str) -> list[tuple[str, str]]:
    """The files of old versions that can go, each with its place in the storage. They count until ``let_go``."""
    f, r = T.files, T.source_runs
    old = conn.execute(sa.select(f.c.id, f.c.storage_key).join(r, r.c.file_id == f.c.id).where(
        r.c.source_id == source_id, r.c.status == "loaded", f.c.storage_key != "", f.c.deleted_at.is_(None))
        .order_by(r.c.started_at.desc()).offset(KEEP_FILES)).all()
    # The newest that finished stays too, should every later one have failed to load.
    current = set(conn.execute(sa.select(f.c.id).where(f.c.id.in_([x.id for x in old]), f.c.status != "SUPERSEDED")).scalars())
    return [(x.id, x.storage_key) for x in old if x.id not in current]


def let_go(conn: Connection, file_id: str) -> None:
    """The storage no longer has it. Said only then, so that one that could not be deleted is tried again after the next pull."""
    conn.execute(T.files.update().where(T.files.c.id == file_id).values(storage_key="", size_bytes=0))


# --------------------------------------------------------------------------- the door
def whose(conn: Connection, token: str) -> Any:
    """The table that a token opens, or None. Every condition is checked on every request."""
    if not token.startswith(PREFIX):
        return None
    m = T.memberships
    return conn.execute(sa.select(P, T.data_sources.c.config).select_from(
        P.join(T.data_sources, T.data_sources.c.id == P.c.source_id).join(T.workspaces, T.workspaces.c.id == P.c.workspace_id)
        .join(T.users, T.users.c.id == P.c.made_by)
        .join(m, sa.and_(m.c.workspace_id == P.c.workspace_id, m.c.user_id == P.c.made_by))).where(
        P.c.token_hash == token_digest(token), T.workspaces.c.deleted_at.is_(None), T.users.c.is_active.is_(True),
        m.c.role == "owner")).first()


def build_intake_router(rt: Runtime) -> APIRouter:
    router = APIRouter()

    def answer(source: Any, raw: bytes) -> dict:
        try:
            sent = read(raw, source.config["key"])
            with rt.engine.begin() as conn:
                return jsonable(take(conn, rt.settings, source, sent))
        except Refused as exc:
            raise HTTPException(422, f"{exc}. Nothing was kept") from exc

    def find(token: str) -> Any:
        with rt.engine.connect() as conn:
            return whose(conn, token)

    @router.post(PATH)
    async def rows(request: Request) -> dict:
        """Send rows to the table that the token belongs to."""
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        source = await run_in_threadpool(find, token.strip()) if scheme.lower() == "bearer" else None
        if source is None:
            raise HTTPException(401, "Send the token of the table as: Authorization: Bearer <token>", {"www-authenticate": "Bearer"})
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise HTTPException(415, "Content-Type must be application/json")
        raw = bytearray()
        async for part in request.stream():
            raw += part
            if len(raw) > MAX_BODY:
                raise HTTPException(413, f"Send at most {MAX_BODY // (1024 * 1024)} MB at a time")
        return await run_in_threadpool(answer, source, bytes(raw))

    return router
