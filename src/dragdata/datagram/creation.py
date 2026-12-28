"""Actions that create a record: a follow-up on a customer, a credit note on an invoice.

A new record belongs to the object the action was run on and is linked to it, or stands on its own if the action
starts from nothing. It holds only what the
person or agent filled in, with the same kind of evidence as an edit made by hand, so a file loaded later
that has the same identity adds to it. Undoing the run hides it again, unless something else has used it since.

An action can also change the record that has the number already, and create one only if there is none. Whoever runs or
approves it is told which of the two it is, and nothing happens if that is no longer so.
"""
from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from . import attached, knowledge, link_history, link_limits, lists
from .actions import (ActionDefinition, ActionError, AlreadyLinked, CreateEdit, LinkedError, about_to_run, add_properties,
                      connect, set_property)
from .discovery import property_name
from .pipeline import ensure_link_type, ensure_object_type, jsonable, object_id_for, recompute_objects, type_id_for
from .profiling import normalize_key, singular, tokens
from .renames import FIXED

if TYPE_CHECKING:
    from .interfaces import Target
    from .visibility import View

MOVED = "A record with this number was added or went away since."
_LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # none that look alike


# --------------------------------------------------------------------------- saving the definition
def resolve(conn: Connection, ws: str, about: Target, d: ActionDefinition, e: CreateEdit, user: dict) -> CreateEdit:
    """``e`` naming the stored type and link of the records it creates. Both are added if they are new."""
    if d.starts_from == "nothing" and about.is_interface:
        return e  # each of its types gets its own version, see ``actions.per_type``
    if about.is_interface:
        raise ActionError(f"{about.name} covers several types, which have different links. "
                          "To create records too, make the action for one type")
    kinds = {p.name: p.type if not p.several else "list" for p in d.parameters}
    type_id = e.object_type_id
    if e.new_type:
        concept = singular(" ".join(tokens(e.new_type)))
        type_id = type_id_for(ws, concept)
        if type_id not in G._type_map(conn, ws):
            # Called by the first text a person fills in, such as the subject. Without one it is called by its number.
            title = next((v.property for v in e.values if v.parameter and kinds[v.parameter] == "text"), None)
            key = property_name(f"{concept} id")
            if e.key is None and any(v.property.casefold() == key.casefold() for v in e.values):
                raise ActionError(f"{key} is the number DataGram gives each new record. Choose another name")
            ensure_object_type(conn, ws, concept, key_property=key, title_property=title, origin="action",
                               status="approved", description=f"Created by the action {d.title}",
                               properties=[{"name": key, "type": "text", "sources": [f"action {d.name}"]}])
    t = G._type_map(conn, ws).get(type_id or "")
    if t is None:
        raise ActionError("The type of record to create was not found", 404)
    if t["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {t['name']} itself, so an action cannot create one")
    if not t["key_property"]:
        raise ActionError(f"Nothing identifies a {t['name']}, so an action cannot create one")
    if any(v.property == t["key_property"] for v in e.values):
        raise ActionError(f"{t['key_property']} identifies each {t['name']}. Say which input holds it as the key instead")
    add_properties(conn, ws, t["id"], d.name, e.values, [*d.parameters, *d.lookups], user)
    if d.starts_from == "nothing":
        return e
    direction = e.direction or "in"
    if e.link_type_id:
        lt = G._link_type_map(conn, ws).get(e.link_type_id)
        ends = lt and (lt["source_type_id"], lt["target_type_id"])
        if lt is None or lt["status"] == "rejected" or ends not in ((about.id, t["id"]), (t["id"], about.id)):
            raise ActionError(f"No such link joins {about.name} and {t['name']}")
        if about.id != t["id"]:
            direction = "out" if ends[0] == about.id else "in"
            if e.direction not in (None, direction):
                raise ActionError(f"“{lt['name']}” does not run in that direction from {about.name}")
        elif e.direction is None:
            raise ActionError(f"“{lt['name']}” joins two of the same type, so say the direction: out or in")
        link = e.link_type_id
    else:
        name = e.link_name or f"{t['name']} → {about.name}"
        source, target = (about.id, t["id"]) if direction == "out" else (t["id"], about.id)
        link = ensure_link_type(conn, ws, source, target, f"manual:{name}"[:120], name, f"Created by the action {d.title}",
                                status="approved")
        if G._link_type_map(conn, ws)[link]["status"] == "rejected":
            raise ActionError(f"The link “{name}” was rejected. Choose another name")
    return e.model_copy(update={"object_type_id": t["id"], "new_type": None, "link_type_id": link, "link_name": None,
                                "direction": direction})


# --------------------------------------------------------------------------- running it
def lock_types(conn: Connection, d: ActionDefinition) -> None:
    """Take turns with files that load the same types, so that both cannot create one record at once.

    Before any object is locked, which is the order a file uses too."""
    ids = sorted({e.object_type_id for e in d.edits if isinstance(e, CreateEdit) and e.object_type_id})
    if ids:
        ot = T.object_types.c
        conn.execute(sa.select(ot.id).where(ot.id.in_(ids)).order_by(ot.id).with_for_update(key_share=True)).all()


