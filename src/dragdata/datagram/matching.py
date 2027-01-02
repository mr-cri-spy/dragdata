"""How duplicates of one type are found: what an owner says about its properties, and what people's decisions teach.

An owner says which properties do not count, which ones tell two things apart for certain, and how sure DataGram has to be
before it asks. With ``learn`` on, each decision in the review queue also counts: if people keep apart most pairs that only
share a phone number, a shared phone number says less from then on. What was learned is used only when it helps on decisions
it has not seen (``lesson``). It can take suggestions away and never adds one, as nobody was asked about the other pairs.

After a change all records of the type are compared again on the worker (``look_one``). A suggestion that no longer holds is
closed, and comes back if it holds again later. Nothing here merges anything.

Owners can also have a function in code judge a pair (``Judge``): it adds to the evidence, or says itself how likely it is.
Its inputs are named after properties, with ``_1`` for the one record and ``_2`` for the other.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Connection, Engine

from . import code_functions as CF
from . import db as T
from . import small_python as P
from .actions import ActionError, _Strict
from .duplicates import ANY, Judge, Match, Matcher, Tuning, fit, weigh
from .formulas import _typed, kind_of
from .pipeline import DOCUMENT_CONCEPT, LESS_LIKELY, ask_about_all, matcher, named_after_others, type_id_for
from .visibility import View

S = T.matching
SURE: dict[str, float] = {"unsure": 0.3, "likely": 0.5, "sure": 0.9}
ENOUGH, EACH = 10, 3       # decisions before anything is learned, and how many of each kind
MORE = 5                   # further decisions after which it is learned again
KEPT_REASON = "the function that judges could not go on, and only somebody who may see what it reads is told why"
LAST = 500                  # decisions looked at, the newest
PARTS = 5                  # each decision is tried with what the other four fifths teach
LEASE = timedelta(minutes=30)  # and as much again for every
LEASE_FOR = 200_000        # records of the type
REST = timedelta(minutes=10)  # between two looks at a large type, however often files arrive


NEVER = ("decimal", "boolean", "file", "area")  # amounts and flags describe a thing and do not identify it


STEPS_FOR = 500  # steps of a function that judges pairs, for each record of the type. Beside what any answer can take


class Judging(_Strict):
    function: str = Field(min_length=1, max_length=P.MAX_NAME)
    how: Literal["adds", "decides"] = "adds"
    first: dict[str, str] = Field(default_factory=dict)   # which input takes which property of the one record. Filled in when it is saved
    second: dict[str, str] = Field(default_factory=dict)  # and of the other


class Matching(_Strict):
    ask: Literal["unsure", "likely", "sure"] = "likely"
    ignore: list[str] = Field(default_factory=list, max_length=200)
    identify: list[str] = Field(default_factory=list, max_length=200)
    learn: bool = False
    judge: Judging | None = None


def _row(conn: Connection, ws: str, tid: str) -> Any:
    return conn.execute(sa.select(S).where(S.c.workspace_id == ws, S.c.object_type_id == tid)).mappings().first()


def takes(f: P.Function, properties: Mapping[str, str], fs: dict[str, P.Function], was: Judging | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Which input takes which property of the one record, and of the other. Refuses a function that cannot judge a pair. With ``was`` an input
    of the same function takes what it took before, whose name may have changed since."""
    before = {**was.first, **was.second} if was and was.function == f.name else {}
    if f.on_records or f.on_tables:
        raise ActionError(f"{f.name} works on {'whole tables' if f.on_tables else 'records'}. A function that judges a pair gets values of both, such as phone_1 and phone_2")
    if f.gives != P.NUMBER:
        raise ActionError(f"{f.name} has to give a number, and gives a {f.gives}")
    if CF.dated(f, fs):
        raise ActionError(f"{f.name} uses today(), so the same two records would not be the same thing on every day")
    sides: dict[str, dict[str, str]] = {"1": {}, "2": {}}
    for name, kind, _ in f.inputs:
        prop, _, side = name.rpartition("_")
        prop = before.get(name, prop)
        if side not in sides or prop not in properties:
            raise ActionError(f"{name} of {f.name} has to be a property with _1 or _2 at its end, for the one record and the other")
        if kind not in (P.TEXT, properties[prop]):  # a phone that is kept as a number can be read as a text
            raise ActionError(f"{name} of {f.name} is a {kind}, and {prop} is a {properties[prop]}")
        sides[side][name] = prop
    if not all(sides.values()):
        raise ActionError(f"{f.name} has to take a value of each of the two records, such as phone_1 and phone_2")
    return sides["1"], sides["2"]


