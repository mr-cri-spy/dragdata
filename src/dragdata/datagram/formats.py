"""How the values of a property are shown, and how prominent the property is on a page.

An editor says once that ``total`` is an amount in INR, and every page then shows ₹1,250.00 instead of 1250. Only the
display changes: what is stored, compared, added up, exported or given to an agent stays the value from the file. A
value that does not fit its format is shown as it is.

The format is kept in the property's own entry on its object type, so it survives a rename and later files. A shared
property has one format on every type that uses it.
"""
from __future__ import annotations

import re
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import interfaces as I
from .actions import ActionError, PropName, _Strict
from .auth import membership
from .pipeline import _record_ontology_change
from .visibility import View

NUMBERS, DATES = {"integer", "decimal", "number", "currency"}, {"date", "datetime"}
NUMBER_STYLES = ("number", "plain", "currency", "percent", "ratio")
DATE_STYLES = ("day", "weekday", "month", "ago")
SAID = {"number": "1,234.5", "plain": "1234.5, without separators", "currency": "An amount of money", "percent": "18 is shown as 18%",
        "ratio": "0.18 is shown as 18%", "day": "1 Apr 2026", "weekday": "Wednesday, 1 April 2026", "month": "April 2026",
        "ago": "3 days ago", "first": "First on the page", "last": "Under More"}
OF_NUMBERS, OF_DATES = {"below", "above"}, {"past", "within"}
COLOR_OPS = {"is": "is", "contains": "contains", "starts": "starts with", "below": "is below", "above": "is above", "past": "is before today",
             "within": "is from today on, within days:", "empty": "is empty", "always": "is anything else"}
NUMBER = re.compile(r"-?\d{1,15}(\.\d{1,6})?", re.ASCII)
Formats = dict[str, dict[str, dict]]  # object type or interface id -> property -> its format


class Color(_Strict):
    """A value that fits gets this colour. It is about one value of one record, so a total is never coloured by it."""
    op: Literal["is", "contains", "starts", "below", "above", "past", "within", "empty", "always"]
    value: str = Field(default="", max_length=200)
    color: Literal["red", "amber", "green", "blue", "grey"]

    @model_validator(mode="after")
    def _shape(self) -> Color:
        self.value = self.value.strip()
        if (self.op in ("past", "empty", "always")) == bool(self.value):
            raise ValueError(f"A colour for a value that {COLOR_OPS[self.op]} takes no value" if self.value else "Say which value gets the colour")
        if self.op in OF_NUMBERS and not NUMBER.fullmatch(self.value):
            raise ValueError(f"{self.value} is not a number")
        if self.op == "within" and not (self.value.isascii() and self.value.isdigit() and int(self.value) <= 3650):
            raise ValueError("The days are a whole number, at most 3650")
        return self


class PropertyFormat(_Strict):
    property: PropName
    style: Literal["number", "plain", "currency", "percent", "ratio", "day", "weekday", "month", "ago"] | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    decimals: int | None = Field(default=None, ge=0, le=6)
    compact: bool = False  # 1.2M
    unit: str = Field(default="", max_length=20)  # written after the number, such as kg
    place: Literal["first", "last"] | None = None  # on the page of a record; None: between the two

    colors: list[Color] = Field(default_factory=list, max_length=20)  # the first that fits is used

    @model_validator(mode="after")
    def _shape(self) -> PropertyFormat:
        if (self.style == "currency") != (self.currency is not None):
            raise ValueError("An amount of money needs a currency code such as INR, and only that has one")
        if self.style not in NUMBER_STYLES and (self.decimals is not None or self.compact or self.unit.strip()):
            raise ValueError("Decimals, a unit and short numbers are for numbers")
        if self.unit.strip() and self.style in ("currency", "percent", "ratio"):
            raise ValueError("Money and percentages have their own sign, so they take no other unit")
        return self


def stored(d: PropertyFormat) -> dict:
    """Only what was chosen. Empty when the values are shown as they are."""
    return {k: v for k, v in {**d.model_dump(exclude={"property"}), "unit": d.unit.strip()}.items() if v is not None and v != "" and v is not False and v != []}


def now(t: Any, prop: str) -> dict | None:
    """The format of a property of the type ``t``. None when there is no such property."""
    return next((p.get("format") or {} for p in t["properties"] if p["name"] == prop), None) if t else None


def put(conn: Connection, t: Any, prop: str, fmt: dict) -> None:
    props = [{**{k: v for k, v in p.items() if k != "format"}, **({"format": fmt} if fmt else {})} if p["name"] == prop else p
             for p in t["properties"]]
    conn.execute(T.object_types.update().where(T.object_types.c.id == t["id"]).values(
        properties=props, version=t["version"] + 1, updated_at=T.now()))


def _locked(conn: Connection, ws: str, ids: list[str]) -> list[Any]:
    """The types, so that a file that is being loaded cannot write the old entry back."""
    t = T.object_types
    return list(conn.execute(sa.select(t).where(t.c.workspace_id == ws, t.c.id.in_(ids)).order_by(t.c.id)
                             .with_for_update(key_share=True)).mappings().all())


