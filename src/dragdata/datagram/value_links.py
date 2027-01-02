"""Links between records that name the same thing differently.

A sales register calls it ``Vch/Bill No``, a list of dues ``Ref. No.`` and a ledger ``Vch No.``. The names say nothing, but the values
do. ``suggestions`` finds properties whose values are what identifies the records of another type, and a person accepts the ones that
are right. Such a link knows the property instead of a column of a file, so the property stays what it was, and it can be the key
of its own type too.

Unlike a column that links, this never makes a record: a receipt in the ledger has a voucher number as well, and no bill is missing
because of it. So a link is made when both records are there, whichever file comes first.

The values can also be those of a property that is not the key of the other type. One program knows a party by its name and another
by its GSTIN, and only the first list has both. Such a value has to name one record: if two have it, neither is linked. That can
change with each file about either type, so these links are looked at again as a whole.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import bulk, link_history
from . import db as T
from . import valid_time as V
from .areas import KIND as AREA
from .attached import KIND as FILE
from .attached import MANY
from .lists import element, fields
from .profiling import normalize_key, tokens
from .renames import FIXED
from .visibility import View

VALUES = "values:"  # how a link says which property of its first type names the record of the second
LOOKED_AT = 400     # records of each type
ENOUGH = 0.3        # of the values looked at have to be there, as a list of dues goes further back than the bills of one month
SHOWN = 30
LONGEST = 113       # letters of the name of a property that a link goes by, as it is kept with the word above in 120
MOSTLY = 0.9        # of the values of a property have to be there once, if it is to say which record is meant
OB, L, OT, A = T.objects.c, T.link_types.c, T.object_types.c, T.assertions.c


def _parts(ids: Iterable[str]) -> Iterator[list[str]]:
    listed = sorted(ids)
    for i in range(0, len(listed), 500):
        yield listed[i:i + 500]


def property_of(via: str | None) -> str | None:
    """The property that a link goes by, if it is one of these."""
    return via.removeprefix(VALUES) if via and via.startswith(VALUES) else None


def of_type(conn: Connection, ws: str, type_id: str, names: Iterable[str]) -> list[Any]:
    """The links that go by one of these properties of a type."""
    return list(conn.execute(sa.select(T.link_types).where(
        L.workspace_id == ws, L.source_type_id == type_id, L.via_property.in_([VALUES + n for n in names])).order_by(L.id)))


def goals(conn: Connection, ws: str) -> dict[str, str]:
    """The property of the second type that the values name, of each link where that is not its key."""
    g = T.link_goals.c
    return {lid: prop for lid, prop in conn.execute(sa.select(g.link_type_id, g.property).join(T.link_types, L.id == g.link_type_id).where(L.workspace_id == ws))}


def to_type(conn: Connection, ws: str, type_id: str, names: Iterable[str]) -> list[Any]:
    """The links that lead to records of a type by one of these properties."""
    g = T.link_goals.c
    return list(conn.execute(sa.select(T.link_types).join(T.link_goals, g.link_type_id == L.id).where(
        L.workspace_id == ws, L.target_type_id == type_id, g.property.in_(list(names))).order_by(L.id)))


def plain(kind: str | None) -> bool:
    """Whether a property of this kind holds one value that can name a record."""
    return not (element(kind) or fields(kind) or kind in (FILE, MANY, AREA, "boolean"))


# --------------------------------------------------------------------------- making the links
def tie(conn: Connection, ws: str, job_id: str | None = None, touched: set[str] | None = None, only: str | None = None, goal: bool = False) -> int:
    """Link the records whose values name each other: those in ``touched`` with all others, or without it every one.
    Call it once the records are worked out. Returns how many links are new. ``goal`` leaves out the links that go by a key."""
    from .pipeline import GraphWriter  # it calls this
    links = conn.execute(sa.select(T.link_types).where(
        L.workspace_id == ws, L.status != "rejected", L.via_property.startswith(VALUES, autoescape=True),
        L.id == only if only else sa.true()).order_by(L.id)).all()
    by = goals(conn, ws) if links else {}
    links = [lt for lt in links if lt.id in by or not goal]
    if not links or touched is not None and not touched:
        return 0
    mine: dict[str, set[str]] = defaultdict(set)  # what was touched, by its type
    for part in _parts(touched or ()):
        for oid, tid in conn.execute(sa.select(OB.id, OB.object_type_id).where(OB.id.in_(part))):
            mine[tid].add(oid)
    links = [lt for lt in links if touched is None or mine.keys() & {lt.source_type_id, lt.target_type_id}]
    view, w, dated = View.load(conn, ws), GraphWriter(conn, ws, job_id, "", ""), V.in_use(conn, ws)
    sources = set()
    for lt in links:  # one load at a time, or the two files of a link that come together would each miss the other
        T.hold(conn, T.link_types, L.id == lt.id)
    for lt in links:
        prop = property_of(lt.via_property) or ""
        if view.hides(lt.source_type_id, prop) != (lt.id in by and view.hides(lt.target_type_id, by[lt.id])) and lt.target_type_id not in view.closed:
            continue  # the link would show the value to everybody
        if lt.id in by:
            sources |= _by_goal(conn, w, lt, prop, by[lt.id], dated)
            continue
        near = None if touched is None else _keys_of(conn, mine[lt.target_type_id])
        said: dict[str, list[Any]] = defaultdict(list)
        for r in _said(conn, lt.source_type_id, prop, None if touched is None or near else mine[lt.source_type_id]):
            key = normalize_key(r.value)
            if key and (near is None or key[:300] in near or r.object_id in mine[lt.source_type_id]):
                said[key[:300]].append(r)
        for key, oid in _called(conn, lt.target_type_id, said):
            for r in said[key]:
                sources.add(r.object_id)
                w.link(lt.id, r.object_id, oid, {"file_id": r.file_id, "record_id": r.record_id, "column": r.source_column,
                                                 "location": r.location, **({"dated": True} if dated else {})})
    w.flush()
    if dated:
        for part in _parts(sources):
            V.settle_links(conn, part)
    return w.stats["links_created"]


def _by_goal(conn: Connection, w: Any, lt: Any, prop: str, goal: str, dated: bool) -> set[str]:
    """Work out one link whose values are not the key of the second type. A new file can say that two records have the value, or
    another one, so what no longer holds goes. Returns the records it starts from. A key is kept shortened, but this is the whole value."""
    now: dict[str, set[str]] = defaultdict(set)   # a value -> the records that have it
    ever: dict[str, set[str]] = defaultdict(set)  # also those whose value a person changed since, and dated rows that are over
    there = list(_said(conn, lt.target_type_id, goal, None, every=True))
    holds = _today(conn, [r for r in there if r.active], dated)
    for r in there:
        if key := normalize_key(r.value):
            ever[key].add(r.object_id)
            if r.id in holds:
                now[key].add(r.object_id)
    called, sources = {}, set()
    mine = list(_said(conn, lt.source_type_id, prop, None, every=True))
    before = _once_joined(conn, lt.id, {r.object_id for r in mine if not r.active})
    for r in mine:
        if not (key := normalize_key(r.value)):
            continue
        called[r.record_id, r.source_column] = key
        if len(now[key]) == 1 and (r.active or (r.object_id, *now[key]) in before):
            sources.add(r.object_id)
            w.link(lt.id, r.object_id, next(iter(now[key])), {"file_id": r.file_id, "record_id": r.record_id, "column": r.source_column,
                                                              "location": r.location, **({"dated": True} if dated else {})})
    k, changed = T.links.c, []
    for x in conn.execute(sa.select(k.id, k.source_id, k.target_id, k.status, k.evidence).where(k.link_type_id == lt.id, k.status.not_in(("removed", "merged")))):
        kept = []
        for e in x.evidence or []:
            names = called.get((e.get("record_id"), e.get("column")))
            if not e.get("file_id") or names and x.target_id in ever[names] and now[names] <= {x.target_id}:
                kept.append(e)
        if len(kept) != len(x.evidence or []):
            sources.add(x.source_id)
            changed.append({"id": x.id, "evidence": kept, "updated_at": T.now(), "status": x.status if kept or x.status == "cut" else "removed"})
    if changed:
        link_history.changing_ids(conn, [c["id"] for c in changed])
        bulk.update(conn, T.links, changed)
    return sources


def _today(conn: Connection, rows: list[Any], dated: bool) -> set[str]:
    """Which of these values hold today. That of a dated row stays in use when its time is over, as the past is asked about too."""
    if not dated:
        return {r.id for r in rows}
    return {r["id"] for r in V.true_rows(conn, [r._mapping for r in rows], {}, V.today())}


def _once_joined(conn: Connection, link_type_id: str, sources: set[str]) -> set[tuple[str, str]]:
    """What this link joined once and does not now. Where a person changed the value of a record since, its link stays, so it also
    comes back if it went only because two records had that value. A merge forgets such a link, and the history still knows it."""
    from .pipeline import _resolve_owner_object
    out = set()
    for c in (T.links.c, T.link_states.c):
        for part in _parts(sources):
            out |= {(a, b) for a, b in conn.execute(sa.select(c.source_id, c.target_id).where(
                c.link_type_id == link_type_id, c.source_id.in_(part), c.status == "removed"))}
    return {(a, _resolve_owner_object(conn, "", b)) for a, b in out}


def _said(conn: Connection, type_id: str, prop: str, among: set[str] | None, every: bool = False) -> Iterator[Any]:
    """What files say for the property. A record that a person deleted counts, as its links wait for it. ``every`` also gives
    what a file in use says but does not count now."""
    f = T.files.c
    counts = A.active.is_(True) if not every else sa.or_(A.active.is_(True), A.file_id.in_(
        sa.select(f.id).where(f.workspace_id == A.workspace_id, f.deleted_at.is_(None), f.status != "SUPERSEDED")))
    q = sa.select(A.id, A.property, A.original_object_id, A.object_id, A.value, A.file_id, A.record_id, A.source_column, A.location, A.active).join(
        T.objects, OB.id == A.object_id).where(
        OB.object_type_id == type_id, OB.status.in_(("active", "deleted")), A.property == prop, counts, A.file_id.is_not(None))
    for part in [None] if among is None else _parts(among):
        yield from conn.execute(q if part is None else q.where(A.object_id.in_(part)))


def _keys_of(conn: Connection, ids: set[str]) -> set[str]:
    """What these records are called, also those that were merged into them."""
    return {k for part in _parts(ids) for k in conn.execute(sa.select(OB.key_value).where(sa.or_(OB.id.in_(part), OB.merged_into.in_(part)))).scalars()}


def _called(conn: Connection, type_id: str, keys: Iterable[str]) -> list[tuple[str, str]]:
    """The record that each of these keys names, if it is there."""
    from .pipeline import _resolve_owner_object
    found = [r for part in _parts(keys) for r in conn.execute(sa.select(OB.id, OB.key_value, OB.status, OB.merged_into).where(
        OB.object_type_id == type_id, OB.key_value.in_(part)))]
    out = [(r.key_value, r.id) for r in found if r.status in ("active", "deleted") and not r.merged_into]
    for r in found:
        if r.merged_into:
            oid = _resolve_owner_object(conn, "", r.id)
            if conn.execute(sa.select(OB.status).where(OB.id == oid)).scalar() in ("active", "deleted"):
                out.append((r.key_value, oid))
    return out


def anew(conn: Connection, ws: str, links: Iterable[Any], records: set[str], column: str) -> None:
    """Make these links again, after this column of these records came to fill another property. What a person linked or cut stays,
    and so does what other files say: a record that somebody changed since would not find its link again."""
    k = T.links.c
    for lt in links:
        changed = []
        for x in conn.execute(sa.select(k.id, k.status, k.evidence).where(k.link_type_id == lt.id, k.status != "removed")):
            kept = [e for e in x.evidence or [] if e.get("column") != column or e.get("record_id") not in records]
            if len(kept) != len(x.evidence or []):
                changed.append({"id": x.id, "evidence": kept, "updated_at": T.now(), "status": x.status if kept or x.status == "cut" else "removed"})
        if changed:
            link_history.changing_ids(conn, [c["id"] for c in changed])
            bulk.update(conn, T.links, changed)
        tie(conn, ws, only=lt.id)


def parted(conn: Connection, ws: str, left: set[str], back: set[str]) -> None:
    """A merge was undone: what was linked to the records in ``left`` while they were one, but names one in ``back``, goes there.
    The undo itself knows only the links of before the merge."""
    from .pipeline import GraphWriter
    k = T.links.c
    links = {lt.id: lt for lt in conn.execute(sa.select(T.link_types).where(L.workspace_id == ws, L.via_property.startswith(VALUES, autoescape=True)))}
    if not links:
        return
    by = goals(conn, ws)
    apart = [x for part in _parts(left) for x in conn.execute(sa.select(k.link_type_id, k.source_id, k.evidence).where(
        k.link_type_id.in_(list(by)), k.target_id.in_(part), k.status == "cut"))]
    links = {i: lt for i, lt in links.items() if i not in by}
    w, emptied, cut = GraphWriter(conn, ws, None, "", ""), [], []
    for part in _parts(left):
        rows = conn.execute(sa.select(T.links).where(
            k.link_type_id.in_(list(links)), k.target_id.in_(part), k.status.not_in(("removed", "merged"))).order_by(k.id)).all()
        said: dict[tuple[str, str, str], str] = {}  # also what somebody changed since, as that leaves the link where it was
        for some in _parts({x.source_id for x in rows}):
            for r in conn.execute(sa.select(A.record_id, A.source_column, A.property, A.value).where(
                    A.object_id.in_(some), A.record_id.is_not(None), A.file_id.is_not(None))):
                said[r.record_id, r.source_column, r.property] = (normalize_key(r.value) or "")[:300]
        for lt in links.values():
            prop, mine = property_of(lt.via_property) or "", [x for x in rows if x.link_type_id == lt.id]
            named = {(x.id, i): key for x in mine for i, e in enumerate(x.evidence or [])
                     if e.get("file_id") and (key := said.get((e.get("record_id"), e.get("column"), prop)))}
            owner = dict(_called(conn, lt.target_type_id, set(named.values())))
            for x in mine:
                goes = {i: to for i in range(len(x.evidence or [])) if (to := owner.get(named.get((x.id, i), ""), x.target_id)) in back and to != x.target_id}
                if not goes:
                    continue
                for i, to in goes.items():
                    w.link(lt.id, x.source_id, to, {**x.evidence[i], "dated": True})
                    if x.status == "cut":
                        cut.append((lt.id, x.source_id, to))
                kept = [e for i, e in enumerate(x.evidence or []) if i not in goes]
                emptied.append({"id": x.id, "evidence": kept, "updated_at": T.now(), "status": x.status if kept or x.status == "cut" else "removed"})
    if emptied:
        link_history.changing_ids(conn, [x["id"] for x in emptied])
        bulk.update(conn, T.links, emptied)
        w.flush()
        for lid, source, to in cut:  # a person said that it does not belong there, and nobody took that back
            conn.execute(T.links.update().where(k.link_type_id == lid, k.source_id == source, k.target_id == to, k.status.in_(("active", "dormant"))).values(status="cut"))
    tie(conn, ws, touched=back)  # one that named the other while they were one had no link, as it would have led to itself
    for c in apart:  # a link by another value than the key was made anew just now, and what a person cut stays cut there too
        rows_of = {(e["record_id"], e.get("column")) for e in c.evidence or [] if e.get("file_id") and e.get("record_id")}
        for x in conn.execute(sa.select(k.id, k.evidence).where(k.link_type_id == c.link_type_id, k.source_id == c.source_id,
                                                                k.target_id.in_(list(back)), k.status.in_(("active", "dormant", "ended")))).all():
            if rows_of & {(e.get("record_id"), e.get("column")) for e in x.evidence or []}:
                conn.execute(T.links.update().where(k.id == x.id).values(status="cut"))


def taken_back(conn: Connection, link_id: str) -> bool:
    """Forget the links that values alone made. False, and nothing is forgotten, where a person had a hand in one of them."""
    k = T.links.c
    for x in conn.execute(sa.select(k.status, k.evidence).where(k.link_type_id == link_id)):
        if x.status == "cut" or any(not e.get("file_id") for e in x.evidence or []):
            return False
    conn.execute(T.links.delete().where(k.link_type_id == link_id))
    conn.execute(T.link_states.delete().where(T.link_states.c.link_type_id == link_id))
    return True


# --------------------------------------------------------------------------- finding them
def _telling(key: str) -> bool:
    """Whether two records that share this value are likely to mean the same by it. 1, 2 and 3 are in every file."""
    return len(key) >= 3 and bool(re.search(r"[^\W\d_]", key)) or len(re.sub(r"\D", "", key)) >= 5


def _only_one_has(key: str) -> bool:
    """Whether a value looks like one that is given to one party or thing, such as a GSTIN, a PAN, a phone number or an e-mail
    address. A postcode or a year is not, although each may be there once in a short list."""
    return len(key) < 300 and (len(key) >= 6 and ("@" in key or bool(re.search(r"\d", key)) and bool(re.search(r"[^\W\d_]", key))) or len(re.sub(r"\D", "", key)) >= 8)


def suggestions(conn: Connection, ws: str) -> list[dict]:
    """Properties whose values are what identifies the records of another type, the surest first."""
    view = View.load(conn, ws)  # what not everybody may see is not looked at, as a link would show it
    types = {t.id: t for t in conn.execute(sa.select(T.object_types).where(OT.workspace_id == ws, OT.status != "rejected")) if t.id not in view.closed}
    keyed = {i: t for i, t in types.items() if t.key_property}
    there = conn.execute(sa.select(L.name, L.source_type_id, L.target_type_id, L.via_property, L.status).where(L.workspace_id == ws)).all()
    have = {(x.source_type_id, x.target_type_id, p) for x in there if (p := property_of(x.via_property))}
    found, values, marks, dated = [], {}, defaultdict(list), V.in_use(conn, ws)
    for t in types.values():
        if t.origin in FIXED:
            continue
        names = [p["name"] for p in t.properties if len(p["name"]) <= LONGEST and plain(p.get("type")) and p.get("type") not in ("date", "datetime", "decimal") and not view.hides(t.id, p["name"])]
        held: dict[str, dict[str, str]] = {n: {} for n in names}
        times: dict[str, set[tuple[str, str]]] = {n: set() for n in names}
        some = set(conn.execute(sa.select(OB.id).where(OB.object_type_id == t.id, OB.status == "active").order_by(OB.id).limit(LOOKED_AT)).scalars())
        for part in _parts(some):  # what files say, as only that is linked
            rows = conn.execute(sa.select(A.id, A.property, A.value, A.object_id, A.original_object_id, A.record_id).where(
                A.object_id.in_(part), A.property.in_(names), A.active.is_(True), A.file_id.is_not(None)).order_by(A.object_id, A.id)).all()
            holds = _today(conn, list(rows), dated)
            for r in rows:
                if r.id in holds and (key := normalize_key(r.value)):
                    held[r.property].setdefault(key[:300], str(r.value))
                    times[r.property].add((key[:300], r.object_id))
        values[t.id] = held
        for n, keys in held.items():  # what may say which record it is, without being the key
            if n != t.key_property and len(keys) >= 2 and len(keys) >= MOSTLY * len(times[n]) and sum(map(_only_one_has, keys)) >= MOSTLY * len(keys):
                marks[t.id].append(n)
        named: dict[str, set[str]] = defaultdict(set)  # a key -> the types with such a record
        for part in _parts({k for keys in held.values() for k in keys}):
            for tid, key in conn.execute(sa.select(OB.object_type_id, OB.key_value).where(
                    OB.workspace_id == ws, OB.object_type_id.in_(list(keyed)), OB.status == "active", OB.key_value.in_(part))):
                named[key].add(tid)
        for n, keys in held.items():
            for tid in {x for k in keys for x in named.get(k, ())}:
                goal = keyed[tid]
                if (t.id, tid, n) in have or tid == t.id and n == t.key_property:
                    continue
                alike = bool(set(tokens(n)) & {*tokens(goal.name), *tokens(goal.key_property)} - {"no", "id", "number", "code", "name"})
                hits = [k for k in keys if tid in named.get(k, ()) and (alike or _telling(k))]
                if len(hits) >= 2 and len(hits) >= ENOUGH * len(keys):
                    found.append({"source_type_id": t.id, "source": t.name, "property": n, "target_type_id": tid, "target": goal.name,
                                  "key": goal.key_property, "target_property": None, "found": len(hits), "looked_at": len(keys), "examples": [keys[k] for k in sorted(hits)[:3]]})
    found += _by_marks(conn, dated, types, values, marks, {(x.source_type_id, x.target_type_id) for x in there if x.status != "rejected"}
                       | {(f["source_type_id"], f["target_type_id"]) for f in found})
    # Two keys that are the same number are found from both sides. The link goes from the one of which more is there.
    both = {(f["source_type_id"], f["property"], f["target_type_id"], f["key"]): f for f in found}
    out = []
    for f in found:
        back = both.get((f["target_type_id"], f["key"], f["source_type_id"], f["property"]))
        mine, other = (f["found"] / f["looked_at"], f["source"]), (back["found"] / back["looked_at"], back["source"]) if back else (-1.0, "")
        if (f["target_type_id"], f["source_type_id"], f["key"]) in have and types[f["source_type_id"]].key_property == f["property"] \
                and f["target_property"] is None or mine < other:
            continue
        out.append(f)
    out.sort(key=lambda f: (-f["found"] / f["looked_at"], -f["found"], f["source"], f["property"], f["target"]))
    taken = {(x.source_type_id, x.target_type_id, x.name.casefold()) for x in there}
    for f in out[:SHOWN]:
        name = f"{f['source']} → {f['target']}"
        if (f["source_type_id"], f["target_type_id"], name.casefold()) in taken:
            name += f" by {f['property']}"
        taken.add((f["source_type_id"], f["target_type_id"], name.casefold()))
        f["name"] = name[:100]
    return out[:SHOWN]


def _by_marks(conn: Connection, dated: bool, types: dict[str, Any], values: dict[str, dict[str, dict[str, str]]], marks: dict[str, list[str]],
              linked: set[tuple[str, str]]) -> list[dict]:
    """The same for values that are not the key of the other type, but that only one of its records has. Kinds of records that are
    linked already need no second way."""
    best: dict[tuple[str, str], dict] = {}
    asked = {k for held in values.values() for keys in held.values() for k in keys if _only_one_has(k)}
    for tid, names in marks.items():
        has: dict[str, dict[str, set[str]]] = {n: defaultdict(set) for n in names}
        rows = [r for r in conn.execute(sa.select(A.id, A.property, A.value, A.object_id, A.original_object_id, A.record_id).join(
            T.objects, OB.id == A.object_id).where(OB.object_type_id == tid, OB.status == "active", A.property.in_(names), A.active.is_(True),
                                                   A.file_id.is_not(None))) if normalize_key(r.value) in asked]  # of all records, what somebody else has
        holds = _today(conn, rows, dated)
        for r in rows:
            if r.id in holds:
                has[r.property][normalize_key(r.value) or ""].add(r.object_id)
        for sid, held in values.items():
            if sid == tid or {(sid, tid), (tid, sid)} & linked:
                continue
            for n, keys in held.items():
                for q in names:
                    hits = [k for k in keys if len(has[q].get(k, ())) == 1 and _only_one_has(k)]
                    if len(hits) >= 2 and len(hits) >= ENOUGH * len(keys) and len(hits) > best.get((sid, tid), {"found": 0})["found"]:
                        best[sid, tid] = {"source_type_id": sid, "source": types[sid].name, "property": n, "target_type_id": tid, "target": types[tid].name, "key": q,
                                          "target_property": q, "found": len(hits), "looked_at": len(keys), "examples": [keys[k] for k in sorted(hits)[:3]]}
    return list(best.values())
