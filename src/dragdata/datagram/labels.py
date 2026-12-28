"""Security labels, such as "Payroll" or "Personal data".

An owner puts a label on properties, or on a kind of content such as phone numbers. Only the people who hold the label
see those values, whatever their role, and someone needs every label a property has. A kind of content is looked up
each time, so a file that comes later is covered at once. What is worked out from a labelled property is covered too,
because the ``View`` of ``visibility.py`` refuses anything that reads it.

Owners see everything, since they decide who holds a label. Agents, webhooks and external AI never hold one.
"""
from __future__ import annotations

from collections import defaultdict

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import content
from . import db as T

L, ON, WHO, RULED = T.labels.c, T.label_properties.c, T.label_people.c, T.directory_labels.c
OT = T.object_types.c


def _former(properties: list[dict]) -> dict[str, list[str]]:
    """Every name a property had. History keeps the old ones."""
    return {p["name"]: [w["name"] for w in p.get("was") or ()] for p in properties}


def covered(conn: Connection, ws: str) -> dict[str, set[tuple[str, str]]]:
    """The (type, property) pairs behind each label, with the former names."""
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
    return out


def unseen(conn: Connection, ws: str, user_id: str | None) -> set[tuple[str, str]]:
    """What someone who is not an owner cannot see. Without a person, as for an agent, that is everything labelled."""
    pairs = covered(conn, ws)
    if not pairs:
        return set()
    held = set(conn.execute(sa.select(WHO.label_id).where(WHO.user_id == user_id, WHO.label_id.in_(pairs))).scalars()) if user_id else set()
    return {p for lid, props in pairs.items() if lid not in held for p in props}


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


def save(conn: Connection, ws: str, lid: str | None, name: str, kinds: list[str], properties: list[tuple[str, str]],
         people: list[str]) -> str:
    if not name:
        raise ValueError("Give the label a name")
    if lid and conn.execute(sa.select(L.id).where(L.workspace_id == ws, L.id == lid)).scalar() is None:
        raise LookupError("That label does not exist")
    if any(r.id != lid and r.name.casefold() == name.casefold() for r in conn.execute(
            sa.select(L.id, L.name).where(L.workspace_id == ws))):
        raise ValueError(f"There is already a label named {name}")
    if unknown := set(kinds) - content.KINDS.keys():
        raise ValueError(f"Unknown kind of content: {sorted(unknown)[0]}")
    # Held, so that a file that is being loaded is there before this or sees it. A kind of content can be in any type.
    conn.execute(sa.select(OT.id).where(OT.workspace_id == ws, sa.true() if kinds else OT.id.in_({t for t, _ in properties}))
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
    m = T.memberships.c
    here = set(conn.execute(sa.select(m.user_id).where(m.workspace_id == ws)).scalars())
    if set(people) - here:
        raise LookupError("That person is not a member of this workspace")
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
            {f"holds:{k}" for k in content.by_values(values[p["name"]])} - {*(p.get("semantic") or ())})) else p for p in t.properties]
        if after != t.properties:
            conn.execute(T.object_types.update().where(OT.id == t.id).values(properties=after))


def delete(conn: Connection, ws: str, lid: str) -> str | None:
    name = conn.execute(sa.select(L.name).where(L.workspace_id == ws, L.id == lid)).scalar()
    if name is not None:
        conn.execute(T.label_properties.delete().where(ON.label_id == lid))
        conn.execute(T.label_people.delete().where(WHO.label_id == lid))
        conn.execute(T.directory_labels.delete().where(RULED.label_id == lid))
        conn.execute(T.labels.delete().where(L.id == lid))
    return name


def leave(conn: Connection, ws: str, user_id: str) -> None:
    """Someone who is taken out of the workspace gives their labels back."""
    here = sa.select(L.id).where(L.workspace_id == ws)
    conn.execute(T.label_people.delete().where(WHO.user_id == user_id, WHO.label_id.in_(here)))
    conn.execute(T.directory_labels.delete().where(RULED.user_id == user_id, RULED.label_id.in_(here)))


def finds_content(conn: Connection, ws: str) -> bool:
    """Whether a label covers a kind of content, which nobody can tell of a file that was not read yet."""
    return any(conn.execute(sa.select(L.kinds).where(L.workspace_id == ws)).scalars())


def renamed(conn: Connection, type_id: str, old: str, new: str) -> None:
    """A renamed property keeps its labels, under both names."""
    has = set(conn.execute(sa.select(ON.label_id).where(ON.object_type_id == type_id, ON.property == new)).scalars())
    for lid in conn.execute(sa.select(ON.label_id).where(ON.object_type_id == type_id, ON.property == old)).scalars().all():
        if lid not in has:
            conn.execute(T.label_properties.insert().values(label_id=lid, object_type_id=type_id, property=new))


def on_properties(conn: Connection, ws: str) -> dict[tuple[str, str], list[str]]:
    names = dict(conn.execute(sa.select(L.id, L.name).where(L.workspace_id == ws)).all())
    out: dict[tuple[str, str], list[str]] = defaultdict(list)
    for lid, pairs in covered(conn, ws).items():
        for pair in pairs:
            out[pair].append(names[lid])
    return {k: sorted(v) for k, v in out.items()}


def listed(conn: Connection, ws: str) -> dict:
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
    items = []
    for r in conn.execute(sa.select(T.labels).where(L.workspace_id == ws).order_by(L.name)):
        covers, names = [], []
        for t in types:
            for p in t.properties:
                at = (t.id, p["name"])
                if at in pairs[r.id]:
                    covers.append({"object_type_id": t.id, "type": t.name, "property": p["name"], "chosen": at in chosen[r.id]})
                elif content.of(p) & set(r.kinds):
                    names.append({"type": t.name, "property": p["name"]})
        items.append({"id": r.id, "name": r.name, "kinds": r.kinds, "covers": covers, "not_covered": names, "people": people[r.id]})
    return {"items": items, "kinds": [{"kind": k, "title": v} for k, v in content.KINDS.items()]}
