"""Merging many likely duplicates at once: an owner says how certain a pair has to be, and the worker does it.

A long list has more suggestions than anybody can read. An owner first sees how many pairs are at least so certain, some of
them picked at random, and how often people agreed with suggestions like these. Then ``merge_some`` merges them a hundred at a
time, so that others can work in between, and one press takes all of it back.

Suggestions chain: B is like A and C is like B, though A and C may have little in common. So several records become one only
if each of them was suggested with each of the others and all these pairs are as certain, and only if no person kept any of
their parts apart. Other pairs stay open for a person.

The record that stays keeps its own values. Where the other one says something else, that is history and no question, or a
thousand merges would only lead to a thousand questions. These decisions teach nothing (see ``matching``), as nobody looked
at the pairs one by one.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from itertools import product
from typing import Any

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.engine import Connection, Engine

from . import db as T
from . import graphops as G
from . import labels, value_links
from .actions import ActionError, _Strict
from .matching import _about, _type, look_soon
from .pipeline import mark_of, questions, recompute_objects
from .row_limits import Rows
from .visibility import View

log = logging.getLogger("datagram")
M, W, Q = T.merge_runs.c, T.merge_run_pairs.c, T.review_tasks.c
AT_ONCE = 100   # pairs in one transaction
SHOWN = 8       # pairs that an owner sees before deciding
TOO_MANY = 400  # pairs between two groups that are already so large that a person should look
TRIES = 5       # times that the same step may fail before the run stops
GOING = ("merging", "undoing")


class Many(_Strict):
    at_least: float = Field(default=0.99, ge=0.9, le=1)
    alike: bool = True  # leave out pairs where a value differs


def _such(ws: str, tid: str, at_least: float, alike: bool) -> list[Any]:
    """The conditions on questions about pairs of a type that are this certain."""
    o, texts = T.objects.c, [sa.func.coalesce(sa.cast(Q.payload[k], sa.Text), "") for k in ("signs", "reasons")]
    out = [Q.workspace_id == ws, Q.kind == "duplicate", Q.payload["score"].as_float() >= at_least,
           sa.exists().where(o.id == Q.payload[("object_ids", 0)].as_string(), o.object_type_id == tid).correlate(T.review_tasks)]
    return [*out, texts[0].notlike('%"different:%'), texts[1].notlike('%"Different %')] if alike else out


def _count(conn: Connection, *which: Any) -> int:
    return conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks).where(*which)).scalar_one()


# --------------------------------------------------------------------------- for owners
def _all_of(conn: Connection, ws: str, tid: str, user: dict) -> None:
    """Only for an owner whom no label keeps out of a part of these records: nobody merges what they cannot see."""
    _type(conn, ws, tid)
    view = View.load(conn, ws, "owner", user["id"])
    if tid in view.closed or view.hidden.get(tid) or Rows.load(conn, ws, user["id"], "owner").limited:
        raise ActionError(labels.refusal(conn, ws, user["id"], "owner") or labels.KEPT_OUT, 403)


def shown(conn: Connection, ws: str, tid: str, body: Many, user: dict) -> dict:
    """What such a decision would do, and what was done like this before."""
    _all_of(conn, ws, tid, user)
    such, still = _such(ws, tid, body.at_least, body.alike), Q.status == "open"
    some = conn.execute(sa.select(T.review_tasks).where(*such, still).order_by(sa.func.random()).limit(SHOWN)).mappings().all()
    people = dict(conn.execute(sa.select(Q.status, sa.func.count()).where(*_about(ws, tid), *such).group_by(Q.status)).all())
    runs = conn.execute(sa.select(T.merge_runs).where(M.workspace_id == ws, M.object_type_id == tid).order_by(M.created_at.desc()).limit(5)).mappings().all()
    return {"open": _count(conn, *_such(ws, tid, 0, False), still), "would": _count(conn, *such, still),
            "some": [{"id": r["id"], "title": r["title"], "score": r["payload"]["score"], "reasons": r["payload"].get("reasons", [])} for r in some],
            "people": {"same": people.get("approved", 0), "different": people.get("rejected", 0)},
            "runs": [{"id": r["id"], **r["definition"], "status": r["status"], "by": r["created_by"], "created_at": r["created_at"], "finished_at": r["finished_at"],
                      **{k: r["counts"].get(k, 0) for k in ("found", "merged", "left", "undone", "stuck")}} for r in runs]}


def start(conn: Connection, ws: str, tid: str, body: Many, user: dict) -> dict:
    _all_of(conn, ws, tid, user)
    T.hold(conn, T.object_types, T.object_types.c.id == tid)  # two owners at the same time
    if conn.execute(sa.select(M.id).where(M.object_type_id == tid, M.status.in_(GOING))).first():
        raise ActionError("Duplicates of this type are being merged already", 409)
    found = _count(conn, *_such(ws, tid, body.at_least, body.alike), Q.status == "open")
    if not found:
        raise ActionError("No open suggestion is that certain", 409)
    run = {"id": T.new_id("mr"), "workspace_id": ws, "object_type_id": tid, "definition": body.model_dump(), "status": "merging",
           "counts": {"found": found}, "created_by": user["email"], "actor": user["id"], "created_at": T.now()}
    conn.execute(T.merge_runs.insert().values(**run))
    return {"id": run["id"], "found": found}


def take_back(conn: Connection, ws: str, tid: str, run_id: str, user: dict) -> None:
    """Undo all of it, also while it is going on."""
    _all_of(conn, ws, tid, user)
    which = (M.id == run_id, M.workspace_id == ws, M.object_type_id == tid, M.status.in_(("merging", "merged", "stopped")))
    counts = conn.execute(sa.select(M.counts).where(*which)).scalar() if T.hold(conn, T.merge_runs, *which) else None
    if counts is None:
        raise ActionError("There is nothing to undo", 409)
    # Undoing has tries of its own, also after merging stopped because it had none left.
    conn.execute(T.merge_runs.update().where(M.id == run_id).values(status="undoing", finished_at=None, counts={**counts, "failed": 0}))


def one_at_a_time(conn: Connection, ws: str, task_id: str) -> None:
    """For a person who decides about a pair: waits until no step of a run merges records of its type, and none begins before this
    transaction ends. So a run knows every pair that was kept apart. Read the question after this."""
    o, pair = T.objects.c, conn.execute(sa.select(Q.payload[("object_ids", 0)].as_string()).where(Q.id == task_id, Q.workspace_id == ws, Q.kind == "duplicate")).scalar()
    if tid := pair and conn.execute(sa.select(o.object_type_id).where(o.id == pair, o.workspace_id == ws)).scalar():
        T.hold(conn, T.object_types, T.object_types.c.id == tid)


# --------------------------------------------------------------------------- on the worker
def merge_some(engine: Engine) -> str | None:
    """The next step of a run that is going on. Returns its id, or None when there is nothing to do."""
    with engine.connect() as conn:
        due = conn.execute(sa.select(M.id).join(T.workspaces, T.workspaces.c.id == M.workspace_id).where(
            M.status.in_(GOING), T.workspaces.c.deleted_at.is_(None)).order_by(M.created_at).limit(1)).scalar()
    if due is None:
        return None
    try:
        with engine.begin() as conn:
            _step(conn, due)
    except Exception:
        log.exception("could not merge or undo the next duplicates of %s", due)
        with engine.begin() as conn:
            T.hold(conn, T.merge_runs, M.id == due)
            row = conn.execute(sa.select(T.merge_runs).where(M.id == due)).mappings().one()
            failed = row["counts"].get("failed", 0) + 1
            if row["status"] in GOING:
                conn.execute(T.merge_runs.update().where(M.id == due).values(
                    counts={**row["counts"], "failed": failed}, **({"status": "stopped", "finished_at": T.now()} if failed >= TRIES else {})))
        return None  # wait a little before the next try
    return due


def _step(conn: Connection, run_id: str) -> None:
    T.hold(conn, T.merge_runs, M.id == run_id)  # another worker, or somebody who takes it back
    run = conn.execute(sa.select(T.merge_runs).where(M.id == run_id)).mappings().one()
    if run["status"] not in GOING:
        return
    counts, more = (_merge if run["status"] == "merging" else _undo)(conn, run)
    done = {} if more else {"status": "merged" if run["status"] == "merging" else "undone", "finished_at": T.now()}
    conn.execute(T.merge_runs.update().where(M.id == run_id).values(counts={**run["counts"], **counts, "failed": 0}, **done))
    if not more:  # what is left may now be like another record
        look_soon(conn, run["workspace_id"], run["object_type_id"])


def stands_for(conn: Connection, ids: Iterable[str]) -> dict[str, str]:
    """The record that each of these is part of now, which is itself for one that was not merged."""
    now = {i: i for i in ids}
    while True:
        o = T.objects.c
        on = dict(conn.execute(sa.select(o.id, o.merged_into).where(o.id.in_(set(now.values())), o.status == "merged", o.merged_into.is_not(None))).all())
        if not on:
            return now
        now = {i: on.get(x, x) for i, x in now.items()}


def _parts(conn: Connection, ids: set[str], run_id: str | None = None) -> dict[str, set[str]]:
    """What each of these records took in, with the record itself. With a run, only what that run merged."""
    of_run = [sa.exists().where(W.merge_id == T.merges.c.id, W.run_id == run_id)] if run_id else []
    m, out, new = T.merges.c, {i: {i} for i in ids}, {i: {i} for i in ids}
    while any(new.values()):
        into = defaultdict(set)
        for survivor, merged in conn.execute(sa.select(m.survivor_id, m.merged_id).where(m.survivor_id.in_(set().union(*new.values())), m.undone_at.is_(None), *of_run)):
            into[survivor].add(merged)
        new = {i: set().union(*(into[x] for x in xs)) - out[i] for i, xs in new.items()}
        for i, xs in new.items():
            out[i] |= xs
    return out


def _sources(conn: Connection, ids: Iterable[str]) -> dict[str, set[str]]:
    """The files that each of these records is made of, told as in ``recompute_objects``."""
    a, out = T.assertions.c, defaultdict[str, set[str]](set)
    where = sa.func.coalesce(a.file_id, a.location["file"].as_string(), a.location["source_file"].as_string())
    for oid, file in conn.execute(sa.select(a.object_id, where).where(a.object_id.in_(list(ids)), a.active.is_(True)).distinct()):
        out[oid] |= {file} if file else set()
    return out


def _merge(conn: Connection, run: Any) -> tuple[dict, bool]:
    ws, tid, d, counts = run["workspace_id"], run["object_type_id"], run["definition"], run["counts"]
    T.hold(conn, T.object_types, T.object_types.c.id == tid)  # see ``one_at_a_time``
    such, o = _such(ws, tid, d["at_least"], d["alike"]), T.objects.c
    rows = conn.execute(sa.select(Q.id, Q.payload[("object_ids", 0)].as_string(), Q.payload[("object_ids", 1)].as_string()).where(
        *such, Q.status == "open", Q.created_at <= run["created_at"], Q.id > counts.get("after", "")).order_by(Q.id).limit(AT_ONCE)).all()
    now = stands_for(conn, {i for _, *pair in rows for i in pair})
    alive = {r.id: r for r in conn.execute(sa.select(o.id, o.created_at).where(o.id.in_(set(now.values())), o.status == "active"))}
    sources = _sources(conn, alive)  # those of a record grow with each merge
    parts, mine = _parts(conn, set(now.values())), _parts(conn, set(now.values()), run["id"])
    merged, left, changed = counts.get("merged", 0), counts.get("left", 0), set[str]()
    for task, a, b in rows:
        x, y = sorted((now[a], now[b]))
        if x != y and not (x in alive and y in alive and _may(conn, ws, such, parts[x], parts[y], mine[x], mine[y])):
            left += 1
            continue
        if not conn.execute(T.review_tasks.update().where(Q.id == task, Q.status == "open").values(
                status="approved", resolved_by=run["actor"], resolved_at=T.now(), resolution={"decision": "approve", "together": run["id"]})).rowcount:
            continue  # somebody answered it just now
        merged += 1
        if x == y:  # through other pairs
            continue
        stays, goes = sorted((alive[x], alive[y]), key=lambda r: (-len(sources[r.id]), T.aware(r.created_at), r.id))
        done = G.merge_objects(conn, ws, stays.id, goes.id, run["actor"], task, together=True)
        conn.execute(T.merge_run_pairs.insert().values(run_id=run["id"], merge_id=done["merge_id"]))
        now = {i: stays.id if at == goes.id else at for i, at in now.items()}
        sources[stays.id] |= sources[goes.id]
        parts[stays.id] |= parts[goes.id]
        mine[stays.id] |= mine[goes.id]
        changed = changed - {goes.id} | {stays.id}
    recompute_objects(conn, ws, changed, None, "merged with likely duplicates", recount=True)
    value_links.tie(conn, ws, touched=changed, goal=True)
    return {"merged": merged, "left": left, **({"after": rows[-1][0]} if rows else {})}, len(rows) == AT_ONCE


def _may(conn: Connection, ws: str, such: list[Any], xs: set[str], ys: set[str], now_xs: set[str], now_ys: set[str]) -> bool:
    """Whether two records may be merged that stand for ``xs`` and ``ys``. What this run put into them is ``now_xs`` and ``now_ys``."""
    if len(xs) * len(ys) > TOO_MANY:
        return False
    alike = [mark_of(*sorted(pair)) for pair in product(now_xs, now_ys)]
    if _count(conn, *such, Q.status == "open", Q.fingerprint.in_(alike)) < len(alike):
        return False
    return len(xs) == len(ys) == 1 or not any(q.status == "rejected" for q in questions(conn, ws, [mark_of(*sorted(p)) for p in product(xs, ys)]).values())


def _undo(conn: Connection, run: Any) -> tuple[dict, bool]:
    """The newest merges first, so that each finds things as it left them."""
    ws, counts, m = run["workspace_id"], run["counts"], T.merges.c
    undone, stuck, touched, gone = counts.get("undone", 0), counts.get("stuck", 0), set[str](), set[str]()
    back_again = set[str]()
    which = sa.select(W.id, m.id.label("merge"), m.undone_at).join(T.merges, m.id == W.merge_id).where(
        W.run_id == run["id"], *([W.id < counts["before"]] if "before" in counts else []))
    rows = conn.execute(which.order_by(W.id.desc()).limit(AT_ONCE)).all()
    for r in rows:
        if r.undone_at is not None:  # somebody did it by hand
            continue
        try:
            back = G.undo_merge(conn, ws, r.merge, together=True)
        except (LookupError, ValueError):
            stuck += 1
            continue
        undone += 1
        touched |= {back["survivor"], back["restored"]}
        back_again.add(back["restored"])
        gone |= {back["restored"]} if back["gone"] else set()
    value_links.parted(conn, ws, touched, back_again)
    recompute_objects(conn, ws, touched, None, "merge undone", gone or None, recount=True)
    more = len(rows) == AT_ONCE
    if not more:  # also the questions that were answered through other pairs
        conn.execute(T.review_tasks.update().where(Q.workspace_id == ws, Q.kind == "duplicate", Q.status == "approved", Q.resolution["together"].as_string() == run["id"],
                                                   sa.not_(sa.exists().where(m.review_task_id == Q.id, m.undone_at.is_(None)))).values(status="open", resolved_at=None, resolution=None, resolved_by=None))
    return {"undone": undone, "stuck": stuck, **({"before": rows[-1].id} if rows else {})}, more
