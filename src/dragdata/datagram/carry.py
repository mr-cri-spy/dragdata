"""When a newer version of a file replaces an older one, the rows that say the same are moved to it, not read again.

Most rows of a daily export are those of the day before. Reading them again would take minutes and store everything they
say once more. So a row that did not change keeps its record and its values, with the day they were first read. Only the
file, the row number and the place in the file become those of the new version. Changed, new and missing rows go the
ordinary way. The graph is the same as after reading everything again.

This is only done when nothing else could have changed what a row means: the same columns, read as the same kinds and
mapped to the same properties, and a key that is different for every row. A row that takes part in a disagreement is read
again too, since the newest value wins there.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import EXTRACTION_VERSION, bulk
from . import db as T
from .discovery import TablePlan
from .extract import Table
from .profiling import normalize_key

R, A = T.records.c, T.assertions.c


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
              mapped: set[tuple], job_id: str, file_id: str, filename: str, dataset_id: str, jsonable) -> set[int]:
    """Move the records of rows that did not change to the new file, and return the positions of those rows."""
    found = conn.execute(sa.select(T.datasets).where(T.datasets.c.file_id == old_id)).all()
    old_file = conn.execute(sa.select(T.files).where(T.files.c.id == old_id)).first()
    if not plan.key_column or plan.period or len(found) != 1 or not _same_reading(conn, old_file, found[0], table, profile, mapped):
        return set()
    times = Counter(keys)
    at = {k: i for i, k in enumerate(keys) if k and times[k] == 1}
    move: list[dict] = []
    seen: Counter[str | None] = Counter()
    rows = conn.execute(sa.select(R.id, R.data, R.object_id).where(R.file_id == old_id).execution_options(yield_per=1000))
    kept: dict[str, tuple[int, str]] = {}
    for r in rows:
        k = normalize_key(r.data.get(plan.key_column))
        seen[k] += 1
        i = at.get(k) if k else None
        if i is not None and r.object_id and jsonable(table.rows[i]) == r.data:
            kept[k or ""] = (i, r.id)
    disputed, against = _disputed(conn, old_id), _against_each_other(table, plan, keys)
    kept = {k: v for k, v in kept.items() if seen[k] == 1 and v[1] not in disputed and v[0] not in against}
    if len(kept) * 2 < len(keys):  # most rows are written anyway
        return set()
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
    return {i for i, _ in kept.values()}


def _against_each_other(table: Table, plan: TablePlan, keys: list[str | None]) -> set[int]:
    """Rows of the new version that say different things about one linked object, such as two names for a customer."""
    links = [(m.concept, m.column, m.property_name) for m in plan.mappings if m.kind == "link"]
    about: dict[str, list[tuple[str, str]]] = {c: [] for c, _, _ in links}
    for m in plan.mappings:
        if m.kind == "linked_property" and m.concept in about:
            about[m.concept].append((m.column, m.property_name))
    itself = [(m.column, m.property_name) for m in plan.mappings if m.kind in ("key", "property")] if plan.concept in about else []
    said: dict[tuple, Any] = {}
    by: dict[tuple, list[int]] = defaultdict(list)
    bad: set[tuple] = set()
    for i, row in enumerate(table.rows):
        linked: dict[str, list[tuple[str, str, str, Any]]] = {}
        for concept, column, name in links:
            if key := normalize_key(row.get(column)):
                linked[concept] = [(concept, key, name, row.get(column))]
        for concept, says in linked.items():
            says += [(concept, says[0][1], name, row.get(column)) for column, name in about[concept]]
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
