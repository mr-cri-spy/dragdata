"""The objects and links of some types as DataGram knew them at an earlier moment.

Everything is read once, then answered for as many moments as needed, which is what a trend asks for.
The past is worked out from what is already stored: each object's versions, the merges and their undos,
and when objects and links appeared or went away. No daily copies are kept.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from .renames import as_named

MAX_STATES = 100_000


class TooMuchHistory(ValueError):
    pass


@dataclass(frozen=True)
class State:
    """One object as it was. It has the fields of a stored object that measures and node views read."""
    id: str
    object_type_id: str
    key_value: str
    title: str
    properties: dict
    is_stub: bool
    source_count: int
    conflicts: list = field(default_factory=list)
    status: str = "active"


@dataclass(frozen=True)
class _Life:
    type_id: str
    born: datetime
    gone: datetime | None                             # when it was retired, if it still is
    merged: list[tuple[datetime, datetime | None]]    # while it was part of another object
    states: list[tuple[datetime, State | None]]       # oldest first; None while no source held it
    described: datetime | None = None                 # until then it was only referred to


def end_of(day: date) -> datetime:
    return datetime.combine(day, time.max, UTC)


class Past:
    def __init__(self, conn: Connection, ws: str, type_ids: list[str], link_type_ids: set[str] | None = None, others: Collection[str] = ()):
        """``others`` are types to know the records of besides, which a function in code searches."""
        self.conn, self.ws = conn, ws
        self.types = G._type_map(conn, ws)
        ltypes = G._link_type_map(conn, ws)
        ends = {ltypes[i][k] for i in link_type_ids or () for k in ("source_type_id", "target_type_id")}
        o, v = T.objects.c, T.object_versions.c
        about = [o.workspace_id == ws, o.object_type_id.in_({*type_ids, *ends, *others})]
        joined = T.object_versions.join(T.objects, o.id == v.object_id)
        size = sum(conn.execute(sa.select(sa.func.count()).select_from(f).where(*about)).scalar() or 0
                   for f in (T.objects, joined))
        if size > MAX_STATES:
            raise TooMuchHistory(f"There are {size:,} past values to read, and the limit is {MAX_STATES:,}")
        merged: dict[str, list] = defaultdict(list)
        for m in conn.execute(sa.select(T.merges.c.merged_id, T.merges.c.created_at, T.merges.c.undone_at)
                              .where(T.merges.c.workspace_id == ws)):
            merged[m.merged_id].append((T.aware(m.created_at), T.aware(m.undone_at) if m.undone_at else None))
        versions: dict[str, list] = defaultdict(list)
        for r in conn.execute(sa.select(v.object_id, v.created_at, v.properties, v.changed, v.reason).select_from(joined)
                              .where(*about).order_by(v.object_id, v.version)):
            versions[r.object_id].append(r)
        k = T.object_described.c
        self.described = {i: T.aware(x) for i, x in conn.execute(sa.select(k.object_id, sa.func.min(k.since))
                          .select_from(T.object_described.join(T.objects, o.id == k.object_id)).where(*about).group_by(k.object_id))}
        self.renames: dict[tuple[str, str], datetime] = {}
        self.lives = {r.id: self._life(r, versions.get(r.id, []), merged.get(r.id, [])) for r in conn.execute(
            sa.select(T.objects).where(*about).order_by(o.title, o.id))}
        self.wanted = set(type_ids)
        k = T.links.c
        self.links = conn.execute(sa.select(k.id, k.link_type_id, k.source_id, k.target_id, k.status, k.created_at,
                                            k.updated_at).where(k.workspace_id == ws, k.link_type_id.in_(link_type_ids))
                                  ).all() if link_type_ids else []

    def _life(self, o: sa.Row, versions: list, merged: list) -> _Life:
        now = State(o.id, o.object_type_id, o.key_value, o.title, o.properties or {}, bool(o.is_stub), o.source_count)
        states: list[tuple[datetime, State | None]] = []
        known = self.types.get(o.object_type_id, {}).get("properties") or []

        def named(props: dict, at: datetime) -> dict:
            now_called = as_named(known, at)
            return {now_called.get(k, k): x for k, x in props.items()} if now_called else props
        if versions:
            # Before its first version it had what that version replaced.
            first = versions[0]
            before = {k: x for k, x in first.properties.items() if k not in first.changed}
            before.update({k: c["from"] for k, c in first.changed.items() if c.get("from") is not None})
            states.append((T.aware(o.created_at), self._then(now, named(before, T.aware(o.created_at)))))
            for r in versions:
                if r.reason.startswith("mapping corrected: "):
                    for k, c in named(r.changed, T.aware(r.created_at)).items():
                        if c.get("from") is None:
                            self.renames[(o.object_type_id, k)] = max(
                                T.aware(r.created_at), self.renames.get((o.object_type_id, k), T.aware(r.created_at)))
            states += [(T.aware(r.created_at), self._then(now, named(r.properties, T.aware(r.created_at))) if r.properties else None)
                       for r in versions]
            if states[-1][1] and states[-1][1].properties == now.properties:
                states[-1] = (states[-1][0], now)
        else:
            states.append((T.aware(o.created_at), now))
        return _Life(o.object_type_id, T.aware(o.created_at), T.aware(o.updated_at) if o.status in ("retired", "deleted") else None, merged, states,
                     self.described.get(o.id))

    def _then(self, now: State, props: dict) -> State:
        named = props.get(self.types.get(now.object_type_id, {}).get("title_property")) or props.get("name")
        return replace(now, properties=props, title=str(named or now.title))

    @property
    def first_day(self) -> date | None:
        born = [x.born for x in self.lives.values() if x.type_id in self.wanted]
        return min(born).date() if born else None

    def _at(self, life: _Life | None, at: datetime) -> State | None:
        if life is None or life.born > at or (life.gone and life.gone <= at) or any(
                a <= at and (b is None or b > at) for a, b in life.merged):
            return None
        s = next((s for when, s in reversed(life.states) if when <= at), None)
        return replace(s, is_stub=True) if s and life.described and life.described > at else s

    def objects(self, at: datetime) -> Iterator[State]:
        for life in self.lives.values():
            s = self._at(life, at)
            if s and s.object_type_id in self.wanted:
                yield s

    def every(self, type_id: str, at: datetime) -> Iterator[State]:
        """All that was there of one type."""
        return (s for x in self.lives.values() if x.type_id == type_id and (s := self._at(x, at)))

    def degree(self, at: datetime) -> dict[tuple[str, str], Counter]:
        """How many links of each type left ("out") and reached ("in") every object, of those between objects that were there."""
        out: dict[tuple[str, str], Counter] = defaultdict(Counter)
        for lt, s, t in self._linked(at):
            out[lt, "out"][s] += 1
            out[lt, "in"][t] += 1
        return out

    def pairs(self, at: datetime, link_type_id: str) -> set[tuple[str, str]]:
        """The source and target of every link of one type that was there."""
        return {(s, t) for lt, s, t in self._linked(at, link_type_id)}

    def state(self, object_id: str, at: datetime) -> State | None:
        return self._at(self.lives.get(object_id), at)

    def _linked(self, at: datetime, only: str | None = None) -> Iterator[tuple[str, str, str]]:
        """Type, source and target of each link between objects that were there."""
        if not self.links:
            return
        moved = G._links_as_of(self.conn, self.ws, at)
        for lk in self.links:
            if only and lk.link_type_id != only:
                continue
            if T.aware(lk.created_at) > at or (lk.status in ("removed", "cut", "dormant", "ended") and T.aware(lk.updated_at) <= at):
                continue
            s, t, live = moved.get(lk.id, (lk.source_id, lk.target_id, lk.status != "merged"))
            if live and self._at(self.lives.get(s), at) and self._at(self.lives.get(t), at):
                yield lk.link_type_id, s, t

    def renamed_on(self, props: set[tuple[str, str]]) -> tuple[str, datetime] | None:
        """The latest moment one of these (type, property) pairs got its name. Earlier values have another name."""
        found = [(p, when) for (t, p), when in self.renames.items() if (t, p) in props]
        return max(found, key=lambda f: f[1], default=None)
