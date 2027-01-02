"""When a value was true, as opposed to when DataGram learnt it.

A history file has several rows for one object, each with the date it starts from, such as a credit
limit per customer and "effective from". Every row's dates are kept in ``value_periods``. The graph shows
the row that is true today, and ``on_date`` answers for any other day.

On a given day the row that started last wins, among those that have started and not ended. An end date
is the last day the row is true. Dates have no time zone, and "today" is the server's date (UTC).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import db as T
from .knowledge import known_at
from .link_history import changing_ids, links_at
from .profiling import norm_name
from .row_limits import Rows
from .visibility import View

STARTS = {"validfrom", "validsince", "effectivefrom", "effectivedate", "effectivestartdate", "applicablefrom",
          "applicablesince", "witheffectfrom", "wef"}
ENDS = {"validto", "validuntil", "validtill", "validthrough", "effectiveto", "effectiveuntil", "effectivetill",
        "effectiveenddate", "applicableto", "applicabletill", "applicableuntil"}
P = T.value_periods.c


def today() -> str:
    return T.now().date().isoformat()


def date_columns(columns: list[str], profiles: dict[str, dict]) -> tuple[str, str | None] | None:
    """The columns that say from when, and until when, a row is true."""
    def first(names: set[str], kinds: tuple[str, ...]) -> str | None:
        return next((c for c in columns if norm_name(c) in names and profiles[c]["type"] in kinds), None)
    start = first(STARTS, ("date", "datetime"))
    return (start, first(ENDS, ("date", "datetime", "empty"))) if start else None


def day(value: Any) -> str | None:
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def next_change(start: str | None, end: str | None, now: str) -> str | None:
    """The next day on which this row starts or stops being true."""
    days = [d for d in (start, end and _after(end)) if d and d > now]
    return min(days, default=None)


def _after(d: str) -> str | None:
    try:
        return (date.fromisoformat(d) + timedelta(days=1)).isoformat()
    except OverflowError:  # 9999-12-31 is a common way to write "no end"
        return None


def in_use(conn: Connection, ws: str) -> bool:
    return bool(conn.execute(sa.select(P.record_id).where(P.workspace_id == ws).limit(1)).first() or conn.execute(
        sa.select(T.links.c.id).where(T.links.c.workspace_id == ws, T.links.c.status == "ended").limit(1)).first())


def standing(conn: Connection, record_ids: Iterable[str], on: str) -> dict[str, Any]:
    """For each dated record: its period row and ``state`` on that day.

    ``true``, or ``past`` or ``future``. ``nearest`` marks the row to take a name from when none is true.
    The rows of one file are one history, but each list for one day stands for itself: the stock of two godowns in two
    sheets does not take turns.
    """
    wanted, groups = set(record_ids) - {None}, set()
    sheet = T.day_sheets.c.dataset_id.label("sheet")
    dated = T.value_periods.outerjoin(T.records, T.records.c.id == P.record_id).outerjoin(
        T.day_sheets, T.day_sheets.c.dataset_id == T.records.c.dataset_id)
    for part in _parts(wanted):
        groups.update(tuple(r) for r in conn.execute(sa.select(P.file_id, P.object_id, sheet).select_from(dated).where(P.record_id.in_(part))))
    if not groups:
        return {}
    rows: dict[tuple, list] = defaultdict(list)
    for part in _parts({oid for _, oid, _ in groups}):
        for r in conn.execute(sa.select(T.value_periods, sheet).select_from(dated).where(P.object_id.in_(part))).mappings():
            rows[r["file_id"], r["object_id"], r["sheet"]].append(r)
    out = {}
    for group in groups:
        started = [r for r in rows[group] if (r["valid_from"] or "") <= on]
        valid = [r for r in started if not r["valid_to"] or r["valid_to"] >= on]
        last = max((r["valid_from"] or "" for r in valid), default=None)
        near = None if valid else max((r["valid_from"] or "" for r in started), default=None)
        if not valid and near is None:
            near = min(r["valid_from"] or "" for r in rows[group])
        for r in rows[group]:
            begins = r["valid_from"] or ""
            state = "true" if r in valid and begins == last else "past" if begins <= on else "future"
            out[r["record_id"]] = {**r, "state": state, "nearest": begins == near}
    return {k: v for k, v in out.items() if k in wanted}


def _parts(ids: Iterable[str], size: int = 500) -> list[list[str]]:
    listed = sorted(ids)
    return [listed[i:i + size] for i in range(0, len(listed), size)]


def true_rows(conn: Connection, rows: list, identity: dict[str, set[str]], on: str) -> list:
    """The assertions that hold on ``on``. A name or key also stays when every period is over."""
    at = standing(conn, {r["record_id"] for r in rows if r["record_id"]}, on)

    def holds(r: Any) -> bool:
        p = _period(r, at)
        return p is None or p["state"] == "true" or (p["nearest"] and r["property"] in identity.get(r["object_id"], ()))
    return [r for r in rows if holds(r)] if at else rows


def _period(assertion: Any, at: dict) -> Any:
    """A row's dates are about the object the row describes, not the ones it refers to."""
    p = at.get(assertion["record_id"])
    return p if p and p["object_id"] == assertion["original_object_id"] else None


