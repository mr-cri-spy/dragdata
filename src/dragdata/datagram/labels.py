"""Security labels, such as "Payroll" or "Personal data".

An owner puts a label on properties, on a kind of content such as phone numbers, or on whole files. Only the people who hold the label
see those values, whatever their role, and someone needs every label a property has. A kind of content is looked up
each time, so a file that comes later is covered at once. What is worked out from a labelled property is covered too,
because the ``View`` of ``visibility.py`` refuses anything that reads it.

A file is covered by its name, which every version of it has, or by the folder that this name is in (``folders.py``). The label then closes its table, its text and its download,
and covers each property that a version of it filled, also where another file fills the same one: a record holds one value,
whichever file it came from. What names a record stays visible, as everywhere.

Owners see everything, since they decide who holds a label, unless the label has **keepers**. Then an owner sees what it
covers only by holding it, and only a keeper says who holds it, what it covers and who else keeps it. A label that has
keepers always has one who is still an owner here. Agents, webhooks and external AI never hold a label.

A label can also cover a **whole kind of record**, or all of them. Then the names go too: whoever does not hold it reads the other
kinds and nothing else, as ``Rows`` of ``row_limits.py`` decides. A page that shows everything together cannot leave one kind
out reliably, so it stays closed to them.

A label can also ask for a **reason**. Then those who may see what it covers, owners too, do so only for some hours after they
said why, and the people who change the label read what was said.

Someone can also choose a kind of work, which leaves only some of their labels open (``working.py``).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import content, folders, working
from . import db as T

L, ON, WHO, RULED, KEEP, FILE = (T.labels.c, T.label_properties.c, T.label_people.c, T.directory_labels.c, T.label_keepers.c,
                                T.label_files.c)
ASK, OP, KIND = T.label_asks.c, T.label_openings.c, T.label_types.c
ALL = "*"  # every kind of record, also those that come later
MOST_HOURS = 24
SAY_WHY = "A security label asks for a reason before it shows a part of this. Say why with the key at the top of the page"
KEPT_OUT = "A security label keeps you out of a part of this. The people who look after the label can let you in"
CLOSED_FILE = "A security label covers this file. Ask who holds the label"
OT = T.object_types.c


def _former(properties: list[dict]) -> dict[str, list[str]]:
    """Every name a property had. History keeps the old ones."""
    return {p["name"]: [w["name"] for w in p.get("was") or ()] for p in properties}


def _names(conn: Connection, ws: str) -> dict[str, set[str]]:
    """The names of the files that each label covers, without regard to capitals."""
    out: dict[str, set[str]] = defaultdict(set)
    for lid, name in conn.execute(sa.select(FILE.label_id, FILE.filename).join(T.labels, L.id == FILE.label_id).where(L.workspace_id == ws)):
        out[lid].add(name.casefold())
    for lid, named in folders.labelled(conn, ws).items():
        out[lid] |= named
    return dict(out)


def files(conn: Connection, ws: str) -> dict[str, set[str]]:
    """The ids of the files behind each label, in every version, also one that waits to be read or was deleted."""
    names, f = _names(conn, ws), T.files.c
    there = [(i, n.casefold()) for i, n in conn.execute(sa.select(f.id, f.filename).where(f.workspace_id == ws))] if names else []
    return {lid: {i for i, n in there if n in named} for lid, named in names.items()}


def _filled(conn: Connection, ws: str) -> dict[str, set[tuple[str, str]]]:
    """The (type, property) pairs that the files behind each label filled, with the former names."""
    by_label = files(conn, ws)
    out: dict[str, set[tuple[str, str]]] = {lid: set() for lid in by_label}
    if not by_label:
        return out
    m, d, r = T.mappings.c, T.datasets.c, T.cashflow_records.c
    fed: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for fid, tid, prop in conn.execute(sa.select(d.file_id, m.object_type_id, m.property_name).select_from(
            T.mappings.join(T.datasets, d.id == m.dataset_id)).where(m.workspace_id == ws, d.file_id.is_not(None),
                                                                     m.object_type_id.is_not(None), m.property_name.is_not(None))):
        fed[fid].add((tid, prop))
    was = T.former_mappings.c
    for fid, tid, prop in conn.execute(sa.select(was.file_id, was.object_type_id, was.property).select_from(
            T.former_mappings.join(T.files, T.files.c.id == was.file_id)).where(T.files.c.workspace_id == ws)):
        fed[fid].add((tid, prop))
    in_cashflow = {n.casefold() for n in conn.execute(sa.select(r.source_file).where(r.workspace_id == ws).distinct()).scalars()}
    types = {t.id: t for t in conn.execute(sa.select(OT.id, OT.key_property, OT.title_property, OT.properties).where(OT.workspace_id == ws))}
    names = _names(conn, ws)
    for lid, ids in by_label.items():
        found = {pair for i in ids for pair in fed.get(i, ())}
        if in_cashflow & names[lid]:  # its checks weigh all records together, so any of its fields can tell
            found |= set(_of_cashflow(ws))
        for tid, prop in found:
            if (t := types.get(tid)) is None:
                continue
            former = _former(t.properties)
            now = next((n for n, was in former.items() if prop == n or prop in was), prop)
            if now not in (t.key_property, t.title_property, "name"):
                out[lid] |= {(tid, n) for n in (prop, now, *former.get(now, ()))}
    return out


def _of_cashflow(ws: str) -> list[tuple[str, str]]:
    from .cashflow_ontology import TYPE_DEFS
    from .pipeline import type_id_for
    return [(type_id_for(ws, c), p[0]) for c, d in TYPE_DEFS.items() for p in d["properties"]]


def whole(conn: Connection, ws: str) -> dict[str, set[str]]:
    """The ids of the kinds of records that each label covers as a whole. A kind whose records take their key or name from one of them
    shows those names, so it is covered too."""
    chosen: dict[str, set[str]] = defaultdict(set)
    for lid, tid in conn.execute(sa.select(KIND.label_id, KIND.object_type_id).join(T.labels, L.id == KIND.label_id).where(L.workspace_id == ws)):
        chosen[lid].add(tid)
    for lid, ids in folders.labelled_in(conn, ws, T.folder_types).items():
        if ids:
            chosen[lid] |= ids
    if not chosen:
        return {}
    types = {t.id: t for t in conn.execute(sa.select(OT.id, OT.key_property, OT.title_property).where(OT.workspace_id == ws))}
    def names(tid: str, prop: str) -> bool:
        return tid in types and prop in (types[tid].key_property, types[tid].title_property, "name")
    d = T.derived_properties.c
    named_by = {(tid, by) for tid, prop, by in conn.execute(sa.select(d.object_type_id, d.property, d.from_type_id).where(d.workspace_id == ws))
                if names(tid, prop)}
    # What identifies the records of a combined table is not among those properties. Its columns say what they were worked out from.
    m, ds, made = T.mappings.c, T.datasets.c, T.made_files.c
    for kind, tid, column, columns, conditions in conn.execute(sa.select(
            m.kind, m.object_type_id, m.source_column, made.columns, made.conditions).select_from(
            T.mappings.join(T.datasets, ds.id == m.dataset_id).join(T.made_files, made.file_id == ds.file_id)).where(
            m.workspace_id == ws, m.kind.in_(("key", "link")), m.object_type_id.is_not(None))):
        reads = columns.get(column, {}).get("reads", ())
        # A linked record is made with the name in the cell, if there is none yet. Which rows there are says nothing of it.
        named_by |= {(tid, by) for by, prop in ([*reads, *conditions] if kind == "key" else reads) if by != tid and (kind == "key" or names(by, prop))}
    for lid, ids in chosen.items():
        ids |= set(types) if ALL in ids else set()
        while more := {tid for tid, by in named_by if by in ids} - ids:
            ids |= more
    return dict(chosen)


def closed_types(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str]:
    """The kinds of records that someone does not see at all, decided as in ``unseen``. With ``ALL`` in it, that is every one."""
    if not (by_label := whole(conn, ws)):
        return set()
    shut = _shut(conn, ws, user_id, role)
    return {tid for lid, ids in by_label.items() if lid in shut for tid in ids}


def open_types(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str] | None:
    """The kinds of records that are left, or None when no label closes one as a whole."""
    if not (gone := closed_types(conn, ws, user_id, role)):
        return None
    return set() if ALL in gone else set(conn.execute(sa.select(OT.id).where(OT.workspace_id == ws, OT.status != "rejected")).scalars()) - gone


def _of_whole(conn: Connection, ws: str, without: str | None = None) -> dict[str, set[tuple[str, str]]]:
    """The (type, property) pairs of those records, and of the values of other records that say which of them they are linked to.
    Not what names a record: ``closed_types`` decides who reads those. So where a link goes by the key of its own type, as from a
    due to the bill of the same number, that number is still read there. It is what the due is called in its own file."""
    if not (by_label := whole(conn, ws)):
        return {}
    types = {t.id: t for t in conn.execute(sa.select(OT.id, OT.key_property, OT.title_property, OT.properties).where(OT.workspace_id == ws))}
    lt = T.link_types.c
    via = conn.execute(sa.select(lt.source_type_id, lt.via_property, lt.target_type_id).where(lt.workspace_id == ws, lt.via_property.is_not(None), lt.id != without if without else sa.true())).all()
    out: dict[str, set[tuple[str, str]]] = {}
    for lid, ids in by_label.items():
        pairs = {(tid, p["name"]) for tid in ids if tid in types for p in types[tid].properties}
        pairs |= {(tid, prop.removeprefix("values:")) for tid, prop, to in via if to in ids and tid in types}
        out[lid] = {(tid, n) for tid, prop in pairs if prop not in (types[tid].key_property, types[tid].title_property, "name")
                    for n in (prop, *_former(types[tid].properties).get(prop, ()))}
    return out


def covered(conn: Connection, ws: str, without: str | None = None) -> dict[str, set[tuple[str, str]]]:
    """The (type, property) pairs behind each label, with the former names. ``without`` is a link that is left out of it."""
    found = conn.execute(sa.select(L.id, L.kinds).where(L.workspace_id == ws)).all()
    if not found:
        return {}
    out: dict[str, set[tuple[str, str]]] = {r.id: set() for r in found}
    for lid, tid, prop in conn.execute(sa.select(ON.label_id, ON.object_type_id, ON.property).where(ON.label_id.in_(out))):
        out[lid].add((tid, prop))
    if any(r.kinds for r in found):
        for t in conn.execute(sa.select(OT.id, OT.key_property, OT.title_property, OT.properties).where(OT.workspace_id == ws)):
            former = _former(t.properties)
            for p in t.properties:
                holds = content.of(p)
                if holds and p["name"] not in (t.key_property, t.title_property, "name"):
                    for r in found:
                        if holds & set(r.kinds):
                            out[r.id] |= {(t.id, n) for n in (p["name"], *former[p["name"]])}
    for part in (_filled(conn, ws), _of_whole(conn, ws, without)):
        for lid, pairs in part.items():
            out[lid] |= pairs
    return out


def outlast(conn: Connection, ws: str, link_id: str) -> None:
    """Before a link goes: what a label covers only because the link goes by it gets the label itself, or everybody could read it."""
    left = covered(conn, ws, link_id)
    if rows := [{"label_id": lid, "object_type_id": tid, "property": prop} for lid, pairs in covered(conn, ws).items() for tid, prop in sorted(pairs - left[lid])]:
        conn.execute(T.label_properties.insert(), rows)


def keepers(conn: Connection, ws: str) -> dict[str, set[str]]:
    """The people who look after each label that is closed to owners as well."""
    out: dict[str, set[str]] = defaultdict(set)
    for lid, uid in conn.execute(sa.select(KEEP.label_id, KEEP.user_id).join(T.labels, L.id == KEEP.label_id).where(L.workspace_id == ws)):
        out[lid].add(uid)
    return dict(out)


def _may_open(conn: Connection, ws: str, user_id: str | None, role: str) -> tuple[set[str], set[str]]:
    """The ids of all labels here, and of those that someone holds, or needs not hold as an owner."""
    every = set(conn.execute(sa.select(L.id).where(L.workspace_id == ws)).scalars())
    if not every:
        return every, every
    held = set(conn.execute(sa.select(WHO.label_id).where(WHO.user_id == user_id, WHO.label_id.in_(every))).scalars()) if user_id else set()
    return every, held | (every - keepers(conn, ws).keys() if role == "owner" else set())


def may_open(conn: Connection, ws: str, user_id: str, role: str) -> set[str]:
    """The labels someone holds or needs not hold, whatever they work on now and whether or not a reason is asked."""
    return _may_open(conn, ws, user_id, role)[1]


def _opened(conn: Connection, user_id: str | None, among: set[str]) -> dict[str, datetime]:
    """Until when the labels are open for someone who said why."""
    return {lid: until for lid, until in conn.execute(sa.select(OP.label_id, sa.func.max(OP.until)).where(
        OP.user_id == user_id, OP.label_id.in_(among), OP.until > T.now()).group_by(OP.label_id))} if user_id and among else {}


def _asking(conn: Connection, among: set[str]) -> dict[str, int]:
    return {lid: hours for lid, hours in conn.execute(sa.select(ASK.label_id, ASK.hours).where(ASK.label_id.in_(among)))} if among else {}


def _shut(conn: Connection, ws: str, user_id: str | None, role: str) -> set[str]:
    """The labels whose content someone does not see now. Without a person nobody can say why."""
    every, may = _may_open(conn, ws, user_id, role)
    if may and (work := working.left_open(conn, ws, user_id, role)) is not None:
        may = may & work
    asking = _asking(conn, may).keys()
    return every - may | (asking - _opened(conn, user_id, set(asking)).keys())


def to_open(conn: Connection, ws: str, user_id: str, role: str) -> list[dict]:
    """The labels that ask this person for a reason, and until when each is open."""
    may, work = _may_open(conn, ws, user_id, role)[1], working.left_open(conn, ws, user_id, role)
    asking = _asking(conn, may if work is None else may & work)
    until = _opened(conn, user_id, set(asking))
    return [{"id": r.id, "name": r.name, "hours": asking[r.id], "open_until": until.get(r.id)} for r in conn.execute(
        sa.select(L.id, L.name).where(L.id.in_(asking)).order_by(L.name))]


def say_why(conn: Connection, ws: str, user_id: str, role: str, lid: str, reason: str) -> tuple[str, datetime]:
    """Open a label for its hours. Returns its name and until when."""
    m = T.memberships.c  # held, so that taking them out of the workspace waits for this and then ends it
    if not conn.execute(sa.select(m.user_id).where(m.workspace_id == ws, m.user_id == user_id).with_for_update(read=True)).first():
        raise LookupError("That label does not ask you for a reason")
    label = next((x for x in to_open(conn, ws, user_id, role) if x["id"] == lid), None)
    if label is None:
        raise LookupError("That label does not ask you for a reason")
    if len(reason := " ".join(reason.split())) < 5:
        raise ValueError("Say in a few words why you need it")
    at = T.now()
    until = at + timedelta(hours=label["hours"])
    conn.execute(T.label_openings.insert().values(id=T.new_id("opn"), label_id=lid, user_id=user_id, reason=reason, opened_at=at, until=until))
    return label["name"], until


def shut_again(conn: Connection, ws: str, user_id: str, lid: str | None = None) -> None:
    """End what someone opened before its time, for one label or all of them."""
    here = sa.select(L.id).where(L.workspace_id == ws, sa.true() if lid is None else L.id == lid)
    conn.execute(T.label_openings.update().where(OP.user_id == user_id, OP.label_id.in_(here), OP.until > T.now()).values(until=T.now()))


def refusal(conn: Connection, ws: str, user_id: str, role: str) -> str | None:
    """What to do about a page that is closed because of labels, if a reason or another choice of work is all that is missing."""
    every, may = _may_open(conn, ws, user_id, role)
    if every and every == may and (work := working.left_open(conn, ws, user_id, role)) is not None and every - work:
        if not working.chosen(conn, ws, user_id):
            return working.CHOOSE
        return f"{working.OUTSIDE}. {SAY_WHY}" if _shut(conn, ws, user_id, role) - (every - work) else working.OUTSIDE
    return SAY_WHY if every == may and _shut(conn, ws, user_id, role) else None


def closed_files(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str]:
    """The files that someone cannot open, decided as in ``unseen``."""
    if not (shut := _shut(conn, ws, user_id, role)):
        return set()
    return {i for lid, ids in files(conn, ws).items() if lid in shut for i in ids}


def closed_boards(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str]:
    """The dashboards that someone does not see, because of a label on their folder."""
    return _closed_in(conn, ws, user_id, role, T.folder_boards)


def closed_measures(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str]:
    """The names of the metrics and rules that someone does not see, for the same reason, and the ids of what asks for actions by itself with one."""
    ids, m, u = _closed_in(conn, ws, user_id, role, T.folder_measures), T.measures.c, T.automations.c
    return {x for q in (sa.select(m.name).where(m.workspace_id == ws, m.id.in_(ids)), sa.select(u.id).where(u.workspace_id == ws, u.measure_id.in_(ids)))
            for x in conn.execute(q).scalars()} if ids else set()


def closed_actions(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str]:
    """The names and the ids of the actions that someone does not see, for the same reason. Also of retired ones, which have a history,
    and the ids of what asks for one by itself."""
    ids, a, u = _closed_in(conn, ws, user_id, role, T.folder_actions), T.action_types.c, T.automations.c
    return ids | {x for q in (sa.select(a.name).where(a.workspace_id == ws, a.id.in_(ids)), sa.select(u.id).where(u.workspace_id == ws, u.action_type_id.in_(ids)))
                  for x in conn.execute(q).scalars()} if ids else set()


def closed_folders(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[str]:
    """The folders that a label closes to someone, with those below them. What is asked for in one is not in it yet."""
    if not (shut := _shut(conn, ws, user_id, role)):
        return set()
    return {f for f in folders.inside(conn, ws) if folders.labels_at(conn, ws, f) & shut}


def _closed_in(conn: Connection, ws: str, user_id: str | None, role: str, table: sa.Table) -> set[str]:
    if not (shut := _shut(conn, ws, user_id, role)):
        return set()
    return {x for lid, ids in folders.labelled_in(conn, ws, table).items() if lid in shut for x in ids}


def sees_all(conn: Connection, ws: str, user_id: str, role: str) -> bool:
    """Whether no label keeps anything from them now."""
    return not _shut(conn, ws, user_id, role)


def shuts(conn: Connection, ws: str, fid: str, user_id: str, role: str) -> bool:
    """Whether a label on this folder, or on one around it, closes it to someone."""
    return bool(folders.labels_at(conn, ws, fid) & _shut(conn, ws, user_id, role))


def unseen(conn: Connection, ws: str, user_id: str | None, role: str = "viewer") -> set[tuple[str, str]]:
    """What someone cannot see: for an owner, what a label with keepers covers and they do not hold, or what asks for a reason they
    did not give. Without a person, as for an agent, that is everything labelled."""
    if not (shut := _shut(conn, ws, user_id, role)):
        return set()
    return {p for lid, props in covered(conn, ws).items() if lid in shut for p in props}


def not_shown_by_a_link(conn: Connection, ws: str, type_id: str, names: set[str]) -> None:
    """Raises ``ValueError`` if a file in use has the property, under one of these names, as a column that links to other
    records. Its values are what those records are called, which no limit on this property hides."""
    from .discovery import property_name
    m, d, f = T.mappings.c, T.datasets.c, T.files.c
    for column, target, file in conn.execute(sa.select(m.source_column, OT.name, f.filename).select_from(T.mappings.join(
            T.datasets, d.id == m.dataset_id).join(T.files, f.id == d.file_id).join(T.object_types, OT.id == m.object_type_id)).where(
            m.workspace_id == ws, m.kind == "link", d.object_type_id == type_id, f.deleted_at.is_(None), f.status != "SUPERSEDED").order_by(f.filename)):
        if property_name(column) in names:
            raise ValueError(f"{column} in {file} links to records of {target}, which are called by its values, so hiding the property would not "
                             "hide them. Delete that file, hide the property and upload the file again: the column is then no link")

    from . import value_links
    if by := value_links.to_type(conn, ws, type_id, names):
        raise ValueError(f"The link {by[0].name} leads to records by this property, so it would show the value to who sees the other end. Delete the link first")
    lt = T.link_types.c
    for name, target in conn.execute(sa.select(lt.name, OT.name).join(T.object_types, OT.id == lt.target_type_id).where(
            lt.workspace_id == ws, lt.source_type_id == type_id, lt.via_property.in_([f"values:{n}" for n in names]), lt.status != "rejected").order_by(lt.name)):
        raise ValueError(f"The link {name} goes by this property, and the records of {target} it leads to are called by its values, so hiding "
                         "the property would not hide them. Delete the link first")


def may_change(conn: Connection, ws: str, lid: str, by: str) -> bool:
    """Whether there is such a label. Raises ``PermissionError`` if others look after it. The label stays locked, so
    that nobody becomes its keeper between this and the change."""
    name = conn.execute(sa.select(L.name).where(L.workspace_id == ws, L.id == lid).with_for_update()).scalar()
    if name is not None and by not in (kept := keepers(conn, ws).get(lid, {by})):
        who = conn.execute(sa.select(T.users.c.email).where(T.users.c.id.in_(kept)).order_by(T.users.c.email)).scalars()
        raise PermissionError(f"Only {' and '.join(who)} can change the label {name}")
    return name is not None


def save(conn: Connection, ws: str, lid: str | None, name: str, kinds: list[str], properties: list[tuple[str, str]],
         people: list[str], by: str = "", kept_by: list[str] | None = None, whole: list[str] | None = None, hours: int | None = None, whole_types: list[str] | None = None,
         in_folders: list[str] | None = None) -> str:
    """``kept_by`` are its keepers. None leaves them as they are, and an empty list opens the label to every owner. ``whole``
    are the names of files that it covers, which need not be there yet. None leaves those as they are too.
    ``hours`` is for how long a reason opens the label, and 0 asks for none. ``whole_types`` are the kinds of records that it covers
    with their names, or ``ALL``. ``in_folders`` are the ids of folders, which it covers with what is in them."""
    if not name:
        raise ValueError("Give the label a name")
    folders.in_turn(conn, ws)  # or a file is taken out of a folder by someone who did not see this label on it
    if lid and not may_change(conn, ws, lid, by):
        raise LookupError("That label does not exist")
    if any(r.id != lid and r.name.casefold() == name.casefold() for r in conn.execute(
            sa.select(L.id, L.name).where(L.workspace_id == ws))):
        raise ValueError(f"There is already a label named {name}")
    if unknown := set(kinds) - content.KINDS.keys():
        raise ValueError(f"Unknown kind of content: {sorted(unknown)[0]}")
    # Held, so that a file that is being loaded is there before this or sees it. A kind of content can be in any type.
    lies, below = (folders.within(conn, ws, T.folder_types), folders.inside(conn, ws)) if in_folders else ({}, {})
    there = {tid for tid, at in lies.items() if any(at in below.get(f, ()) for f in in_folders or ())}
    conn.execute(sa.select(OT.id).where(OT.workspace_id == ws, sa.true() if kinds else OT.id.in_({*(t for t, _ in properties), *(whole_types or ()), *there}))
                 .order_by(OT.id).with_for_update()).all()
    types = {t.id: t for t in conn.execute(sa.select(OT.id, OT.name, OT.key_property, OT.title_property, OT.properties)
                                           .where(OT.workspace_id == ws))}
    pairs: set[tuple[str, str]] = set()
    for tid, prop in properties:
        t = types.get(tid)
        former = _former(t.properties) if t else {}
        if t is None or prop not in former:
            raise LookupError("Property not found")
        if prop in (t.key_property, t.title_property, "name"):
            raise ValueError(f"{prop} names each {t.name} everywhere, including on the graph, so it cannot have a label")
        not_shown_by_a_link(conn, ws, tid, {prop, *former[prop]})
        pairs |= {(tid, n) for n in (prop, *former[prop])}
    if set(whole_types or ()) - types.keys() - {ALL}:
        raise LookupError("That kind of record does not exist")
    m = T.memberships.c
    here = set(conn.execute(sa.select(m.user_id).where(m.workspace_id == ws)).scalars())
    if set(people) - here:
        raise LookupError("That person is not a member of this workspace")
    if set(kept_by or ()) - set(conn.execute(sa.select(m.user_id).where(m.workspace_id == ws, m.role == "owner").with_for_update()).scalars()):
        raise ValueError("Only an owner can look after a label")
    if lid:
        conn.execute(T.labels.update().where(L.id == lid).values(name=name, kinds=sorted(set(kinds))))
        conn.execute(T.label_properties.delete().where(ON.label_id == lid))
        conn.execute(T.label_people.delete().where(WHO.label_id == lid))
        conn.execute(T.directory_labels.delete().where(RULED.label_id == lid, RULED.user_id.not_in(people)))
    else:
        lid = T.new_id("lab")
        conn.execute(T.labels.insert().values(id=lid, workspace_id=ws, name=name, kinds=sorted(set(kinds)), created_at=T.now()))
    if pairs:
        conn.execute(T.label_properties.insert(), [{"label_id": lid, "object_type_id": t, "property": p} for t, p in sorted(pairs)])
    if people:
        conn.execute(T.label_people.insert(), [{"label_id": lid, "user_id": u} for u in sorted(set(people))])
    if whole is not None:
        conn.execute(T.label_files.delete().where(FILE.label_id == lid))
        if named := {n.casefold(): n for n in whole}:
            conn.execute(T.label_files.insert(), [{"label_id": lid, "filename": n} for n in sorted(named.values())])
    if in_folders is not None:
        folders.choose(conn, ws, lid, in_folders)
    if whole_types is not None:
        conn.execute(T.label_types.delete().where(KIND.label_id == lid))
        if chosen := {ALL} if ALL in whole_types else set(whole_types):
            conn.execute(T.label_types.insert(), [{"label_id": lid, "object_type_id": t} for t in sorted(chosen)])
    if hours is not None:
        conn.execute(T.label_asks.delete().where(ASK.label_id == lid))
        if hours:
            conn.execute(T.label_asks.insert().values(label_id=lid, hours=hours))
    if kept_by is not None:
        conn.execute(T.label_keepers.delete().where(KEEP.label_id == lid))
        if kept_by:
            conn.execute(T.label_keepers.insert(), [{"label_id": lid, "user_id": u} for u in sorted(set(kept_by))])
    return lid


def look(conn: Connection, ws: str) -> None:
    """Note what the values already here hold. Files that come later are looked at when they are read."""
    o = T.objects.c
    for t in conn.execute(sa.select(OT.id, OT.properties).where(OT.workspace_id == ws)).all():
        values = defaultdict(list)
        for props in conn.execute(sa.select(o.properties).where(o.object_type_id == t.id, o.status == "active").limit(2000)).scalars():
            for k, v in (props or {}).items():
                values[k].append(v)
        after = [{**p, "semantic": [*(p.get("semantic") or ()), *more]} if (more := sorted(
            {f"holds:{k}" for k in content.by_groups(values[p["name"]], p.get("type") or "")} - {*(p.get("semantic") or ())})) else p for p in t.properties]
        if after != t.properties:
            conn.execute(T.object_types.update().where(OT.id == t.id).values(properties=after))


def delete(conn: Connection, ws: str, lid: str, by: str = "") -> str | None:
    may_change(conn, ws, lid, by)
    name = conn.execute(sa.select(L.name).where(L.workspace_id == ws, L.id == lid)).scalar()
    if name is not None:
        conn.execute(T.label_properties.delete().where(ON.label_id == lid))
        for table in (T.label_files, T.label_folders, T.label_types, T.label_asks, T.label_openings, T.work_labels):
            conn.execute(table.delete().where(table.c.label_id == lid))
        conn.execute(T.label_people.delete().where(WHO.label_id == lid))
        conn.execute(T.directory_labels.delete().where(RULED.label_id == lid))
        conn.execute(T.label_keepers.delete().where(KEEP.label_id == lid))
        conn.execute(T.labels.delete().where(L.id == lid))
    return name


def leave(conn: Connection, ws: str, user_id: str) -> None:
    """Someone who is taken out of the workspace gives their labels back."""
    shut_again(conn, ws, user_id)
    working.leave(conn, ws, user_id)
    folders.leave(conn, ws, user_id)
    here = sa.select(L.id).where(L.workspace_id == ws)
    conn.execute(T.label_people.delete().where(WHO.user_id == user_id, WHO.label_id.in_(here)))
    conn.execute(T.directory_labels.delete().where(RULED.user_id == user_id, RULED.label_id.in_(here)))


def no_longer_owner(conn: Connection, ws: str, user_id: str) -> None:
    """Before someone stops being an owner. Raises ``ValueError`` if nobody would look after a label then, because nobody
    could ever say again who holds it."""
    m = T.memberships.c  # locked as in ``save``, so that two keepers do not leave at the same moment
    conn.execute(sa.select(m.user_id).where(m.workspace_id == ws, m.role == "owner").with_for_update()).all()
    mine = {lid for lid, who in keepers(conn, ws).items() if user_id in who}
    if alone := sorted(lid for lid in mine if keepers(conn, ws)[lid] == {user_id}):
        names = conn.execute(sa.select(L.name).where(L.id.in_(alone)).order_by(L.name)).scalars()
        raise ValueError(f"Nobody else looks after the label {' and '.join(names)}. They have to choose someone first")
    conn.execute(T.label_keepers.delete().where(KEEP.user_id == user_id, KEEP.label_id.in_(mine)))


def of_others(conn: Connection, ws: str, by: str) -> set[str]:
    """The labels that this person may not give to anyone, because others look after them."""
    return {lid for lid, who in keepers(conn, ws).items() if by not in who}


def closes_unread(conn: Connection, ws: str, role: str, user_id: str | None) -> bool:
    """Whether a label covers a kind of content, which nobody can tell of a file that was not read. Such a file is for
    owners, and for an owner only if no label of this kind is shut."""
    kinds = {lid for lid, found in conn.execute(sa.select(L.id, L.kinds).where(L.workspace_id == ws)) if found}
    if role == "owner":
        return bool(kinds and kinds & _shut(conn, ws, user_id, role))
    return bool(kinds)


def renamed(conn: Connection, type_id: str, old: str, new: str) -> None:
    """A renamed property keeps its labels, under both names."""
    has = set(conn.execute(sa.select(ON.label_id).where(ON.object_type_id == type_id, ON.property == new)).scalars())
    for lid in conn.execute(sa.select(ON.label_id).where(ON.object_type_id == type_id, ON.property == old)).scalars().all():
        if lid not in has:
            conn.execute(T.label_properties.insert().values(label_id=lid, object_type_id=type_id, property=new))


def moved(conn: Connection, ws: str, file_id: str | None, pairs: Iterable[tuple[str, str]]) -> None:
    """Before columns of a file stop filling these (type, property) pairs. History keeps what the file told there, so a label
    on the file covers them for good, also one that is made later."""
    was = T.former_mappings.c
    if file_id is None or not (pairs := set(pairs)):
        return
    known = {(tid, prop) for tid, prop in conn.execute(sa.select(was.object_type_id, was.property).where(was.file_id == file_id))}
    if new := sorted(pairs - known):
        conn.execute(T.former_mappings.insert(), [{"file_id": file_id, "object_type_id": tid, "property": prop} for tid, prop in new])


def keepers_of(conn: Connection, ws: str, lid: str) -> list[str]:
    """Who looks after one label, for a line in the audit log."""
    return sorted(keepers(conn, ws).get(lid, ()))


def audited(conn: Connection, ws: str, user_id: str, role: str) -> Callable[[dict], dict | None]:
    """What someone may read of a line in the audit log, or None if they may not know of it. Who holds a label with keepers is only for
    the owners who look after it, now and when the line was written. Opening one takes holding it, so who opened it tells that too."""
    kept = keepers(conn, ws)

    def may(lid: str | None, then: Iterable[str] | None) -> bool:
        both = [set(who) for who in (kept.get(lid or ""), then) if who]
        return not both or (role == "owner" and all(user_id in who for who in both))

    def told(line: dict) -> dict | None:
        action, detail = line["action"], line["detail"] or {}
        then = detail.get("keepers")
        if action == "workspace.label_saved" and "people" in detail:
            # Lines from before version 33 was finished say None where the label kept the keepers it had.
            unknown = "keepers" in detail and then is None
            if role != "owner" or unknown or not may(line["target"], then):
                detail = {k: v for k, v in detail.items() if k != "people"}
        elif action in ("label.opened", "label.closed"):
            if line["actor_id"] != user_id and not may(line["target"], then):
                return None
        elif action == "work.chosen":  # it takes holding every label of the work
            if line["actor_id"] != user_id and not all(may(x, (then or {}).get(x)) for x in detail.get("labels", ())):
                return None
            detail = {k: v for k, v in detail.items() if k != "keepers"}
        elif action == "workspace.labels_given":
            open_to = {x for x in {*detail.get("labels", ()), *detail.get("changed", ())} if may(x, (then or {}).get(x))}
            changed = detail.get("changed", detail.get("labels", []))
            if changed and not open_to & set(changed):
                return None
            detail = {k: [x for x in v if x in open_to] if k in ("labels", "changed") else v for k, v in detail.items() if k != "keepers"}
        return {**line, "detail": detail}
    return told


def on_properties(conn: Connection, ws: str) -> dict[tuple[str, str], list[str]]:
    names = dict(conn.execute(sa.select(L.id, L.name).where(L.workspace_id == ws)).all())
    out: dict[tuple[str, str], list[str]] = defaultdict(list)
    for lid, pairs in covered(conn, ws).items():
        for pair in pairs:
            out[pair].append(names[lid])
    return {k: sorted(v) for k, v in out.items()}


def listed(conn: Connection, ws: str, by: str = "") -> dict:
    """For an owner: each label with what it covers now, and the names a label cannot cover."""
    pairs = covered(conn, ws)
    types = conn.execute(sa.select(OT.id, OT.name, OT.key_property, OT.title_property, OT.properties).where(OT.workspace_id == ws)).all()
    chosen, people = defaultdict(set), defaultdict(list)
    for lid, tid, prop in conn.execute(sa.select(ON.label_id, ON.object_type_id, ON.property).where(ON.label_id.in_(pairs))):
        chosen[lid].add((tid, prop))
    m = T.memberships.c
    for lid, uid in conn.execute(sa.select(WHO.label_id, WHO.user_id).select_from(T.label_people.join(T.memberships, sa.and_(
            m.user_id == WHO.user_id, m.workspace_id == ws))).where(WHO.label_id.in_(pairs))):
        people[lid].append(uid)
    items, kept, in_files = [], keepers(conn, ws), defaultdict(list)
    for lid, name in conn.execute(sa.select(FILE.label_id, FILE.filename).where(FILE.label_id.in_(pairs)).order_by(FILE.filename)):
        in_files[lid].append(name)
    chosen_folders = defaultdict(list)
    for lid, fid in conn.execute(sa.select(T.label_folders.c.label_id, T.label_folders.c.folder_id).where(T.label_folders.c.label_id.in_(pairs))):
        chosen_folders[lid].append(fid)
    whole_types, asked = whole(conn, ws), defaultdict(set)
    for lid, tid in conn.execute(sa.select(KIND.label_id, KIND.object_type_id).where(KIND.label_id.in_(pairs))):
        asked[lid].add(tid)
    asks = _asking(conn, set(pairs))
    said: dict[str, list[dict]] = defaultdict(list)
    latest = sa.select(OP.label_id, OP.user_id, OP.reason, OP.opened_at, OP.until, sa.func.row_number().over(
        partition_by=OP.label_id, order_by=(OP.opened_at.desc(), OP.id)).label("n")).where(OP.label_id.in_(asks)).subquery()
    for lid, email, reason, at, until in conn.execute(sa.select(
            latest.c.label_id, T.users.c.email, latest.c.reason, latest.c.opened_at, latest.c.until).join(
            T.users, T.users.c.id == latest.c.user_id).where(latest.c.n <= 20).order_by(latest.c.n)):
        if by in kept.get(lid, {by}):
            said[lid].append({"email": email, "reason": reason, "at": at, "until": until})
    behind = files(conn, ws)
    m2, d = T.mappings.c, T.datasets.c
    named = {lid: {tuple(x) for x in conn.execute(sa.select(m2.object_type_id, m2.property_name).select_from(
        T.mappings.join(T.datasets, d.id == m2.dataset_id)).where(d.file_id.in_(ids)))} for lid, ids in behind.items()}
    for r in conn.execute(sa.select(T.labels).where(L.workspace_id == ws).order_by(L.name)):
        covers, names = [], []
        for t in types:
            for p in t.properties:
                at = (t.id, p["name"])
                if t.id in whole_types.get(r.id, ()) and at not in chosen[r.id]:  # said as one, but what an owner chose is still their choice
                    continue
                if at in pairs[r.id]:
                    covers.append({"object_type_id": t.id, "type": t.name, "property": p["name"], "chosen": at in chosen[r.id]})
                elif content.of(p) & set(r.kinds) or at in named.get(r.id, ()):
                    names.append({"type": t.name, "property": p["name"]})
        items.append({"id": r.id, "name": r.name, "kinds": r.kinds, "files": in_files[r.id], "folders": sorted(chosen_folders[r.id]), "types": sorted(asked[r.id]),
                      "whole": sorted(t.name for t in types if t.id in whole_types.get(r.id, ())), "reason_hours": asks.get(r.id, 0), "reasons": said[r.id], "covers": covers, "not_covered": names,
                      # Who holds it is for those who look after it. Who they are is not, since they are the ones to ask.
                      "people": people[r.id] if (may := by in kept.get(r.id, {by})) else [], "keepers": sorted(kept.get(r.id, ())), "may_change": may})
    return {"items": items, "kinds": [{"kind": k, "title": v} for k, v in content.KINDS.items()]}
