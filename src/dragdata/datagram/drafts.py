"""Several changes to definitions, worked on together before any of them is made. Like a branch in Foundry.

A draft is a review task that holds a list of changes. Whoever works in it sees the definitions, metrics and Explore as if
they were made: every read makes them in a transaction of which nothing is kept (``reading``). New ids follow from the
id of the change, so a metric can refer to an interface that exists only in the draft. When it is done, all of them are
made in one go, or none. Its maker can let the other editors work in it too: each change then keeps who made it, and is made
with their rights.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.engine import Connection, Engine

from . import db as T
from . import proposals as P
from .actions import ActionError
from .auth import require_role
from .impact import taken_back
from .pipeline import jsonable
from .renames import RenameError
from .visibility import View

R = T.review_tasks
MAX_STEPS, MAX_DRAFTS = 30, 10


class Named(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def _tidy(cls, v: str) -> str:
        if not (v := " ".join(v.split())):
            raise ValueError("give it a name")
        return v


def _log(conn: Connection, ws: str, user: dict, action: str, rid: str, detail: dict) -> None:
    conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=f"draft.{action}", target=rid,
                                                detail=detail, created_at=T.now()))


class Shared(BaseModel):
    shared: bool


def _get(conn: Connection, ws: str, user: dict, rid: str, own: bool = True, lock: bool = False, decides: bool = False) -> tuple[Any, str]:
    """The draft and the reader's role. ``own``: only for who works in it, and while it can still be worked on.
    ``decides``: only for who started it, or for an owner who works in it, as the person may have left."""
    role = require_role(conn, ws, user, "editor")
    q = sa.select(R).where(R.c.id == rid, R.c.workspace_id == ws, R.c.kind == P.KIND)
    task = conn.execute(q.with_for_update() if lock else q).mappings().first()
    mine = task is not None and task["payload"]["by"] == user["id"]
    ours = mine or (task is not None and task["status"] == "draft" and bool(task["payload"].get("shared")))
    if task is None or "steps" not in task["payload"] or not (ours or (role == "owner" and task["status"] not in T.UNSUBMITTED)):
        raise ActionError("Draft not found", 404)
    if (own and not ours) or (decides and not mine and role != "owner"):
        raise ActionError("Only the person who made this draft can do that", 403)
    if task["status"] not in ("draft", "open"):
        raise ActionError("This draft is finished. Leave it to go on", 409)
    if own and task["status"] != "draft":
        raise ActionError("This draft waits for an owner. Take it back to change it", 409)
    return task, role


def _title(name: str, steps: list[dict]) -> str:
    return f"{name}: {len(steps)} {'change' if len(steps) == 1 else 'changes'}"[:400]


def _keep(conn: Connection, task: Any, steps: list[dict]) -> None:
    conn.execute(R.update().where(R.c.id == task["id"]).values(
        title=_title(task["payload"]["name"], steps), payload=jsonable({**task["payload"], "steps": steps})))


# --------------------------------------------------------------------------- the drafts of a person
def start(engine: Engine, ws: str, user: dict, name: str) -> dict:
    with P.answering(), engine.begin() as conn:
        require_role(conn, ws, user, "editor")
        if len(_mine(conn, ws, user)) >= MAX_DRAFTS:
            raise ActionError(f"You have {MAX_DRAFTS} drafts. Finish or discard one first", 409)
        rid = T.new_id("rv")
        conn.execute(R.insert().values(
            id=rid, workspace_id=ws, kind=P.KIND, status="draft", title=_title(name, []), fingerprint=f"{P.KIND}:{rid}", created_at=T.now(),
            payload={"name": name, "steps": [], "mark": rid, "by": user["id"], "by_email": user["email"]}))
        _log(conn, ws, user, "started", rid, {"name": name})
    return {"id": rid}


def _mine(conn: Connection, ws: str, user: dict) -> list[Any]:
    return [r for r in _unfinished(conn, ws) if r["payload"]["by"] == user["id"]]


def _unfinished(conn: Connection, ws: str) -> list[Any]:
    rows = conn.execute(sa.select(R).where(R.c.workspace_id == ws, R.c.kind == P.KIND, R.c.status.in_(("draft", "open")))
                        .order_by(R.c.created_at.desc())).mappings()
    return [r for r in rows if "steps" in r["payload"]]


def listed(engine: Engine, ws: str, user: dict) -> list[dict]:
    """Those of this person, and those that others let them work in."""
    with P.answering(), engine.connect() as conn:
        require_role(conn, ws, user, "editor")
        return [{"id": r["id"], "name": p["name"], "status": r["status"], "changes": len(p["steps"]), "mine": p["by"] == user["id"], "by_email": p["by_email"]}
                for r in _unfinished(conn, ws) if (p := r["payload"])["by"] == user["id"] or (r["status"] == "draft" and p.get("shared"))]


def share(engine: Engine, ws: str, user: dict, rid: str, shared: bool) -> None:
    """Let every editor and owner work in it, or only the person who started it. What others added stays."""
    with P.answering(), engine.begin() as conn:
        task, _ = _get(conn, ws, user, rid, lock=True, decides=True)
        conn.execute(R.update().where(R.c.id == rid).values(payload=jsonable({**task["payload"], "shared": shared})))
        _log(conn, ws, user, "shared" if shared else "closed", rid, {"name": task["payload"]["name"]})


def _waits(conn: Connection, ws: str, user: dict, role: str, steps: list[dict]) -> bool:
    """Whether an owner has to approve it: where the workspace asks for that, and where the person would make what others added,
    some of which could need more rights than theirs."""
    return role != "owner" and (P.reviewed(conn, ws) or any(s.get("by", user["id"]) != user["id"] for s in steps))


def show(engine: Engine, ws: str, user: dict, rid: str) -> dict:
    """The draft with its changes, and the first one that can no longer be made."""
    problem, at = None, None
    with P.answering(), taken_back(engine) as conn:
        task, role = _get(conn, ws, user, rid, own=False)
        p = task["payload"]
        waits, view = _waits(conn, ws, user, role, p["steps"]), View.load(conn, ws, role, user["id"])
        new = P.unfamiliar(conn, ws, task) if view else ()
        seen = [P.told(s, role, view, new) for s in p["steps"]]
        try:
            P.make_all(conn, ws, task, reader=role, view=view)
        except ActionError as exc:
            problem, at = str(exc), getattr(exc, "step", None)
    mine = p["by"] == user["id"]
    return {"id": rid, "name": p["name"], "status": task["status"], "mine": mine, "by_email": p["by_email"], "waits": waits,
            "shared": bool(p.get("shared")), "works": task["status"] == "draft", "decides": mine or role == "owner",
            "changes": [{**{k: s[k] for k in ("id", "title", "rows")}, "by_email": s.get("by_email") or p["by_email"]} for s in seen], "problem": problem, "problem_at": at}


# --------------------------------------------------------------------------- working in one
@contextmanager
def reading(engine: Engine, ws: str, user: dict, rid: str) -> Iterator[Connection]:
    """A connection that sees the workspace with the changes of the draft made. Nothing is kept."""
    with P.answering(), taken_back(engine) as conn:
        task, role = _get(conn, ws, user, rid, own=False)
        P.make_for(conn, ws, task, role, View.load(conn, ws, role, user["id"]))
        yield conn


def _tried(conn: Connection, ws: str, by: tuple[dict, str], op: str, at: str, body: BaseModel, sid: str) -> tuple[dict, dict]:
    """One more change, made on top of those that ``conn`` already has, and what making it gave."""
    user, role = by
    was = P.OPS[op].now(conn, ws, at, body)
    title, rows = P._words(conn, ws, op, at, body, was)
    with T.ids_from(sid):
        done = P._make(conn, ws, op, at, body, P._by(conn, ws, user, role))
    return jsonable({"id": sid, "op": op, "at": at, "body": body.model_dump(mode="json", exclude_unset=True), "was": was, "title": title, "rows": rows,
                     "by": user["id"], "by_email": user["email"]}), done


def add(engine: Engine, ws: str, user: dict, rid: str, op: str, body: BaseModel, at: str) -> dict:
    with P.answering():
        for _ in range(2):  # somebody else who works in it can add a change in between
            try:
                return _add(engine, ws, user, rid, op, body, at)
            except Meanwhile:
                continue
        return _add(engine, ws, user, rid, op, body, at)


class Finished(BaseModel):
    seen: list[str] | None = Field(default=None, max_length=MAX_STEPS)  # the ids of the changes that were looked at


class Meanwhile(ActionError):
    """The draft got or lost a change while another one was tried."""


def _add(engine: Engine, ws: str, user: dict, rid: str, op: str, body: BaseModel, at: str) -> dict:
    with taken_back(engine) as conn:
        task, role = _get(conn, ws, user, rid)
        before = task["payload"]["steps"]
        if len(before) >= MAX_STEPS:
            raise ActionError(f"A draft can hold {MAX_STEPS} changes. Finish this one first", 409)
        view = View.load(conn, ws, role, user["id"])
        P.make_all(conn, ws, task, reader=role, view=view)
        P.in_the_open(conn, ws, op, at, body, view)
        step, done = _tried(conn, ws, (user, role), op, at, body, T.new_id("st"))
    _replace(engine, ws, user, rid, before, [*before, step])
    return {"ok": True, "drafted": True, **({"id": done["id"]} if "id" in done else {})}


def _replace(engine: Engine, ws: str, user: dict, rid: str, before: list[dict], steps: list[dict]) -> None:
    with engine.begin() as conn:
        task, _ = _get(conn, ws, user, rid, lock=True)
        if [s["id"] for s in task["payload"]["steps"]] != [s["id"] for s in before]:
            raise Meanwhile("The draft changed at the same time. Try again", 409)
        _keep(conn, task, steps)


def remove(engine: Engine, ws: str, user: dict, rid: str, sid: str) -> None:
    """Take one change out. Those after it must still be possible, unless the draft had a problem already."""
    with P.answering():
        with taken_back(engine) as conn:
            task, role = _get(conn, ws, user, rid)
            before = task["payload"]["steps"]
            i = next((n for n, s in enumerate(before) if s["id"] == sid), None)
            if i is None:
                raise ActionError("This change is not in the draft any more", 404)
            view = View.load(conn, ws, role, user["id"])
            new = P.unfamiliar(conn, ws, task) if view else ()
            try:
                P.make_all(conn, ws, task)
                sound = True
            except ActionError:
                sound = False
        rest = [*before[:i], *before[i + 1:]]
        if sound and i < len(before) - 1:
            with taken_back(engine) as conn:
                P.make_all(conn, ws, {**task, "payload": {**task["payload"], "steps": before[:i]}})
                rest = before[:i]
                for s in before[i + 1:]:  # what each one starts from can be different now
                    try:
                        rest.append(_tried(conn, ws, P.asker(conn, ws, s if "by" in s else task["payload"]), s["op"], s["at"], P.OPS[s["op"]].body.model_validate(s["body"]), s["id"])[0])
                    except (ActionError, RenameError, LookupError) as exc:
                        seen = P.told(s, role, view, new)
                        raise ActionError(f"\u201c{seen['title']}\u201d needs this change{f' ({exc})' if seen is s else ''}. Remove that one first", 409) from exc
        _replace(engine, ws, user, rid, before, rest)


# --------------------------------------------------------------------------- finishing one
def finish(engine: Engine, ws: str, user: dict, rid: str, seen: list[str] | None = None) -> dict:
    """Make all changes, or ask an owner to, if this workspace wants that. ``seen`` are the ids of the changes they looked at:
    somebody else who works in the draft can have added one since."""
    with P.answering(), engine.begin() as conn:
        task, role = _get(conn, ws, user, rid, lock=True, decides=True)
        if not task["payload"]["steps"]:
            raise ActionError("This draft has no changes yet")
        there = task["payload"]["steps"]
        if seen != [s["id"] for s in there] and (seen is not None or any(s.get("by", user["id"]) != user["id"] for s in there)):
            raise ActionError("This draft was changed since you opened it. Look at it again before you finish it", 409)
        if _waits(conn, ws, user, role, there):
            conn.execute(R.update().where(R.c.id == rid).values(status="open"))
            _log(conn, ws, user, "submitted", rid, {"name": task["payload"]["name"]})
            return {"proposed": True}
        P.knows_all(task, View.load(conn, ws, role, user["id"]))
        P.make_all(conn, ws, task)
        _done(conn, task, user, "approved", {"decision": "approve", "applied": True})
        _log(conn, ws, user, "made", rid, {"name": task["payload"]["name"], "changes": len(task["payload"]["steps"])})
    return {"applied": True}


def take_back(engine: Engine, ws: str, user: dict, rid: str) -> None:
    """Work on it again instead of waiting for an owner."""
    with P.answering(), engine.begin() as conn:
        task, _ = _get(conn, ws, user, rid, own=False, lock=True)
        if task["payload"]["by"] != user["id"]:
            raise ActionError("Only the person who made this draft can change it", 403)
        conn.execute(R.update().where(R.c.id == rid).values(status="draft"))


def discard(engine: Engine, ws: str, user: dict, rid: str) -> None:
    with P.answering(), engine.begin() as conn:
        task, _ = _get(conn, ws, user, rid, lock=True, decides=True)
        _done(conn, task, user, "discarded", {"decision": "reject", "applied": False})
        _log(conn, ws, user, "discarded", rid, {"name": task["payload"]["name"]})


def _done(conn: Connection, task: Any, user: dict, status: str, resolution: dict) -> None:
    conn.execute(R.update().where(R.c.id == task["id"]).values(status=status, resolution=resolution, resolved_by=user["id"], resolved_at=T.now()))
