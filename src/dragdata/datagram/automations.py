"""Rules that start work: when an object begins to match a rule, ask for an action on it.

An automation joins one saved rule to one action type, with the inputs filled in ahead. It never
changes the graph itself. Each request waits in the review queue for a person, as an agent's does,
and it sees only what a viewer sees.

An object is asked about once for as long as it keeps matching, whatever the person decides. If it
stops matching first, the waiting request is withdrawn. If it matches again later, that is new.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection, Engine

from . import actions as AX
from . import asking
from . import by_function as BF
from . import by_query
from . import conditions as C
from . import db as T
from . import graphops as G
from . import measures as M
from .interfaces import Target
from .pipeline import jsonable
from .visibility import EVERYTHING, View

EVERY = timedelta(minutes=15)  # rules that compare dates change without new data
LEASE = timedelta(minutes=10)  # renewed at each request; after a crash another worker may take over
MAX_WAITING = 50  # per automation, so a wide rule cannot bury the review queue
MAX_PER_WORKSPACE = 50
A, H = T.automations, T.automation_matches
GONE = "Automatic request not found"
UNSEEN = "It uses a property that viewers cannot see. Automatic requests see only what a viewer sees"


class AutomationBody(BaseModel):
    rule: str = Field(max_length=60)
    action: str = Field(max_length=60)
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=20)


class ActiveBody(BaseModel):
    active: bool

    @property
    def kind(self) -> str:
        return "resumed" if self.active else "paused"


def _parts(ids: list[str]) -> list[list[str]]:
    return [ids[i:i + 500] for i in range(0, len(ids), 500)]


def _load(conn: Connection, ws: str, measure_id: str, action_type_id: str, parameters: dict | None
          ) -> tuple[M.MeasureDefinition, sa.Row, dict, set[str], Target]:
    """The rule, the action, its clean inputs, the types both cover and what the rule is about, or an ``ActionError``
    that says why not. Matching uses the same ``Target``, as a formula could be edited in between.
    With no ``parameters``, the inputs are not looked at."""
    rule = conn.execute(sa.select(T.measures).where(
        T.measures.c.workspace_id == ws, T.measures.c.id == measure_id, T.measures.c.kind == "rule")).first()
    if rule is None:
        raise AX.ActionError("The rule was deleted", 404)
    action = conn.execute(sa.select(T.action_types).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.id == action_type_id,
        T.action_types.c.status == "active")).first()
    if action is None:
        raise AX.ActionError("The action was retired", 404)
    d = M.MeasureDefinition.model_validate(rule.definition)
    view = View.load(conn, ws).with_every_action()
    try:
        about = M._check_references(conn, ws, d, view)
    except AX.ActionError as exc:
        raise AX.ActionError(UNSEEN, 403) if exc.status == 403 else exc from exc
    ad = AX.ActionDefinition.model_validate(action.definition)
    if ad.starts_from == "nothing":
        raise AX.ActionError("This action creates a record without starting from an object, and a rule is about objects")
    if ad.lookups:
        raise AX.ActionError("This action looks something up with a saved query, so a person or an agent has to ask for it")
    if any(isinstance(x, AX.CodeEdit) for x in ad.edits):
        raise AX.ActionError("A function decides what this action changes, so a person or an agent has to ask for it")
    if any(p.type == "file" for p in ad.parameters):
        raise AX.ActionError("This action takes a file, so a person has to ask for it")
    _, own, _ = AX.per_type(conn, ws, ad)
    both = own.keys() & set(about.type_ids)
    if not both:
        raise AX.ActionError(f"The rule is about {about.name}, and the action changes another type of object")
    if not all(view.allows_run(tid, {}, own[tid].model_dump(mode="json")) for tid in both):
        raise AX.ActionError(UNSEEN, 403)
    if C.varies(action.definition):
        raise AX.ActionError("What this action asks for depends on the object, so a person or an agent has to ask for it")
    return d, action, {} if parameters is None else AX._clean_parameters(conn, ws, ad, parameters, None, {}), both, about


def _matching(conn: Connection, ws: str, d: M.MeasureDefinition, about: Target, type_ids: set[str]) -> dict[str, int]:
    """Every object the action can change that meets the rule now, with its version."""
    return {o.id: o.version for o, _ in M._matching(conn, ws, d, about, Counter()) if o.object_type_id in type_ids}


def still_matches(conn: Connection, ws: str, payload: dict, object_id: str) -> bool:
    """Whether a waiting request is still true. A rule that was deleted or broken cannot say it is not."""
    row = conn.execute(sa.select(T.measures.c.definition).where(
        T.measures.c.workspace_id == ws, T.measures.c.id == payload.get("rule_id"))).first()
    if row is None:
        return True
    d = M.MeasureDefinition.model_validate(row.definition)
    try:
        about = M._check_references(conn, ws, d, EVERYTHING)
    except AX.ActionError:
        return True
    known, view = payload.get("reads") or [], View.load(conn, ws)
    if any([tid, p] not in known and view.hides(tid, p) for tid, p in _reads(conn, ws, d, about)):  # a formula was edited since
        raise AX.ActionError(f"The rule was changed since it asked for this. {UNSEEN}", 409)
    return any(True for _ in M._matching(conn, ws, d, about, Counter(), object_id))


def _reads(conn: Connection, ws: str, d: M.MeasureDefinition, about: Target) -> list[list[str]]:
    """The properties a match gives something away about, under each type's own names."""
    names = {b for c in d.conditions if c.property for b in about.behind(c.property)}
    pairs = {(tid, p if m is None else m.get(p)) for tid, m in about.maps.items() for p in names}
    pairs |= {x for c in d.conditions if c.property for x in about.linked_behind(c.property)}
    pairs |= {x for c in d.conditions if c.query for x in by_query.behind(conn, ws, c)}
    if in_code := {c.function for c in d.conditions if c.function}:
        pairs |= {(tid, p) for tid in G._type_map(conn, ws) for p in BF.touches(conn, ws, in_code, tid)}
        pairs |= {x for c in d.conditions if c.function for x in asking.behind(conn, ws, c.function, c.inputs)}
    return sorted([tid, p] for tid, p in pairs if p)


