"""Metrics and rules a workspace defines as data, evaluated over the graph.

A **metric** is a number: a count, sum, average, minimum, maximum or distinct count of one object
type, optionally filtered and grouped. A **rule** lists the objects that need attention because all
of its conditions hold. Both report exactly which objects they used and how many they left out, so
a number can be traced to its objects, and from there to its source rows. Definitions are data:
nothing here evaluates an expression, and no model is called.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from . import interfaces as I
from .actions import ActionError, Name, PropName, Scalar, _number, _plain, _Strict, compare
from .pipeline import _record_ontology_change
from .visibility import View

MAX_GROUPS = 50


class Condition(_Strict):
    """``property <op> value``, or a comparison on how many links of one type the object has."""
    property: PropName | None = None
    link_type_id: str | None = Field(default=None, max_length=40)
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "is_set", "is_empty"]
    value: Scalar | list[Scalar] | None = None
    days_from_today: int | None = Field(default=None, ge=-36500, le=36500)

    @model_validator(mode="after")
    def _shape(self) -> Condition:
        if (self.property is None) == (self.link_type_id is None):
            raise ValueError("a condition reads exactly one property or one link type")
        if self.op in ("is_set", "is_empty"):
            if self.value is not None or self.days_from_today is not None:
                raise ValueError(f"{self.op} takes no value")
            return self
        if (self.value is None) == (self.days_from_today is None):
            raise ValueError(f"{self.op} needs either value or days_from_today")
        if (self.op in ("in", "not_in")) != isinstance(self.value, list):
            raise ValueError("in and not_in take a list, other comparisons take one value")
        return self


class MeasureDefinition(_Strict):
    kind: Literal["metric", "rule"]
    name: Name
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1000)
    object_type_id: str = Field(max_length=40)
    conditions: list[Condition] = Field(default_factory=list, max_length=20)
    aggregate: Literal["count", "sum", "avg", "min", "max", "count_distinct"] = "count"
    property: PropName | None = None
    group_by: PropName | None = None
    severity: Literal["low", "medium", "high"] = "medium"

    @model_validator(mode="after")
    def _shape(self) -> MeasureDefinition:
        if self.kind == "rule":
            if not self.conditions:
                raise ValueError("a rule needs at least one condition")
            if self.aggregate != "count" or self.property or self.group_by:
                raise ValueError("a rule lists objects; use a metric to add numbers up or group them")
        elif (self.aggregate == "count") != (self.property is None):
            raise ValueError("count takes no property, and every other calculation needs one")
        return self


def _check_references(conn: Connection, ws: str, d: MeasureDefinition, view: View) -> I.Target:
    t = I.target(conn, ws, d.object_type_id)
    if t is None:
        raise ActionError("Object type not found", 404)
    if t.problem:
        raise ActionError(f"The {t.name} interface needs attention: {t.problem}")
    known = {p["name"] for p in t.properties}
    for p in (d.property, d.group_by, *(c.property for c in d.conditions)):
        if p and p not in known:
            raise ActionError(f"{p!r} is not a property of {t.name}")
        if p and t.hides(view, p):
            raise ActionError(f"It uses {p}, which is hidden from your role", 403)
    links = G._link_type_map(conn, ws)
    for c in d.conditions:
        lt = links.get(c.link_type_id or "")
        if c.link_type_id and t.is_interface:
            raise ActionError("Links belong to one object type, so a condition on an interface cannot count them")
        if c.link_type_id and (lt is None or t.id not in (lt["source_type_id"], lt["target_type_id"])):
            raise ActionError(f"A condition uses a link type that does not touch {t.name}")
    return t


# --------------------------------------------------------------------------- evaluation
def _matching(conn: Connection, ws: str, d: MeasureDefinition, t: I.Target, left_out: Counter,
              only: str | None = None) -> Iterator[tuple[sa.Row, dict]]:
    """Each object (or just ``only``) that meets the conditions, with its properties under the names the definition uses."""
    today = T.now().date()
    tests = [(c, c.value if c.days_from_today is None else (today + timedelta(days=c.days_from_today)).isoformat())
             for c in d.conditions]
    degree: dict[str, Counter] = {}
    for c in d.conditions:
        if c.link_type_id and c.link_type_id not in degree:
            degree[c.link_type_id] = Counter()
            for end in (T.links.c.source_id, T.links.c.target_id):
                for oid, n in conn.execute(sa.select(end, sa.func.count()).where(
                        T.links.c.workspace_id == ws, T.links.c.link_type_id == c.link_type_id,
                        T.links.c.status == "active", *([end == only] if only else [])).group_by(end)):
                    degree[c.link_type_id][oid] += n
    rows = conn.execute(sa.select(T.objects).where(
        T.objects.c.workspace_id == ws, T.objects.c.object_type_id.in_(t.type_ids),
        T.objects.c.status == "active", *([T.objects.c.id == only] if only else [])).order_by(
        T.objects.c.title, T.objects.c.id))
    for o in rows:
        if o.is_stub:  # only referred to by another record, so its properties are unknown, not empty
            left_out["referenced_only"] += 1
            continue
        props = t.read(o.object_type_id, o.properties)
        if all(compare(_left(c, props, degree, o.id), c.op, v) for c, v in tests):
            yield o, props


def _left(c: Condition, props: dict, degree: dict[str, Counter], oid: str):
    if c.property:
        return props.get(c.property)
    n = degree[c.link_type_id or ""][oid]
    return None if n == 0 and c.op in ("is_set", "is_empty") else n  # "is empty" means "has no such link"


def _aggregate(kind: str, values: list) -> int | float | str | None:
    if kind == "count":
        return len(values)
    if kind == "count_distinct":
        return len({str(v).strip().casefold() for v in values})
    if not values:
        return None
    if kind == "sum":
        return _plain(sum(values, Decimal(0)))
    if kind == "avg":
        return _plain((sum(values, Decimal(0)) / len(values)).quantize(Decimal("0.0001")))
    return _plain(min(values) if kind == "min" else max(values))


def evaluate(conn: Connection, ws: str, d: MeasureDefinition, sample: int = 0) -> dict:
    """The current value, how many objects made it up, how many could not be used, and a warning if they mix currencies."""
    types = G._type_map(conn, ws)
    t = I.target(conn, ws, d.object_type_id)
    if t is None:
        raise ActionError("Object type not found", 404)
    left_out: Counter = Counter()
    groups: dict[str | None, list] = defaultdict(list)
    values, currencies, nodes = [], set(), []
    currency = next((p["name"] for p in t.properties
                     if re.fullmatch(r"currency(_?code)?", p["name"], re.I)), None)
    for o, props in _matching(conn, ws, d, t, left_out):
        v = props.get(d.property) if d.property else o.id
        if d.property:
            if v in (None, ""):
                left_out["no_value"] += 1
                continue
            if d.aggregate != "count_distinct" and (v := _number(v)) is None:
                left_out["not_a_number"] += 1
                continue
        values.append(v)
        if currency and props.get(currency):
            currencies.add(str(props[currency]).strip().upper())
        if d.group_by:
            g = props.get(d.group_by)
            groups[None if g in (None, "") else str(g)].append(v)
        if len(nodes) < sample:
            nodes.append({**G.node_view(o, types), "value": props.get(d.property) if d.property else None})
    out: dict = {"value": _aggregate(d.aggregate, values), "objects_used": len(values), "left_out": dict(left_out),
                 "warning": None, "as_of": T.now().isoformat()}
    if len(currencies) > 1 and d.aggregate in ("sum", "avg", "min", "max") and d.group_by != currency:
        out["warning"] = f"This mixes amounts in {', '.join(sorted(currencies))}. Group by {currency}, or filter to one"
    if d.group_by:
        ranked = sorted(({"group": g, "value": _aggregate(d.aggregate, v), "objects": len(v)} for g, v in groups.items()),
                        key=lambda x: (-(_number(x["value"]) or Decimal(0)), str(x["group"])))
        out["groups"], out["groups_hidden"] = ranked[:MAX_GROUPS], max(0, len(ranked) - MAX_GROUPS)
    if sample:
        out["objects"] = nodes
    return out


# --------------------------------------------------------------------------- definitions
def save(conn: Connection, ws: str, d: MeasureDefinition, user: dict, view: View) -> str:
    t = _check_references(conn, ws, d, view)
    m = T.measures
    old = conn.execute(sa.select(m).where(m.c.workspace_id == ws, m.c.name == d.name)).first()
    if old and old.kind != d.kind:
        raise ActionError(f"A {old.kind} already uses the name {d.name!r}", 409)
    values = {"title": d.title, "object_type_id": d.object_type_id, "definition": d.model_dump(mode="json"),
              "updated_at": T.now()}
    if old:
        mid = old.id
        conn.execute(m.update().where(m.c.id == mid).values(version=old.version + 1, **values))
    else:
        mid = T.new_id("ms")
        conn.execute(m.insert().values(id=mid, workspace_id=ws, kind=d.kind, name=d.name, version=1,
                                       created_by=user["id"], created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": f"{'update' if old else 'create'}_{d.kind}", "type": t.name,
                                       "name": d.name}, actor=user["email"])
    return mid


def list_measures(conn: Connection, ws: str, view: View, name: str | None = None, sample: int = 0) -> list[dict]:
    m = T.measures
    q = sa.select(m).where(m.c.workspace_id == ws)
    if name:
        q = q.where(m.c.name == name)
    names = {k: t["name"] for k, t in G._type_map(conn, ws).items()} | {i["id"]: i["name"] for i in I.list_interfaces(conn, ws)}
    out = []
    for r in conn.execute(q.order_by(m.c.kind, m.c.title)).mappings().all():
        item = {**r["definition"], "id": r["id"], "version": r["version"],
                "object_type": names.get(r["object_type_id"]), "result": None, "problem": None}
        d = MeasureDefinition.model_validate(r["definition"])
        try:  # a property or link type may have been renamed since; say so instead of showing a wrong number
            _check_references(conn, ws, d, view)
            item["result"] = evaluate(conn, ws, d, sample)
        except ActionError as exc:
            item["problem"] = str(exc) if exc.status == 403 else f"{exc}. Edit or delete this {d.kind}"
        out.append(item)
    return out


def _slug(text: str) -> str:
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", text).lower()
    return re.sub(r"^[^a-z]+|_+$", "", re.sub(r"[^a-z0-9]+", "_", s))[:60].rstrip("_")


def _words(name: str) -> str:
    return _slug(name).replace("_", " ")


def suggest(conn: Connection, ws: str, view: View, limit: int = 12) -> list[dict]:
    """Useful starting points read off the ontology. Deterministic, and saved only if a person picks one."""
    have = set(conn.execute(sa.select(T.measures.c.name).where(T.measures.c.workspace_id == ws)).scalars())
    counts = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active", T.objects.c.is_stub.is_(False))
        .group_by(T.objects.c.object_type_id)).all())
    types = G._type_map(conn, ws)
    links = list(G._link_type_map(conn, ws).values())
    ranked = []
    for t in sorted(types.values(), key=lambda t: -counts.get(t["id"], 0)):
        if not counts.get(t["id"]) or t["status"] == "rejected":
            continue
        label = _words(t["name"])
        for p in t["properties"]:
            words = set(_words(p["name"]).split())
            if p["name"] == t["key_property"] or view.hides(t["id"], p["name"]):
                continue
            if p.get("type") in ("integer", "decimal") and words & {"amount", "total", "balance", "value", "outstanding"}:
                ranked.append((0, {"kind": "metric", "title": f"Total {_words(p['name'])} of {label}s", "aggregate": "sum",
                                   "property": p["name"]}, t, "It adds up a money or amount column"))
            elif "due" in words and p.get("type") in ("date", "datetime"):
                ranked.append((1, {"kind": "rule", "title": f"{label.capitalize()}s past their {_words(p['name'])}",
                                   "conditions": [{"property": p["name"], "op": "lt", "days_from_today": 0}]}, t,
                               "It compares a due date with today. Add a condition to leave out settled ones"))
            elif words & {"status", "stage", "category", "city", "region"}:
                ranked.append((2, {"kind": "metric", "title": f"{label.capitalize()}s by {_words(p['name'])}",
                                   "group_by": p["name"]}, t, "It counts objects in each group"))
        for lt in links:
            if lt["source_type_id"] == t["id"] and lt["status"] != "rejected" and lt["target_type_id"] in types:
                other = _words(types[lt["target_type_id"]]["name"])
                ranked.append((1, {"kind": "rule", "title": f"{label.capitalize()}s with no {other}",
                                   "conditions": [{"link_type_id": lt["id"], "op": "is_empty"}]}, t,
                               f"It finds each {label} that is not linked to a {other}"))
    out: list[dict] = []
    for _, body, t, why in sorted(ranked, key=lambda r: r[0]):
        name = _slug(body["title"])
        if name in have or not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", name):
            continue
        have.add(name)
        d = MeasureDefinition(name=name, object_type_id=t["id"], **body)
        out.append({"definition": d.model_dump(mode="json"), "object_type": t["name"], "why": why,
                    "result": evaluate(conn, ws, d)})
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- answering questions
def _bag(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", _words(text))} - {
        "", "of", "the", "a", "by", "with", "their", "all", "how", "many", "what", "i", "is", "are", "in", "for", "and"}


def match_question(conn: Connection, ws: str, question: str, view: View) -> dict | None:
    """The saved measure whose whole title appears in the question. The most specific one wins."""
    asked = _bag(question)
    best: tuple[int, str] | None = None
    for r in conn.execute(sa.select(T.measures.c.name, T.measures.c.title).where(T.measures.c.workspace_id == ws)
                          .order_by(T.measures.c.name)):
        words = _bag(r.title)
        if words and words <= asked and (best is None or len(words) > best[0]):
            best = (len(words), r.name)
    return list_measures(conn, ws, view, best[1], sample=50)[0] if best else None


def say(m: dict) -> str:
    """One plain sentence for a measure's result."""
    r = m["result"]
    if r is None:
        return f"{m['title']} cannot be calculated: {m['problem']}."
    skipped = sum(v for k, v in r["left_out"].items() if k != "referenced_only")
    if m["kind"] == "rule":
        text = f"{m['title']}: {r['value']} {m['object_type']} object(s) need attention."
    elif r["value"] is None:
        text = f"{m['title']}: no {m['object_type']} object has a usable value."
    else:
        value = f"{r['value']:,}" if isinstance(r["value"], (int, float)) else r["value"]
        text = f"{m['title']}: {value}, from {r['objects_used']} {m['object_type']} object(s)."
    if skipped:
        text += f" {skipped} were left out because their value is missing or not a number."
    return text + (f" {r['warning']}." if r["warning"] else "")