def _judge(conn: Connection, ws: str, tid: str, d: Judging) -> Judge:
    fs = CF.ready(conn, ws)
    f = fs.get(d.function)
    if f is None or {*d.first, *d.second} != {n for n, _, _ in f.inputs}:
        raise ActionError(f"The function {d.function} cannot be used any more. Choose another one")
    o = T.objects.c
    many = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(o.object_type_id == tid)).scalar_one()
    return judge_of(f, d, P.Meter(P.STEPS_TOGETHER + STEPS_FOR * many), fs)


def judge_of(f: P.Function, d: Judging, meter: P.Meter, fs: Mapping[str, P.Function]) -> Judge:
    today = T.now().date()  # it never asks for it, see ``takes``
    wants = [(0 if n in d.first else 1, d.first.get(n) or d.second[n], kind) for n, kind, _ in f.inputs]

    def ask(a: dict[str, Any], b: dict[str, Any]) -> float | None:
        try:
            said = f.call([_typed(kind, (b if side else a).get(prop)) for side, prop, kind in wants], today, meter, fs)
        except P.CodeError:  # as in a formula, it is not known then
            return None
        return None if said is None else float(said)
    return Judge(f.name, d.how == "decides", frozenset(p for _, p, _ in wants), ask)


def _tuning(row: Any, judge: Judge | None = None) -> Tuning:
    if row is None:
        return Tuning()
    d, learned = Matching.model_validate(row["definition"]), row["learned"] or {}
    return Tuning(SURE[d.ask], frozenset(d.ignore), frozenset(d.identify), learned["weights"] if d.learn and learned.get("helps") else {}, judge)


def tuning(conn: Connection, ws: str, tid: str) -> Tuning:
    row = _row(conn, ws, tid)
    judge = Matching.model_validate(row["definition"]).judge if row else None
    return _tuning(row, judge and _judge(conn, ws, tid, judge))