def link_state(evidence: list | None, at: dict) -> str:
    """``undated`` when something without dates supports the link, else ``true`` or ``ended``."""
    states = {at[e["record_id"]]["state"] if e.get("record_id") in at else "undated" for e in evidence or [{}]}
    return "undated" if "undated" in states else "true" if "true" in states else "ended"


def records_of(links: Iterable) -> set[str]:
    return {e["record_id"] for lk in links for e in lk.evidence or [] if e.get("record_id")}


def settle_links(conn: Connection, ids: list[str]) -> None:
    """Links of these objects that are no longer, or not yet, true get the status "ended"."""
    lk = T.links.c
    found = conn.execute(sa.select(T.links).where(lk.status.in_(("active", "ended")), sa.or_(
        lk.source_id.in_(ids), lk.target_id.in_(ids)))).all()
    at = standing(conn, records_of(found), today())
    change: dict[str, list[str]] = defaultdict(list)
    for x in found:
        now = "ended" if link_state(x.evidence, at) == "ended" else "active"
        if now != x.status:
            change[now].append(x.id)
    changing_ids(conn, (*change["ended"], *change["active"]))
    alive = sa.select(T.objects.c.id).where(T.objects.c.status == "active")
    for part in _parts(change["ended"]):
        conn.execute(T.links.update().where(lk.id.in_(part)).values(status="ended", updated_at=T.now()))
    for part in _parts(change["active"]):
        conn.execute(T.links.update().where(lk.id.in_(part)).values(updated_at=T.now(), status=sa.case(
            (sa.and_(lk.source_id.in_(alive), lk.target_id.in_(alive)), "active"), else_="dormant")))


def turn_the_page(engine: Engine) -> str | None:
    """Bring one workspace up to date with rows that started or ended since it was last looked at."""
    from . import value_links  # both build on this module
    from .pipeline import _resolve_owner_object, recompute_objects
    now = today()
    with engine.begin() as conn:
        ws = conn.execute(sa.select(P.workspace_id).where(P.due <= now).limit(1)).scalar()
        if ws is None:
            return None
        rows = conn.execute(sa.select(T.value_periods).where(P.workspace_id == ws, P.due <= now).limit(2000)
                            .with_for_update(skip_locked=True)).all()
        objects = {_resolve_owner_object(conn, ws, oid) for oid in {r.object_id for r in rows}}
        recompute_objects(conn, ws, objects, None, f"dated rows on {now}")
        value_links.tie(conn, ws, touched=objects, goal=True)  # another record may have the number now that one of these had
        for due in {next_change(r.valid_from, r.valid_to, now) for r in rows}:
            for part in _parts(r.record_id for r in rows if next_change(r.valid_from, r.valid_to, now) == due):
                conn.execute(T.value_periods.update().where(P.record_id.in_(part)).values(due=due))
    return ws if rows else None


# ---------------------------------------------------------------- reading
def _names(conn: Connection, ids: Iterable[str]) -> dict[str, Any]:
    return {r.id: r for part in _parts(ids) for r in conn.execute(sa.select(
        T.objects.c.id, T.objects.c.title, T.object_types.c.name.label("type")).select_from(T.objects.join(
            T.object_types, T.object_types.c.id == T.objects.c.object_type_id)).where(T.objects.c.id.in_(part)))}


