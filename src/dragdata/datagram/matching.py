"""How duplicates of one type are found: what an owner says about its properties, and what people's decisions teach.

An owner says which properties do not count, which ones tell two things apart for certain, and how sure DataGram has to be
before it asks. With ``learn`` on, each decision in the review queue also counts: if people keep apart most pairs that only
share a phone number, a shared phone number says less from then on. What was learned is used only when it helps on decisions
it has not seen (``lesson``). It can take suggestions away and never adds one, as nobody was asked about the other pairs.

After a change all records of the type are compared again on the worker (``look_one``). A suggestion that no longer holds is
closed, and comes back if it holds again later. Nothing here merges anything.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Connection, Engine

from . import db as T
from .actions import ActionError, _Strict
from .duplicates import ANY, Match, Tuning, fit, weigh
from .pipeline import DOCUMENT_CONCEPT, LESS_LIKELY, Compared, ask_about, mark_of, matcher, questions, type_id_for
from .visibility import View

S = T.matching
SURE: dict[str, float] = {"unsure": 0.3, "likely": 0.5, "sure": 0.9}
ENOUGH, EACH = 10, 3       # decisions before anything is learned, and how many of each kind
MORE = 5                   # further decisions after which it is learned again
LAST = 500                  # decisions looked at, the newest
PARTS = 5                  # each decision is tried with what the other four fifths teach
LEASE = timedelta(minutes=30)
REST = timedelta(minutes=10)  # between two looks at a large type, however often files arrive


NEVER = ("decimal", "boolean", "file", "area")  # amounts and flags describe a thing and do not identify it


class Matching(_Strict):
    ask: Literal["unsure", "likely", "sure"] = "likely"
    ignore: list[str] = Field(default_factory=list, max_length=200)
    identify: list[str] = Field(default_factory=list, max_length=200)
    learn: bool = False


def _row(conn: Connection, ws: str, tid: str) -> Any:
    return conn.execute(sa.select(S).where(S.c.workspace_id == ws, S.c.object_type_id == tid)).mappings().first()


def _tuning(row: Any) -> Tuning:
    if row is None:
        return Tuning()
    d, learned = Matching.model_validate(row["definition"]), row["learned"] or {}
    return Tuning(SURE[d.ask], frozenset(d.ignore), frozenset(d.identify), learned["weights"] if d.learn and learned.get("helps") else {})


def tuning(conn: Connection, ws: str, tid: str) -> Tuning:
    return _tuning(_row(conn, ws, tid))


# --------------------------------------------------------------------------- what decisions teach
def _signs(payload: dict, names: dict[str, str], ignore: Iterable[str]) -> list[str]:
    """What spoke for and against a pair when it was suggested, with the properties as they are called now."""
    found = payload.get("signs")
    if found is None:  # suggested before this was kept
        first, *rest = payload.get("reasons") or ["Same name"]
        found = ["name:same" if first.startswith("Same name") else "name:part"]
        found += [f"{how.lower()}:{prop}" for how, _, prop in (r.partition(" ") for r in rest) if how in ("Same", "Similar", "Different")]
    out = []
    for s in found:
        how, _, prop = s.partition(":")
        prop = names.get(prop, prop) if how != "name" else prop
        if how == "name" or prop not in ignore:
            out.append(f"{how}:{prop}")
    return out


def _bits(payload: dict) -> float:
    if "bits" in payload:
        return float(payload["bits"])
    return _evidence(float(payload.get("score", 0.5)))


def _evidence(score: float) -> float:
    """The evidence behind a score that was kept without it."""
    p = min(max(score, 0.001), 0.999)
    return math.log2(p / (1 - p))


def _about(ws: str, tid: str) -> list[Any]:
    """The conditions on review tasks that somebody decided about, for pairs of one type."""
    r, o = T.review_tasks.c, T.objects.c
    return [r.workspace_id == ws, r.kind == "duplicate", r.status.in_(("approved", "rejected")),
            sa.exists().where(o.id == r.payload[("object_ids", 0)].as_string(), o.object_type_id == tid).correlate(T.review_tasks)]


def decisions(conn: Connection, ws: str, t: Any, ignore: Iterable[str] = ()) -> list[tuple[float, list[str], bool]]:
    """What people decided about pairs of this type, oldest first."""
    r = T.review_tasks.c
    rows = conn.execute(sa.select(r.payload, r.status).where(*_about(ws, t["id"])).order_by(r.resolved_at.desc(), r.id).limit(LAST)).all()
    names = {w["name"]: p["name"] for p in t["properties"] for w in p.get("was", ())}
    names = {old: new for old, new in names.items() if not any(p["name"] == old for p in t["properties"])}
    gone = set(ignore)
    return [(_bits(row.payload), _signs(row.payload, names, gone), row.status == "approved")
            for row in reversed(rows)]


def lesson(decided: list[tuple[float, list[str], bool]], sure: float) -> dict:
    """What the decisions teach, and how that did on decisions it was not taught with.

    ``spared`` are pairs that people kept apart and would not have been asked about. ``missed`` are pairs they merged that
    would not have been suggested. A missed one counts twice, since nobody notices it. A pair that is not suggested anyway, as
    after an owner asked for more certainty, is no gain and no loss."""
    same = sum(1 for *_, s in decided if s)
    out: dict[str, Any] = {"same": same, "different": len(decided) - same, "spared": 0, "missed": 0, "helps": False, "weights": {}}
    if len(decided) < ENOUGH or min(same, len(decided) - same) < EACH:
        return out
    floor = math.log(sure / (1 - sure))
    for part in range(PARTS):
        learned = fit([d for i, d in enumerate(decided) if i % PARTS != part])
        for bits, signs, was_same in decided[part::PARTS]:
            if weigh(bits, (), {}) >= floor > weigh(bits, signs, learned):
                out["missed" if was_same else "spared"] += 1
    out["helps"], out["weights"] = out["spared"] > 2 * out["missed"], fit(decided)
    return out


def decided(conn: Connection, ws: str, object_id: str) -> None:
    """A person decided about a pair. After a few more of them it is learned again."""
    tid = conn.execute(sa.select(T.objects.c.object_type_id).where(T.objects.c.id == object_id)).scalar()
    row = _row(conn, ws, tid) if tid else None
    if row is None or not row["definition"].get("learn") or row["look_at"]:
        return
    since = (row["learned"] or {}).get("at")
    r = T.review_tasks.c
    new = sa.select(sa.func.count()).select_from(T.review_tasks).where(*_about(ws, row["object_type_id"]))
    if since:
        new = new.where(r.resolved_at > datetime.fromisoformat(since))
    if (conn.execute(new).scalar() or 0) + 1 >= MORE:  # with this one, which is written after
        conn.execute(S.update().where(S.c.id == row["id"], S.c.look_at.is_(None)).values(look_at=T.now()))


# --------------------------------------------------------------------------- for owners
def _type(conn: Connection, ws: str, tid: str) -> Any:
    t = conn.execute(sa.select(T.object_types).where(T.object_types.c.workspace_id == ws, T.object_types.c.id == tid)).mappings().first()
    if t is None or tid == type_id_for(ws, DOCUMENT_CONCEPT):
        raise ActionError("Object type not found", 404)
    return t


def _choosable(t: Any) -> list[str]:
    """The key is never compared, and the title always is."""
    return [p["name"] for p in t["properties"] if p["name"] not in (t["key_property"], t["title_property"])
            and (p.get("type") or "text") not in NEVER and not str(p.get("type")).startswith("list of")]


def shown(conn: Connection, ws: str, tid: str, view: View) -> dict:
    """The settings, what the decisions teach, and what the last look found. Without what is hidden from this owner."""
    t, row = _type(conn, ws, tid), _row(conn, ws, tid)
    d = Matching.model_validate(row["definition"]) if row else Matching()
    taught = lesson(decisions(conn, ws, t, d.ignore), SURE[d.ask])
    weights = [{"sign": s, "weight": w} for s, w in sorted(taught.pop("weights").items(), key=lambda x: (-abs(x[1]), x[0]))
               if s == ANY or not view.hides(tid, s.partition(":")[2])]
    return {**d.model_dump(), "ignore": [p for p in d.ignore if not view.hides(tid, p)], "identify": [p for p in d.identify if not view.hides(tid, p)],
            "properties": [p for p in _choosable(t) if not view.hides(tid, p)], "lesson": {**taught, "weights": weights[:12], "needs": ENOUGH, "each": EACH},
            "looking": bool(row and (row["look_at"] or row["lease_until"])), "looked": row["looked"] if row else None}


def save(conn: Connection, ws: str, tid: str, body: Matching, view: View, user: dict) -> None:
    t = _type(conn, ws, tid)
    conn.execute(sa.select(T.object_types.c.id).where(T.object_types.c.id == tid).with_for_update())  # two owners at the same time
    row = _row(conn, ws, tid)
    if both := set(body.ignore) & set(body.identify):
        raise ActionError(f"{min(both)} cannot both not count and tell two records apart")
    known = {p for p in _choosable(t) if not view.hides(tid, p)}
    if unknown := {*body.ignore, *body.identify} - known:
        raise ActionError(f"{min(unknown)} cannot be compared, or is not a property of {t['name']}")
    was = row["definition"] if row else {}
    kept = {k: [p for p in was.get(k, ()) if view.hides(tid, p)] for k in ("ignore", "identify")}  # another owner's, whom a label lets in
    definition = body.model_copy(update={k: sorted({*getattr(body, k), *kept[k]}) for k in kept}).model_dump()
    values = {"definition": definition, "learned": None, "look_at": T.now(), "updated_by": user["email"], "updated_at": T.now()}
    if row:
        conn.execute(S.update().where(S.c.id == row["id"]).values(**values))
    else:
        conn.execute(S.insert().values(id=T.new_id("mt"), workspace_id=ws, object_type_id=tid, lease_until=None, looked=None, **values))


def renamed(conn: Connection, tid: str, old: str, new: str) -> None:
    row = conn.execute(sa.select(S.c.id, S.c.definition, S.c.learned).where(S.c.object_type_id == tid)).first()
    if row is None:
        return
    d = {**row.definition, **{k: sorted(new if p == old else p for p in row.definition.get(k, ())) for k in ("ignore", "identify")}}
    learned = row.learned and {**row.learned, "weights": {f"{how}:{new}" if prop == old and how != "name" else s: w for s, w in row.learned["weights"].items()
                                                          for how, _, prop in [s.partition(":")]}}
    conn.execute(S.update().where(S.c.id == row.id).values(definition=d, learned=learned, updated_at=T.now()))  # a look under way then knows that it is out of date


def look_soon(conn: Connection, ws: str, tid: str) -> None:
    """A type that is too large to be compared while a file is loaded changed. Several files in a row lead to one look."""
    insert = postgresql.insert if conn.dialect.name == "postgresql" else sqlite.insert
    conn.execute(insert(S).values(id=T.new_id("mt"), workspace_id=ws, object_type_id=tid, definition=Matching().model_dump(), learned=None, look_at=None,
                                  lease_until=None, looked=None, updated_by="", updated_at=T.now()).on_conflict_do_nothing(index_elements=["object_type_id"]))
    looked = conn.execute(sa.select(S.c.looked).where(S.c.object_type_id == tid)).scalar()
    when = max(T.now(), datetime.fromisoformat(looked["at"]) + REST) if looked else T.now()
    conn.execute(S.update().where(S.c.object_type_id == tid, S.c.look_at.is_(None)).values(look_at=when))


# --------------------------------------------------------------------------- on the worker
def look_one(engine: Engine) -> str | None:
    """Compare all records of the next type that is due. Returns its id, or None when nothing is due."""
    now = T.now()
    lease = now + LEASE
    # A lease that ran out belongs to a look that never finished, since a finished one takes its lease away.
    due = sa.or_(sa.and_(S.c.look_at <= now, S.c.lease_until.is_(None)), S.c.lease_until < now)
    with engine.begin() as conn:
        row = conn.execute(sa.select(S).join(T.workspaces, T.workspaces.c.id == S.c.workspace_id).where(
            due, T.workspaces.c.deleted_at.is_(None)).order_by(S.c.look_at).limit(1)).mappings().first()
        if row is None or not conn.execute(S.update().where(S.c.id == row["id"], due).values(lease_until=lease, look_at=None)).rowcount:
            return None
    ws, tid = row["workspace_id"], row["object_type_id"]
    with T.one_moment(engine) as conn:
        t, d = _type(conn, ws, tid), Matching.model_validate(row["definition"])
        learned = {**lesson(decisions(conn, ws, t, d.ignore), SURE[d.ask]), "at": now.isoformat()} if d.learn else None
        by_id, compared = matcher(conn, tid, t["key_property"], _tuning({**row, "learned": learned}))
        tasks = T.review_tasks.c
        waiting = conn.execute(sa.select(tasks.id, tasks.payload).where(
            tasks.workspace_id == ws, tasks.kind == "duplicate", tasks.status == "open")).all()
        asked_about = sorted({i for task in waiting for i in task.payload["object_ids"]} & by_id.keys())
        before = _changed_at(conn, asked_about)
    found = {(m.a, m.b): m for m in compared.matches()}
    gone = []
    for task in waiting:
        a, b = sorted(task.payload["object_ids"])
        if a in by_id and b in by_id and (a, b) not in found:
            m = compared.compare(compared.records[a], compared.records[b])
            if m is not None and m.probability >= compared.tuning.sure:
                found[a, b] = m  # it shares nothing rare any more, and still holds
            else:
                gone.append((task.id, a, b))
    with engine.begin() as conn:
        now_row = conn.execute(sa.select(S.c.definition, S.c.updated_at).where(S.c.id == row["id"], S.c.lease_until == lease).with_for_update()).first()
        if now_row is None:  # it took longer than its lease, and another worker looks or has looked since: that answer is the newer one
            return tid
        if (now_row.definition, now_row.updated_at) != (row["definition"], row["updated_at"]):  # changed, or a property was renamed, meanwhile: that look is still to come
            conn.execute(S.update().where(S.c.id == row["id"]).values(lease_until=None, look_at=T.now()))
            return tid
        added = _tell(conn, ws, by_id, list(found.values()))
        # A record that changed since was compared by who changed it, and that answer is the newer one.
        # One that is being changed right now is missing here, and one that is not stays so until the question is closed.
        after, closed = _changed_at(conn, sorted({i for _, *pair in gone for i in pair}), hold=True), 0
        still = [task_id for task_id, a, b in gone if all(i in after and after[i] == before[i] for i in (a, b))]
        # Whoever holds a record can be done with it without a change, and then nothing else would ask about it again.
        held = [i for _, *pair in gone for i in pair if i not in after]
        if held and _changed_at(conn, sorted(set(held))):
            conn.execute(S.update().where(S.c.id == row["id"], S.c.look_at.is_(None)).values(look_at=T.now() + REST))
        for i in range(0, len(still), 500):
            closed += conn.execute(T.review_tasks.update().where(tasks.id.in_(still[i:i + 500]), tasks.status == "open").values(
                status="superseded", resolved_at=T.now(), resolution={"reason": LESS_LIKELY})).rowcount
        conn.execute(S.update().where(S.c.id == row["id"]).values(
            lease_until=None, learned=learned, looked={"at": T.now().isoformat(), "compared": len(by_id), "suggested": len(found), "added": added, "closed": closed}))
    return tid


def _changed_at(conn: Connection, ids: list[str], hold: bool = False) -> dict[str, datetime]:
    """When these records last changed. With ``hold`` nobody changes them until the end of the transaction, and it never
    waits for somebody who does: a load changes many records in an order of its own, and the two could wait for each other."""
    o, out = T.objects.c, {}
    for i in range(0, len(ids), 500):
        q = sa.select(o.id, o.updated_at).where(o.id.in_(ids[i:i + 500]))
        out.update({r.id: r.updated_at for r in conn.execute(q.with_for_update(read=True, skip_locked=True) if hold else q)})
    return out


def _tell(conn: Connection, ws: str, by_id: dict[str, Compared], found: list[Match]) -> int:
    """Suggest the pairs whose records are still there."""
    ids = sorted({i for m in found for i in (m.a, m.b)})
    there: set[str] = set()
    for i in range(0, len(ids), 500):
        there.update(conn.execute(sa.select(T.objects.c.id).where(T.objects.c.id.in_(ids[i:i + 500]), T.objects.c.status == "active")).scalars())
    asked = questions(conn, ws, [mark_of(m.a, m.b) for m in found])
    return sum(ask_about(conn, ws, by_id[m.a], by_id[m.b], m, again=True, asked=asked) for m in found if m.a in there and m.b in there)
