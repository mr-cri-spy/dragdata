"""Object types, properties and links that a person writes down, before there is a file or without one.

DataGram proposes an ontology from files. Someone who knows what they need can also say it first: an Asset is identified by
its tag, has a price and is held by an Employee. What is said by hand counts more than what a file looks like. A later file
follows it (``follow``): the type's key stays its key when the file calls it something else, a value is read as the kind that
was said, and a column that was named as a link becomes one.

What is no longer wanted can be deleted while nothing holds a value for it and nothing uses it. Values are never deleted here.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Annotated, Any, Literal, get_args

import sqlalchemy as sa
from pydantic import Field, field_validator, model_validator
from sqlalchemy.engine import Connection

from . import code_functions as CF
from . import db as T
from . import graphops as G
from . import labels, value_links
from .actions import ActionError, _Strict
from .areas import KIND as AREA
from .areas import shape
from .auth import membership
from .attached import KIND as FILE
from .attached import MANY
from .discovery import ColumnMapping, TablePlan, _title_column, plan_table, property_name
from .extract import Table
from .interfaces import _one_at_a_time
from .lists import GROUPED, element, fields, problem, read
from .places import point
from .pipeline import _record_ontology_change, ensure_link_type, ensure_object_type, jsonable, recompute_objects, type_id_for
from .profiling import CODE, is_code, normalize_key, pascal, singular, table_concept, tokens
from .renames import FIXED, current_names
from .shared_properties import types_with
from .visibility import View

ORIGIN = "by hand"
GROUPS = re.compile(GROUPED)
COLUMN = "column:"  # how a link says which column of a file fills it in
NO_NAME = {FILE: "a file", MANY: "files", AREA: "an area"}  # what neither identifies a record nor names it
MAX_PROPERTIES = 200  # that a person can add to one type
_NAME = r"^[A-Za-z][A-Za-z0-9_]{0,79}$"


Kind = Literal["text", "integer", "decimal", "date", "datetime", "boolean", "email", "place", "area", "file", "list of text", "list of decimal", "list of date", "list of place", "list of file"]


class NewProperty(_Strict):
    name: str = Field(pattern=_NAME)
    type: Kind | Annotated[str, Field(pattern=GROUPED, max_length=2_000)] = "text"
    description: str = Field(default="", max_length=1000)

    @field_validator("type")
    @classmethod
    def _fields(cls, v: str) -> str:
        if why := problem(v):
            raise ValueError(why)
        return v


class AnyProperty(NewProperty):
    """One that may be there already, with a kind that only files give, such as a web address."""
    name: str = Field(min_length=1, max_length=120)  # in any script, as files have it
    type: str = Field(default="text", max_length=2_000)


class NewType(_Strict):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2000)
    key: str = Field(pattern=_NAME)  # the property that says which record it is
    title: str | None = Field(default=None, pattern=_NAME)  # the property that a record is called by
    properties: list[NewProperty] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _shape(self) -> NewType:
        names = [p.name.casefold() for p in self.properties]
        if len(set(names)) != len(names):
            raise ValueError("A property is listed twice")
        if self.title and self.title not in {self.key, *(p.name for p in self.properties)}:
            raise ValueError(f"{self.title} is not one of the properties")
        if any(p.name.casefold() == self.key.casefold() and (element(p.type) or p.type in NO_NAME) for p in self.properties):
            raise ValueError(f"{self.key} identifies a record, so it holds one value")
        if any(p.name == self.title and p.type in NO_NAME for p in self.properties):
            raise ValueError(f"{self.title} holds a file or an area, and a record is not called by one")
        if any(p.name == self.title and fields(p.type) for p in self.properties):
            raise ValueError(f"{self.title} holds groups of fields, and a record is not called by those")
        if any(p.name == "name" for p in self.properties) and self.title != "name":
            raise ValueError("“name” is what a record is called, so choose it as the title or call the property something else")
        return self


class NewLink(_Strict):
    name: str = Field(min_length=1, max_length=100)
    source_type_id: str = Field(max_length=40)
    target_type_id: str = Field(max_length=40)
    description: str = Field(default="", max_length=1000)
    column: str | None = Field(default=None, min_length=1, max_length=100)  # of a file about the first type
    property: str | None = Field(default=None, min_length=1, max_length=value_links.LONGEST)  # of the first type, whose values identify the second
    target_property: str | None = Field(default=None, min_length=1, max_length=120)  # of the second type, where that is not its key


# --------------------------------------------------------------------------- saying it
def hold(conn: Connection, ws: str, type_id: str) -> None:
    """Until the end of the transaction nobody else writes down something here, and no file adds to this type."""
    _one_at_a_time(conn, ws)
    conn.execute(sa.select(T.object_types.c.id).where(T.object_types.c.workspace_id == ws, T.object_types.c.id == type_id).with_for_update()).all()


def _type(conn: Connection, ws: str, type_id: str) -> dict:
    """The type, held so that no file adds to it meanwhile."""
    t = T.object_types
    row = conn.execute(sa.select(t).where(t.c.workspace_id == ws, t.c.id == type_id).with_for_update()).mappings().first()
    if row is None:
        raise ActionError("Object type not found", 404)
    return dict(row)


def called(name: str) -> str:
    """One record of "Assets" is an Asset, as with a file of that name."""
    return pascal(singular(" ".join(tokens(name))))


def add_type(conn: Connection, ws: str, d: NewType, user: dict) -> dict:
    words = tokens(d.name)
    if not words:
        raise ActionError("Give the type a name with letters or digits")
    _one_at_a_time(conn, ws)
    concept, types, name = singular(" ".join(words)), G._type_map(conn, ws), called(d.name)
    if old := types.get(type_id_for(ws, concept)) or next((t for t in types.values() if t["name"].casefold() == name.casefold()), None):
        raise ActionError(f"There is already an object type {old['name']}" + (", which was rejected. Approve it instead" if old["status"] == "rejected" else ""), 409)
    said = {p.name.casefold(): p for p in d.properties}
    key = said.pop(d.key.casefold(), NewProperty(name=d.key))
    tid = ensure_object_type(conn, ws, concept, key_property=key.name, title_property=d.title, origin=ORIGIN, status="approved",
                             description=d.description.strip(), properties=[_stored(p) for p in (key, *said.values())])
    return {"id": tid, "name": name}


def _stored(p: NewProperty | AnyProperty) -> dict:
    return {"name": p.name, "type": p.type, "sources": [], "declared": True, **({"description": d} if (d := p.description.strip()) else {})}


def save_property(conn: Connection, ws: str, type_id: str, d: NewProperty | AnyProperty, user: dict) -> dict:
    """Add a property, or change what it means and, while it has no values, its kind."""
    _one_at_a_time(conn, ws)
    t = _type(conn, ws, type_id)
    if t["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {t['name']} itself, so its properties are fixed", 409)
    if t["status"] == "rejected":
        raise ActionError(f"{t['name']} was rejected. Approve it first", 409)
    old = next((p for p in t["properties"] if p["name"] == d.name), None)
    if d.type not in get_args(Kind) and (problem(d.type) or not GROUPS.fullmatch(d.type)) and d.type != (old or {}).get("type"):
        raise ActionError(f"{d.type} is no kind that can be chosen. You can use {', '.join(get_args(Kind))}, or groups such as list of (name: text, since: date)")
    if (d.type in NO_NAME or fields(d.type)) and d.name == "name":
        raise ActionError(f"“name” is what a record is called, and a record is not called by {NO_NAME.get(d.type, 'groups of fields')}")
    if old is None:
        if not re.fullmatch(_NAME, d.name):
            raise ActionError("Use letters from A to Z, digits and underscores, and start with a letter")
        _name_free(conn, t, d.name)
        if sum(bool(p.get("declared")) for p in t["properties"]) >= MAX_PROPERTIES:
            raise ActionError(f"At most {MAX_PROPERTIES} properties of a type can be added by hand")
        props, change = [*t["properties"], _stored(d)], {"op": "add_properties", "type": t["name"], "properties": [d.name]}
    else:
        _may_see(conn, ws, t, d.name, user)
        if types_with(conn, ws, type_id, d.name):
            raise ActionError(f"{d.name} is a shared property. Change it under Shared properties", 409)
        if (element(d.type) or d.type in NO_NAME) and d.name == t["key_property"]:
            raise ActionError(f"{d.name} identifies each {t['name']}, so it holds one value")
        if (d.type in NO_NAME or fields(d.type)) and d.name == t["title_property"]:
            raise ActionError(f"A {t['name']} is called by its {d.name}, and a record is not called by {NO_NAME.get(d.type, 'groups of fields')}")
        if fields(d.type) and old.get("group"):
            raise ActionError(f"{d.name} is in the group {old['group']['name']}, so it cannot hold groups of fields itself")
        had = [*fields(old.get("type")).items()]  # new fields come after them, as a cell is read in their order
        more = had and [*fields(d.type).items()][:len(had)] == had
        if d.type != old.get("type") and not more:
            _unfilled(conn, ws, t, d.name, "so its kind stays as it is")
            _unused(conn, ws, t, d.name, "so its kind stays as it is", user)
        new = {k: v for k, v in old.items() if k != "description"} | {k: v for k, v in _stored(d).items() if k != "sources"}
        if d.type == old.get("type") and not old.get("declared"):
            new.pop("declared")  # only the words were changed, so files go on deciding its kind
        if new == old:
            return {}
        if d.type != old.get("type"):
            new.pop("format", None)  # it was chosen for the other kind
        props = [new if p["name"] == d.name else p for p in t["properties"]]
        change = {"op": "change_property", "type": t["name"], "property": d.name, "kind": d.type}
    values = {"properties": jsonable(props), "version": t["version"] + 1, "updated_at": T.now()}
    if old is None and d.name == "name":
        values["title_property"] = "name"
    conn.execute(T.object_types.update().where(T.object_types.c.id == type_id).values(**values))
    _record_ontology_change(conn, ws, change, actor=user["email"])
    if "title_property" in values:
        recompute_objects(conn, ws, set(conn.execute(sa.select(T.objects.c.id).where(T.objects.c.object_type_id == type_id)).scalars()), None, "title property chosen")
    return {}


def _tells_apart(conn: Connection, dataset_id: str, column: str) -> bool:
    """Whether every row of a table has its own value here, compared as keys are. A row without one would have no record."""
    r, seen = T.records.c, set()
    for data in conn.execute(sa.select(r.data).where(r.dataset_id == dataset_id).execution_options(yield_per=1000)).scalars():
        k = normalize_key(data.get(column))
        if k is None or k in seen:
            return False
        seen.add(k)
    return True


def choose_key(conn: Connection, ws: str, type_id: str, name: str, user: dict) -> list[dict]:
    """Say what identifies the records of a type whose files had no key that DataGram could tell. Returns those files.

    The records that are here were known by all they say. Once their files are read again they are known by this property,
    and the old ones step back. What a person did to one of them would be left behind with it, so then it is refused."""
    _one_at_a_time(conn, ws)
    T.hold(conn, T.object_types, T.object_types.c.id == type_id)  # before the look at what was done by hand: see graphops.replaced_soon
    t = _type(conn, ws, type_id)
    if t["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {t['name']} itself, so what identifies it is fixed", 409)
    if t["status"] == "rejected":
        raise ActionError(f"{t['name']} was rejected. Approve it first", 409)
    if t["key_property"]:
        raise ActionError(f"Each {t['name']} is identified by its {t['key_property']} already", 409)
    p = next((p for p in t["properties"] if p["name"] == name), None)
    if p is None:
        raise ActionError(f"{t['name']} has no property {name}", 404)
    _may_see(conn, ws, t, name, user)
    if View.load(conn, ws).hides(type_id, name):
        raise ActionError(f"Some people cannot see {name}, so it cannot identify a record")
    if element(p.get("type")) or fields(p.get("type")) or p.get("type") in NO_NAME:
        raise ActionError(f"{name} does not hold one plain value, so it cannot identify a record")
    a, o, m, d, f, lk = T.assertions.c, T.objects.c, T.mappings.c, T.datasets.c, T.files.c, T.links.c
    ours = sa.select(o.id).where(o.object_type_id == type_id)
    by_hand = set(conn.execute(sa.select(a.object_id).distinct().where(a.object_id.in_(ours), a.active.is_(True), a.file_id.is_(None))).scalars())
    by_hand |= set(conn.execute(ours.where(o.status.in_(("merged", "deleted")))).scalars())
    mine = set(conn.execute(ours).scalars())
    for link in conn.execute(sa.select(lk.source_id, lk.target_id, lk.status, lk.evidence).where(
            lk.workspace_id == ws, lk.status != "removed", sa.or_(lk.source_id.in_(ours), lk.target_id.in_(ours)))):
        if link.status == "cut" or any(not e.get("file_id") for e in link.evidence):
            by_hand |= {link.source_id, link.target_id} & mine
    if by_hand:
        raise ActionError(f"Somebody changed, linked, merged or deleted {_several(len(by_hand), 'record', 'records')} of {t['name']} by hand, and that would be lost "
                          "when the files are read again", 409)
    tables: dict[str, Any] = {}
    fed: dict[str, list[str]] = defaultdict(list)
    for r in conn.execute(sa.select(d.id, d.file_id, f.filename, m.source_column, m.property_name).select_from(
            T.datasets.join(T.files, f.id == d.file_id).outerjoin(T.mappings, sa.and_(m.dataset_id == d.id, m.object_type_id == type_id, m.kind == "property"))).where(
            d.workspace_id == ws, d.object_type_id == type_id, f.deleted_at.is_(None), f.status.not_in(("SUPERSEDED", "DUPLICATE"))).order_by(f.created_at, d.id)):
        tables[r.id] = r
        if r.property_name == name:
            fed[r.id].append(r.source_column)
    for i, r in tables.items():
        if not fed[i]:
            raise ActionError(f"{r.filename} has no column for {name}, so its rows could not be told apart", 409)
        if conn.execute(sa.select(T.made_files.c.file_id).where(T.made_files.c.file_id == r.file_id)).first():
            raise ActionError(f"{r.filename} is combined from other tables, and its rows are identified by what they are combined by", 409)
        if not any(_tells_apart(conn, i, c) for c in fed[i]):
            raise ActionError(f"{name} is empty in some rows of {r.filename}, or the same in several, so it does not identify them", 409)
    props = [{**x, "identifies": True} if x["name"] == name else x for x in t["properties"]]
    conn.execute(T.object_types.update().where(T.object_types.c.id == type_id).values(
        properties=jsonable(props), key_property=name, version=t["version"] + 1, updated_at=T.now()))
    _record_ontology_change(conn, ws, {"op": "choose_key", "type": t["name"], "property": name}, actor=user["email"])
    return [{"id": i, "name": n} for i, n in {r.file_id: r.filename for r in tables.values()}.items()]


def _name_free(conn: Connection, t: dict, name: str) -> None:
    if any(p["name"].casefold() == name.casefold() for p in t["properties"]):
        raise ActionError(f"{t['name']} already has a property {name}", 409)
    if now := current_names(t["properties"]).get(name):
        raise ActionError(f"{name} of {t['name']} is now called {now}", 409)
    f = T.calculated_properties.c
    if any(n.casefold() == name.casefold() for n in conn.execute(sa.select(f.name).where(f.object_type_id == t["id"])).scalars()):
        raise ActionError(f"A formula of {t['name']} is already called {name}", 409)
    if name == "name" and t["title_property"]:
        raise ActionError(f"“name” is what a record is called, and a {t['name']} is called by its {t['title_property']}")


def _may_see(conn: Connection, ws: str, t: dict, name: str, user: dict) -> None:
    if View.load(conn, ws, membership(conn, ws, user) or "viewer", user["id"]).hides(t["id"], name):
        raise ActionError(f"You may not see {name}, so an owner has to change it", 403)


def add_link(conn: Connection, ws: str, d: NewLink, user: dict) -> dict:
    _one_at_a_time(conn, ws)
    types, name = G._type_map(conn, ws), " ".join(d.name.split())
    if not name:
        raise ActionError("Give the link a name")
    source, target = types.get(d.source_type_id), types.get(d.target_type_id)
    if source is None or target is None:
        raise ActionError("Object type not found", 404)
    if gone := next((t for t in (source, target) if t["status"] == "rejected"), None):
        raise ActionError(f"{gone['name']} was rejected. Approve it first", 409)
    links = [lt for lt in G._link_type_map(conn, ws).values() if lt["source_type_id"] == source["id"]]
    if any(lt["target_type_id"] == target["id"] and lt["name"].casefold() == name.casefold() for lt in links):
        raise ActionError(f"{source['name']} already has a link {name} to {target['name']}", 409)
    via = f"manual:{name}"
    if d.column and d.property:
        raise ActionError("A link goes by a column of a file or by a property, not both")
    goal = d.target_property if d.target_property != target["key_property"] else None
    if goal and not d.property:
        raise ActionError(f"Say which property of {source['name']} has the same values as {goal} of {target['name']}")
    if d.property:
        via = value_links.VALUES + _names_another(conn, ws, source, target, links, d.property, goal, user)
    elif d.column:
        if source["origin"] in FIXED or not target["key_property"]:
            raise ActionError(f"No column can fill in a link from {source['name']} to {target['name']}")
        via = COLUMN + property_name(d.column)
        if old := next((lt for lt in links if lt["via_property"] == via), None):
            raise ActionError(f"The column {d.column} already fills in the link {old['name']}", 409)
        if property_name(d.column) in {source["key_property"], *(k for k, v in current_names(source["properties"]).items() if v == source["key_property"])}:
            raise ActionError(f"{d.column} says which {source['name']} it is, so it cannot be a link too")
        held = current_names(source["properties"]).get(property_name(d.column), property_name(d.column))
        if View.load(conn, ws).hides(source["id"], held):  # a link shows the value to everyone, as the key of a record
            raise ActionError(f"Not everyone may see {held}, and a link would show it, so {d.column} cannot fill in a link", 409)
    lid = ensure_link_type(conn, ws, source["id"], target["id"], via[:120], name, d.description.strip() or "Added by hand", status="approved")
    if goal:
        conn.execute(T.link_goals.insert().values(link_type_id=lid, property=goal))
    return {"id": lid, **({"linked": value_links.tie(conn, ws, only=lid)} if d.property else {})}


def _names_another(conn: Connection, ws: str, source: dict, target: dict, links: list[dict], name: str, goal: str | None, user: dict) -> str:
    """The property, if its values can say which record of ``target`` is meant, by its key or by ``goal``."""
    for tid in sorted({source["id"], target["id"]}):  # held, so that a file that is being loaded is there before this or sees the link
        _type(conn, ws, tid)
    for t, prop in ((source, name), *([(target, goal)] if goal else [])):
        p = next((p for p in t["properties"] if p["name"] == prop), None)
        if p is None:
            raise ActionError(f"{t['name']} has no property {prop}", 404)
        _may_see(conn, ws, t, prop, user)
        if not value_links.plain(p.get("type")):
            raise ActionError(f"{prop} does not hold one plain value, so it cannot name a record")
    if source["origin"] in FIXED or not (goal or target["key_property"]):
        raise ActionError(f"No property can link {source['name']} to {target['name']}")
    if source["id"] == target["id"] and name == (goal or source["key_property"]):
        raise ActionError(f"{name} says which {source['name']} it is, so it would link each one to itself")
    if old := next((lt for lt in links if lt["target_type_id"] == target["id"] and lt["via_property"] == value_links.VALUES + name), None):
        raise ActionError(f"{name} already fills in the link {old['name']}", 409)
    everyone = View.load(conn, ws)
    for tid, prop in ((source["id"], name), *([(target["id"], goal)] if goal else [])):
        if everyone.hides(tid, prop):  # a link shows the value to everyone, as the key of a record or as that of the other end
            raise ActionError(f"Not everyone may see {prop}, and a link would show it, so it cannot fill in a link", 409)
    return name


# --------------------------------------------------------------------------- taking it back
def _several(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _unfilled(conn: Connection, ws: str, t: dict, name: str, so: str) -> None:
    """Refuse while a record has, or had, a value for the property, or a file in use feeds it."""
    a, o, m, d, f = T.assertions.c, T.objects.c, T.mappings.c, T.datasets.c, T.files.c
    if n := conn.execute(sa.select(sa.func.count(sa.distinct(a.object_id))).select_from(T.assertions.join(T.objects, o.id == a.object_id)).where(
            o.object_type_id == t["id"], a.property == name)).scalar_one():
        raise ActionError(f"{_several(n, 'record has or had', 'records have or had')} a value for {name}, {so}", 409)
    if file := conn.execute(sa.select(f.filename).select_from(T.mappings.join(T.datasets, d.id == m.dataset_id).join(T.files, f.id == d.file_id)).where(
            m.object_type_id == t["id"], m.property_name == name, f.deleted_at.is_(None), f.status != "SUPERSEDED").limit(1)).scalar():
        raise ActionError(f"{file} has a column for {name}, {so}", 409)


def _unused(conn: Connection, ws: str, t: dict, name: str | None, so: str, user: dict) -> None:
    """Refuse while a definition uses the property, or the type if there is no ``name``."""
    from .by_function import touches  # they build on what is defined here
    from .impact import usage
    role = membership(conn, ws, user) or "viewer"
    names = set(CF.ready(conn, ws))
    about = name or t["name"]
    if name is None and names:
        for n, f in CF.ready(conn, ws).items():
            if any(word.casefold() == t["name"].casefold() for word, *_ in f.names if word):
                raise ActionError(f"The function {n} uses {about}, {so}", 409)
    if name and name in touches(conn, ws, names, t["id"]):
        raise ActionError(f"A function in code uses {about}, {so}", 409)
    seen = usage(conn, ws, t["id"], role, View.load(conn, ws, role, user["id"])) or {}
    for shown, uses in ((True, seen["used_by"]), (False, (usage(conn, ws, t["id"], "owner") or seen)["used_by"])):
        for u in uses:
            if name is None and u["kind"] == "formula" and "." not in u["name"]:
                continue  # its own formulas go with it
            if name is None or any(r["property"] == name for r in u["reads"]):
                what = f"The {u['kind']} {u['title']}" if shown else "Something you may not see"
                raise ActionError(f"{what} uses {about}, {so}", 409)


def delete_property(conn: Connection, ws: str, type_id: str, name: str, user: dict) -> None:
    """Take a property off a type that never had a value for it. Who may see it is kept, for if it comes back."""
    _one_at_a_time(conn, ws)
    t = _type(conn, ws, type_id)
    if name not in {p["name"] for p in t["properties"]}:
        raise ActionError(f"{t['name']} has no property {name}", 404)
    _may_see(conn, ws, t, name, user)
    if t["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {t['name']} itself, so its properties are fixed", 409)
    if name in (t["key_property"], t["title_property"]):
        raise ActionError(f"{name} says {'which' if name == t['key_property'] else 'what'} {t['name']} it is, so it stays", 409)
    _unfilled(conn, ws, t, name, "so it stays")
    _unused(conn, ws, t, name, "so it stays", user)
    if by := value_links.of_type(conn, ws, type_id, [name]) or value_links.to_type(conn, ws, type_id, [name]):
        raise ActionError(f"The link {by[0].name} goes by {name}, so it stays", 409)
    conn.execute(T.object_types.update().where(T.object_types.c.id == type_id).values(
        properties=[p for p in t["properties"] if p["name"] != name], version=t["version"] + 1, updated_at=T.now()))
    _record_ontology_change(conn, ws, {"op": "delete_property", "type": t["name"], "property": name}, actor=user["email"])


def delete_type(conn: Connection, ws: str, type_id: str, user: dict) -> None:
    """Take away a type that never had a record, with its links."""
    _one_at_a_time(conn, ws)
    t, so = _type(conn, ws, type_id), "so it stays. You can reject it instead"
    if t["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {t['name']} itself, so it stays", 409)
    if n := conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(T.objects.c.object_type_id == type_id)).scalar_one():
        raise ActionError(f"There {'is or was' if n == 1 else 'are or were'} {_several(n, 'record', 'records')} of {t['name']}, {so}", 409)
    m, d = T.mappings.c, T.datasets.c
    if conn.execute(sa.select(m.id).where(m.object_type_id == type_id).limit(1)).first() or \
            conn.execute(sa.select(d.id).where(d.object_type_id == type_id).limit(1)).first():
        raise ActionError(f"A file has columns for {t['name']}, {so}", 409)
    if membership(conn, ws, user) != "owner" and any(conn.execute(sa.select(x.c.object_type_id).where(x.c.object_type_id == type_id).limit(1)).first()
                                                     for x in (T.property_visibility, T.label_properties, T.label_types)):
        raise ActionError(f"An owner chose who sees a part of {t['name']}, so an owner has to delete it", 403)
    others = labels.of_others(conn, ws, user["id"])
    if any(conn.execute(sa.select(x.c.label_id).where(x.c.object_type_id == type_id, x.c.label_id.in_(others)).limit(1)).first()
           for x in (T.label_properties, T.label_types)):
        raise ActionError(f"Others look after a label on {t['name']}, so one of them has to delete it", 403)
    _unused(conn, ws, t, None, "so it stays", user)
    for lt in G._link_type_map(conn, ws).values():
        if type_id in (lt["source_type_id"], lt["target_type_id"]):
            _link_unused(conn, ws, lt)
            if lt["source_type_id"] != type_id and value_links.property_of(lt["via_property"]):
                labels.outlast(conn, ws, lt["id"])
    conn.execute(T.label_types.delete().where(T.label_types.c.object_type_id == type_id))
    conn.execute(T.folder_types.delete().where(T.folder_types.c.object_type_id == type_id))
    conn.execute(T.object_types.delete().where(T.object_types.c.id == type_id))
    _record_ontology_change(conn, ws, {"op": "delete_object_type", "type": t["name"]}, actor=user["email"])


def _link_unused(conn: Connection, ws: str, lt: dict) -> None:
    so = "so it stays"
    by_values = value_links.property_of(lt["via_property"]) is not None  # what these joined is found again, so it can go
    if not by_values and any(conn.execute(sa.select(x.c.id).where(x.c.link_type_id == lt["id"]).limit(1)).first() for x in (T.links, T.link_states)):
        raise ActionError(f"Records are or were linked by {lt['name']}, {so}", 409)
    if conn.execute(sa.select(T.mappings.c.id).where(T.mappings.c.link_type_id == lt["id"]).limit(1)).first():
        raise ActionError(f"A file has a column for {lt['name']}, {so}", 409)
    x = T.detailed_links.c
    if name := conn.execute(sa.select(x.name).where(sa.or_(x.from_link == lt["id"], x.to_link == lt["id"])).limit(1)).scalar():
        raise ActionError(f"The link with details {name} uses {lt['name']}, {so}", 409)
    # A definition names a link by its id, so its text tells. Who wrote it can matter, so only its kind is said.
    for what, table in (("A metric or rule", T.measures), ("An action", T.action_types), ("An interface", T.interfaces),
                        ("A dashboard", T.dashboards), ("A saved exploration", T.explorations)):
        in_use = [table.c.status == "active"] if table is T.action_types else []
        if any(lt["id"] in str(d) for d in conn.execute(sa.select(table.c.definition).where(table.c.workspace_id == ws, *in_use)).scalars()):
            raise ActionError(f"{what} uses {lt['name']}, {so}", 409)
    from . import formulas, saved_sql  # they build on what is defined here
    types = {k: t["name"] for k, t in G._type_map(conn, ws).items()}
    ends = (lt["source_type_id"], lt["target_type_id"])
    words, at_ends = {w.casefold() for w in (lt["name"], *(types[e] for e in ends))}, {types[e].casefold() for e in ends}
    for n, code in CF.ready(conn, ws).items():  # which records it is about shows only when it runs
        if words & {w.casefold() for w in code.links} or "" in code.links and at_ends & {w.casefold() for w, *_ in code.names}:
            raise ActionError(f"The function {n} may use {lt['name']}, {so}", 409)
    for tid, fs in formulas.listed(conn, ws).items():
        for f in fs:
            if (tid in ends and any(x["type_id"] in ends for x in f["linked"])) or \
                    (f["linked"] and lt["name"].casefold() in f["formula"].casefold()):
                raise ActionError(f"The formula {types[tid]}.{f['name']} may use {lt['name']}, {so}", 409)
    if any(about == lt["id"] for q in saved_sql.uses(conn, ws) for about, _ in q["reads"]):
        raise ActionError(f"A saved query uses {lt['name']}, {so}", 409)


def delete_link(conn: Connection, ws: str, link_id: str, user: dict) -> None:
    """Take away a link that never joined two records, or one that only the values of a property made."""
    _one_at_a_time(conn, ws)
    lt = conn.execute(sa.select(T.link_types).where(T.link_types.c.workspace_id == ws, T.link_types.c.id == link_id).with_for_update()).mappings().first()
    if lt is None:
        raise ActionError("Link type not found", 404)
    _link_unused(conn, ws, dict(lt))
    if value_links.property_of(lt["via_property"]) and not value_links.taken_back(conn, link_id):
        raise ActionError(f"Somebody linked or unlinked records of {lt['name']} by hand, so it stays", 409)
    for tid in sorted({lt["source_type_id"], lt["target_type_id"]}):  # held, so that a label that comes now is there before this or after it
        _type(conn, ws, tid)
    if value_links.property_of(lt["via_property"]):
        labels.outlast(conn, ws, link_id)
    conn.execute(T.link_types.delete().where(T.link_types.c.id == link_id))
    _record_ontology_change(conn, ws, {"op": "delete_link_type", "name": lt["name"]}, actor=user["email"])


# --------------------------------------------------------------------------- how it is now, for a change that waits
def type_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    t = G._type_map(conn, ws).get(at or type_id_for(ws, singular(" ".join(tokens(body.name)))))
    return {"description": t["description"], "properties": [p["name"] for p in t["properties"]]} if t else None


def property_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    t = G._type_map(conn, ws).get(at)
    p = next((p for p in t["properties"] if p["name"] == body.name), None) if t else None
    return {"name": body.name, "type": p.get("type"), "description": p.get("description", "")} if p else None


def link_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    lt = G._link_type_map(conn, ws).get(at) if at else None
    return {"name": lt["name"], "source_type_id": lt["source_type_id"], "target_type_id": lt["target_type_id"], "description": lt["rationale"]} if lt else None


# --------------------------------------------------------------------------- what a file makes of it
NUMBERS = ("integer", "decimal")


class Said:
    """What people wrote down about the types of a workspace, by concept."""

    def __init__(self, conn: Connection, ws: str):
        ot, lk = T.object_types.c, T.link_types.c
        self.keys: dict[str, str] = {}
        self.names: dict[str, dict[str, str]] = {}  # a former name of a property -> the name now
        self.kinds: dict[str, dict[str, str]] = {}
        self.holds: dict[str, dict[str, str]] = {}  # what every property holds, whoever said so
        self.links: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)  # concept -> column -> (concept, link type)
        concept, target_keys = {}, {}
        for r in conn.execute(sa.select(ot.id, ot.concept, ot.key_property, ot.origin, ot.status, ot.properties).where(ot.workspace_id == ws)):
            concept[r.id], target_keys[r.concept] = r.concept, r.key_property
            self.names[r.concept] = current_names(r.properties)
            self.kinds[r.concept] = {p["name"]: p["type"] for p in r.properties if p.get("declared")}
            self.holds[r.concept] = {p["name"]: p["type"] for p in r.properties if p.get("type")}
            if r.key_property and (r.origin == ORIGIN or any(p.get("identifies") and p["name"] == r.key_property for p in r.properties)):
                self.keys[r.concept] = r.key_property
        for link in conn.execute(sa.select(lk.id, lk.source_type_id, lk.target_type_id, lk.via_property).where(
                lk.workspace_id == ws, lk.status != "rejected", lk.via_property.startswith(COLUMN, autoescape=True))):
            self.links[concept[link.source_type_id]][link.via_property.removeprefix(COLUMN)] = (concept[link.target_type_id], link.id)
        self.target_keys = target_keys
        self.view = View.load(conn, ws)  # what not everyone may see
        self.ids = {c: i for i, c in concept.items()}

    def __bool__(self) -> bool:
        return bool(self.keys or self.links or any(self.kinds.values()))

    @staticmethod
    def names_of(table: str) -> list[str]:
        """What the rows of a table can be, the most exact first: every word of its name, those that say something, the last."""
        return [singular(" ".join(tokens(table))), table_concept(table, whole=True), table_concept(table)]

    def concept_of(self, table: str) -> str:
        """The type that a table is about. One that was written down with the whole name comes before one with its last word."""
        names = self.names_of(table)
        return next((c for c in names if c in self.keys), names[-1])

    def about(self, concepts: set[str]) -> dict[str, tuple]:
        """What was said about these types, to see whether it is still the same."""
        return {c: (self.keys.get(c), self.kinds.get(c) or {}, self.links.get(c) or {}) for c in concepts}

    def one_name(self, plan: TablePlan) -> None:
        """The "Employee Name" of a salary sheet is the name of the employee, as in the list of employees. One file calls it ``name`` and the
        other ``employeeName``, so a type that has one of them so far goes on with it. One that has both stays as it is."""
        for m in plan.mappings:
            long = property_name(f"{m.concept} name")
            if m.kind not in ("property", "linked_property") or m.property_name not in ("name", long):
                continue
            other, held, now = long if m.property_name == "name" else "name", self.holds.get(m.concept, {}), self.names.get(m.concept, {})
            if other not in held or self._now(m) in held or now.get(other, other) != other or any(
                    x is not m and x.concept == m.concept and self._now(x) == other for x in plan.mappings):
                continue
            if plan.linked_titles.get(m.concept) == m.property_name:
                plan.linked_titles[m.concept] = other
            m.property_name = other

    def other_form(self, plan: TablePlan, profiles: dict[str, dict], rows: list[dict]) -> dict[str, bool]:
        """Columns of codes, such as mobile numbers, that were read as texts where their property holds numbers so far, or the other way
        round, and whether they are texts there. Otherwise the records of one type would hold 9876543210 as a number and as a text,
        and a query that compares them would fail."""
        out = {}
        for m in plan.mappings:
            held, now = self.holds.get(m.concept, {}).get(self._now(m)), profiles[m.column]
            if m.kind not in ("key", "property", "linked_property") or held is None:
                continue
            if held in NUMBERS and now.get("mark") == CODE:
                out[m.column] = False
            elif held not in NUMBERS and now["type"] in NUMBERS and is_code(m.column, [r.get(m.column) for r in rows], True):
                out[m.column] = True
        return out

    def planned(self, plan: TablePlan, profiles: dict[str, dict]) -> None:
        """What the properties hold once this table is loaded, for the tables after it in the same file."""
        for m in plan.mappings:
            if m.kind in ("key", "property", "linked_property", "link"):
                kind = "text" if m.kind == "link" else plan.kinds.get(m.column) or profiles[m.column]["type"]
                self.holds.setdefault(m.concept, {}).setdefault(self._now(m), kind)

    def _now(self, m: ColumnMapping) -> str:
        return self.names.get(m.concept, {}).get(m.property_name, m.property_name)

    def _closed(self, concept: str, m: ColumnMapping) -> bool:
        """Whether some people may not see what the column holds. As a link it would show it to them."""
        now, own = self.names.get(concept, {}), {property_name(m.column), m.property_name}
        return any(self.view.hides(self.ids.get(concept, ""), n) for p in own for n in (p, now.get(p, p)))

    def shows(self, plan: TablePlan) -> bool:
        """Whether a key or a link of this plan would show what not everyone may see."""
        return any(m.kind in ("key", "link") and self._closed(plan.concept, m) for m in plan.mappings)

    def shows_key(self, plan: TablePlan) -> bool:
        return any(m.kind == "key" and self._closed(plan.concept, m) for m in plan.mappings)

    def key_column(self, t: Table, profiles: dict[str, dict]) -> str | None:
        """The column that holds the key a person chose for the type this table is about."""
        concept = self.concept_of(t.name)
        if (key := self.keys.get(concept)) is None:
            return None
        return next((c for c in t.columns if self.names[concept].get(property_name(c), property_name(c)) == key and profiles[c]["count"]
                     and profiles[c]["null_rate"] <= 0.05 and profiles[c]["uniqueness"] >= 0.98), None)

    def known_column(self, t: Table) -> str | None:
        """The column that identified the records of this type so far, without a person having chosen it."""
        concept = self.concept_of(t.name)
        return next((c for c in t.columns if self.names.get(concept, {}).get(property_name(c), property_name(c)) == self.target_keys.get(concept)), None)

    def follow(self, plan: TablePlan, profiles: dict[str, dict], plain: set[str]) -> None:
        """Change how a table is read to what was said by hand."""
        named, own, now = self.links.get(plan.concept, {}), self.kinds.get(plan.concept, {}), self.names.get(plan.concept, {})
        for m in plan.mappings:
            closed = m.kind in ("property", "link") and self._closed(plan.concept, m)
            if closed and m.kind == "link":
                m.kind, m.concept, m.property_name, m.transform = "property", plan.concept, property_name(m.column), "trim"
                m.rationale = f"Not everyone may see '{m.column}', and as a link it would show what it holds, so it is a property of each {pascal(plan.concept)}"
            elif m.kind == "link" and property_name(m.column) not in named and (p := now.get(property_name(m.column), property_name(m.column))) in own:
                m.kind, m.concept, m.property_name, m.transform = "property", plan.concept, property_name(m.column), "trim"
                m.rationale = f"'{m.column}' was written down as {p}, a property of each {pascal(plan.concept)}, so it is no link"
            elif m.kind in ("property", "link") and m.column not in plain and (to := named.get(property_name(m.column))) \
                    and not closed:
                m.kind, m.concept, m.transform = "link", to[0], "normalize_key"
                m.property_name = self.target_keys.get(to[0]) or property_name(m.column)
                m.rationale = f"'{m.column}' was named by hand as the column that links to {pascal(to[0])}"
                plan.links[m.column] = to[1]
        linked = {(m.column, m.concept) for m in plan.mappings if m.kind == "link"}
        for m in plan.mappings:
            if m.kind == "linked_property" and (m.through, m.concept) not in linked:  # the column it described leads elsewhere now
                m.kind, m.concept, m.property_name = "property", plan.concept, property_name(m.column)
                m.rationale = f"'{m.column}' is an attribute of each {pascal(plan.concept)}"
        if plan.title_column in plan.links:
            plan.title_column = _title_column([m.column for m in plan.mappings if m.kind == "property"], plan.concept, set())
        for m in plan.mappings:
            self._own_key(m, plan)
            held = self.names.get(m.concept, {}).get(m.property_name, m.property_name)
            kind = self.kinds.get(m.concept, {}).get(held)
            if m.kind not in ("key", "property", "linked_property") or not kind:
                continue
            if not profiles[m.column].get("unread"):  # or the numbers that cannot be read are told already
                plan.declared[m.column] = kind
            if kind != profiles[m.column]["type"]:
                plan.kinds[m.column] = kind
                if m.kind != "key":
                    m.transform = "parse_number" if kind in ("integer", "decimal") else "parse_date" if kind in ("date", "datetime") else "split_list" if element(kind) else "trim"
        if plan.title_column and (element(plan.kinds.get(plan.title_column)) or plan.kinds.get(plan.title_column) in NO_NAME):
            plan.title_column = None  # a record is not called by a list, a file or an area

    def _own_key(self, m: ColumnMapping, plan: TablePlan) -> None:
        """asset_id in a file is the tag of an Asset, if a person said that its tag identifies it."""
        key = self.keys.get(m.concept)
        if m.kind not in ("key", "link") or key is None or m.column in plan.links:
            return
        now = self.names[m.concept]
        if now.get(m.property_name, m.property_name) != key and not any(
                x is not m and x.concept == m.concept and x.kind in ("property", "linked_property") and now.get(x.property_name, x.property_name) == key for x in plan.mappings):
            m.rationale += f". It fills in {key}, which was chosen by hand as what identifies each {pascal(m.concept)}"
            m.property_name = key


def plan_own(t: Table, profiles: dict[str, dict], concepts: set[str], about: str, key: str | None, repeats: set[str] | None = None,
             plain: set[str] | None = None, known: str | None = None, kept: dict[str, set[str]] | None = None) -> TablePlan:
    return plan_table(t.name, t.columns, profiles, concepts, rows=t.rows, repeats=repeats, plain=plain, own_key=key, about=about, known=known, kept=kept)


def misfits(plan: TablePlan, rows: list[dict], normal: Any) -> list[dict]:
    """The columns with values that are not of the kind that was said. ``normal`` reads one value as a kind."""
    fits: dict[str, Any] = {"integer": lambda v: isinstance(v, int), "decimal": lambda v: isinstance(v, (int, float)), "boolean": lambda v: isinstance(v, bool),
                            "date": lambda v: isinstance(v, str) and v[:4].isdigit() and v[4:5] == "-", "email": lambda v: "@" in str(v),
                            "place": lambda v: point(v) is not None, "area": lambda v: shape(v) is not None, "file": lambda v: False}
    fits["datetime"] = fits["date"]
    words = {"integer": "whole numbers", "decimal": "numbers", "boolean": "yes or no", "date": "dates", "datetime": "dates", "email": "email addresses", "place": "places", "area": "areas or lines", "file": "attached files"}
    out = []
    said_groups = {c: held for c, k in plan.kinds.items() if (held := fields(k))}
    for column, held in said_groups.items():
        odd = [i for i, r in enumerate(rows, start=1) if any(
            not isinstance(g, dict) or any(k in fits and n in g and not fits[k](g[n]) for n, k in held.items()) for g in read(r.get(column), plan.kinds[column]) or ())]
        if odd:
            out.append({"severity": "warning", "column": column, "code": "NOT_AS_SAID",
                        "message": f"{_several(len(odd), 'value does', 'values do')} not fit the fields {', '.join(held)} of {column}. The first is in row {odd[0]} of the table"})
    for column, said in {**plan.declared, **plan.kinds}.items():
        if column in said_groups:
            continue
        kind = element(said) or said
        odd = [i for i, r in enumerate(rows, start=1) if kind in fits and any(not fits[kind](v) for v in (
            read(r.get(column), said) or () if element(said) else (normal(r.get(column), column, kind),)) if v is not None)]
        if odd:  # the value itself stays out, as everyone in the workspace reads this
            out.append({"severity": "warning", "column": column, "code": "NOT_AS_SAID",
                        "message": f"{_several(len(odd), 'value is', 'values are')} not {words[kind]}, which is what {column} was said to hold. The first is in row {odd[0]} of the table"})
    return out