def _same(conn: Connection, ws: str, t: dict, key: str, change: bool = False) -> sa.Row | None:
    """The stored record with this identity. One that is hidden can be created again, and with ``change`` one that is
    there can be changed; any other is refused."""
    o = T.objects.c
    row = conn.execute(sa.select(T.objects).where(
        o.workspace_id == ws, o.object_type_id == t["id"], o.key_value == key).with_for_update()).first()
    if row is not None and row.status == "deleted":
        raise ActionError(f"{t['name']} {key} was deleted. Undo that instead of creating it again", 409)
    if row is not None and change and row.status == "merged":
        raise ActionError(f"{t['name']} {key} was merged into another record. Use the number of that one", 409)
    if row is not None and row.status != "retired" and not (change and row.status == "active"):
        raise ActionError(f"{t['name']} {key} already exists", 409)
    return row


def _given_key(t: dict, given: Any) -> str:
    key = normalize_key(given)
    if key is None or len(key) > 300:
        raise ActionError(f"{t['key_property']} must be a name or number of at most 300 characters")
    return key


def may_change(d: ActionDefinition) -> bool:
    return any(isinstance(e, CreateEdit) and e.if_exists for e in d.edits)


def check(conn: Connection, ws: str, d: ActionDefinition, params: dict, about_id: str | None) -> list[sa.Row | None]:
    """Refuse a record that already exists, or one link too many, while the person or agent can still correct it.

    Returns the record that each such edit changes instead, or None where it creates one."""
    types = G._type_map(conn, ws)
    out: list[sa.Row | None] = []
    for e in d.edits:
        if not isinstance(e, CreateEdit):
            continue
        there = None
        if e.key and e.key in params:
            t = types[e.object_type_id or ""]
            there = _same(conn, ws, t, _given_key(t, params[e.key]), bool(e.if_exists))
        there = there if there is not None and there.status == "active" else None
        out.append(there)
        other = there.id if there else None
        if about_id and other == about_id:
            raise ActionError(f"{there.title} is the record this is run on, and it cannot be linked to itself", 409)
        ends = (about_id, other) if e.direction == "out" else (other, about_id)
        if there and _linked(conn, e.link_type_id, *ends):
            continue
        if about_id and (why := link_limits.problem(conn, ws, e.link_type_id or "", *ends)):
            raise LinkedError(why, 409)  # the limit or the other link can go, so a rule tries again
    return out


def _linked(conn: Connection, link_type_id: str | None, source_id: str | None, target_id: str | None) -> bool:
    lk = T.links.c
    return conn.execute(sa.select(lk.id).where(lk.link_type_id == link_type_id, lk.source_id == source_id,
                                               lk.target_id == target_id, lk.status == "active")).first() is not None


def shown(conn: Connection, ws: str, name: str, object_id: str | None, parameters: dict, view: View, who: dict) -> dict:
    """Which records the action would change and not create, with what they hold now in the properties it fills in, for
    the person about to run it. And why it would be refused, if so."""
    d, obj, params = about_to_run(conn, ws, name, object_id, parameters, view, who)
    types = G._type_map(conn, ws)
    try:
        there = check(conn, ws, d, params, obj.id)
    except ActionError as exc:
        return {"items": [], "refused": str(exc)}
    made = [e for e in d.edits if isinstance(e, CreateEdit)]
    return {"refused": None, "items": [{
        "type": types[e.object_type_id or ""]["name"],
        "record": {"id": r.id, "title": r.title, "now": [
            {"property": v.property, "value": (r.properties or {}).get(v.property)} for v in e.values
            if not v.source or v.source in params or v.lookup]} if r else None} for e, r in zip(made, there, strict=True)]}


def names(conn: Connection, ws: str, d: ActionDefinition) -> list[str]:
    """The type of each record it creates, for the person who approves."""
    types = G._type_map(conn, ws)
    return [types[e.object_type_id or ""]["name"] for e in d.edits if isinstance(e, CreateEdit)]


def create_or_change(conn: Connection, ws: str, e: CreateEdit, about_id: str | None, given: Any, values: dict[str, Any],
                     actor: str, note: str) -> tuple[str, list[dict]]:
    """The id of the record and what was done: one is created, or the one that is there gets the values that differ."""
    if e.if_exists and given is not None:
        t = G._type_map(conn, ws)[e.object_type_id or ""]
        old = _same(conn, ws, t, _given_key(t, given), True)
        if old is not None and old.status == "active":
            return old.id, _change(conn, ws, e, old, about_id, values, actor, note)
    made = create(conn, ws, e, about_id, given, values, actor, note)
    return made["object_id"], [made]