def save(conn: Connection, ws: str, type_id: str, d: PropertyFormat, user: dict) -> list[str]:
    """Set the format, on every type that shares the property. Returns the names of the other types."""
    from .shared_properties import types_with  # it uses this module
    I._one_at_a_time(conn, ws)  # or a type that joins at the same moment is missed
    found = {t["id"]: t for t in _locked(conn, ws, [type_id, *types_with(conn, ws, type_id, d.property)])}
    if type_id not in found:
        raise ActionError("Object type not found", 404)
    if now(found[type_id], d.property) is None:
        raise ActionError(f"{found[type_id]['name']} has no property {d.property}", 404)
    if View.load(conn, ws, membership(conn, ws, user) or "viewer", user["id"]).hides(type_id, d.property):
        raise ActionError(f"You may not see {d.property}, so an owner has to choose how it is shown", 403)
    fmt = stored(d)
    chosen = [found.pop(type_id), *(t for t in found.values() if now(t, d.property) is not None)]
    for t in chosen:
        kind = next(p.get("type") for p in t["properties"] if p["name"] == d.property)
        if d.style and kind not in (NUMBERS if d.style in NUMBER_STYLES else DATES):
            raise ActionError(f"{d.property} of {t['name']} is a {kind}, so it cannot be shown as a {'number' if d.style in NUMBER_STYLES else 'date'}")
        for c in d.colors:
            if (c.op in OF_NUMBERS and kind not in NUMBERS) or (c.op in OF_DATES and kind not in DATES):
                raise ActionError(f"{d.property} of {t['name']} is a {kind}, so no colour can depend on whether it {COLOR_OPS[c.op]} {c.value}".strip())
    behind = [t for t in chosen if now(t, d.property) != fmt]
    if not behind:
        return []
    for t in behind:
        put(conn, t, d.property, fmt)
    _record_ontology_change(conn, ws, {"op": "format_property", "type": chosen[0]["name"], "property": d.property, "format": fmt},
                            actor=user["email"])
    return [t["name"] for t in chosen[1:]]


def share(conn: Connection, ws: str, prop: str, type_ids: list[str], already: list[str]) -> None:
    """One format for a shared property: the one it has on the types that shared it before, else the first that has any."""
    types = {t["id"]: t for t in _locked(conn, ws, type_ids)}
    before = [t for t in already if t in types]
    fmt = now(types[before[0]], prop) if before else next((f for t in type_ids if (f := now(types[t], prop))), None)
    for t in types.values():
        if now(t, prop) != (fmt or {}):
            put(conn, t, prop, fmt or {})


def listed(conn: Connection, ws: str, view: View) -> Formats:
    """Every format this reader may use. An interface has the one that all its types agree on."""
    t = T.object_types.c
    out: Formats = {r.id: {p["name"]: p["format"] for p in r.properties if p.get("format") and not view.hides(r.id, p["name"])}
                    for r in conn.execute(sa.select(t.id, t.properties).where(t.workspace_id == ws))}
    for i in I.list_interfaces(conn, ws):
        for p in i["properties"]:
            own = [out.get(x["object_type_id"], {}).get(x["properties"][p["name"]]) for x in i["implementations"] if p["name"] in x["properties"]]
            if own and own[0] and all(f == own[0] for f in own):
                out.setdefault(i["id"], {})[p["name"]] = own[0]
    return {k: v for k, v in out.items() if v}


def history(change: dict, types: list[dict], view: View) -> dict:
    """A change of the ontology for this reader. It has the names of its day, so what is not known to be open is left out."""
    if not view or change.get("op") != "format_property":
        return change
    if any(t["name"] == change.get("type") and p["name"] == change.get("property") and not view.hides(t["id"], p["name"])
           for t in types for p in t["properties"]):
        return change
    return {k: v for k, v in change.items() if k != "format"}


def of_measure(d: Any, formats: Formats) -> dict | None:
    """The format of a metric that adds up, averages or picks values of one property. Other results are other quantities."""
    if d.aggregate in ("count", "count_distinct") or d.times or d.over or d.plus or d.minus or d.percent:
        return None
    # What is too much for one record says nothing of a total.
    return {k: v for k, v in formats.get(d.object_type_id, {}).get(d.property or "", {}).items() if k != "colors"} or None


def said(fmt: dict) -> dict:
    """The format in the words of the page, for who approves it."""
    out = {k: SAID.get(v, v) if k in ("style", "place") else v for k, v in fmt.items() if k != "colors"}
    if colors := fmt.get("colors"):
        out["colors"] = "; ".join(f"{c['color']} if it {COLOR_OPS[c['op']]} {c['value']}".strip() for c in colors)
    return out


def in_words(fmt: dict) -> str:
    """For agents, who get the bare value and need to know what it is an amount of."""
    if fmt.get("style") in ("percent", "ratio"):
        return SAID[fmt["style"]]
    return fmt.get("currency") or fmt.get("unit") or ""
