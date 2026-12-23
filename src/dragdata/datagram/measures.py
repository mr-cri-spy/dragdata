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
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from . import interfaces as I
from .actions import ActionError, Name, PropName, Scalar, _number, _plain, _Strict, compare
from .past import Past, State, TooMuchHistory, end_of
from .pipeline import _record_ontology_change
from .visibility import View

MAX_GROUPS = 50
MAX_POINTS = 31
MAX_READS = 300_000  # objects read for one trend, about two seconds; a bigger type gets fewer points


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
    over: Name | None = None  # divide by another saved metric
    percent: bool = False
    severity: Literal["low", "medium", "high"] = "medium"

    @model_validator(mode="after")
    def _shape(self) -> MeasureDefinition:
        if self.kind == "rule":
            if not self.conditions:
                raise ValueError("a rule needs at least one condition")
            if self.aggregate != "count" or self.property or self.group_by or self.over:
                raise ValueError("a rule lists objects; use a metric to add numbers up, group or divide them")
        elif (self.aggregate == "count") != (self.property is None):
            raise ValueError("count takes no property, and every other calculation needs one")
        if self.over == self.name:
            raise ValueError("a metric cannot be divided by itself")
        if self.percent and not self.over:
            raise ValueError("only a metric that is divided by another can be a percentage")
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


def _base(conn: Connection, ws: str, d: MeasureDefinition, view: View) -> MeasureDefinition | None:
    """The metric that ``d`` is divided by, split into the same groups."""
    if not d.over:
        return None
    found = _saved(conn, ws, d.over)
    if found is None or found[0].kind != "metric":
        raise ActionError(f"There is no metric named {d.over!r} to divide by")
    base = found[0]
    if base.over:
        raise ActionError(f"{base.title} is itself divided by another metric, so nothing can be divided by it")
    if d.group_by and base.object_type_id != d.object_type_id:
        raise ActionError(f"{base.title} is about other objects, so the result cannot be split into groups")
    base = base.model_copy(update={"group_by": d.group_by})
    _check_references(conn, ws, base, view)
    return base


