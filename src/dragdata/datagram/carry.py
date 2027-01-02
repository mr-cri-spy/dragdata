"""When a newer version of a file replaces an older one, the rows that say the same are moved to it, not read again.

Most rows of a daily export are those of the day before. Reading them again would take minutes and store everything they
say once more. So a row that did not change keeps its record and its values, with the day they were first read. Only the
file, the row number and the place in the file become those of the new version. Changed, new and missing rows go the
ordinary way. The graph is the same as after reading everything again.

This is only done when nothing else could have changed what a row means: the same columns, read as the same kinds and
mapped to the same properties, and a key that is different for every row. A row that takes part in a disagreement is read
again too, since the newest value wins there.

**Where few rows changed, the others are not even moved.** Giving 20,000 rows another file writes them all again, with every
value, however little changed. So for a file that a source pulled, the new version takes over the id of the one before it, and
the old version gets the new id, with the few rows that are only true of it. What is stored in the end says the same. An
uploaded file always keeps the id that whoever uploaded it was given.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import EXTRACTION_VERSION, bulk
from . import db as T
from .discovery import TablePlan
from .extract import Table
from .profiling import normalize_key

R, A = T.records.c, T.assertions.c
PULLED = "pull"  # the kind of a load whose file nobody has the id of yet
FEW = 4  # the old version steps aside if at most one row in so many is written


@dataclass
class Carried:
    """Which rows are there already, and under which ids the two versions go on."""
    same: set[int] = field(default_factory=set)  # the positions of rows that did not change
    file_id: str = ""  # of the new version, and its table
    dataset_id: str = ""
    old_id: str = ""  # of the version that steps back
    stayed: bool = False


def how_read(profile: dict[str, dict]) -> dict[str, tuple]:
    return {c: (p.get("type"), p.get("mark"), p.get("day_month") == "month") for c, p in profile.items()}


def _same_reading(conn: Connection, old_file: Any, dataset: Any, table: Table, profile: dict[str, dict], mapped: set[tuple]) -> bool:
    if old_file is None or old_file.extraction_version != EXTRACTION_VERSION:
        return False
    if how_read(dataset.profile or {}) != how_read(profile) or [c["name"] for c in dataset.columns] != table.columns:
        return False
    if conn.execute(sa.select(T.value_periods.c.record_id).where(T.value_periods.c.file_id == old_file.id).limit(1)).first():
        return False
    m = T.mappings.c
    before = {tuple(r) for r in conn.execute(sa.select(
        m.source_column, m.kind, m.object_type_id, m.property_name, m.link_type_id, m.transform).where(m.dataset_id == dataset.id))}
    return before == mapped


def unchanged(conn: Connection, old_id: str, table: Table, plan: TablePlan, profile: dict[str, dict], keys: list[str | None],
              mapped: set[tuple], job_id: str, file_id: str, filename: str, dataset_id: str, jsonable) -> Carried:
    """Make the records of rows that did not change those of the new version."""
    none = Carried(set(), file_id, dataset_id, old_id)
    found = conn.execute(sa.select(T.datasets).where(T.datasets.c.file_id == old_id)).all()
    old_file = conn.execute(sa.select(T.files).where(T.files.c.id == old_id)).first()
    if not plan.key_column or plan.period or table.as_on or len(found) != 1 or not _same_reading(conn, old_file, found[0], table, profile, mapped):
        return none
    times = Counter(keys)
    at = {k: i for i, k in enumerate(keys) if k and times[k] == 1}
    move: list[dict] = []
    seen: Counter[str | None] = Counter()
    rows = conn.execute(sa.select(R.id, R.data, R.object_id, R.row_number, R.location).where(R.file_id == old_id).execution_options(yield_per=1000))
    kept: dict[str, tuple[int, str]] = {}
    had: dict[str, tuple[str | None, bool]] = {}  # each record -> its object, and whether it stands where it stood
    for r in rows:
        had[r.id] = r.object_id, False
        k = normalize_key(r.data.get(plan.key_column))
        seen[k] += 1
        i = at.get(k) if k else None
        if i is not None and r.object_id and jsonable(table.rows[i]) == r.data:
            kept[k or ""] = (i, r.id)
            had[r.id] = r.object_id, r.row_number == i + 1 and r.location == jsonable({"file": filename, **table.locations[i]})
    disputed, against = _disputed(conn, old_id), _against_each_other(table, plan, keys)
    kept = {k: v for k, v in kept.items() if seen[k] == 1 and v[1] not in disputed and v[0] not in against}
    if len(kept) * 2 < len(keys):  # most rows are written anyway
        return none
    same = {i for i, _ in kept.values()}
    staying = {rid for _, rid in kept.values()}
    left = {rid: o for rid, (o, _) in had.items() if rid not in staying}
    shifted = {rid: (i, had[rid][0]) for i, rid in kept.values() if not had[rid][1]}
    if (len(left) + len(shifted) + len(keys) - len(kept)) * FEW <= len(keys) and _pulled(conn, job_id, old_id):
        _change_places(conn, old_id, found[0].id, file_id, dataset_id, job_id)
        _leave(conn, left, old_id, file_id, dataset_id)
        _shift(conn, {rid: (i, jsonable({"file": filename, **table.locations[i]}), o) for rid, (i, o) in shifted.items()})
        return Carried(same, old_id, found[0].id, file_id, stayed=True)
    for i, rid in kept.values():
        move.append({"id": rid, "file_id": file_id, "dataset_id": dataset_id, "row_number": i + 1, "job_id": job_id,
                     "location": jsonable({"file": filename, **table.locations[i]})})
    bulk.update(conn, T.records, move)
    # PostgreSQL has no statistics yet on rows moved a moment ago. It would expect none and compare each with every value.
    postgres = conn.dialect.name == "postgresql"
    if postgres:
        conn.exec_driver_sql("SET LOCAL enable_nestloop = off")
    conn.execute(T.assertions.update().where(A.file_id == old_id, A.record_id == R.id, R.file_id == file_id)
                 .values(file_id=file_id, location=R.location))
    if postgres:
        conn.exec_driver_sql("SET LOCAL enable_nestloop = on")
    _move_links(conn, old_id, {m["id"]: m["location"] for m in move}, file_id)
    return Carried(same, file_id, dataset_id, old_id)


# --------------------------------------------------------------------------- the new version under the old id
def _pulled(conn: Connection, job_id: str, old_id: str) -> bool:
    """Whether both versions were pulled, as whoever uploaded a file knows it by its id, and neither was made from other
    tables, which know each other by their file."""
    j, m = T.jobs.c, T.made_files.c
    return conn.execute(sa.select(j.kind).where(j.id == job_id)).scalar() == PULLED \
        and conn.execute(sa.select(j.id).where(j.file_id == old_id, j.kind == PULLED)).first() is not None \
        and conn.execute(sa.select(m.file_id).where(m.file_id == old_id)).first() is None


def _swap(conn: Connection, table: sa.Table, a: str, b: str, but: Iterable[str] = ()) -> None:
    """Two rows change everything but their ids."""
    was = {r["id"]: dict(r) for r in conn.execute(sa.select(table).where(table.c.id.in_([a, b]))).mappings()}
    for mine, other in ((a, b), (b, a)):
        conn.execute(table.update().where(table.c.id == mine).values({k: v for k, v in was[other].items() if k not in ("id", *but)}))


def _change_places(conn: Connection, old: str, old_table: str, new: str, new_table: str, job_id: str) -> None:
    """From here on ``old`` is the id of the new version, and ``new`` that of the version before it."""
    f, d, m, v, j, e = T.files, T.datasets, T.mappings, T.schema_versions, T.jobs, T.job_events
    conn.execute(j.update().where(j.c.file_id == old).values(file_id=new))
    # The pull notes its file after the load was asked for. It asks this row for the id, so this comes before its notes.
    conn.execute(j.update().where(j.c.id == job_id).values(file_id=old))
    conn.execute(e.update().where(e.c.file_id == old).values(file_id=new))
    conn.execute(e.update().where(e.c.job_id == job_id, e.c.file_id == new).values(file_id=old))
    _swap(conn, f, old, new, but=["supersedes"])
    before = conn.execute(sa.select(f.c.supersedes).where(f.c.id == old)).scalar()
    conn.execute(f.update().where(f.c.id == new).values(supersedes=before))
    conn.execute(f.update().where(f.c.id == old).values(supersedes=new))
    conn.execute(f.update().where(f.c.duplicate_of == old).values(duplicate_of=new))
    _swap(conn, d, old_table, new_table, but=["file_id"])
    for t in (m, v):
        conn.execute(t.update().where(t.c.dataset_id.in_([old_table, new_table])).values(
            dataset_id=sa.case((t.c.dataset_id == old_table, new_table), else_=old_table)))
    conn.execute(v.update().where(v.c.file_id.in_([old, new])).values(file_id=sa.case((v.c.file_id == old, new), else_=old)))
    for t in (T.source_runs, T.source_readings):
        conn.execute(t.update().where(t.c.file_id.in_([old, new])).values(file_id=sa.case((t.c.file_id == old, new), else_=old)))


def _in_parts(ids: Iterable[str]) -> Iterator[list[str]]:
    listed = sorted(ids)
    for i in range(0, len(listed), 500):
        yield listed[i:i + 500]


def _leave(conn: Connection, left: dict[str, str | None], old: str, new: str, new_table: str) -> None:
    """The rows that are only true of the old version go with it to its new id."""
    for part in _in_parts(left):
        conn.execute(T.records.update().where(R.id.in_(part)).values(file_id=new, dataset_id=new_table))
        conn.execute(T.assertions.update().where(A.record_id.in_(part)).values(file_id=new))
    _say_anew(conn, {o for o in left.values() if o}, lambda e: {**e, "file_id": new} if e.get("record_id") in left else e, T.link_states)


def _shift(conn: Connection, moved: dict[str, tuple[int, dict, str | None]]) -> None:
    """Rows that say the same, in another place of the file."""
    bulk.update(conn, T.records, [{"id": rid, "row_number": i + 1, "location": at} for rid, (i, at, _) in moved.items()])
    for part in _in_parts(moved):
        conn.execute(T.assertions.update().where(A.record_id.in_(part), A.record_id == R.id).values(location=R.location))
    _say_anew(conn, {o for _, _, o in moved.values() if o},
              lambda e: {**e, "location": moved[e["record_id"]][1]} if e.get("record_id") in moved else e)


def _say_anew(conn: Connection, objects: set[str], change: Any, *also: sa.Table) -> None:
    """Change what stands behind the links from these objects."""
    for t in (T.links, *also):
        for part in _in_parts(objects):
            found = [(x.id, x.evidence, [change(e) for e in x.evidence]) for x in conn.execute(
                sa.select(t.c.id, t.c.evidence).where(t.c.source_id.in_(part))) if x.evidence]
            bulk.update(conn, t, [{"id": i, "evidence": now} for i, was, now in found if now != was])


def _against_each_other(table: Table, plan: TablePlan, keys: list[str | None]) -> set[int]:
    """Rows of the new version that say different things about one linked object, such as two names for a customer."""
    links = [(m.concept, m.column, m.property_name) for m in plan.mappings if m.kind == "link"]
    about: dict[str | None, list[tuple[str, str]]] = {c: [] for _, c, _ in links}  # by the column that links
    for m in plan.mappings:
        if m.kind == "linked_property" and m.through in about:
            about[m.through].append((m.column, m.property_name))
    itself = [(m.column, m.property_name) for m in plan.mappings if m.kind in ("key", "property")] if plan.concept in {c for c, _, _ in links} else []
    said: dict[tuple, Any] = {}
    by: dict[tuple, list[int]] = defaultdict(list)
    bad: set[tuple] = set()
    for i, row in enumerate(table.rows):
        linked: dict[str, list[tuple[str, str, str, Any]]] = {}
        for concept, column, name in links:
            if key := normalize_key(row.get(column)):
                linked[column] = [(concept, key, name, row.get(column)), *((concept, key, p, row.get(c)) for c, p in about[column])]
        if itself and (own := keys[i]):
            linked[""] = [(plan.concept, own, name, row.get(column)) for column, name in itself]
        for says in linked.values():
            for *what, value in says:
                if value is None or value == "":
                    continue
                at = tuple(what)
                by[at].append(i)
                if said.setdefault(at, value) != value:
                    bad.add(at)
    return {i for at in bad for i in by[at]}


def _disputed(conn: Connection, file_id: str) -> set[str]:
    """Records with a value that another active one contradicts, or that a person set aside."""
    value, own = sa.cast(A.value, sa.Text), T.assertions.alias("own").c
    pairs = {tuple(p) for p in conn.execute(sa.select(A.object_id, A.property).where(
        A.active.is_(True), value != "null", A.object_id.in_(sa.select(own.object_id).where(own.file_id == file_id)))
        .group_by(A.object_id, A.property).having(sa.func.min(value) != sa.func.max(value)))}
    out = set(conn.execute(sa.select(A.record_id).where(A.file_id == file_id, A.active.is_(False))).scalars())
    objects = sorted({o for o, _ in pairs})
    for i in range(0, len(objects), 500):
        for rid, oid, prop in conn.execute(sa.select(A.record_id, A.object_id, A.property).where(
                A.object_id.in_(objects[i:i + 500]), A.file_id == file_id)):
            if (oid, prop) in pairs:
                out.add(rid)
    return out


def _move_links(conn: Connection, old_id: str, moved: dict[str, dict], file_id: str) -> None:
    objects = sorted(set(conn.execute(sa.select(R.object_id).where(R.file_id == file_id)).scalars()))
    for i in range(0, len(objects), 5000):
        changed = []
        for n in range(i, min(i + 5000, len(objects)), 500):
            for lk in conn.execute(sa.select(T.links.c.id, T.links.c.evidence).where(T.links.c.source_id.in_(objects[n:n + 500]))):
                evidence = [{**e, "file_id": file_id, "location": moved[e["record_id"]]} if e.get("file_id") == old_id
                            and e.get("record_id") in moved else e for e in lk.evidence]
                if evidence != lk.evidence:
                    changed.append({"id": lk.id, "evidence": evidence})
        bulk.update(conn, T.links, changed)