def timeline(conn: Connection, ws: str, oid: str, on: str | None, view: View, known: date | None = None,
             seen: Rows | None = None) -> dict | None:
    """Every dated row about an object, and with ``on`` what was true that day.

    ``known`` asks what the files and edits of an earlier day said about ``on``. It does not apply the limits
    in ``seen`` to links, so the caller refuses it for a limited member."""
    from . import together  # it builds on this module
    seen = seen or Rows()
    o = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == oid, seen.where())).first()
    if o is None:
        return None
    a = T.assertions.c
    every: list[Any] = list(conn.execute(sa.select(T.assertions, T.files.c.filename).select_from(
        T.assertions.outerjoin(T.files, T.files.c.id == a.file_id)).where(a.object_id == oid, a.active.is_(True))
        .order_by(a.created_at, a.id)).mappings())
    rows = [r for r in every if not view.hides(o.object_type_id, r["property"])]
    lk = T.links.c
    links = conn.execute(sa.select(T.links).where(lk.workspace_id == ws, lk.status.in_(("active", "ended")),
                                                  sa.or_(lk.source_id == oid, lk.target_id == oid)).limit(500)).all()
    others = {x.target_id if x.source_id == oid else x.source_id for x in links}
    if seen.limited:
        others = seen.among(conn, ws, others)
        links = [x for x in links if (x.target_id if x.source_id == oid else x.source_id) in others]
    names = _names(conn, others)
    records = {r["record_id"] for r in rows if r["record_id"]} | records_of(links)
    at = standing(conn, records, today())
    key, defined = conn.execute(sa.select(T.object_types.c.key_property, T.object_types.c.properties).where(T.object_types.c.id == o.object_type_id)).one()
    periods: dict[str, dict] = {}
    for r in rows:
        if p := _period(r, at):
            row = periods.setdefault(r["record_id"], {
                "from": p["valid_from"], "to": p["valid_to"], "state": p["state"], "values": {}, "links": [],
                "filename": r["filename"], "location": r["location"]})
            if r["property"] != key:
                row["values"][r["property"]] = r["value"]
    for x in links:
        if x.source_id == oid:
            for rid in {e.get("record_id") for e in x.evidence or []} & set(periods):
                periods[rid]["links"].append({"id": x.target_id, "title": names[x.target_id].title, "type": names[x.target_id].type})
    out: dict = {"today": today(), "periods": sorted(periods.values(), key=lambda p: p["from"] or "", reverse=True)[:200]}
    if on:
        earlier = known is not None and known.isoformat() < today()
        unsure = False
        if earlier:
            every, unsure = known_at(conn, oid, datetime.combine(known, time.max, UTC))
            rows = [r for r in every if not view.hides(o.object_type_id, r["property"])]
            links, lost = links_at(conn, ws, oid, datetime.combine(known, time.max, UTC))
            unsure |= lost
            links = links[:500]
            names = _names(conn, {x.target_id if x.source_id == oid else x.source_id for x in links})
            records = {r["record_id"] for r in rows if r["record_id"]} | records_of(links)
        then = standing(conn, records, on)
        values: dict[str, dict] = {}
        # With all rows, also what the reader may not see, or a hidden city would leave a street of another one.
        true = [r for r in every if (p := _period(r, then)) is None or p["state"] == "true"]
        true.sort(key=lambda r: _period(r, then) is not None)  # a dated value says more about that day
        apart = {i for ps in together.of(defined).values() for i in together.left_out(true, ps)}
        for r in rows:
            p = _period(r, then)
            if r["value"] is None or r["id"] in apart or (p and p["state"] != "true"):
                continue
            if p or not (values.get(r["property"]) or {}).get("dated"):  # a dated value says more about that day
                values[r["property"]] = {"value": r["value"], "dated": bool(p), "from": p and p["valid_from"],
                                         "to": p and p["valid_to"], "filename": r["filename"], "location": r["location"]}
        shown = []
        for x in links:
            other = names[x.target_id if x.source_id == oid else x.source_id]
            if (state := link_state(x.evidence, then)) != "ended":
                shown.append({"id": other.id, "title": other.title, "type": other.type, "dated": state == "true",
                              "direction": "out" if x.source_id == oid else "in"})
        out["on"] = {"date": on, "values": values, "links": shown}
        if known:
            out["on"] |= {"known": known.isoformat(), "incomplete": unsure}
    return out