# --------------------------------------------------------------------------- evaluation
def _matching(conn: Connection, ws: str, d: MeasureDefinition, t: I.Target, left_out: Counter,
              only: str | None = None, past: tuple[Past, date] | None = None) -> Iterator[tuple[sa.Row | State, dict]]:
    """Each object (or just ``only``) that meets the conditions, with its properties under the names the definition uses.

    With ``past``, the objects are those known at the end of that day, and "today" in a condition is that day.
    """
    today = past[1] if past else T.now().date()
    tests = [(c, c.value if c.days_from_today is None else (today + timedelta(days=c.days_from_today)).isoformat())
             for c in d.conditions]
    degree: dict[str, Counter] = past[0].degree(end_of(today)) if past else {}
    for c in d.conditions:
        if not past and c.link_type_id and c.link_type_id not in degree:
            degree[c.link_type_id] = Counter()
            for end in (T.links.c.source_id, T.links.c.target_id):
                for oid, n in conn.execute(sa.select(end, sa.func.count()).where(
                        T.links.c.workspace_id == ws, T.links.c.link_type_id == c.link_type_id,
                        T.links.c.status == "active", *([end == only] if only else [])).group_by(end)):
                    degree[c.link_type_id][oid] += n
    rows = past[0].objects(end_of(today)) if past else conn.execute(sa.select(T.objects).where(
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


def evaluate(conn: Connection, ws: str, d: MeasureDefinition, sample: int = 0,
             past: tuple[Past, date] | None = None) -> dict:
    """What ``_tally`` finds for a metric or rule that is not divided by another one."""
    return _public(_tally(conn, ws, d, sample, past))


def _public(result: dict) -> dict:
    return {k: v for k, v in result.items() if not k.startswith("_")}


def _divide(top: dict, base: MeasureDefinition, bottom: dict) -> dict:
    """One result over another. The parts stay visible, and nothing is ever divided by zero."""
    def ratio(a, b) -> int | float | str | None:
        x, y = _number(a), _number(b)
        return None if x is None or not y else _plain((x / y).quantize(Decimal("0.000001")))
    out = {**top, "value": ratio(top["value"], bottom["value"]), "divided": top["value"],
           "over": {"name": base.name, "title": base.title,
                    **{k: bottom[k] for k in ("value", "objects_used", "left_out", "warning")}}}
    a, b = top["_currencies"], bottom["_currencies"]
    if not out["warning"] and bottom["warning"]:
        out["warning"] = f"{base.title}: {bottom['warning']}"
    elif not out["warning"] and a and b and a != b:
        out["warning"] = f"This divides amounts in {', '.join(sorted(a))} by amounts in {', '.join(sorted(b))}"
    if "groups" in top:
        parts = {g["group"]: g["value"] for g in bottom["_groups"]}
        # A group that only the second metric has is a real zero: none of its objects met the conditions.
        rows = {**{g: {"group": g, "value": 0, "objects": 0} for g in parts}, **{g["group"]: g for g in top["_groups"]}} \
            if top["_adds_up"] else {g["group"]: g for g in top["_groups"]}
        ranked = _ranked([{**g, "value": ratio(g["value"], parts.get(k))} for k, g in rows.items()])
        out["groups"], out["groups_hidden"] = ranked[:MAX_GROUPS], max(0, len(ranked) - MAX_GROUPS)
        out["_groups"] = ranked
    return out


def _ranked(groups: list[dict]) -> list[dict]:
    return sorted(groups, key=lambda x: (-(_number(x["value"]) or Decimal(0)), str(x["group"])))


def current(conn: Connection, ws: str, d: MeasureDefinition, view: View, sample: int = 0, every_group: bool = False) -> dict:
    """The value now, divided by the other metric if there is one. The references must already be checked."""
    base = _base(conn, ws, d, view)
    out = _tally(conn, ws, d, sample)
    if base is not None:
        out = _divide(out, base, _tally(conn, ws, base))
    if every_group and "groups" in out:
        out["groups"], out["groups_hidden"] = out["_groups"], 0
    return _public(out)


def _tally(conn: Connection, ws: str, d: MeasureDefinition, sample: int = 0,
           past: tuple[Past, date] | None = None) -> dict:
    """The value now, or at the end of the day in ``past``, with how many objects made it up, how many could not
    be used, and a warning if they mix currencies."""
    types = G._type_map(conn, ws)
    t = I.target(conn, ws, d.object_type_id)
    if t is None:
        raise ActionError("Object type not found", 404)
    left_out: Counter = Counter()
    groups: dict[str | None, list] = defaultdict(list)
    values, currencies, nodes = [], set(), []
    currency = next((p["name"] for p in t.properties
                     if re.fullmatch(r"currency(_?code)?", p["name"], re.I)), None)
    for o, props in _matching(conn, ws, d, t, left_out, past=past):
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
                 "_currencies": currencies if d.aggregate in ("sum", "avg", "min", "max") else set(),
                 "warning": None, "as_of": (end_of(past[1]) if past else T.now()).isoformat()}
    if len(currencies) > 1 and d.aggregate in ("sum", "avg", "min", "max") and d.group_by != currency:
        out["warning"] = f"This mixes amounts in {', '.join(sorted(currencies))}. Group by {currency}, or filter to one"
    if d.group_by:
        ranked = _ranked([{"group": g, "value": _aggregate(d.aggregate, v), "objects": len(v)} for g, v in groups.items()])
        out["_groups"], out["_adds_up"] = ranked, d.aggregate in ("count", "sum", "count_distinct")
        out["groups"], out["groups_hidden"] = ranked[:MAX_GROUPS], max(0, len(ranked) - MAX_GROUPS)
    if sample:
        out["objects"] = nodes
    return out


# --------------------------------------------------------------------------- the past
class _History:
    """One measure on earlier days. The definition is today's; the objects, values and links are the ones known then."""

    def __init__(self, conn: Connection, ws: str, d: MeasureDefinition, view: View):
        self.conn, self.ws, self.d = conn, ws, d
        t = _check_references(conn, ws, d, view)
        try:
            self.past = Past(conn, ws, t.type_ids, {c.link_type_id for c in d.conditions if c.link_type_id})
        except TooMuchHistory as exc:
            raise ActionError(str(exc), 413) from exc
        self.first_day = self.past.first_day
        # Values from before a rename are stored under the old name, so counting them would show a false drop.
        used = {p for p in (d.property, d.group_by, *(c.property for c in d.conditions)) if p}
        self.renamed = self.past.renamed_on({(tid, p if m is None else m.get(p, p)) for tid, m in t.maps.items() for p in used})
        if self.renamed and (self.first_day is None or self.renamed[1].date() > self.first_day):
            self.first_day = self.renamed[1].date()
        else:
            self.renamed = None
        base = _base(conn, ws, d, view)
        self.base = _History(conn, ws, base, view) if base else None
        if self.base and self.base.first_day and (self.first_day is None or self.base.first_day > self.first_day):
            self.first_day, self.renamed = self.base.first_day, self.base.renamed

    @property
    def why(self) -> str:
        """Why nothing is known before the first day."""
        if self.renamed:
            return f"{self.renamed[0]} had another name until then"
        return "that is when DataGram first learnt of these objects"

    def on(self, day: date, sample: int = 0) -> dict:
        today = T.now().date()
        if day > today:
            raise ActionError("That day has not happened yet")
        if day < today and (self.first_day is None or day < self.first_day):
            since = f"Nothing is known before {self.first_day}: {self.why}" if self.first_day else "There is no data yet"
            raise ActionError(since, 404)
        return _public(self._tally(day, sample))

    def _tally(self, day: date, sample: int) -> dict:
        top = _tally(self.conn, self.ws, self.d, sample, None if day == T.now().date() else (self.past, day))
        return _divide(top, self.base.d, self.base._tally(day, 0)) if self.base else top


def _saved(conn: Connection, ws: str, name: str) -> tuple[MeasureDefinition, sa.Row] | None:
    row = conn.execute(sa.select(T.measures).where(T.measures.c.workspace_id == ws, T.measures.c.name == name)).first()
    return (MeasureDefinition.model_validate(row.definition), row) if row else None


def history(conn: Connection, ws: str, name: str, view: View, days: int = 30) -> dict | None:
    """The value at the end of up to 31 evenly spaced days, and now. A large type gets fewer days."""
    found = _saved(conn, ws, name)
    if found is None:
        return None
    d, row = found
    past = _History(conn, ws, d, view)
    today = T.now().date()
    start = max(past.first_day or today, today - timedelta(days=days))
    most = max(6, min(MAX_POINTS, MAX_READS // max(1, len(past.past.lives) + (len(past.base.past.lives) if past.base else 0)))) - 1
    step = max(1, -(-(today - start).days // most))
    asked = [today - timedelta(days=k) for k in range((today - start).days, -1, -1) if k % step == 0]
    if start < asked[0]:
        asked = [start, *asked]  # so that the first known day is always there
    points = []
    for day in asked:
        r = past.on(day)
        points.append({"on": day.isoformat(), "value": r["value"], "objects_used": r["objects_used"],
                       "left_out": r["left_out"], "warning": r["warning"]})
    return {"name": d.name, "title": d.title, "kind": d.kind, "percent": d.percent, "version": row.version, "days": days, "points": points,
            "first_day": past.first_day.isoformat() if past.first_day else None,
            "note": f"Nothing is known before {past.first_day}: {past.why}" if past.first_day and past.first_day > today - timedelta(days=days) else None}


def say_history(h: dict) -> str:
    """One or two plain sentences for how a measure moved."""
    known = [p for p in h["points"] if p["value"] is not None]
    if len(known) < 2:
        return f"{h['title']}: there is no earlier value to compare with. {h['note'] or 'No past day has a usable value'}."
    first, last = known[0], known[-1]
    pc = h["percent"]
    text = f"{h['title']}: {_shown(first['value'], pc)} on {first['on']}, {_shown(last['value'], pc)} on {last['on']}"
    a, b = _number(first["value"]), _number(last["value"])
    if a is not None and b is not None:
        text += " (no change)" if a == b else f" ({'up' if b > a else 'down'} {_shown(_plain(abs(b - a)), pc, ' points')})"
        top = max(known, key=lambda p: _number(p["value"]) or Decimal(0))
        if top["value"] not in (first["value"], last["value"]):
            text += f". The highest was {_shown(top['value'], pc)} on {top['on']}"
    warning = next((p["warning"] for p in reversed(known) if p["warning"]), None)
    return text + "." + (f" {warning}." if warning else "") + (f" {h['note']}." if h["note"] else "")


def _shown(v: int | float | str | None, percent: bool = False, unit: str = "%") -> str:
    if percent and (n := _number(v)) is not None:
        return f"{_plain((n * 100).quantize(Decimal('0.01'))):,}{unit}"
    return f"{v:,}" if isinstance(v, (int, float)) else str(v)


# --------------------------------------------------------------------------- definitions
def save(conn: Connection, ws: str, d: MeasureDefinition, user: dict, view: View) -> str:
    t = _check_references(conn, ws, d, view)
    _base(conn, ws, d, view)
    if d.over and (users := divided_by(conn, ws, d.name)):
        raise ActionError(f"{users[0]} is divided by this metric, so this one cannot be divided too", 409)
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


def divided_by(conn: Connection, ws: str, name: str) -> list[str]:
    """Titles of the metrics that divide by ``name``."""
    m = T.measures.c
    return [r.title for r in conn.execute(sa.select(m.title, m.definition).where(
        m.workspace_id == ws, m.kind == "metric").order_by(m.title)) if r.definition.get("over") == name]


def list_measures(conn: Connection, ws: str, view: View, name: str | None = None, sample: int = 0,
                  day: date | None = None, every_group: bool = False) -> list[dict]:
    """Each measure with its value now, or at the end of ``day``. ``every_group`` lifts the limit on groups."""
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
            item["result"] = _History(conn, ws, d, view).on(day, sample) if day else \
                current(conn, ws, d, view, sample, every_group)
        except ActionError as exc:
            item["problem"] = str(exc) if exc.status == 403 or day else f"{exc}. Edit or delete this {d.kind}"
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


def match_question(conn: Connection, ws: str, question: str, view: View, day: date | None = None) -> dict | None:
    """The saved measure whose whole title appears in the question. The most specific one wins."""
    asked = _bag(question)
    best: tuple[int, str] | None = None
    for r in conn.execute(sa.select(T.measures.c.name, T.measures.c.title).where(T.measures.c.workspace_id == ws)
                          .order_by(T.measures.c.name)):
        words = _bag(r.title)
        if words and words <= asked and (best is None or len(words) > best[0]):
            best = (len(words), r.name)
    return list_measures(conn, ws, view, best[1], sample=50, day=day)[0] if best else None


def say(m: dict) -> str:
    """One plain sentence for a measure's result."""
    r = m["result"]
    if r is None:
        return f"{m['title']} cannot be calculated: {m['problem']}."
    if over := r.get("over"):
        parts = f"{_shown(r['divided'])} divided by {_shown(over['value'])} ({over['title']})"
        value = "no value" if r["value"] is None else _shown(r["value"], m["percent"])
        lost = sum(v for x in (r, over) for k, v in x["left_out"].items() if k != "referenced_only")
        return (f"{m['title']}: {value}, which is {parts}."
                + (f" {lost} were left out because their value is missing or not a number." if lost else "")
                + (f" {r['warning']}." if r["warning"] else ""))
    skipped = sum(v for k, v in r["left_out"].items() if k != "referenced_only")
    if m["kind"] == "rule":
        text = f"{m['title']}: {r['value']} {m['object_type']} object(s) need attention."
    elif r["value"] is None:
        text = f"{m['title']}: no {m['object_type']} object has a usable value."
    else:
        text = f"{m['title']}: {_shown(r['value'])}, from {r['objects_used']} {m['object_type']} object(s)."
    if skipped:
        text += f" {skipped} were left out because their value is missing or not a number."
    return text + (f" {r['warning']}." if r["warning"] else "")