# --------------------------------------------------------------------------- what decisions teach
NOT_OF_ONE = ("name", "own")  # signs that are not about one property: the names, and what a function of the owners says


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
        prop = prop if how in NOT_OF_ONE else names.get(prop, prop)
        if how in NOT_OF_ONE or prop not in ignore:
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
    """The conditions on review tasks that somebody decided about, for pairs of one type. Not those merged with many others (see ``merging``)."""
    r, o = T.review_tasks.c, T.objects.c
    return [r.workspace_id == ws, r.kind == "duplicate", r.status.in_(("approved", "rejected")), sa.func.coalesce(r.resolution["together"].as_string(), "") == "",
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


def _can_judge(conn: Connection, ws: str, tid: str, t: Any, view: View) -> tuple[dict[str, P.Function], dict[str, str]]:
    """The functions of the workspace, and the properties that one can take here with the kind of their values. These may also be amounts."""
    return CF.ready(conn, ws), {p["name"]: kind_of(p) for p in t["properties"]
                                if not view.hides(tid, p["name"]) and (p.get("type") or "text") not in ("file", "area") and not str(p.get("type")).startswith("list of")}


def _hidden(judge: Judging | None, tid: str, view: View) -> bool:
    """Whether it reads something that this owner may not see."""
    return bool(judge and any(view.hides(tid, p) for p in (*judge.first.values(), *judge.second.values())))


def _told(looked: dict | None, secret: bool) -> dict | None:
    """What the last look found. How many pairs were suggested, or where the function stopped, changes with the values that it
    reads, so who may not see these is told only that there was a look."""
    if not looked or not secret:
        return looked
    return {**{k: looked[k] for k in ("at", "compared") if k in looked}, **({"problem": KEPT_REASON} if "problem" in looked else {})}


def shown(conn: Connection, ws: str, tid: str, view: View) -> dict:
    """The settings, what the decisions teach, and what the last look found. Without what is hidden from this owner."""
    t, row = _type(conn, ws, tid), _row(conn, ws, tid)
    d = Matching.model_validate(row["definition"]) if row else Matching()
    taught = lesson(decisions(conn, ws, t, d.ignore), SURE[d.ask])
    weights = [{"sign": s, "weight": w} for s, w in sorted(taught.pop("weights").items(), key=lambda x: (-abs(x[1]), x[0]))
               if s == ANY or not view.hides(tid, s.partition(":")[2])]
    fs, properties = _can_judge(conn, ws, tid, t, view)
    functions = []
    for f in fs.values():
        try:
            takes(f, properties, fs, d.judge)
        except ActionError:
            continue
        functions.append({"name": f.name, "use": f.use, "about": f.about})
    secret = _hidden(d.judge, tid, view)
    if secret:  # how often people agreed with it tells what it says
        weights = [w for w in weights if not w["sign"].startswith("own:")]
    return {**d.model_dump(exclude={"judge"}), "judge": {"function": d.judge.function, "how": d.judge.how} if d.judge and not secret else None,
            "judge_kept": secret, "functions": functions, "ignore": [p for p in d.ignore if not view.hides(tid, p)], "identify": [p for p in d.identify if not view.hides(tid, p)],
            "properties": [p for p in _choosable(t) if not view.hides(tid, p)], "lesson": {**taught, "weights": weights[:12], "needs": ENOUGH, "each": EACH},
            "looking": bool(row and (row["look_at"] or row["lease_until"])), "looked": _told(row["looked"], secret) if row else None}


def save(conn: Connection, ws: str, tid: str, body: Matching, view: View, user: dict) -> None:
    CF.hold_all(conn, ws)  # until this is saved nobody changes or deletes the function that judges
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
    judge = Matching.model_validate(was).judge
    if _hidden(judge, tid, view):
        if body.judge:
            raise ActionError("Another owner chose a function that reads something you may not see. Only somebody who may see it can choose another one", 403)
    elif body.judge:
        fs, properties = _can_judge(conn, ws, tid, t, view)
        if body.judge.function not in fs:
            raise ActionError(f"There is no function {body.judge.function} here")
        first, second = takes(fs[body.judge.function], properties, fs, judge)
        judge = Judging(function=body.judge.function, how=body.judge.how, first=first, second=second)
    else:
        judge = None
    definition = body.model_copy(update={**{k: sorted({*getattr(body, k), *kept[k]}) for k in kept}, "judge": judge}).model_dump()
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
    if judge := d.get("judge"):  # its inputs keep their names, and take the property under its new one
        d["judge"] = {**judge, **{k: {i: new if p == old else p for i, p in judge[k].items()} for k in ("first", "second")}}
    learned = row.learned and {**row.learned, "weights": {f"{how}:{new}" if prop == old and how not in NOT_OF_ONE else s: w for s, w in row.learned["weights"].items()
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
    # A lease that ran out belongs to a look that never finished, since a finished one takes its lease away.
    due = sa.or_(sa.and_(S.c.look_at <= now, S.c.lease_until.is_(None)), S.c.lease_until < now)
    with engine.begin() as conn:
        row = conn.execute(sa.select(S).join(T.workspaces, T.workspaces.c.id == S.c.workspace_id).where(
            due, T.workspaces.c.deleted_at.is_(None)).order_by(S.c.look_at).limit(1)).mappings().first()
        if row is None:
            return None
        o = T.objects.c
        many = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(o.object_type_id == row["object_type_id"])).scalar_one()
        lease = now + LEASE * (1 + many // LEASE_FOR)
        if not conn.execute(S.update().where(S.c.id == row["id"], due).values(lease_until=lease, look_at=None)).rowcount:
            return None
    ws, tid = row["workspace_id"], row["object_type_id"]
    try:
        learned, compared, before, found, gone = _compare(engine, ws, tid, row, now)
    except ActionError as exc:  # from the function that judges. What was asked before stays as it is, and the owners see why
        with engine.begin() as conn:
            conn.execute(S.update().where(S.c.id == row["id"], S.c.lease_until == lease).values(
                lease_until=None, looked={"at": T.now().isoformat(), "problem": str(exc)}))
        return tid
    with engine.begin() as conn:
        now_row = conn.execute(sa.select(S.c.definition, S.c.updated_at).where(S.c.id == row["id"], S.c.lease_until == lease).with_for_update()).first()
        if now_row is None:  # it took longer than its lease, and another worker looks or has looked since: that answer is the newer one
            return tid
        if (now_row.definition, now_row.updated_at) != (row["definition"], row["updated_at"]):  # changed, or a property was renamed, meanwhile: that look is still to come
            conn.execute(S.update().where(S.c.id == row["id"]).values(lease_until=None, look_at=T.now()))
            return tid
        added = ask_about_all(conn, ws, list(found.values()), again=True, by=compared.tuning.judge.needs if compared.tuning.judge else ())
        # A record that changed since was compared by who changed it, and that answer is the newer one.
        # One that is being changed right now is missing here, and one that is not stays so until the question is closed.
        after, closed = _changed_at(conn, sorted({i for _, *pair in gone for i in pair}), hold=True), 0
        still = [task_id for task_id, a, b in gone if all(i in after and after[i] == before[i] for i in (a, b))]
        # Whoever holds a record can be done with it without a change, and then nothing else would ask about it again.
        held = [i for _, *pair in gone for i in pair if i not in after]
        if held and _changed_at(conn, sorted(set(held))):
            conn.execute(S.update().where(S.c.id == row["id"], S.c.look_at.is_(None)).values(look_at=T.now() + REST))
        for i in range(0, len(still), 500):
            closed += conn.execute(T.review_tasks.update().where(T.review_tasks.c.id.in_(still[i:i + 500]), T.review_tasks.c.status == "open").values(
                status="superseded", resolved_at=T.now(), resolution={"reason": LESS_LIKELY})).rowcount
        conn.execute(S.update().where(S.c.id == row["id"]).values(
            lease_until=None, learned=learned, looked={"at": T.now().isoformat(), "compared": compared.size, "suggested": len(found), "added": added, "closed": closed}))
    return tid


def _compare(engine: Engine, ws: str, tid: str, row: Any, now: datetime) -> tuple[dict | None, Matcher, dict[str, datetime], dict[tuple[str, str], Match], list]:
    """What the decisions teach, the records, when those that are asked about last changed, the pairs to ask about, and the open questions that no longer hold."""
    with T.one_moment(engine) as conn:
        t, d = _type(conn, ws, tid), Matching.model_validate(row["definition"])
        learned = {**lesson(decisions(conn, ws, t, d.ignore), SURE[d.ask]), "at": now.isoformat()} if d.learn else None
        compared = matcher(conn, tid, t["key_property"], _tuning({**row, "learned": learned}, d.judge and _judge(conn, ws, tid, d.judge)))
        apart = t["key_property"] is None and not compared.tuning.judge and named_after_others(conn, tid)
        tasks = T.review_tasks.c
        pair = [tasks.payload[("object_ids", i)].as_string() for i in (0, 1)]  # not all of the payload, as there can be 100,000
        asked = [(task_id, *sorted(ids)) for task_id, *ids in conn.execute(sa.select(tasks.id, *pair).where(
            tasks.workspace_id == ws, tasks.kind == "duplicate", tasks.status == "open"))]
        # Records that are named after something else are not compared at all, so what was asked about them before is closed.
        ours = _of_type(conn, tid, {i for _, *ids in asked for i in ids}) if apart else compared.records
        waiting = [x for x in asked if all(i in ours for i in x[1:])]
        asked_about = sorted({i for _, *ids in waiting for i in ids})
        before = _changed_at(conn, asked_about)
    found, floor = {(m.a, m.b): m for m in compared.matches()}, math.log2(compared.tuning.sure / (1 - compared.tuning.sure))
    gone = []
    for task_id, a, b in waiting:
        if apart:
            gone.append((task_id, a, b))
        elif (a, b) not in found:
            m = compared.compare(compared.records[a], compared.records[b], floor)
            if m is not None and m.probability >= compared.tuning.sure:
                found[a, b] = m  # it shares nothing rare any more, and still holds
            else:
                gone.append((task_id, a, b))
    return learned, compared, before, found, gone


def _of_type(conn: Connection, tid: str, ids: set[str]) -> set[str]:
    o, every = T.objects.c, sorted(ids)
    return {i for n in range(0, len(every), 500) for i in conn.execute(sa.select(o.id).where(o.object_type_id == tid, o.id.in_(every[n:n + 500]))).scalars()}


def _changed_at(conn: Connection, ids: list[str], hold: bool = False) -> dict[str, datetime]:
    """When these records last changed. With ``hold`` nobody changes them until the end of the transaction, and it never
    waits for somebody who does: a load changes many records in an order of its own, and the two could wait for each other."""
    o, out = T.objects.c, {}
    for i in range(0, len(ids), 500):
        q = sa.select(o.id, o.updated_at).where(o.id.in_(ids[i:i + 500]))
        out.update({r.id: r.updated_at for r in conn.execute(q.with_for_update(read=True, skip_locked=True) if hold else q)})
    return out