def _change(conn: Connection, ws: str, e: CreateEdit, old: sa.Row, about_id: str | None, values: dict[str, Any],
            actor: str, note: str) -> list[dict]:
    done = [{**set_property(conn, ws, old.id, p, v, actor, note), "object_type_id": old.object_type_id}
            for p, v in values.items() if (old.properties or {}).get(p) != jsonable(v)]
    if about_id:
        source, target = (about_id, old.id) if e.direction == "out" else (old.id, about_id)
        try:
            link = connect(conn, ws, e.link_type_id or "", source, target, actor)
        except AlreadyLinked:
            return done
        name = G._link_type_map(conn, ws)[e.link_type_id or ""]["name"]
        done.append({"op": "add_link", "link_id": link, "source_id": source, "target_id": target, "name": name})
    return done


def create(conn: Connection, ws: str, e: CreateEdit, about_id: str | None, given: Any, values: dict[str, Any], actor: str,
           note: str) -> dict:
    """Create one record and link it to ``about_id``, if there is one. ``given`` is its identity, or None to number it here."""
    t = G._type_map(conn, ws)[e.object_type_id or ""]
    if given is None:
        given = "".join(w[0] for w in tokens(t["name"])).upper()[:4] + "-" + "".join(secrets.choice(_LETTERS) for _ in range(8))
    given = str(given).strip()
    key, now = _given_key(t, given), T.now()
    old = _same(conn, ws, t, key)
    oid = old.id if old else object_id_for(ws, t["id"], key)
    if old is None:
        conn.execute(T.objects.insert().values(
            id=oid, workspace_id=ws, object_type_id=t["id"], key_value=key, title=given[:400], properties={}, conflicts=[],
            status="active", version=0, source_count=0, is_stub=False, created_at=now, updated_at=now))
    else:
        conn.execute(T.objects.update().where(T.objects.c.id == oid).values(title=given[:400], is_stub=False))
        if old.is_stub:
            conn.execute(T.object_described.insert().values(id=T.new_id("od"), object_id=oid, since=now))
    kinds = {p["name"]: p.get("type") for p in t["properties"]}
    for p, v in values.items():
        if kinds.get(p) == attached.KIND and (why := attached.problem(conn, oid, p, v)):
            raise ActionError(why, 409 if isinstance(v, attached.Held) else 422)
        if isinstance(v, list) and not lists.element(kinds.get(p)):
            raise ActionError(f"{p} holds one value, and got a list", 409)
    facts = {t["key_property"]: given, **{p: lists.as_kept(v, kinds.get(p)) for p, v in values.items()}}
    if wrong := next((f"{p} {why}" for p, v in facts.items() if (why := lists.misfit(v, kinds.get(p)))), None):
        raise ActionError(wrong)
    rows = [{"id": T.new_id("as"), "workspace_id": ws, "object_id": oid, "original_object_id": oid, "property": p,
             "value": jsonable(v), "record_id": None, "file_id": None, "source_column": None, "transform": "manual_edit",
             "location": {"actor": actor, "note": note}, "active": True, "created_at": now} for p, v in facts.items()]
    conn.execute(T.assertions.insert(), rows)
    recompute_objects(conn, ws, {oid}, None, f"created by {actor}")
    link = None
    if about_id:
        source, target = (about_id, oid) if e.direction == "out" else (oid, about_id)
        link = connect(conn, ws, e.link_type_id or "", source, target, actor)
    title = conn.execute(sa.select(T.objects.c.title).where(T.objects.c.id == oid)).scalar_one()
    return {"op": "create_object", "object_id": oid, "object_type_id": t["id"], "type": t["name"], "key": key, "title": title,
            "values": [{"property": p, "value": jsonable(v)} for p, v in facts.items()],
            "assertion_ids": [r["id"] for r in rows], "link_id": link}


def undo(conn: Connection, ws: str, effect: dict, actor: str) -> None:
    """Hide a created record again. Refuses once anything else has added to it or is linked to it."""
    oid, mine = effect["object_id"], set(effect["assertion_ids"])
    a, lk = T.assertions, T.links
    obj = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == oid)
                       .with_for_update()).first()
    if obj is None or obj.status != "active":
        raise ActionError(f"{effect['title']}, which this created, was merged or removed since. Undo that first", 409)
    held = set(conn.execute(sa.select(a.c.id).where(a.c.object_id == oid, a.c.active.is_(True))).scalars())
    if held != mine:
        raise ActionError(f"{obj.title}, which this created, was changed since. Undo that change first", 409)
    if conn.execute(sa.select(lk.c.id).where(sa.or_(lk.c.source_id == oid, lk.c.target_id == oid), lk.c.status == "active",
                                             lk.c.id != effect["link_id"]).limit(1)).first():
        raise ActionError(f"Other records were linked to {obj.title}, which this created. Remove those links first", 409)
    knowledge.stop(conn, ws, a.c.object_id == oid, a.c.id.in_(mine))
    if effect["link_id"]:
        link_history.changing_ids(conn, [effect["link_id"]])
    conn.execute(lk.update().where(lk.c.workspace_id == ws, lk.c.id == effect["link_id"]).values(
        status="removed", updated_at=T.now()))
    recompute_objects(conn, ws, {oid}, None, f"undone by {actor}", {oid})