def preview(conn: Connection, ws: str, rule: str, action: str, parameters: dict, closed: Container[str] = ()) -> dict:
    """How many objects match today. Raises ``ActionError`` when the pair cannot work."""
    mid, aid = _ids(conn, ws, rule, action, closed)
    d, _, _, types, about = _load(conn, ws, mid, aid, parameters)
    n = len(_matching(conn, ws, d, about, types))
    return {"matching": n, "first": min(n, MAX_WAITING)}


def _ids(conn: Connection, ws: str, rule: str, action: str, closed: Container[str]) -> tuple[str, str]:
    mid = conn.execute(sa.select(T.measures.c.id).where(T.measures.c.workspace_id == ws, T.measures.c.name == rule,
                                                        T.measures.c.kind == "rule")).scalar()
    aid = conn.execute(sa.select(T.action_types.c.id).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.name == action, T.action_types.c.status == "active")).scalar()
    if mid is None or aid is None or aid in closed:
        raise AX.ActionError("Rule not found" if mid is None else "Action not found", 404)
    return mid, aid


def create(conn: Connection, ws: str, rule: str, action: str, parameters: dict, user: dict, closed: Container[str] = ()) -> str:
    """``closed`` are the actions that a label keeps from this owner."""
    mid, aid = _ids(conn, ws, rule, action, closed)
    _, _, clean, _, _ = _load(conn, ws, mid, aid, parameters)
    have = conn.execute(sa.select(A.c.measure_id, A.c.action_type_id).where(A.c.workspace_id == ws)).all()
    if (mid, aid) in {tuple(h) for h in have}:
        raise AX.ActionError("This rule already asks for this action. Delete that one first to change its inputs", 409)
    if len(have) >= MAX_PER_WORKSPACE:
        raise AX.ActionError(f"A workspace can have {MAX_PER_WORKSPACE} automatic requests", 409)
    new = T.new_id("aut")
    conn.execute(A.insert().values(id=new, workspace_id=ws, measure_id=mid, action_type_id=aid, parameters=jsonable(clean),
                                   active=True, next_check_at=T.now(), created_by=user["id"], created_at=T.now()))
    return new


def now(conn: Connection, ws: str, aid: str) -> dict | None:
    """How one is at the moment, in words and without what its last check found."""
    return next(({k: a[k] for k in ("rule", "action", "parameters", "active")} for a in overview(conn, ws) if a["id"] == aid), None)


