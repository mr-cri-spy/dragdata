"""Changes to definitions: made at once, or first shown to an owner when the workspace asks for that.

Metrics, formulas, interfaces, shared properties, types, names, how values are shown, links with details, link limits and mappings are changed through ``ask``. An owner's change is
made at once. With ``review_definitions`` on, an editor's change is tried, taken back, and kept as a review task. The
owner can see what it would change (``effect``) and decides. It is then made as the editor asked for it (``approve``),
unless the definition has changed since. A task can also hold several changes, one after the other (``drafts``).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Callable, Collection, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from inspect import signature
from typing import Annotated, Any, Literal, NamedTuple

import sqlalchemy as sa
from fastapi import Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection, Engine

from . import areas, attached
from . import automations as AU
from . import code_functions as CF
from . import db as T
from . import detailed_links as DL
from . import formats as FM
from . import formulas as FX
from . import graphops as G
from . import interfaces as I
from . import folders, labels, link_limits, value_links
from . import measures as M
from . import modelling as MD
from . import shared_properties as SP
from . import together as TG
from . import dashboards as DB
from . import table_drafts as TD
from .actions import ActionDefinition, ActionError, retire_action_type, save_action_type, stored_action
from .auth import ROLES, membership, require_role
from .checked import Around
from .config import Settings
from .impact import Busy, taken_back
from .pipeline import _record_ontology_change, jsonable, recompute_objects
from .renames import RenameError, only_feeder, rename_property, why_not
from .visibility import View
from .visibility import renamed as rename_limit

KIND, SETTING = "definition", "review_definitions"
Draft = Annotated[str | None, Header(alias="X-DataGram-Draft", max_length=40)]  # the draft that a person works in


class TypePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["approved", "rejected", "proposed", "auto_approved"] | None = None
    title_property: str | None = Field(default=None, max_length=120)
    key_property: str | None = Field(default=None, min_length=1, max_length=120)  # what identifies a record, if nothing does yet


class MappingPatch(BaseModel):
    property_name: str | None = Field(default=None, min_length=1, max_length=120)
    status: Literal["approved", "rejected"] | None = None


class RenameBody(BaseModel):
    property: str = Field(min_length=1, max_length=120)
    to: str = Field(min_length=1, max_length=120)


class LinkLimitBody(BaseModel):
    one_target: bool = False
    one_source: bool = False


class Named(BaseModel):
    """For what is deleted by its name."""
    name: str


class OneVersion(Named):
    """For what is deleted as it was when the page was opened."""
    version: int


class By(NamedTuple):
    """Who a change is made as, and what they may see."""
    user: dict
    view: View
    role: str = "editor"
    asked: bool = False  # an owner decides about it, or it is only tried


# --------------------------------------------------------------------------- the changes
def _said(body: BaseModel) -> dict:
    return {k: v for k, v in body.model_dump().items() if v is not None}


def _save_measure(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    """``at`` is the folder where a new one is made."""
    new = at and _measure(conn, ws, body.name) is None
    mid = M.save(conn, ws, body, by.user, by.view)
    if new:
        _into(conn, ws, T.folder_measures, mid, at, by)
    return {"id": mid}


def _measure(conn: Connection, ws: str, name: str) -> str | None:
    m = T.measures.c
    return conn.execute(sa.select(m.id).where(m.workspace_id == ws, m.name == name)).scalar()


def _into(conn: Connection, ws: str, table: sa.Table, thing: str, folder: str, by: By) -> None:
    """Something new goes into a folder at once."""
    folders.stays(conn, ws, folder)
    if labels.shuts(conn, ws, folder, by.user["id"], by.role):
        raise ActionError("A security label covers that folder, and you do not hold it", 403)
    folders.made_in(conn, table, thing, folder)


def _delete_measure(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    mid = None if body.name in by.view.measures else _measure(conn, ws, body.name)
    if mid is None:
        raise ActionError("Metric or rule not found", 404)
    if users := M.used_by(conn, ws, body.name):
        raise ActionError(f"{users[0]} uses this metric. Change or delete that one first", 409)
    conn.execute(T.folder_measures.delete().where(T.folder_measures.c.measure_id == mid))
    conn.execute(T.measures.delete().where(T.measures.c.id == mid))
    return {}


def _save_formula(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    FX.save(conn, ws, at, body, by.view, by.user)
    return {}


def _delete_formula(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    FX.delete(conn, ws, at, body.name, by.user)
    return {}


def _save_interface(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    return {"id": I.save(conn, ws, body, by.user)}


def _delete_interface(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    I.delete(conn, ws, body.name, by.user)
    return {}


def _save_shared(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    return SP.save(conn, ws, body, by.user)


def _delete_shared(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    SP.delete(conn, ws, body.name, by.user)
    return {}


def _rename(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    SP.refuse_alone(conn, ws, at, body.property)
    return rename_property(conn, ws, at, body.property, body.to.strip(), by.user["email"])


def _format(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    also = FM.save(conn, ws, at, body, by.user)
    return {"also": also} if also else {}


def _limit(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    link_limits.set_limit(conn, ws, at, body.one_target, body.one_source, by.user)
    return {}


def _save_detailed(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    return {"id": DL.save(conn, ws, body, by.user)}


def _delete_detailed(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    DL.delete(conn, ws, body.name, by.user)
    return {}


def _update_type(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    t = _row(conn, ws, T.object_types, at)
    if t is None:
        raise ActionError("Object type not found", 404)
    values, found = _said(body), {}
    if key := values.pop("key_property", None):
        found = {"files": MD.choose_key(conn, ws, at, key, by.user)}  # to be read again
        t = _row(conn, ws, T.object_types, at) or t
    if "title_property" in values and values["title_property"] not in {p["name"] for p in t["properties"]}:
        raise ActionError("Unknown property")
    if "title_property" in values and View.load(conn, ws).hides(at, values["title_property"]):
        raise ActionError("Some people cannot see that property, so it cannot be the title")
    if any(p["name"] == values.get("title_property") and (attached.holds(p.get("type")) or p.get("type") == areas.KIND) for p in t["properties"]):
        raise ActionError(f"{values['title_property']} holds a file or an area, and a record is not called by one")
    if values:
        if values.get("name", t["name"]) != t["name"]:
            FX.type_renamed(conn, ws, at, values["name"])
        conn.execute(T.object_types.update().where(T.object_types.c.id == at).values(
            **values, version=t["version"] + 1, updated_at=T.now()))
        _record_ontology_change(conn, ws, {"op": "update_object_type", "type": t["name"],
                                           "changes": {**values, "version": t["version"] + 1}}, actor=by.user["email"])
        if "title_property" in values:
            ids = set(conn.execute(sa.select(T.objects.c.id).where(T.objects.c.object_type_id == at)).scalars())
            recompute_objects(conn, ws, ids, None, "title property changed")
    return found


def _save_type(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    """``at`` is the folder where it is made."""
    done = MD.add_type(conn, ws, body, by.user)
    if at:
        _into(conn, ws, T.folder_types, done["id"], at, by)
    return done


def _delete_type(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    MD.delete_type(conn, ws, at, by.user)
    return {}


def _save_property(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    return MD.save_property(conn, ws, at, body, by.user)


def _delete_property(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    MD.delete_property(conn, ws, at, body.name, by.user)
    return {}


def _save_group(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    TG.save(conn, ws, at, body, by.user)
    return {}


def _delete_group(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    TG.delete(conn, ws, at, body.name, by.user, body.was)
    return {}


def _save_link(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    return MD.add_link(conn, ws, body, by.user)


def _delete_link(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    MD.delete_link(conn, ws, at, by.user)
    return {}


def _update_mapping(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    m = _row(conn, ws, T.mappings, at)
    if m is None:
        raise ActionError("Mapping not found", 404)
    values, done = _said(body), {}
    t = conn.execute(sa.select(T.object_types).where(T.object_types.c.id == m["object_type_id"])).mappings().first()
    new = body.property_name if m["kind"] in ("property", "key") and body.property_name != m["property_name"] else None
    alone = only_feeder(conn, m)
    if new and alone:  # else the property stays, and only the values of this file move
        SP.refuse_alone(conn, ws, m["object_type_id"], m["property_name"])
    if new and t and alone and why_not(conn, t, m["property_name"], new) is None:
        # Nothing else feeds it, so this is a rename, and what uses the property follows.
        done = {**rename_property(conn, ws, t["id"], m["property_name"], new, by.user["email"]), "renamed": True}
        new = None
    if new:
        labels.moved(conn, ws, conn.execute(sa.select(T.datasets.c.file_id).where(T.datasets.c.id == m["dataset_id"])).scalar(),
                     [(m["object_type_id"], m["property_name"])])
    conn.execute(T.mappings.update().where(T.mappings.c.id == at).values(**values))
    if new:
        # Another file feeds it too: only the evidence from this dataset moves to the other name.
        rec_ids = sa.select(T.records.c.id).where(T.records.c.dataset_id == m["dataset_id"])
        conn.execute(T.assertions.update().where(T.assertions.c.record_id.in_(rec_ids),
                                                 T.assertions.c.source_column == m["source_column"]).values(property=new))
        rename_limit(conn, m["object_type_id"], m["property_name"], new)
        ids = set(conn.execute(sa.select(T.assertions.c.object_id).where(T.assertions.c.record_id.in_(rec_ids))).scalars())
        if t := conn.execute(sa.select(T.object_types).where(T.object_types.c.id == m["object_type_id"])).mappings().first():
            old = m["property_name"]
            kept = not alone or conn.execute(sa.select(T.assertions.c.id).join(
                T.objects, T.objects.c.id == T.assertions.c.object_id).where(
                T.objects.c.object_type_id == t["id"], T.assertions.c.property == old).limit(1)).first()
            props = [p for p in t["properties"] if p["name"] != old or kept]
            if not any(p["name"] == new for p in props):
                kind = next((p["type"] for p in t["properties"] if p["name"] == old), "text")
                props.append({"name": new, "type": kind, "sources": [m["source_column"]]})
            conn.execute(T.object_types.update().where(T.object_types.c.id == t["id"]).values(
                properties=jsonable(props), version=t["version"] + 1))
        recompute_objects(conn, ws, ids, None, f"mapping corrected: {m['source_column']} -> {new}"[:200])
        value_links.anew(conn, ws, value_links.of_type(conn, ws, m["object_type_id"], [m["property_name"], new]),
                         set(conn.execute(rec_ids).scalars()), m["source_column"])
        value_links.tie(conn, ws, touched=ids, goal=True)
    _record_ontology_change(conn, ws, {"op": "update_mapping", "column": m["source_column"], "changes": values},
                            actor=by.user["email"])
    return done


def _not_covered(conn: Connection, ws: str, board: str) -> None:
    """A dashboard is changed through here in a draft only, which others read."""
    if any(board in ids for ids in folders.labelled_in(conn, ws, T.folder_boards).values()):
        raise ActionError("A security label covers the folder of this dashboard, and others can read a draft. Leave the draft to change it", 409)


def _save_dashboard(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _not_covered(conn, ws, at)
    return {"id": DB.save(conn, ws, at or None, body, by.view, by.user, by.role)}


def _delete_dashboard(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _not_covered(conn, ws, at)
    DB.delete(conn, ws, at, by.view, by.user["id"], by.role)
    return {}


def _owner_only(by: By, what: str) -> None:
    if by.role != "owner":
        raise ActionError(f"Only an owner can change {what}", 403)


def _action(conn: Connection, ws: str, name: str) -> Any:
    a = T.action_types.c
    return conn.execute(sa.select(a.id, a.status).where(a.workspace_id == ws, a.name == name)).first()


def _place_of_action(conn: Connection, ws: str, name: str, at: str) -> tuple[str | None, bool]:
    """The folder where the action will lie when it is saved, and whether it has to be put there. One that is there stays where it is."""
    have = _action(conn, ws, name)
    if have and ((now := folders.within(conn, ws, T.folder_actions).get(have.id)) or have.status == "active"):
        return now, False
    return at or None, bool(at)


def _save_action(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    """``at`` is the folder where a new one is made."""
    if not by.asked:
        _owner_only(by, "an action")
    if body.name in by.view.actions:
        raise ActionError(f"Something else already uses the name {body.name!r}", 409)
    fid, new = _place_of_action(conn, ws, body.name, at)
    aid = save_action_type(conn, ws, body, by.user)
    if new and fid:
        _into(conn, ws, T.folder_actions, aid, fid, by)
    return {"id": aid}


def _retire_action(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    if not by.asked:
        _owner_only(by, "an action")
    if at in by.view.actions:
        raise ActionError("Action not found", 404)
    retire_action_type(conn, ws, at)
    return {}


def _save_function(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _owner_only(by, "a function in code")
    CF.save(conn, ws, body, by.user)
    return {}


def _delete_function(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _owner_only(by, "a function in code")
    CF.delete(conn, ws, body.name, body.version, by.user)
    return {}


def _save_combined(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _owner_only(by, "a combined table")
    return {"id": TD.save(conn, ws, at, body, by.user)}


def _save_automation(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _owner_only(by, _ASKS)
    return {"id": AU.create(conn, ws, body.rule, body.action, body.parameters, by.user, by.view.actions)}


def _switch_automation(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _owner_only(by, _ASKS)
    AU.switch(conn, ws, at, body.active)
    return {}


def _delete_automation(conn: Connection, ws: str, at: str, body: Any, by: By) -> dict:
    _owner_only(by, _ASKS)
    AU.delete(conn, ws, at)
    return {}


_ASKS = "what is asked for automatically"


# --------------------------------------------------------------------------- how a definition is now
def _row(conn: Connection, ws: str, table: sa.Table, rid: str) -> Any:
    return conn.execute(sa.select(table).where(table.c.id == rid, table.c.workspace_id == ws)).mappings().first()


def _measure_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    m = T.measures.c
    return conn.execute(sa.select(m.definition).where(m.workspace_id == ws, m.name == body.name)).scalar()


def _formula_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    f = T.calculated_properties.c
    r = conn.execute(sa.select(f.name, f.formula, f.description).where(
        f.workspace_id == ws, f.object_type_id == at, f.name == body.name)).mappings().first()
    return dict(r) if r else None


def _interface_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    i = T.interfaces.c
    return next((r.definition for r in conn.execute(sa.select(i.name, i.definition).where(i.workspace_id == ws))
                 if r.name.casefold() == body.name.casefold()), None)


def _shared_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    return SP.now(conn, ws, body)


def _type_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    t = _row(conn, ws, T.object_types, at)
    return {k: t[k] for k in _said(body)} if t else None


def _property_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    t = _row(conn, ws, T.object_types, at)
    return {"name": body.property} if t and any(p["name"] == body.property for p in t["properties"]) else None


def _format_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    """With the types that share the property, so that nobody approves it for a type they were not told about."""
    fmt, same = FM.now(_row(conn, ws, T.object_types, at), body.property), SP.types_with(conn, ws, at, body.property)
    return fmt if fmt is None or not same else {**fmt, "also": sorted(t for t in same if t != at)}


def _limit_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    return link_limits.limits(conn, ws).get(at, dict.fromkeys(link_limits.SIDES, False))


def _detailed_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    return DL.now(conn, ws, body.name)


def _mapping_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    m = _row(conn, ws, T.mappings, at)
    return {k: m[k] for k in _said(body)} if m else None


def _dashboard_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    d = T.dashboards  # locked, so that nobody saves it between this look and the change that relies on it
    r = conn.execute(sa.select(d).where(d.c.id == at, d.c.workspace_id == ws).with_for_update()).mappings().first() if at else None
    return {"name": r["name"], **r["definition"]} if r else None


def _action_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    a = T.action_types.c  # ``at`` is a folder where one is saved
    return conn.execute(sa.select(a.definition).where(  # held, so that nobody saves or retires it between this look and the end
        a.workspace_id == ws, a.name == body.name if isinstance(body, ActionDefinition) else a.id == at, a.status == "active").with_for_update()).scalar()


def _function_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    return CF.now(conn, ws, body.name)


def _automation_now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    return AU.now(conn, ws, at) if at else None  # a second one for the same pair is refused when it is made


class Op(NamedTuple):
    body: type[BaseModel]
    make: Callable[[Connection, str, str, Any, By], dict]
    now: Callable[[Connection, str, str, Any], dict | None]
    audit: str  # as the action is called in the audit log
    what: str


OPS = {
    "save_measure": Op(M.MeasureDefinition, _save_measure, _measure_now, "{kind}.saved", "{kind}"),
    "delete_measure": Op(Named, _delete_measure, _measure_now, "measure.deleted", "{kind}"),
    "save_formula": Op(FX.FormulaBody, _save_formula, _formula_now, "formula.saved", "formula"),
    "delete_formula": Op(Named, _delete_formula, _formula_now, "formula.deleted", "formula"),
    "save_interface": Op(I.InterfaceDefinition, _save_interface, _interface_now, "interface.saved", "interface"),
    "delete_interface": Op(Named, _delete_interface, _interface_now, "interface.deleted", "interface"),
    "save_shared_property": Op(SP.SharedProperty, _save_shared, _shared_now, "shared_property.saved", "shared property"),
    "delete_shared_property": Op(Named, _delete_shared, _shared_now, "shared_property.deleted", "shared property"),
    "update_type": Op(TypePatch, _update_type, _type_now, "ontology.type_updated", "object type"),
    "rename_property": Op(RenameBody, _rename, _property_now, "ontology.property_renamed", "property"),
    "format_property": Op(FM.PropertyFormat, _format, _format_now, "ontology.property_formatted", "how to show"),
    "limit_link": Op(LinkLimitBody, _limit, _limit_now, "ontology.link_limited", "link"),
    "save_detailed_link": Op(DL.DetailedLink, _save_detailed, _detailed_now, "ontology.detailed_link_saved", "link with details"),
    "delete_detailed_link": Op(Named, _delete_detailed, _detailed_now, "ontology.detailed_link_deleted", "link with details"),
    "save_type": Op(MD.NewType, _save_type, lambda conn, ws, at, body: MD.type_now(conn, ws, "", body), "ontology.type_added", "object type"),
    "delete_type": Op(Named, _delete_type, MD.type_now, "ontology.type_deleted", "object type"),
    "save_property": Op(MD.AnyProperty, _save_property, MD.property_now, "ontology.property_saved", "property"),
    "delete_property": Op(Named, _delete_property, MD.property_now, "ontology.property_deleted", "property"),
    "save_property_group": Op(TG.PropertyGroup, _save_group, TG.now, "ontology.properties_grouped", "group"),
    "delete_property_group": Op(TG.Ungroup, _delete_group, TG.now, "ontology.properties_ungrouped", "group"),
    "save_link": Op(MD.NewLink, _save_link, MD.link_now, "ontology.link_added", "link"),
    "delete_link": Op(Named, _delete_link, MD.link_now, "ontology.link_deleted", "link"),
    "update_mapping": Op(MappingPatch, _update_mapping, _mapping_now, "ontology.mapping_updated", "column"),
    # These are made at once by whoever may make them, and come here only as part of a draft.
    "save_dashboard": Op(DB.DashboardBody, _save_dashboard, _dashboard_now, "dashboard.saved", "dashboard"),
    "delete_dashboard": Op(Named, _delete_dashboard, _dashboard_now, "dashboard.deleted", "dashboard"),
    "save_action": Op(ActionDefinition, _save_action, _action_now, "action_type.saved", "action"),
    "retire_action": Op(Named, _retire_action, _action_now, "action_type.retired", "action"),
    "save_function": Op(CF.CodeBody, _save_function, _function_now, "function.saved", "function"),
    "delete_function": Op(OneVersion, _delete_function, _function_now, "function.deleted", "function"),
    TD.SAVE: Op(TD.TableBody, _save_combined, TD.now, "combined.saved", "combined table"),
    "save_automation": Op(AU.AutomationBody, _save_automation, _automation_now, "automation.created", "automatic request"),
    "switch_automation": Op(AU.ActiveBody, _switch_automation, _automation_now, "automation.{kind}", "automatic request"),
    "delete_automation": Op(Named, _delete_automation, _automation_now, "automation.deleted", "automatic request"),
}


# --------------------------------------------------------------------------- made at once, or asked for
def only_drafted(request: Request, draft: Draft = None) -> None:
    """Router dependency: while someone works in a draft, a change that cannot be part of it is refused instead of made."""
    if draft and request.method != "GET" and "draft" not in signature(request.scope["endpoint"]).parameters:
        raise HTTPException(409, "This cannot be part of a draft. Leave the draft to do it")


def reviewed(conn: Connection, ws: str) -> bool:
    return bool((conn.execute(sa.select(T.workspaces.c.settings).where(T.workspaces.c.id == ws)).scalar() or {}).get(SETTING))


@contextmanager
def answering() -> Iterator[None]:
    """What went wrong, as the API says it."""
    try:
        yield
    except (ActionError, RenameError) as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Busy as exc:
        raise HTTPException(503, str(exc)) from exc
    except sa.exc.IntegrityError as exc:
        raise HTTPException(409, "The same change was submitted twice at once. Reload and check the result") from exc


_OF_A_TYPE = {"save_formula", "delete_formula", "update_type", "rename_property", "format_property", "delete_type", "save_property", "delete_property",
              "save_property_group", "delete_property_group"}
_SHARED = {"rename_property", "format_property", "save_property", "delete_property"}  # these can reach the other types that share the property


def _touched(conn: Connection, ws: str, op: str, at: str, body: Any) -> tuple[set[str], bool] | None:
    """The types that a change is about, and whether it is also about the whole workspace. None is for what is no type."""
    links = G._link_type_map(conn, ws)

    def ends(*ids: str) -> set[str]:
        return {links[i][k] for i in ids if i in links for k in ("source_type_id", "target_type_id")}
    if op in _OF_A_TYPE:
        return {at, *(SP.types_with(conn, ws, at, getattr(body, "property", None) or body.name) if op in _SHARED else ())}, False
    if op == "update_mapping":
        m = _row(conn, ws, T.mappings, at)
        return {m["object_type_id"]} - {None} if m else set(), False
    if op == "save_link":
        return {body.source_type_id, body.target_type_id}, False
    if op in ("delete_link", "limit_link"):
        return ends(at), False
    if op in ("save_detailed_link", "delete_detailed_link"):
        ways = [w for w in (DL.now(conn, ws, body.name), body.model_dump() if op.startswith("save") else None) if w]
        return {t for w in ways for t in (w["through"], *ends(w["from_link"], w["to_link"]))}, False
    if op in ("save_interface", "delete_interface"):  # a type is touched where what it says about the interface comes, goes or changes
        was, then = _interface_now(conn, ws, at, body) or {}, I._stored(body) if op == "save_interface" else {}
        a, b = ({i["object_type_id"]: i for i in d.get("implementations", ())} for d in (was, then))
        return {t for t in a.keys() | b.keys() if a.get(t) != b.get(t)}, True
    if op in ("save_shared_property", "delete_shared_property"):
        was, then = SP.now(conn, ws, body) or {}, SP.stored(body) if op == "save_shared_property" else {}
        old, new = set(was.get("used_by", ())), set(then.get("used_by", ()))
        return old | new if any(was.get(k) != then.get(k) for k in ("name", "type")) else old ^ new, True
    return None


def _allowed(conn: Connection, ws: str, op: str, at: str, body: Any, by: By) -> None:
    """Refuse a change by somebody who may not change what is in the folder where it lies. What is in no folder, or about the whole
    workspace, takes the editor role."""
    if by.role == "owner" or op in ("save_dashboard", "delete_dashboard"):  # ``dashboards`` sees to those
        return
    rights = folders.Rights(conn, ws, by.user["id"], by.role)
    places: set[str | None]
    if op in _ASKED_FOR:
        if (body.name if op == "save_action" else at) in by.view.actions:
            return  # it is refused as if nobody had said that there is one
        if not rights.in_team(_place_of_action(conn, ws, body.name, at)[0] if op == "save_action" else folders.within(conn, ws, T.folder_actions).get(at)):
            raise ActionError("Only an owner can change an action, and the team of its folder can ask for it", 403)
        return
    if op in ("save_measure", "delete_measure"):
        if body.name in by.view.measures:
            return  # it is refused as if nobody had said that there is one
        mid = _measure(conn, ws, body.name)
        places = {folders.within(conn, ws, T.folder_measures).get(mid) if mid else at or None}
    elif op == "save_type":
        places = {at or None}
    elif (found := _touched(conn, ws, op, at, body)) is None:
        places = {None}
    else:
        where = folders.within(conn, ws, T.folder_types)
        places = {where.get(t) for t in found[0]} | ({None} if found[1] or not found[0] else set())
    for fid in sorted(places, key=str):
        if not rights.may(fid):
            raise ActionError(folders.NOT_YOURS if fid else "This needs the editor role", 403)


def may_ask(conn: Connection, ws: str, user: dict) -> str:
    """The role of somebody who may change definitions, at least those in the folder of their team."""
    role = require_role(conn, ws, user, "viewer")
    return role if role != "viewer" or folders.in_a_team(conn, ws, user["id"]) else require_role(conn, ws, user, "editor")


def in_the_open(conn: Connection, ws: str, op: str, at: str, body: Any, view: View) -> None:
    """Refuse to keep a change of a metric, a rule or an action where others can read it, when a label hides it."""
    if op in _ASKED_FOR and not {at, body.name} & view.actions:
        have = _action(conn, ws, body.name) if op == "save_action" else None
        aid = have.id if have else None if op == "save_action" else at
        if any(aid in ids for ids in folders.labelled_in(conn, ws, T.folder_actions).values()) if aid and not (
                op == "save_action" and _place_of_action(conn, ws, body.name, at)[1]) else folders.labels_at(conn, ws, at or None):
            raise ActionError("A security label covers the folder of this action, and others can read a draft or what waits for approval. "
                              "An owner can change it outside a draft", 409)
    if op in ("save_measure", "delete_measure") and body.name not in view.measures:
        mid = _measure(conn, ws, body.name)
        if any(mid in ids for ids in folders.labelled_in(conn, ws, T.folder_measures).values()) if mid else folders.labels_at(conn, ws, at or None):
            raise ActionError("A security label covers the folder of this metric or rule, and others can read a draft or what waits for approval. "
                              "An owner can change it outside a draft", 409)


def _make(conn: Connection, ws: str, op: str, at: str, body: Any, by: By, approver: dict | None = None) -> dict:
    _allowed(conn, ws, op, at, body, by)
    done = OPS[op].make(conn, ws, at, body, by)
    detail = {"name": body.name} if hasattr(body, "name") and op != "update_type" else _said(body)
    conn.execute(T.audit_events.insert().values(
        workspace_id=ws, actor_id=(approver or by.user)["id"], created_at=T.now(),
        action=OPS[op].audit.format(kind=getattr(body, "kind", "")), target=done.get("id") or at or body.name,
        detail=jsonable({**detail, **({"asked_by": by.user["email"]} if approver else {})})))
    return done


def _by(conn: Connection, ws: str, user: dict, role: str) -> By:
    return By(user, View.load(conn, ws, role, user["id"]), role)


def ask(engine: Engine, ws: str, user: dict, op: str, body: BaseModel, at: str = "", draft: str | None = None) -> dict:
    """Make the change, keep it for an owner to decide, or put it in a draft."""
    if draft:
        from .drafts import add  # it builds on this module
        return add(engine, ws, user, draft, op, body, at)
    with answering():
        with engine.begin() as conn:
            role = may_ask(conn, ws, user)
            if at and op in ("save_measure", "save_type", "save_action") or folders.decides(conn, ws):
                folders.in_turn(conn, ws)  # or it is moved to another folder between this look and the change
            if role == "owner" or op not in _ASKED_FOR and not reviewed(conn, ws):
                by = _by(conn, ws, user, role)
                done = _make(conn, ws, op, at, body, by)
                if "updated" in done:
                    done["updated"] = unnamed(conn, ws, by.view, done["updated"])
                return {"ok": True, **({"updated": done["updated"]} if done.pop("renamed", False) else done)}
        with taken_back(engine) as conn:  # so that what can never be made is refused while the editor can still correct it
            in_the_open(conn, ws, op, at, body, View.load(conn, ws, role, user["id"]))
            was = OPS[op].now(conn, ws, at, body)
            title, rows = _words(conn, ws, op, at, body, was)
            _make(conn, ws, op, at, body, _by(conn, ws, user, role)._replace(asked=True))
        with engine.begin() as conn:
            r, sent = T.review_tasks, body.model_dump(mode="json", exclude_unset=True)
            mark = hashlib.sha256(json.dumps([op, at, sent], sort_keys=True).encode()).hexdigest()[:32]
            for x in conn.execute(sa.select(r.c.id, r.c.payload).where(
                    r.c.workspace_id == ws, r.c.kind == KIND, r.c.status == "open")):
                if (x.payload["mark"], x.payload["by"]) == (mark, user["id"]):
                    return {"ok": True, "proposed": True, "review_id": x.id}
            rid = T.new_id("rv")
            conn.execute(r.insert().values(
                id=rid, workspace_id=ws, kind=KIND, status="open", title=title[:400], fingerprint=f"{KIND}:{rid}", created_at=T.now(),
                payload=jsonable({"op": op, "at": at, "body": sent, "was": was, "rows": rows, "mark": mark,
                                  "by": user["id"], "by_email": user["email"]})))
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"], action="definition.proposed", target=rid,
                detail={"title": f"A change to {_private(op)}" if op in _FOR_OWNERS else title}, created_at=T.now()))
    return {"ok": True, "proposed": True, "review_id": rid}


def asker(conn: Connection, ws: str, p: dict) -> tuple[dict, str]:
    """The person who asked for a change, if they may still make changes, and their role. ``p`` says who it was."""
    user = conn.execute(sa.select(T.users).where(T.users.c.id == p["by"], T.users.c.is_active.is_(True))).mappings().first()
    role = membership(conn, ws, dict(user)) if user else None
    if user is None or role is None or ROLES[role] < ROLES["editor"] and not folders.in_a_team(conn, ws, p["by"]):
        raise ActionError(f"{p['by_email']} is no longer an editor here. Reject this, or make the change yourself", 409)
    return dict(user), role


def steps(task: Any) -> list[dict]:
    return task["payload"]["steps"] if "steps" in task["payload"] else [task["payload"]]


def unfamiliar(conn: Connection, ws: str, task: Any) -> frozenset[tuple[str, str]]:
    """The properties, of those whose format a draft changes, that are not there under this name yet. ``conn`` sees the workspace as it is now.
    So it is not known whether they are hidden: the draft could have renamed a hidden one, or work one out from it."""
    named = {(s["at"], s["body"]["property"]) for s in steps(task) if s["op"] == "format_property"}
    if not named:
        return frozenset()
    t = T.object_types.c
    there = {(tid, p["name"]) for tid, props in conn.execute(sa.select(t.id, t.properties).where(t.workspace_id == ws, t.id.in_({x for x, _ in named}))) for p in props}
    there -= {(s["at"], s["body"]["to"]) for s in steps(task) if s["op"] == "rename_property"}
    return frozenset(named - there)


def _private(op: str) -> str:
    """What a change is about, for those who are told no more."""
    return "a combined table" if op == TD.SAVE else "a metric or rule" if op in ("save_measure", "delete_measure") else f"an {OPS[op].what}"


def unnamed(conn: Connection, ws: str, view: View, titles: list[str]) -> list[str]:
    """What a change has also updated, without what a label on a folder hides from this reader."""
    if not (view.boards or view.measures or view.actions):
        return titles
    d, m, a = T.dashboards.c, T.measures.c, T.action_types.c
    gone = {x for q in (sa.select(d.name).where(d.workspace_id == ws, d.id.in_(view.boards)), sa.select(m.title).where(m.workspace_id == ws, m.name.in_(view.measures)),
                        sa.select(a.title).where(a.workspace_id == ws, a.id.in_(view.actions))) for x in conn.execute(q).scalars()}
    return [x for x in titles if x not in gone]


def told(step: dict, role: str, view: View | None = None, new: Collection[tuple[str, str]] = ()) -> dict:
    """A change of a draft as this reader may see it. What an action, an automatic request or a combined table does is for owners, so others who
    work in the same draft, or see it in the review queue, only learn that there is one. So it is with how a value is shown that is hidden from them, and for whom anything is hidden also with
    ``new`` properties, see ``unfamiliar``."""
    if step["op"] == "format_property" and view and (view.hides(step["at"], step["body"]["property"]) or (step["at"], step["body"]["property"]) in new):
        what = "how a property is shown"
    elif view is not None and view.keeps(step):
        what = _private(step["op"])  # not for an owner either, from whom a label keeps it
    elif role == "owner" or step["op"] not in _FOR_OWNERS:
        return step
    else:
        what = _private(step["op"])
    return {"id": step["id"], "op": step["op"], "title": f"A change to {what}", "rows": [], "by_email": step.get("by_email")}


def told_all(conn: Connection, ws: str, task: dict, role: str, view: View, reader: str | None = None) -> dict:
    """A review task with ``told`` for each of its changes. ``reader`` is who reads it: what they asked for themselves they know."""
    p = task["payload"]
    if task["kind"] == KIND and p.get("op") in _FOR_OWNERS and role != "owner" and p["by"] != reader:
        seen = told({"id": task["id"], **p, "title": task["title"]}, role)
        return {**task, "title": seen["title"], "payload": {**{k: p[k] for k in ("op", "by", "by_email")}, "rows": []}}
    if task["kind"] != KIND or "steps" not in p:
        return task
    seen = {"seen": mark(task)} if role == "owner" else {}  # nobody else approves, and it is worked out from what they are not told
    new = unfamiliar(conn, ws, task) if view else ()
    return {**task, "payload": {**p, "steps": [told(s, role, view, new) for s in p["steps"]]}, **seen}


def knows_all(task: Any, view: View) -> None:
    """Refuse to make changes that this person is not told of. A label can have come after they were asked for."""
    if any(view.keeps(s) for s in steps(task)):
        raise ActionError("A security label keeps one of these changes from you. Somebody who holds the label has to decide", 403)


def mark(task: Any) -> str:
    """What stands for the changes of a task as they are now. A draft can be taken back, changed and sent again under
    the same id, so an owner who approves says which of them they looked at."""
    return hashlib.sha256(json.dumps(steps(task), sort_keys=True, default=str).encode()).hexdigest()


_ASKED_FOR = {"save_action", "retire_action"}  # an action says what other people may do, so what the team of its folder changes waits for an owner
_FOR_OWNERS = {"save_action", "retire_action", "save_automation", "switch_automation", "delete_automation", TD.SAVE}


class StepError(ActionError):
    """One change of a draft cannot be made. ``step`` is its id."""
    def __init__(self, message: str, step: str):
        super().__init__(message, 409)
        self.step = step


_HELD = {"save_type", "delete_type", "save_property", "delete_property", "save_link", "delete_link"}


def make_all(conn: Connection, ws: str, task: Any, approver: dict | None = None, reader: str = "owner", view: View | None = None,
             around: Callable[[str], AbstractContextManager] = lambda op: nullcontext()) -> list[dict]:
    """Every change of the task in its order, as the person who asked for it may make it. Returns what each one did.
    ``reader`` is the role of who is told what went wrong, and ``view`` what they may see.
    Each change is made inside ``around`` of what it does."""
    known: dict[str, tuple[dict, str]] = {}
    new = unfamiliar(conn, ws, task) if view else ()
    out = []
    if folders.decides(conn, ws):
        folders.in_turn(conn, ws)
    for s in steps(task):
        p = s if "by" in s else task["payload"]  # several people can work in one draft
        op, at, body = s["op"], s["at"], OPS[s["op"]].body.model_validate(s["body"])
        try:
            if p["by"] not in known:
                known[p["by"]] = asker(conn, ws, p)
            user, role = known[p["by"]]
            if op in _HELD:  # first, so that nobody changes it between this look and the end
                MD.hold(conn, ws, at)
            if jsonable(OPS[op].now(conn, ws, at, body)) != s["was"]:
                raise ActionError("This definition has changed since. Reject this and ask for the change again" if s is task["payload"]
                                  else "this definition has changed since", 409)
            with T.ids_from(s["id"]) if "id" in s else nullcontext(), around(op):
                out.append(_make(conn, ws, op, at, body, _by(conn, ws, user, role)._replace(asked=s is task["payload"]), approver))
        except (ActionError, RenameError, LookupError) as exc:
            if "id" in s:
                seen = told(s, reader, view, new)
                raise StepError(f"{s['title']}: {exc}" if seen is s else f"{seen['title']} can no longer be made", s["id"]) from exc
            raise
    return out


def _unsaid(task: Any, role: str) -> set[str]:
    """What the actions and automatic requests of a draft are called, for a reader who only learns that there are some."""
    return set() if role == "owner" else {str(n) for s in steps(task) if s["op"] in _FOR_OWNERS for n in (s["body"].get("name"), s["body"].get("title"), s["at"]) if n}


def make_for(conn: Connection, ws: str, task: Any, role: str, view: View) -> None:
    """The same for somebody who looks around in the draft. They do not see what an owner prepares of actions and automatic
    requests, just as ``told`` keeps it from them: those stay as they are now, with the properties and the history that they would add."""
    private = [] if role == "owner" else [s for s in steps(task) if s["op"] in _FOR_OWNERS]
    if not private:
        make_all(conn, ws, task, reader=role, view=view)
        return
    start = conn.execute(sa.select(sa.func.max(T.ontology_changes.c.version)).where(T.ontology_changes.c.workspace_id == ws)).scalar() or 0
    kept = [(t, {r["id"]: dict(r) for r in conn.execute(sa.select(t).where(t.c.workspace_id == ws)).mappings()})
            for t in (T.action_types, T.automations)]
    types, history, added = T.object_types.c, T.ontology_changes.c, set()

    def names() -> set[tuple[str, str]]:
        return {(tid, p["name"]) for tid, props in conn.execute(sa.select(types.id, types.properties).where(types.workspace_id == ws)) for p in props}

    @contextmanager
    def around(op: str) -> Iterator[None]:
        if op not in _FOR_OWNERS:
            yield
            return
        last, before = conn.execute(sa.select(sa.func.max(history.version)).where(history.workspace_id == ws)).scalar() or 0, names()
        yield
        added.update(names() - before)
        conn.execute(T.ontology_changes.delete().where(history.workspace_id == ws, history.version > last))
    make_all(conn, ws, task, reader=role, view=view, around=around)
    for t, rows in kept:
        there = {r["id"]: dict(r) for r in conn.execute(sa.select(t).where(t.c.workspace_id == ws)).mappings()}
        if new := there.keys() - rows.keys():
            if t is T.action_types:
                conn.execute(T.folder_actions.delete().where(T.folder_actions.c.action_type_id.in_(new)))
            conn.execute(t.delete().where(t.c.id.in_(new)))
        for i, row in rows.items():
            if i not in there:
                conn.execute(t.insert().values(**row))
            elif there[i] != row:
                conn.execute(t.update().where(t.c.id == i).values(**row))
    for h in conn.execute(sa.select(history.id, history.change).where(history.workspace_id == ws, history.version > start)).all():
        if (also := (h.change or {}).get("updated")) and (gone := _unsaid(task, role) & {*also}):
            conn.execute(T.ontology_changes.update().where(history.id == h.id).values(change={**h.change, "updated": [x for x in also if x not in gone]}))
    # a property that a change they are told of names too stays, but not where it came from
    others = set(re.findall(r"\w+", json.dumps([s["body"] for s in steps(task) if s["op"] not in _FOR_OWNERS])))
    by = {f"action {s['body']['name']}" for s in private if s["op"] == "save_action"}
    for tid, props in conn.execute(sa.select(types.id, types.properties).where(types.workspace_id == ws)).all():
        rest = [{**p, "sources": [x for x in p.get("sources") or [] if x not in by]} if by & {*(p.get("sources") or [])} else p
                for p in props if (tid, p["name"]) not in added or p["name"] in others]
        if rest != props:
            conn.execute(T.object_types.update().where(types.id == tid).values(properties=rest))


def decide(conn: Connection, ws: str, task: Any, approve: bool, user: dict, role: str) -> dict:
    """An owner approves or rejects. The person who asked can take it back."""
    if role != "owner" and (approve or task["payload"]["by"] != user["id"]):
        raise ActionError("An owner decides about this change", 403)
    if approve:
        knows_all(task, View.load(conn, ws, role, user["id"]))
        make_all(conn, ws, task, approver=user)
    return {"applied": approve}


# --------------------------------------------------------------------------- what it would change
def effect(engine: Engine, ws: str, user: dict, rid: str, settings: Settings) -> dict:
    """The change made and taken back, with every metric and rule that differs, as this reader may see them."""
    with answering(), taken_back(engine) as conn:
        role = require_role(conn, ws, user, "editor")
        task = _row(conn, ws, T.review_tasks, rid)
        if task is None or task["kind"] != KIND:
            raise HTTPException(404, "Review task not found")
        if task["status"] in T.UNSUBMITTED and task["payload"]["by"] != user["id"] and not (task["status"] == "draft" and task["payload"].get("shared")):
            raise HTTPException(404, "Review task not found")
        if task["status"] not in ("open", "draft"):
            raise HTTPException(409, "This task is already resolved")
        if not (sees := View.load(conn, ws, role, user["id"])).allows_task(conn, task) and "op" in task["payload"] and sees.keeps(task["payload"]):
            raise HTTPException(404, "Review task not found")
        if role != "owner" and task["payload"].get("op") in _ASKED_FOR and task["payload"]["by"] != user["id"]:
            raise HTTPException(403, "An owner decides about this change")
        formulas = {(x["at"], x["body"]["name"]): FX.FormulaBody.model_validate(x["body"]) for x in steps(task) if x["op"] == "save_formula"}

        def tried() -> dict:
            return {k: _examples(conn, ws, k[0], _formula_now(conn, ws, k[0], f), user, role) for k, f in formulas.items()}
        before, was = _values(conn, ws, user, role), tried()
        view = View.load(conn, ws, role, user["id"])
        around = Around(conn, ws, settings) if role == "owner" and not view else None
        made = TD.Compared(conn, ws, settings, steps(task)) if around and any(x["op"] in (TD.SAVE, "save_function") for x in steps(task)) else None
        try:
            done = make_all(conn, ws, task, reader=role, view=view)
        except (ActionError, RenameError, LookupError) as exc:
            return {"problem": str(exc), "measures": [], "examples": [], "notes": [], "questions": None, "tables": []}
        after = _values(conn, ws, user, role)
        measures = [{"title": (after.get(k) or before[k])[0], "before": before[k][1] if k in before else None,
                     "after": after[k][1] if k in after else None, "groups_differ": k in before and k in after and before[k][1] == after[k][1]}
                    for k in {**before, **after} if (before.get(k) or (0, 0, 0))[1:] != (after.get(k) or (0, 0, 0))[1:]]
        examples = [{"title": f"{k[1]} of {title}" if len(formulas) > 1 else title, "before": was[k].get(oid, (None, None))[1], "after": v}
                    for k, now in tried().items() for oid, (title, v) in now.items()]
        questions = around.result() if around else None
        tables = made.result() if made else []
        notes = []
        for x, did in zip(steps(task), done, strict=True):
            if did.get("objects"):
                notes.append(f"{did['objects']:,} {'object has' if did['objects'] == 1 else 'objects have'} this property.")
            if also := [n for n in unnamed(conn, ws, view, did.get("updated") or []) if n not in _unsaid(task, role)]:
                notes.append(f"Also updated: {', '.join(also)}.")
            if x["op"] == "limit_link" and (n := link_limits.summary(conn, ws).get(x["at"], {}).get("over_limit")):
                notes.append(f"{n:,} {'record already has' if n == 1 else 'records already have'} more links than that.")
    return jsonable({"problem": None, "measures": measures, "examples": examples, "notes": notes, "questions": questions, "tables": tables})


def _values(conn: Connection, ws: str, user: dict, role: str) -> dict[str, tuple[str, str, Any]]:
    """Each metric and rule: its title, its value in words, and its groups. Who may see what is read afresh, as a change can move it."""
    out = {}
    for m in M.list_measures(conn, ws, View.load(conn, ws, role, user["id"]), every_group=True):
        r = m["result"]
        out[m["id"]] = (m["title"], M._shown(r["value"], m["percent"]) if r else f"cannot be calculated: {m['problem']}",
                        [[(g["group"], g["value"]) for g in r.get(k) or []] for k in ("groups", "columns")] + [r.get("filled")] if r else None)
    return out


def _examples(conn: Connection, ws: str, at: str, formula: dict | None, user: dict, role: str) -> dict[str, tuple[str, Any]]:
    """What a formula gives on the first few objects."""
    if not formula:
        return {}
    try:
        found = FX.preview(conn, ws, at, FX.FormulaBody(**{k: formula[k] for k in ("name", "formula")}), View.load(conn, ws, role, user["id"]))
    except ActionError:
        return {}
    return {o["id"]: (o["title"], o["value"]) for o in found["objects"]}


# --------------------------------------------------------------------------- in words
_OP = {"eq": "is", "ne": "is not", "gt": "is more than", "gte": "is at least", "lt": "is less than", "lte": "is at most",
       "in": "is one of", "not_in": "is none of", "is_set": "has a value", "is_empty": "is empty",
       "near": "is within", "inside": "is inside", "touches": "touches", "like": "looks like", "not_like": "does not look like"}
_LABEL = {"object_type_id": "Counts", "aggregate": "Calculation", "group_by": "Split by", "group_every": "For each", "group_bands": "In bands that start at", "group_width": "In steps of", "percentile": "Place, of a hundred", "year_starts": "The year starts in month", "then_by": "Then by", "over": "Divided by", "plus": "Plus", "minus": "Minus",
          "times": "Multiplied by",
          "implementations": "Covers", "used_by": "Used by", "property_name": "Property", "through": "Details on", "style": "Shown as", "compact": "Short, such as 1.2M", "place": "On the page", "colors": "Colours", "from_link": "Starts with", "to_link": "Leads to",
          "source_type_id": "From", "target_type_id": "To", "column": "Filled in by the column", "key": "Identified by", "title": "Called by", "type": "Kind"}


def _say(v: Any, names: dict[str, str]) -> str:
    if v is None or v == "" or v == [] or v == {}:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, list):
        return ("; " if any(isinstance(x, dict) for x in v) else ", ").join(_say(x, names) for x in v)
    if isinstance(v, dict):
        if "op" in v:
            if v.get("query") or v.get("function"):
                given = ", ".join(f"{k}: {_say(x, names)}" for k, x in (v.get("inputs") or {}).items())
                lister = f"function {v['function']}" if v.get("function") else f"saved query {names.get(v['query'], 'that is gone')}"
                return f"{'is' if v['op'] == 'in' else 'is not'} listed by the {lister}" + (f" with {given}" if given else "")
            about = " ".join(filter(None, (v.get("property"), v.get("part")))) or f"links by {names.get(v.get('link_type_id') or '', 'a link')}"
            days = v.get("days_from_today")
            value = f"{abs(days)} days {'ago' if days < 0 else 'from today'}" if days is not None else _say(v.get("value"), names)
            return f"{about} {_OP.get(v['op'], v['op'])} {value}".strip()
        first = names.get(v.get("object_type_id") or "") or v.get("name")
        rest = [f"{k}: {x}" for k, y in v.items() if k not in ("object_type_id", "name") and (x := _say(y, names))]
        return f"{first} ({', '.join(rest)})" if first and rest else first or ", ".join(rest)
    return names.get(v, v) if isinstance(v, str) else f"{v:,}" if isinstance(v, (int, float)) else str(v)


def _board_part(k: str, v: Any, names: dict[str, str]) -> str:
    if k == "tiles":
        return ", ".join(t.get("title") or (t.get("measure") or "").replace("_", " ") or names.get(t.get("object_type_id") or t.get("query") or "", "")
                         or t.get("function") or t["kind"] for t in v or [])
    return _say(v, names)


def _action_part(k: str, v: Any, names: dict[str, str]) -> str:
    if k == "edits":
        said = {"set_property": "sets {}", "set_linked": "sets {} of linked records", "add_link": "adds a link", "remove_link": "removes a link",
                "create_object": "creates {}", "delete_object": "deletes the record", "by_function": "does what {} decides"}
        return ", ".join(said[e["op"]].format(e.get("property") or e.get("function") or names.get(e.get("object_type_id") or "", "a record")) for e in v or [])
    if k in ("parameters", "lookups"):
        return ", ".join(p["name"] for p in v or [])
    if k in ("checks", "notify"):
        return ", ".join(x["message"] for x in v or [])
    return _say(v, names)


def _function_words(op: str, body: Any, was: dict | None) -> tuple[str, list[list[str]]]:
    """The lines of code that go and those that come, so that an owner reads what differs and not two whole texts."""
    if op == "delete_function":
        return f"Delete function {body.name}", [["Code", (was or {}).get("code", ""), ""]]
    old, new = (was or {}).get("code", "").strip().splitlines(), body.code.strip().splitlines()
    diff = [x for x in difflib.ndiff(old, new) if x[0] in "+-"]
    rows = [["Code", "\n".join(x[2:] for x in diff if x[0] == "-"), "\n".join(x[2:] for x in diff if x[0] == "+")]] if diff else []
    before, then = (len((was or {}).get("examples", [])), len(body.examples))
    if (was or {}).get("examples", []) != [e.model_dump(mode="json") for e in body.examples]:
        rows.append(["Examples", str(before or ""), f"{then}, with other details" if before == then else str(then or "")])
    return f"{'Change' if was else 'Add'} function {body.name}", rows


def _automation_words(conn: Connection, ws: str, op: str, body: Any, was: dict | None) -> tuple[str, list[list[str]]]:
    if op != "save_automation":
        w = was or {}
        called = f"{w.get('rule') or 'Deleted rule'}: {w.get('action') or 'deleted action'}"
        verb = "Delete" if op == "delete_automation" else "Resume" if body.active else "Pause"
        return f"{verb} automatic request {called}", [["Runs", _say(w.get("active"), {}), "" if op == "delete_automation" else _say(body.active, {})]]
    m, a = T.measures.c, T.action_types.c
    rule = conn.execute(sa.select(m.title).where(m.workspace_id == ws, m.name == body.rule)).scalar() or body.rule
    action = conn.execute(sa.select(a.title).where(a.workspace_id == ws, a.name == body.action, a.status == "active")).scalar() or body.action
    return f"Add automatic request {rule}: {action}", [
        ["When this matches", "", rule], ["Ask for", "", action], *([["Inputs", "", _say(body.parameters, {})]] if body.parameters else [])]


_PART = {"for_limited": "For people who see only some records", "object_type_id": "Works on", "edits": "What it does", "parameters": "Inputs", "lookups": "Looks up",
         "notify": "Tells", "required_role": "Who may run it", "requires_approval": "Needs approval"}


def _insides(was: dict, then: dict, say: Callable[[str, Any, dict[str, str]], str], names: dict[str, str]) -> list[list[str]]:
    """The parts of a dashboard or an action that differ, in short. A part that reads the same and is not says so."""
    rows = []
    for k in {**was, **then}:
        a, b = was.get(k), then.get(k)
        if (a or None) == (b or None):
            continue
        x, y = say(k, a, names), say(k, b, names)
        if {x, y} == {"", "No"} or not was and k == "starts_from":
            continue
        rows.append([_PART.get(k, k.replace("_", " ").capitalize()), x, f"{y}, with other details" if x == y else y])
    return rows


def _words(conn: Connection, ws: str, op: str, at: str, body: Any, was: dict | None) -> tuple[str, list[list[str]]]:
    """A title for the task, and each part that differs: what it is called, how it is and how it would be."""
    types, links = G._type_map(conn, ws), G._link_type_map(conn, ws)
    names = {k: x["name"] for k, x in (types | links).items()} | {i["id"]: i["name"] for i in I.list_interfaces(conn, ws)}
    names |= {r.id: r.name for r in conn.execute(sa.select(T.saved_queries.c.id, T.saved_queries.c.name).where(T.saved_queries.c.workspace_id == ws))}
    of = f" of {names[at]}" if at in types and op not in ("update_type", "delete_type") else ""
    what = OPS[op].what.format(kind=getattr(body, "kind", None) or (was or {}).get("kind", "metric"))
    if what == "function":
        return _function_words(op, body, was)
    if what == "combined table":
        return TD.words(at, body, was)
    if what == "automatic request":
        return _automation_words(conn, ws, op, body, was)
    if what in ("dashboard", "action"):
        new = {} if op in ("delete_dashboard", "retire_action") else {"name": body.name, **body.stored()} if what == "dashboard" else stored_action(body)
        verb = "Add" if was is None else "Retire" if op == "retire_action" else "Change" if new else "Delete"
        called = new.get("title") or new.get("name") or (was or {}).get("title") or body.name
        return f"{verb} {what} {called}", _insides(was or {}, new, _board_part if what == "dashboard" else _action_part, names)
    if op == "rename_property":
        return f"Rename {body.property} to {body.to.strip()}{of}", [["Property", body.property, body.to.strip()]]
    then: dict = {} if op.startswith("delete_") else (
        M.stored(body) if op == "save_measure" else I._stored(body) if op == "save_interface" else SP.stored(body) if op == "save_shared_property"
        else FM.said(FM.stored(body)) if op == "format_property" else _said(body))
    if op == "format_property":
        also, was = (was or {}).get("also", []), FM.said({k: v for k, v in (was or {}).items() if k != "also"})
    called = names.get(at, "") if op in ("update_type", "limit_link") else MD.called(body.name) if op == "save_type" else body.property if op == "format_property" else (
        (_row(conn, ws, T.mappings, at) or {}).get("source_column", "") if op == "update_mapping" else then.get("title") or (was or {}).get("title") or body.name)
    verb = "Delete" if op.startswith("delete_") else "Add" if was is None and op.startswith("save_") else "Change"
    ends = [types[links[at][k]]["name"] for k in ("source_type_id", "target_type_id")] if op == "limit_link" and at in links else ["", ""]
    label = {**_LABEL, "one_target": f"At most one {ends[1]} for each {ends[0]}", "one_source": f"At most one {ends[0]} for each {ends[1]}"}
    rows = [[label.get(k, k.replace("_", " ").capitalize()), a, b] for k in {**(was or {}), **then}
            if k != "kind" and (k != "severity" or what == "rule")
            and (a := _say((was or {}).get(k), names)) != (b := _say(then.get(k), names)) and {a, b} != {"", "No"}]
    if op == "format_property" and also:
        rows.append(["Also on", "", ", ".join(names[t] for t in also if t in names)])
    if op == "save_shared_property":  # a type that joins under another name
        rows += [[f"Property of {names.get(u.object_type_id, 'a type')}", u.property, body.name] for u in body.used_by if u.property != body.name]
    return f"{verb} {what} {called}{of}", rows
