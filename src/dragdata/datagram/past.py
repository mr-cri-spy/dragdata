"""The objects and links of some types as DataGram knew them at an earlier moment.

Everything is read once, then answered for as many moments as needed, which is what a trend asks for.
The past is worked out from what is already stored: each object's versions, the merges and their undos,
and when objects and links appeared or went away. No daily copies are kept.
"""
from __future__ import annotations

import secrets
from collections import Counter, defaultdict
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from typing import Any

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


def can_be_quick(conn: Connection, ws: str, type_ids: Collection[str]) -> bool:
    """Not on SQLite, which is for small workspaces, and not when a property got another name: older values are under the old one."""
    types = G._type_map(conn, ws)
    long_ago = datetime.min.replace(tzinfo=UTC)
    return conn.dialect.name == "postgresql" and not any(as_named((types.get(t) or {}).get("properties") or [], long_ago) for t in type_ids)


def _changed(conn: Connection, about: list[Any]) -> sa.Table:
    """The ids of the objects that were once something else than they are now, in a table that is gone when the connection is
    done. Most objects have one version, from the load that made them, and count as never changed."""
    o, v = T.objects.c, T.object_versions.c
    text = sa.cast(v.properties, sa.Text)

    def day(x: Any) -> Any:
        return sa.cast(sa.func.timezone("UTC", x), sa.Date)
    t = sa.Table(f"changed_{secrets.token_hex(6)}", sa.MetaData(), sa.Column("id", sa.Text, primary_key=True), prefixes=["TEMPORARY"], postgresql_on_commit="DROP")
    t.create(conn)
    one = sa.select(o.id).join(T.object_versions, v.object_id == o.id).where(*about, sa.or_(
        text != sa.cast(o.properties, sa.Text), text == "{}", v.reason.like("mapping corrected: %"), day(v.created_at) != day(o.created_at)))
    many = sa.select(o.id).join(T.object_versions, v.object_id == o.id).where(*about).group_by(o.id).having(sa.func.count() > 1)
    others = [sa.select(o.id).where(*about, o.id.in_(sa.select(x))) for x in (T.merges.c.merged_id, T.object_described.c.object_id)]
    conn.execute(t.insert().from_select(["id"], sa.union(one, many, *others)))
    conn.exec_driver_sql(f"ANALYZE {t.name}")
    return t


class Past:
    def __init__(self, conn: Connection, ws: str, type_ids: list[str], link_type_ids: set[str] | None = None, others: Collection[str] = (), quick: bool = False):
        """``others`` are types to know the records of besides, which a function in code searches. With ``quick`` only the
        objects that changed are read, which is enough for a metric over the values of one type: the database finds the rest,
        which are as they always were, with ``unchanged``. ``objects`` then has only those that changed."""
        self.conn, self.ws = conn, ws
        self.types = G._type_map(conn, ws)
        ltypes = G._link_type_map(conn, ws)
        ends = {ltypes[i][k] for i in link_type_ids or () for k in ("source_type_id", "target_type_id")}
        o, v = T.objects.c, T.object_versions.c
        about = [o.workspace_id == ws, o.object_type_id.in_({*type_ids, *ends, *others})]
        self.changed = _changed(conn, about) if quick else None
        self.asked: list[date] = []  # the days that a trend is about, so that the database can find them all at once
        self.unchanged_on: tuple[list[date], list[Any]] | None = None
        self._first: datetime | None = None
        self._never_changed = 0
        if self.changed is not None:
            self._first, self._never_changed = conn.execute(sa.select(sa.func.min(o.created_at), sa.func.count()).where(*about)).one()
            about.append(sa.exists().where(self.changed.c.id == o.id))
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
        self._never_changed = max(0, self._never_changed - len(self.lives))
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
        if self._first is not None:
            return T.aware(self._first).date()
        born = [x.born for x in self.lives.values() if x.type_id in self.wanted]
        return min(born).date() if born else None

    def _at(self, life: _Life | None, at: datetime) -> State | None:
        if life is None or life.born > at or (life.gone and life.gone <= at) or any(
                a <= at and (b is None or b > at) for a, b in life.merged):
            return None
        s = next((s for when, s in reversed(life.states) if when <= at), None)
        return replace(s, is_stub=True) if s and life.described and life.described > at else s

    @property
    def never_changed(self) -> int:
        """How many objects are left to ``unchanged``."""
        return self._never_changed

    def unchanged(self, days: Sequence[date]) -> tuple[list[Any], Any, Any]:
        """The objects that are not in ``objects``, as conditions for the database, with the first of these days on which each was
        there and the first after it on which it was not, by their places in ``days``."""
        assert self.changed is not None
        o, n = T.objects.c, len(days)
        ended = o.status.in_(("retired", "deleted"))
        since = sa.case(*((o.created_at <= end_of(d), sa.literal_column(str(i))) for i, d in enumerate(days)), else_=sa.literal_column(str(n)))
        until = sa.case(*((sa.and_(ended, o.updated_at <= end_of(d)), sa.literal_column(str(i))) for i, d in enumerate(days)), else_=sa.literal_column(str(n)))
        return [o.created_at <= end_of(days[-1]), since < until, sa.not_(sa.exists().where(self.changed.c.id == o.id))], since, until

    def in_order(self, at: datetime, worth: Any | None, first: int | None) -> Iterator[State]:
        """Every object that was there, changed or not, sorted as they are today. ``worth`` leaves out those that never changed
        and surely do not count, and ``first`` ends it after so many."""
        assert self.changed is not None
        o = T.objects.c
        never = sa.and_(sa.not_(sa.exists().where(self.changed.c.id == o.id)), *([worth] if worth is not None else []))
        for r in self.conn.execute(sa.select(o.id, o.object_type_id, o.key_value, o.title, o.properties, o.is_stub, o.source_count, o.status, o.created_at, o.updated_at).where(
                o.workspace_id == self.ws, o.object_type_id.in_(self.wanted), o.created_at <= at, sa.or_(never, sa.exists().where(self.changed.c.id == o.id))).order_by(o.title, o.id).limit(first)):
            if r.id in self.lives:
                s = self.state(r.id, at)
            else:
                gone = r.status in ("retired", "deleted") and T.aware(r.updated_at) <= at
                s = None if gone else State(r.id, r.object_type_id, r.key_value, r.title, r.properties or {}, bool(r.is_stub), r.source_count)
            if s:
                yield s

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