def switch(conn: Connection, ws: str, aid: str, active: bool) -> None:
    if not conn.execute(A.update().where(A.c.workspace_id == ws, A.c.id == aid).values(active=active, next_check_at=T.now())).rowcount:
        raise AX.ActionError(GONE, 404)


def delete(conn: Connection, ws: str, aid: str) -> None:
    """Stops new requests. Those already waiting stay in the review queue."""
    if now(conn, ws, aid) is None:
        raise AX.ActionError(GONE, 404)
    conn.execute(H.delete().where(H.c.automation_id == aid))
    conn.execute(A.delete().where(A.c.id == aid))


def wake(conn: Connection, ws: str, automation_id: str | None = None) -> int:
    """Check soon: after new data, or because a person asked. One that is due already keeps its place in line."""
    q = A.update().where(A.c.workspace_id == ws, A.c.active.is_(True), A.c.next_check_at > T.now())
    if automation_id:
        q = q.where(A.c.id == automation_id)
    return conn.execute(q.values(next_check_at=T.now())).rowcount


def overview(conn: Connection, ws: str, kept: Container[str] = (), closed: Container[str] = ()) -> list[dict]:
    """``kept`` are the names of the rules that a label keeps from the reader, and ``closed`` those of the actions."""
    waiting = dict(conn.execute(sa.select(H.c.automation_id, sa.func.count()).select_from(
        H.join(T.action_runs, T.action_runs.c.id == H.c.run_id)).where(
        T.action_runs.c.workspace_id == ws, T.action_runs.c.status == "waiting").group_by(H.c.automation_id)).all())
    rows = conn.execute(sa.select(
        A, T.measures.c.title.label("rule"), T.measures.c.name.label("named"), T.action_types.c.title.label("action"), T.action_types.c.name.label("does")).select_from(
        A.outerjoin(T.measures, T.measures.c.id == A.c.measure_id)
        .outerjoin(T.action_types, T.action_types.c.id == A.c.action_type_id)).where(
        A.c.workspace_id == ws).order_by(A.c.created_at)).mappings()

    def result(r: Any) -> dict | None:
        """How the last check went. Why something was refused is in the words of the rule or the action, so without those only the numbers are left."""
        return {k: v for k, v in r["result"].items() if k not in ("refused", "problem")} if r["result"] and (r["named"] in kept or r["does"] in closed) else r["result"]
    return [{**{k: r[k] for k in ("id", "rule", "action", "parameters", "active", "checked_at")}, "result": result(r),
             **({"rule": "A rule that a security label keeps from you"} if r["named"] in kept else {}),
             **({"action": "An action that a security label keeps from you", "parameters": {}} if r["does"] in closed else {}), "waiting": waiting.get(r["id"], 0)} for r in rows]


# --------------------------------------------------------------------------- checking
def _withdraw(conn: Connection, run_ids: list[str]) -> int:
    """Close requests nobody has decided yet. One being approved right now is left alone."""
    n = 0
    r, v = T.action_runs, T.review_tasks
    for part in _parts(run_ids):
        for run in conn.execute(sa.select(r.c.id, r.c.review_task_id).where(r.c.id.in_(part), r.c.status == "waiting")).all():
            if conn.execute(v.update().where(v.c.id == run.review_task_id, v.c.status == "open").values(
                    status="withdrawn", resolution={"reason": "It no longer matches the rule"}, resolved_at=T.now())).rowcount:
                conn.execute(r.update().where(r.c.id == run.id).values(status="withdrawn", decided_at=T.now()))
                n += 1
    return n


class _Lease:
    """One worker's hold on an automation. Its expiry time also says whose it is."""

    def __init__(self, automation_id: str, until: datetime):
        self.id, self.until = automation_id, until

    def held(self) -> sa.Update:
        return A.update().where(A.c.id == self.id, A.c.lease_expires_at == self.until)

    def renew(self, conn: Connection) -> bool:
        """False once the automation was paused, deleted or taken over."""
        until = T.now() + LEASE
        if not conn.execute(self.held().where(A.c.active.is_(True)).values(lease_expires_at=until)).rowcount:
            return False
        self.until = until
        return True


def check_one(engine: Engine) -> str | None:
    """Check the automation that is most overdue. Returns its id, or None when none is due."""
    now = T.now()
    with engine.begin() as conn:
        free = sa.or_(A.c.lease_expires_at.is_(None), A.c.lease_expires_at <= now)
        living = sa.select(T.workspaces.c.id).where(T.workspaces.c.deleted_at.is_(None))
        a = conn.execute(sa.select(A).where(A.c.active.is_(True), A.c.next_check_at <= now, A.c.workspace_id.in_(living), free)
                         .order_by(A.c.next_check_at).limit(1)).mappings().first()
        # The lease keeps a second worker away even if a person asks for another check meanwhile.
        if a is None or not conn.execute(A.update().where(A.c.id == a["id"], free).values(
                next_check_at=now + EVERY, lease_expires_at=now + LEASE)).rowcount:
            return None
    lease = _Lease(a["id"], now + LEASE)
    result = None
    try:
        result = _check(engine, a, lease)
    except AX.ActionError as exc:
        result = {"problem": str(exc)}
    finally:
        with engine.begin() as conn:
            conn.execute(lease.held().values(lease_expires_at=None, **(
                {} if result is None else {"checked_at": T.now(), "result": jsonable(result)})))
    return a["id"]


def _check(engine: Engine, a, lease: _Lease) -> dict:
    ws = a["workspace_id"]
    # What a request says it was read from has to be what decided the match, also when someone changes a record or a
    # function meanwhile: a person who may not see a property would otherwise see the request.
    with T.one_moment(engine) as conn:
        d, action, _, types, about = _load(conn, ws, a["measure_id"], a["action_type_id"], None)
        found = _matching(conn, ws, d, about, types)
        view = View.load(conn, ws).with_every_action()
        origin = {"rule_id": a["measure_id"], "reads": _reads(conn, ws, d, about)}
    with engine.begin() as conn:
        seen = {r.object_id: r for r in conn.execute(sa.select(H).where(H.c.automation_id == a["id"]))}
        gone = [r for oid, r in seen.items() if oid not in found]
        withdrawn = _withdraw(conn, [r.run_id for r in gone if r.run_id])
        for part in _parts([r.object_id for r in gone]):
            conn.execute(H.delete().where(H.c.automation_id == a["id"], H.c.object_id.in_(part)))
        room = MAX_WAITING - conn.execute(sa.select(sa.func.count()).select_from(
            H.join(T.action_runs, T.action_runs.c.id == H.c.run_id)).where(
            H.c.automation_id == a["id"], T.action_runs.c.status == "waiting")).scalar_one()
    # Only now, so that requests which no longer match are withdrawn even while an input cannot be used, such as a
    # record that does not fit any more.
    with engine.begin() as conn:
        params = _load(conn, ws, a["measure_id"], a["action_type_id"], a["parameters"])[2]

    def tried(oid: str) -> str:  # a refused object is worth another try only once it or the action has changed
        return f"{found[oid]}:{action.version}"
    asked = held = 0
    refused: Counter = Counter(r.problem for oid, r in seen.items() if r.problem and oid in found and r.tried == tried(oid))
    for oid in found:
        old = seen.get(oid)
        if old and (old.run_id or old.tried == tried(oid)):
            continue
        if asked >= room:
            held += 1
            continue
        run_id = problem = None
        when = tried(oid)
        # One short transaction each: holding many objects at once could deadlock with a file being loaded.
        with engine.begin() as conn:
            if not lease.renew(conn):
                break
            try:
                run_id = AX.submit(conn, ws, action.name, oid, params, submitted_by=f"Rule: {d.title}", user=None, role=None,
                                   view=view, note=f"It matches the rule “{d.title}”", via="rule",
                                   rule=origin)["id"]
                asked += 1
            except AX.ActionError as exc:
                problem = str(exc)
                if isinstance(exc, AX.LinkedError):
                    when = ""  # the linked records can change on their own, so try at every check
                refused[problem] += 1
            conn.execute(H.delete().where(H.c.automation_id == a["id"], H.c.object_id == oid))
            conn.execute(H.insert().values(automation_id=a["id"], object_id=oid, run_id=run_id, tried=when,
                                           problem=problem, created_at=T.now()))
    return {"matching": len(found), "asked": asked, "withdrawn": withdrawn, "held_back": held,
            "refused": [{"reason": k, "objects": n} for k, n in refused.most_common(5)]}
